"""Bot 1 – neues Kleidungsstück erfassen.

Neue Teile: nur Fotos schicken -> Auswertung + Prüfung -> Einkaufstyp, EK, Rechnungs-/Bestellnr, Shopify?
Altbestand: Zeile aus der alten Tabelle (tab-getrennt) schicken, gern mit Fotos -> Prüfung ->
Einkaufstyp, Rechnungs-/Bestellnr, schon in Shopify? Danach Speichern im Master-Sheet.
Befehle: /neu, /online VS-0042, /ausgabe (sonstige Ausgabe erfassen), /abbrechen
"""
import asyncio
import base64
import json
import logging
import os
import re
from datetime import datetime

import anthropic
from dotenv import load_dotenv
from telegram import InlineKeyboardButton as Btn
from telegram import InlineKeyboardMarkup as Markup
from telegram import Update
from telegram.ext import (Application, CallbackQueryHandler, CommandHandler, ContextTypes,
                          MessageHandler, filters)

load_dotenv()
logging.basicConfig(level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("bot-neu")

import sheets  # noqa: E402
from schema import (COMMISSION_SHARES, EINKAUFSTYPEN, KEYMAP, MONEY_KEYS, classify_purchase,  # noqa: E402
                    find_alt_nr, num, parse_date, parse_legacy_line)

TOKEN = os.getenv("TELEGRAM_TOKEN_NEU") or os.environ["TELEGRAM_TOKEN"]
ALLOWED = {int(x) for x in os.environ["ALLOWED_USER_IDS"].split(",") if x.strip()}
MODEL = os.getenv("CLAUDE_MODEL", "claude-sonnet-5-5")
SHOPIFY_ON = bool(os.getenv("SHOPIFY_SHOP"))
if SHOPIFY_ON:
    import shopify_api as sh

claude = anthropic.AsyncAnthropic()  # liest ANTHROPIC_API_KEY aus der Umgebung
sessions: dict[int, dict] = {}


def today():
    return datetime.now(sheets.TZ).date()


# ---------------------------------------------------------------- Felder
FIELDS = [
    dict(key="beschreibung", label="Beschreibung", kind="text", required=True,
         q="Was ist das für ein Teil? (z. B. „Levi's 501 Jeans blau“)"),
    dict(key="brand", label="Marke", kind="text", ask=False, q="Welche Marke?"),
    dict(key="kategorie", label="Kategorie", kind="text", ask=False,
         q="Kategorie? (z. B. Jacken, Jeans, Pullover)"),
    dict(key="groesse", label="Größe", kind="text", ask=False, q="Welche Größe?"),
    dict(key="zustand", label="Zustand", kind="choice", ask=False, q="Zustand?",
         choices=["Neu mit Etikett", "Sehr gut", "Gut", "Gebrauchsspuren"]),
    dict(key="alt_nr", label="Alte Inventarnummer", kind="text", legacy=True, ask=False,
         q="Alte Inventarnummer (AXXXX)?"),
    dict(key="einkaufstyp", label="Einkaufstyp", kind="choice", required=True, q="Einkaufstyp?",
         choices=EINKAUFSTYPEN),
    dict(key="tausch_nr", label="Tausch-Nr", kind="text", tausch=True, required=True,
         q="Zu welchem Tausch gehört das Stück? Tausch-Nr (z. B. TS-0003) – die steht in der Bestätigung vom Verkaufs-Bot."),
    dict(key="einkaufspreis", label="Einkaufspreis (EK gesamt)", kind="money", required=True,
         q="Einkaufspreis (EK) in €, gesamt inkl. Versand, Zoll und Gebühren?"),
    dict(key="rechnung", label="Rechnungs-/Bestellnr.", kind="text",
         q="Rechnungs- oder Bestellnummer? (ohne Beleg: Überspringen)"),
    dict(key="kaufdatum", label="Kaufdatum", kind="date", ask=False, default="today",
         q="Kaufdatum? (TT.MM.JJJJ oder „Heute“)"),
    dict(key="soll_vk", label="Soll-Verkaufspreis", kind="money", ask=False,
         q="Geplanter Verkaufspreis in €?"),
    dict(key="bemerkung", label="Bemerkung", kind="text", ask=False, q="Bemerkung? (Mängel, Besonderheiten)"),
    dict(key="in_shopify", label="Schon in Shopify", kind="bool", legacy=True, required=True,
         q="Ist das Teil schon in Shopify vorhanden?"),
    dict(key="online", label="In Shopify hochladen", kind="bool", required=True,
         q="Soll das Teil in Shopify hochgeladen werden?"),
]
BY_KEY = {f["key"]: f for f in FIELDS}
REQUIRED_IF_ONLINE = ("groesse", "soll_vk")
# Diese Felder werden nie aus Bildern geraten, sondern immer gefragt bzw. aus der Altzeile übernommen
SKIP_PREFILL = {"online", "in_shopify", "alt_nr"}
STATUS_LABEL = {"DRAFT": "Entwurf", "ACTIVE": "Aktiv", "ARCHIVED": "Archiviert"}


def is_commission(sess):
    return sess["data"].get("einkaufstyp") in COMMISSION_SHARES


def applies(sess, f):
    """Altbestands-Felder (alte Nummer, schon in Shopify?) gibt es nur bei Teilen aus der alten Tabelle."""
    if f.get("tausch"):                       # Tausch-Nr gibt es nur beim Einkaufstyp „Tausch“
        return sess["data"].get("einkaufstyp") == "Tausch"
    return bool(sess.get("legacy")) or not f.get("legacy")


SYSTEM_PREFILL = """Du bekommst Bilder und/oder Text zu einem gebrauchten Kleidungsstück für ein \
Vintage-Designer-Geschäft. Bilder können sein: Fotos des Teils selbst, Fotos von Etiketten \
(Marke, Größe, Material, Pflegeetikett) oder Screenshots (Vinted, Bestellung, Beleg, Chat). \
Übernimm alles, was du SELBST sehen oder lesen kannst. Antworte NUR mit einem JSON-Objekt, ohne \
Erklärung und ohne Markdown. Felder (null, wenn nicht ersichtlich – erfinde nichts):
- beschreibung: kurz, Artikeltyp + Farbe + auffälliges Merkmal, z. B. "Levi's 501 Jeans blau"
- brand: nur wenn auf Etikett, Logo oder Screenshot lesbar – nicht aus dem Stil raten
- kategorie (z. B. Jacken, Jeans, Pullover), groesse (bevorzugt vom Etikett)
- zustand: genau einer von "Neu mit Etikett", "Sehr gut", "Gut", "Gebrauchsspuren" – nur wenn das \
Bild eine Einschätzung erlaubt
- einkaufstyp: "Online" bei Kauf über Buyee, Vinted, Fleek oder einen anderen Online-Shop, "Cash" bei \
Wholesale/Barkauf, "Commission30"/"Commission50" nur wenn ausdrücklich genannt – nur aus Screenshot/Text, sonst null
- einkaufspreis: Gesamtbetrag in EUR, den man bezahlt hat (Artikel + Versand + Käuferschutz/Gebühren + \
Zoll), NUR aus Screenshot/Beleg/Text, nie aus einem Kleidungsfoto schätzen
- rechnung (Bestell-/Transaktions-/Rechnungsnummer), kaufdatum (YYYY-MM-DD), \
soll_vk (nur wenn der Nutzer einen Wunschpreis nennt)
- bemerkung: NUR wenn Bilder vorhanden sind: ein fertiger Verkaufstext auf Deutsch, der 1:1 als \
Shopify-Beschreibung verwendet werden kann: 2 bis 4 Sätze, sachlich-stilvoll ohne Übertreibung und ohne \
Emojis; nur was auf den Bildern zu sehen oder zu lesen ist (Schnitt, Farbe, Material laut Etikett, \
Details, Mängel ehrlich benannt). Keine Größe, kein Preis, kein Status, keine Quelle, keine \
Inventarnummer. Ohne Bilder null.
- bilder: Liste mit genau einem Eintrag pro Bild in der Reihenfolge der Bilder: "artikelfoto" \
(Foto des Teils, auch Detailfoto), "etikett", "screenshot" (App/Beleg/Chat) oder "sonstiges"
- unsicher: Liste der Feldnamen oben, bei denen du dir nicht sicher bist"""

SYSTEM_DRAFT = """Du schreibst Shopify-Produkttexte für einen Vintage-Designer-Store (Deutsch, \
sachlich-stilvoll, keine Übertreibungen, nichts erfinden, nur angegebene Fakten). \
Antworte NUR mit einem JSON-Objekt ohne Markdown:
{"titel": "Marke + Artikel + Farbe/Merkmal", "beschreibung_html": "<p>…</p><ul><li>Größe</li>\
<li>Zustand</li>…</ul>", "tags": ["…"], "produkttyp": "…", "groesse": "…", "zustand": "…", \
"verkaufspreis": Zahl}
Bei einer Korrektur bekommst du den bisherigen Entwurf plus die Änderung und gibst den kompletten \
neuen Entwurf zurück. Enthält die Eingabe einen "verkaufstext", übernimm ihn unverändert (höchstens in Absätze \
gegliedert) als Haupttext von beschreibung_html und ergänze nur die Liste mit Größe und Zustand; schreibe \
keinen eigenen Beschreibungstext dazu. Interne Nummern gehören nie in den Text."""


def new_session():
    return {"mode": "start", "data": {}, "current": None, "image": None,
            "article": None, "photos": [], "notes": [], "draft": None, "colls": None, "coll_list": None,
            "imgs": [], "caption": "", "task": None, "reply": None,
            "auto": set(), "unsure": set(), "classes": [], "legacy": False, "legacy_info": {}}


def set_value(sess, key, value):
    d = sess["data"]
    prev_type = d.get("einkaufstyp")
    d[key] = value
    if key == "beschreibung":
        sess["legacy_info"].pop("old_name", None)
    if key == "einkaufstyp":
        if value == "Tausch":
            d.pop("einkaufspreis", None)       # kommt aus dem Tausch-Datensatz
        elif prev_type == "Tausch":
            d.pop("tausch_nr", None)
            sess.pop("tausch_offen", None)
            d.pop("einkaufspreis", None)
        if value in COMMISSION_SHARES:
            d["einkaufspreis"] = None
            sess["auto"].discard("einkaufspreis")
        elif prev_type in COMMISSION_SHARES and d.get("einkaufspreis") is None:
            d.pop("einkaufspreis", None)   # war Commission, jetzt echter Einkauf -> Preis wird gefragt
    if key == "einkaufspreis":
        sess["legacy_info"].pop("parts", None)  # Aufschlüsselung der alten Tabelle gilt dann nicht mehr
    sess["auto"].discard(key)
    sess["unsure"].discard(key)


REVIEW_KB = Markup([[Btn("✅ Passt – weiter", callback_data="w:ok"), Btn("✏️ Ändern", callback_data="w:edit")],
                    [Btn("❌ Abbrechen", callback_data="w:cancel")]])
CLASS_LABEL = {"artikelfoto": "Artikelfoto", "etikett": "Etikett", "screenshot": "Screenshot",
               "sonstiges": "sonstiges"}


def fmt_parts(parts):
    return " + ".join(fmt("money", p) for p in parts) + f" = {fmt('money', sum(parts))}"


def legacy_notes(sess):
    info, lines = sess.get("legacy_info") or {}, []
    if info.get("parts") and len(info["parts"]) > 1:
        lines.append(f"EK gesamt = {fmt_parts(info['parts'])}")
    if info.get("old_name") and info["old_name"] != (sess["data"].get("beschreibung") or ""):
        lines.append(f"Name in der alten Tabelle: „{info['old_name']}“ – durch den Namen aus den Bildern ersetzt "
                     "(über „Ändern“ anpassbar).")
    for w in info.get("warnings", []):
        lines.append(f"⚠️ {w}")
    if sess.get("legacy"):
        lines.append("Kaufdatum bleibt bei Altbestand leer, damit der Einkauf nicht noch einmal in der "
                     "neuen EÜR zählt (über „Ändern“ setzbar).")
    return lines


def review_text(sess):
    head = ("Das habe ich aus der alten Tabelle und den Bildern übernommen" if sess.get("legacy")
            else "Das habe ich aus den Bildern/dem Text erkannt")
    lines = [f"{head} (🔍 = erkannt, ❓ = unsicher):"]
    for f in FIELDS:
        k = f["key"]
        if k in sess["auto"] and applies(sess, f):
            lines.append(f"{'❓' if k in sess['unsure'] else '🔍'} {f['label']}: "
                         f"{fmt(f['kind'], sess['data'].get(k))}")
    notes = legacy_notes(sess)
    if notes:
        lines.append("")
        lines += notes
    if sess["classes"]:
        counts = {}
        for c in sess["classes"]:
            counts[CLASS_LABEL.get(c, "sonstiges")] = counts.get(CLASS_LABEL.get(c, "sonstiges"), 0) + 1
        lines.append("\nBilder: " + ", ".join(f"{n}× {label}" for label, n in counts.items()))
        if sess["photos"]:
            lines.append(f"{len(sess['photos'])} Artikelfoto(s) merke ich mir für Shopify.")
    lines.append("\nStimmt das? Mit „Ändern“ korrigierst du Felder, mit „Passt“ frage ich nur noch "
                 "nach den fehlenden Angaben (Einkaufstyp, Rechnungs-/Bestellnr. …).")
    return "\n".join(lines)


async def show_review(sess, reply):
    sess["mode"], sess["current"] = "review", None
    await reply(review_text(sess), REVIEW_KB)


# ---------------------------------------------------------------- Hilfen
def fmt(kind, v):
    if v is None or v == "":
        return "–"
    if kind == "money":
        return f"{float(v):.2f}".replace(".", ",") + " €"
    if kind == "bool":
        return "Ja" if v else "Nein"
    if kind == "date":
        y, m, d = str(v).split("-")
        return f"{d}.{m}.{y}"
    return str(v)


def is_required(sess, f):
    needs_shop_data = sess["data"].get("online") is True and not sess["data"].get("in_shopify")
    if f["key"] == "einkaufspreis" and is_commission(sess):
        return False                       # Kommissionsware wurde nie eingekauft
    return bool(f.get("required")) or (needs_shop_data and f["key"] in REQUIRED_IF_ONLINE)


def next_field(sess):
    data = sess["data"]
    if is_commission(sess):
        data["einkaufspreis"] = None       # Commission30/50: kein Einkaufspreis, Provision = Anteil vom Verkaufspreis
    for f in FIELDS:
        k = f["key"]
        if not applies(sess, f) or k in data:
            continue
        if k == "online" and data.get("in_shopify") is True:
            data["online"] = True  # schon in Shopify -> nichts hochzuladen, nur zu verknüpfen
            continue
        if f.get("ask", True) is False:
            # Altbestand hat kein bekanntes Kaufdatum -> leer lassen statt "heute"
            if "default" in f and not (sess.get("legacy") and k == "kaufdatum"):
                data[k] = today().isoformat() if f["default"] == "today" else f["default"]
            continue
        return f
    if data.get("online") is True and not data.get("in_shopify"):
        for k in REQUIRED_IF_ONLINE:
            if data.get(k) in (None, ""):
                return BY_KEY[k]
    return None


def question_text(sess, f):
    if f["key"] == "einkaufspreis" and sess["data"].get("einkaufstyp") == "Tausch" and sess.get("tausch_offen"):
        offen = " / ".join(f"{v:.2f}".replace(".", ",") + " €" for v in sess["tausch_offen"])
        return f"Wert dieses Tauschstücks in €? Noch offen bei {sess['data'].get('tausch_nr')}: {offen}"
    hint = (sess.get("legacy_info") or {}).get("hints", {}).get(f["key"])
    return f"{f['q']}\n(Alte Tabelle: {hint})" if hint else f["q"]


def question_kb(sess, f):
    rows, k = [], f["kind"]
    if k == "choice":
        btns = [Btn(c, callback_data=f"w:c:{i}") for i, c in enumerate(f["choices"])]
        rows += [btns[i:i + 2] for i in range(0, len(btns), 2)]
    elif k == "bool":
        rows.append([Btn("Ja", callback_data="w:b:1"), Btn("Nein", callback_data="w:b:0")])
    elif k == "date":
        rows.append([Btn("Heute", callback_data="w:today")])
    elif k == "money" and f.get("zero_button"):
        rows.append([Btn("0 €", callback_data="w:zero")])
    tail = []
    if not is_required(sess, f) and k not in ("bool", "date"):
        tail.append(Btn("Überspringen", callback_data="w:skip"))
    tail.append(Btn("❌ Abbrechen", callback_data="w:cancel"))
    rows.append(tail)
    return Markup(rows)


CONFIRM_KB = Markup([[Btn("✅ Speichern", callback_data="w:save"), Btn("✏️ Ändern", callback_data="w:edit")],
                     [Btn("❌ Abbrechen", callback_data="w:cancel")]])
PHOTO_KB = Markup([[Btn("📷 Fotos fertig", callback_data="s:done")],
                   [Btn("🗑 Fotos zurücksetzen", callback_data="s:reset"), Btn("Später", callback_data="s:later")]])
DRAFT_KB = Markup([[Btn("📚 Kollektionen wählen", callback_data="s:coll")],
                   [Btn("🛍 In Shopify anlegen (Entwurf)", callback_data="s:create")],
                   [Btn("Später", callback_data="s:later")]])


def coll_kb(sess):
    rows, btns = [], []
    for i, c in enumerate(sess["coll_list"]):
        mark = "✅" if c["id"] in sess["colls"] else "☐"
        btns.append(Btn(f"{mark} {c['title']}"[:40], callback_data=f"s:c:{i}"))
    rows += [btns[i:i + 2] for i in range(0, len(btns), 2)]
    rows.append([Btn("✔️ Fertig", callback_data="s:cdone")])
    return Markup(rows)


def coll_plan(sess):
    """Was aus den gewählten Kollektionen folgt: Tags, Produkttyp, Hersteller, manuelle Kollektionen, Warnungen."""
    res = {"tags": [], "type": None, "vendor": None, "manual": [], "warn": [], "names": []}
    for c in sess.get("coll_list") or []:
        if c["id"] not in (sess.get("colls") or set()):
            continue
        pl = sh.collection_plan(c)
        res["names"].append(c["title"])
        if pl["manual"]:
            res["manual"].append(c)
        res["tags"] += [t for t in pl["tags"] if t not in res["tags"]]
        res["type"] = pl["type"] or res["type"]
        res["vendor"] = pl["vendor"] or res["vendor"]
        if pl["warn"]:
            res["warn"].append(pl["warn"])
    return res


def summary(sess):
    d = sess["data"]
    lines = ["Das wird gespeichert:"]
    for f in FIELDS:
        if applies(sess, f):
            value = fmt(f["kind"], d.get(f["key"]))
            if f["key"] == "einkaufspreis" and is_commission(sess):
                pct = round(COMMISSION_SHARES[d["einkaufstyp"]] * 100)
                value = f"keiner (Commission – wir behalten {pct} % vom Verkaufspreis)"
            lines.append(f"• {f['label']}: {value}")
    notes = legacy_notes(sess)
    if notes:
        lines.append("")
        lines += notes
    lines.append("\nBeleg-Screenshot: " + ("ja" if sess["image"] else "nein"))
    return "\n".join(lines)


async def advance(sess, reply):
    if sess.pop("edit_from", None) == "review":
        await show_review(sess, reply)
        return
    f = next_field(sess)
    if f is None:
        sess["mode"], sess["current"] = "confirm", None
        await reply(summary(sess), CONFIRM_KB)
        return
    sess["mode"], sess["current"] = "collect", f["key"]
    await reply(question_text(sess, f), question_kb(sess, f))


async def extract(content, system):
    resp = await claude.messages.create(model=MODEL, max_tokens=1500, system=system,
                                        messages=[{"role": "user", "content": content}])
    text = "".join(b.text for b in resp.content if b.type == "text")
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError(f"Keine JSON-Antwort: {text[:200]}")
    return json.loads(m.group(0))


async def download_photo(msg) -> bytes:
    f = await msg.photo[-1].get_file()
    return bytes(await f.download_as_bytearray())


def image_block(data: bytes):
    return {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                        "data": base64.b64encode(data).decode()}}


async def safe_edit(q, text, kb=None):
    try:
        await q.edit_message_text(text, reply_markup=kb)
    except Exception as e:  # z. B. "message is not modified"
        log.debug("edit_message_text: %s", e)


# ---------------------------------------------------------------- Vorbefüllen
async def prefill(sess, text=None):
    imgs = sess["imgs"][:8]
    text = sess["caption"] if text is None else text
    content = [image_block(i) for i in imgs]
    content.append({"type": "text", "text": text or "Werte die Bilder aus."})
    ex = await extract(content, SYSTEM_PREFILL)
    classes = ex.get("bilder")
    if not (isinstance(classes, list) and len(classes) == len(imgs)):
        classes = ["sonstiges"] * len(imgs)
    sess["classes"] = classes
    sess["photos"] = [i for i, c in zip(imgs, classes) if c == "artikelfoto"]
    shots = [i for i, c in zip(imgs, classes) if c == "screenshot"]
    sess["image"] = shots[0] if shots else None
    unsure = ex.get("unsicher") if isinstance(ex.get("unsicher"), list) else []
    for f in FIELDS:
        k = f["key"]
        v = ex.get(k)
        if k in SKIP_PREFILL or v in (None, ""):
            continue
        if k == "bemerkung" and not imgs:
            continue                      # ohne Bilder gibt es nichts zu analysieren
        if k == "einkaufstyp":
            v = classify_purchase(str(v))
            if not v:
                continue
        if f["kind"] == "money":
            v = num(v)
        elif f["kind"] == "date":
            v = parse_date(str(v), today())
        else:
            v = str(v).strip()
        if v not in (None, ""):
            sess["data"][k] = v
            sess["auto"].add(k)
            if k in unsure:
                sess["unsure"].add(k)


def sales_text(bemerkung):
    """Bemerkung ohne den internen Teil „Alte Inventarnummer: …“ – das ist der Text für Shopify."""
    parts = [p.strip() for p in (bemerkung or "").split(" | ")
             if p.strip() and not p.strip().startswith("Alte Inventarnummer:")]
    return " ".join(parts)


def finalize_bemerkung(sess, remark=None):
    """Bemerkung = (Bemerkung aus der alten Tabelle) + Analyse aus den Bildern + alte Inventarnummer – sonst nichts."""
    d = sess["data"]
    parts = [remark, d.get("bemerkung"), f"Alte Inventarnummer: {d['alt_nr']}" if d.get("alt_nr") else None]
    text = " | ".join(p.strip() for p in parts if p and str(p).strip())
    if text:
        d["bemerkung"] = text
        sess["auto"].add("bemerkung")


def reset_start(sess):
    sess.update(mode="start", imgs=[], caption="", task=None)


async def begin_legacy(chat, sess, legacy, reply):
    """Teil aus der alten Tabelle: Daten der Zeile übernehmen, Bilder ergänzend auswerten.
    Gibt False zurück, wenn abgebrochen wurde (Zeile unbrauchbar oder schon vorhanden)."""
    err = legacy.get("error")
    if err == "mehrere":
        reset_start(sess)
        await reply("Ich sehe mehrere Tabellenzeilen. Bitte schick pro Nachricht genau eine Zeile "
                    "(gern zusammen mit den Fotos dieses Teils).")
        return False
    if err == "status":
        reset_start(sess)
        await reply(f"Der Status „{legacy['status']}“ ist mir neu. Ich übernehme nur Teile mit Status INSTOCK "
                    "(Lagerbestand). Verkaufte Teile bitte direkt im Sheet nachtragen.")
        return False
    d = legacy["data"]
    if d.get("alt_nr"):
        try:
            rows = await asyncio.to_thread(sheets.find_rows, "Alte Artikelnummer", d["alt_nr"])
        except Exception:
            log.exception("Duplikat-Prüfung fehlgeschlagen")
            rows = []
        if rows:
            info = await asyncio.to_thread(sheets.row_dict, rows[0])
            reset_start(sess)
            await reply(f"⚠️ {d['alt_nr']} ist schon als {info.get('Artikelnummer') or '?'} im Sheet "
                        f"(Zeile {rows[0]}). Ich habe nichts angelegt.")
            return False
    sess["legacy"] = True
    sess["legacy_info"] = {"hints": legacy["hints"], "parts": legacy["parts"], "warnings": legacy["warnings"]}
    if sess["imgs"]:
        await reply(f"Übernehme die Zeile und werte {len(sess['imgs'])} Bild(er) aus …")
        known = {k: d[k] for k in ("beschreibung", "brand") if d.get(k)}
        text = ("Bekannte Daten aus der alten Tabelle: " + json.dumps(known, ensure_ascii=False)
                + ". Wenn du anhand der Bilder einen besseren, genaueren Namen für das Kleidungsstück kennst "
                "(Marke, Modell/Schnitt, Farbe, Besonderheit), gib ihn in „beschreibung“ zurück, sonst den "
                "bekannten Namen. Ergänze fehlende Angaben (Kategorie, Größe, Zustand) aus den Bildern und "
                "schreibe den Verkaufstext in „bemerkung“.")
        try:
            await prefill(sess, text)
        except Exception:
            log.exception("Auslesen fehlgeschlagen")
            await reply("Die Bilder konnte ich nicht auslesen – ich nehme nur die Daten aus der Zeile.")
    better_name = sess["data"].get("beschreibung") if sess["imgs"] else None   # aus den Bildern erkannt
    for k, v in d.items():
        if k in ("bemerkung", "status") or (k == "beschreibung" and better_name):
            continue                       # Name aus den Bildern ersetzt den Namen aus der Zeile
        sess["data"][k] = v
        sess["auto"].add(k)
        sess["unsure"].discard(k)
    if better_name and d.get("beschreibung") and better_name.strip() != d["beschreibung"].strip():
        sess["legacy_info"]["old_name"] = d["beschreibung"]
        sess["auto"].add("beschreibung")
    sess["data"]["status"] = d["status"]
    finalize_bemerkung(sess, d.get("bemerkung"))
    sess["data"]["legacy"] = True
    return True


async def process_start(chat, sess):
    """Wartet kurz (Fotoalben kommen als einzelne Nachrichten), wertet dann alles zusammen aus."""
    try:
        await asyncio.sleep(3.0 if sess["imgs"] else 0.0)
    except asyncio.CancelledError:
        return
    sess["mode"] = "busy"
    reply = sess["reply"]
    legacy = parse_legacy_line(sess["caption"])
    if legacy:
        if not await begin_legacy(chat, sess, legacy, reply):
            return
    elif sess["imgs"] or sess["caption"].lower() != "manuell":
        if sess["imgs"]:
            await reply(f"Werte {len(sess['imgs'])} Bild(er) aus …")
        try:
            await prefill(sess)
        except Exception:
            log.exception("Auslesen fehlgeschlagen")
            await reply("Das konnte ich nicht auslesen – wir gehen es Schritt für Schritt durch.")
        alt = find_alt_nr(sess["caption"])  # AXXXX in der Nachricht -> als alte Inventarnummer vermerken
        if alt:
            sess["data"]["alt_nr"] = alt
            finalize_bemerkung(sess)
    if sessions.get(chat) is not sess:
        return
    if sess["auto"]:
        await show_review(sess, reply)
    else:
        await advance(sess, reply)


# ---------------------------------------------------------------- Antworten im Wizard
def parse_answer(f, text):
    t, k = text.strip(), f["kind"]
    if k == "money":
        return num(t) if re.search(r"\d", t) else None
    if k == "date":
        return parse_date(t, today())
    if k == "bool":
        low = t.lower()
        return True if low in ("ja", "j", "yes", "y", "1") else False if low in ("nein", "n", "no", "0") else None
    if k == "choice":
        for c in f["choices"]:
            if c.lower() == t.lower():
                return c
    return t or None


async def handle_text_answer(sess, text, reply):
    f = BY_KEY[sess["current"]]
    if f["key"] == "tausch_nr":
        nr = text.strip().upper()
        info = await asyncio.to_thread(sheets.tausch_info, nr)
        if not info:
            await reply(f"Einen Tausch „{nr}“ finde ich nicht (Tab „Tausch“). Bitte die Nummer aus der "
                        "Bestätigung vom Verkaufs-Bot, z. B. TS-0003.", question_kb(sess, f))
            return
        if not info["offen"]:
            await reply(f"Bei {nr} sind schon alle Tauschstücke angelegt.", question_kb(sess, f))
            return
        set_value(sess, "tausch_nr", nr)
        sess["tausch_offen"] = info["offen"]
        if len(set(info["offen"])) == 1:       # alle offenen Stücke gleich viel wert -> Preis steht fest
            set_value(sess, "einkaufspreis", info["offen"][0])
        await advance(sess, reply)
        return
    value = parse_answer(f, text)
    if value is None:
        hint = {"money": "Bitte eine Zahl, z. B. 12,50.", "date": "Bitte TT.MM.JJJJ oder „Heute“.",
                "bool": "Bitte „Ja“ oder „Nein“."}.get(f["kind"], "Bitte nochmal.")
        await reply(f"Das habe ich nicht verstanden. {hint}\n\n{f['q']}", question_kb(sess, f))
        return
    set_value(sess, f["key"], value)
    await advance(sess, reply)


# ---------------------------------------------------------------- Nachrichten
async def on_message(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    if msg.from_user.id not in ALLOWED:
        return
    chat = msg.chat_id
    text = (msg.caption or msg.text or "").strip()

    async def reply(t, kb=None):
        await msg.reply_text(t, reply_markup=kb)

    sess = sessions.get(chat)
    if sess is None:
        sess = sessions[chat] = new_session()

    if sess.get("kind") == "expense":
        await exp_on_message(chat, sess, msg, text, reply)
        return
    if sess["mode"] == "start":
        sess["reply"] = reply
        if msg.photo:
            sess["imgs"].append(await download_photo(msg))
        if text:
            sess["caption"] = f"{sess['caption']}\n{text}".strip()
        if sess.get("task"):
            sess["task"].cancel()
        sess["task"] = asyncio.create_task(process_start(chat, sess))
    elif sess["mode"] == "link":
        await link_message(chat, sess, text, reply)
    elif sess["mode"] == "busy":
        await reply("Moment, ich werte noch aus …")
    elif sess["mode"] == "collect":
        if msg.photo:
            sess["image"] = await download_photo(msg)
            await msg.reply_text("Beleg gespeichert 👍")
        elif text:
            await handle_text_answer(sess, text, reply)
    elif sess["mode"] in ("confirm", "review"):
        await reply("Bitte nutze die Buttons unter der Nachricht (oder „Ändern“).")
    elif sess["mode"] == "photos":
        if msg.photo:
            sess["photos"].append(await download_photo(msg))
            await msg.reply_text(f"Foto {len(sess['photos'])} gespeichert. Weitere Fotos, Infos als Text – "
                                 "oder „Fotos fertig“.")
        elif text:
            sess["notes"].append(text)
            await msg.reply_text("Notiert 👍")
    elif sess["mode"] == "preview":
        if text:
            await reply("Passe den Entwurf an …")
            try:
                sess["draft"] = await make_draft(sess, correction=text)
            except Exception:
                log.exception("Entwurf fehlgeschlagen")
                await reply("Das hat nicht geklappt, bitte nochmal formulieren.")
                return
            await reply(draft_text(sess), DRAFT_KB)


START_TEXT = """👋 Erfassen-Bot – das kann ich

1️⃣ Neues Stück erfassen: /neu
• Ganz neues Teil: nur Fotos schicken (Teil, Etikett, Beleg-Screenshot, gern mehrere auf einmal). Ich lese alles aus, du prüfst mit „Passt“, danach frage ich: Einkaufstyp, Einkaufspreis, Rechnungs-/Bestellnr., Shopify.
  Beispiel: /neu → 3 Fotos senden → „Passt – weiter“ → Einkaufstyp Online → 59,59 → Bestellnr. → Shopify „Ja“
• Teil aus der alten Tabelle: die kopierte Zeile einfügen (gern mit Fotos). Die alte Nummer (AXXXX) wird mit vermerkt.
  Beispiel: DOLCE&GABBANA Jeans.Red Details … A1260 … INSTOCK

2️⃣ Einkaufstypen
• Online (Buyee, Vinted, Fleek) und Cash (Wholesale): Einkaufspreis = Gesamtbetrag inkl. Versand und Zoll
• Commission30 / Commission50: kein Einkaufspreis – wir behalten 30 % bzw. 50 % vom Verkaufspreis
• Tausch: Tausch-Nr aus dem Verkaufs-Bot angeben (z. B. TS-0003), der Wert kommt automatisch

3️⃣ Sonstige Ausgabe buchen: /ausgabe
  Beispiel: /ausgabe → „100 Essen“ senden → dann Foto vom Beleg senden → Speichern (ohne Beleg-Foto wird nicht gespeichert)

4️⃣ Vorhandenes Stück nach Shopify: /online VS-0042
  Beispiel: /online VS-0042 → Fotos senden → „Fotos fertig“ → Entwurf prüfen

5️⃣ Abbrechen: /abbrechen

Verkäufe, Gutscheine, Tausch, Retoure und Ausbuchen laufen im Verkaufs-Bot (dort /start)."""


async def cmd_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if update.message.from_user.id in ALLOWED:
        await update.message.reply_text(START_TEXT)


async def cmd_neu(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    if msg.from_user.id not in ALLOWED:
        return
    sessions[msg.chat_id] = new_session()
    await msg.reply_text(
        "Neues Teil erfassen.\n\n• Ganz neues Teil: schick mir nur Fotos (das Teil, Etikett, Beleg-Screenshot – "
        "gern mehrere auf einmal). Ich lese alles aus, du prüfst, danach frage ich Einkaufstyp, "
        "Einkaufspreis, Rechnungs-/Bestellnr. und Shopify ab.\n"
        "• Teil aus der alten Tabelle: füge die kopierte Zeile ein (gern zusammen mit Fotos). Die alte "
        "Artikelnummer wird mit vermerkt.",
        reply_markup=Markup([[Btn("Einzeln erfassen", callback_data="w:manual")],
                             [Btn("❌ Abbrechen", callback_data="w:cancel")]]))


async def cmd_abbrechen(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if update.message.from_user.id in ALLOWED:
        sessions.pop(update.message.chat_id, None)
        await update.message.reply_text("Abgebrochen.")


# ---------------------------------------------------------------- Speichern + Shopify
async def save_item(q, chat, sess, reply):
    missing = [f["label"] for f in FIELDS
               if applies(sess, f) and f.get("required") and sess["data"].get(f["key"]) in (None, "")
               and not (f["key"] == "einkaufspreis" and is_commission(sess))]
    if missing:
        await q.answer("Pflichtfeld fehlt: " + ", ".join(missing), show_alert=True)
        return
    await q.answer()
    await reply("Speichere …", None)
    try:
        article, row = await asyncio.to_thread(sheets.append_item, sess["data"], sess["image"],
                                               q.from_user.first_name)
    except Exception:
        log.exception("Speichern fehlgeschlagen")
        await reply("Speichern fehlgeschlagen (Details im Log). Deine Eingaben sind noch da.\n\n"
                    + summary(sess), CONFIRM_KB)
        return
    tausch_note = ""
    if sess["data"].get("einkaufstyp") == "Tausch" and sess["data"].get("tausch_nr"):
        try:
            left = await asyncio.to_thread(sheets.claim_tauschwert, sess["data"]["tausch_nr"],
                                           sess["data"].get("einkaufspreis"))
            tausch_note = (f"\n🔄 {sess['data']['tausch_nr']}: noch {left} Tauschstück(e) offen." if left
                           else f"\n🔄 {sess['data']['tausch_nr']}: alle Tauschstücke sind angelegt.")
        except Exception:
            log.exception("Tausch konnte nicht aktualisiert werden")
            tausch_note = "\n⚠️ Der Tausch-Datensatz konnte nicht aktualisiert werden (Tab „Tausch“ prüfen)."
    if sess["data"].get("in_shopify") is True:
        await start_link(chat, sess, article, row, reply)
        return
    if sess["data"].get("online") is True and SHOPIFY_ON:
        sess.update(mode="photos", article=article, notes=[], draft=None)
        have = len(sess["photos"])
        intro = (f"Ich habe {have} Artikelfoto(s) aus der Erfassung übernommen. Weitere Fotos "
                 if have else "Schick mir jetzt eure eigenen Produktfotos ")
        await reply(f"✅ Gespeichert als {article}.{tausch_note}\n\n{intro}"
                    "(gern mehrere) und optional Infos als Text, z. B. Material oder Maße. "
                    "Dann tippe auf „Fotos fertig“.", PHOTO_KB)
        return
    sessions.pop(chat, None)
    extra = ("\n\nShopify ist noch nicht verbunden – im Sheet steht „Online: Ja“."
             if sess["data"].get("online") is True else "")
    await reply(f"✅ Gespeichert als {article}.{extra}{tausch_note}", None)


LINK_KB = Markup([[Btn("Später verknüpfen", callback_data="k:skip")]])


def parse_product_id(text):
    m = re.search(r"(?:products/|Product/)(\d+)", text or "") or re.fullmatch(r"\s*(\d{6,})\s*", text or "")
    return f"gid://shopify/Product/{m.group(1)}" if m else None


def apply_link(row, pid, prod, soll_vk):
    """Trägt die Verknüpfung im Sheet ein. Der Preis aus Shopify gewinnt, damit der Sync den Live-Preis
    nicht mit dem alten Tabellenpreis überschreibt. Gibt einen Hinweistext zurück (oder "")."""
    upd = {"Shopify Produkt-ID": pid, "Online": "Ja", "Shopify Status": STATUS_LABEL.get(prod.get("status"), "")}
    nodes = (prod.get("variants") or {}).get("nodes") or []
    price = num(nodes[0]["price"]) if nodes else None
    note = ""
    if price is not None and (soll_vk is None or abs(price - soll_vk) > 0.004):
        upd["Soll-Verkaufspreis"] = price
        note = f"Preis aus Shopify übernommen: {fmt('money', price)}"
        if soll_vk is not None:
            note += f" (in der alten Zeile stand {fmt('money', soll_vk)})"
    sheets.update_cells(row, {k: v for k, v in upd.items() if v not in (None, "")})
    return note


async def finish_link(chat, sess, pid, reply):
    prod = (await asyncio.to_thread(sh.fetch_products, [pid])).get(pid)
    if not prod:
        return False
    note = await asyncio.to_thread(apply_link, sess["row"], pid, prod, num(sess["data"].get("soll_vk")))
    sessions.pop(chat, None)
    text = (f"✅ {sess['article']} gespeichert und mit Shopify verknüpft: „{prod.get('title') or '?'}“ "
            f"({STATUS_LABEL.get(prod.get('status'), prod.get('status'))}).\n{sh.admin_link(pid)}")
    if prod.get("status") == "ARCHIVED":
        text += "\n⚠️ Das Produkt ist in Shopify archiviert, das Teil steht aber auf Lager."
    if note:
        text += "\n" + note
    await reply(text)
    return True


async def start_link(chat, sess, article, row, reply):
    alt = sess["data"].get("alt_nr") or ""
    if not SHOPIFY_ON:
        sessions.pop(chat, None)
        await reply(f"✅ Gespeichert als {article} (alt: {alt}). „Online“ steht auf Ja. Shopify ist noch nicht "
                    "verbunden – die Produkt-ID kannst du später im Sheet in der Spalte „Shopify Produkt-ID“ "
                    "eintragen.")
        return
    sess.update(mode="link", article=article, row=row)
    try:
        found = await asyncio.to_thread(sh.find_by_sku, alt) if alt else []
    except Exception:
        log.exception("Shopify-Suche fehlgeschlagen")
        found = []
    if len(found) == 1:
        try:
            if await finish_link(chat, sess, found[0]["id"], reply):
                return
        except Exception:
            log.exception("Verknüpfen fehlgeschlagen")
    why = ("kein Produkt" if not found else "mehrere Produkte")
    await reply(f"✅ Gespeichert als {article}. Ich finde in Shopify {why} mit der SKU {alt}.\n\n"
                "Schick mir den Link des Shopify-Produkts (Adresse aus dem Admin) oder die Produkt-Nummer, "
                "dann verknüpfe ich es.", LINK_KB)


async def link_message(chat, sess, text, reply):
    pid = parse_product_id(text)
    if not pid:
        await reply("Das sieht nicht nach einem Shopify-Link aus. Schick die Adresse aus dem Admin "
                    "(…/products/1234567890) oder die Produkt-Nummer.", LINK_KB)
        return
    ok = False
    try:
        ok = await finish_link(chat, sess, pid, reply)
    except Exception:
        log.exception("Verknüpfen fehlgeschlagen")
    if not ok:
        await reply("Dieses Produkt finde ich in Shopify nicht (oder die Verbindung hat nicht geklappt). "
                    "Prüfe den Link oder tippe auf „Später verknüpfen“.", LINK_KB)


async def make_draft(sess, correction=None):
    d = sess["data"]
    info = {k: d.get(k) for k in ("beschreibung", "brand", "kategorie", "groesse", "zustand")}
    info["verkaufstext"] = sales_text(d.get("bemerkung"))
    info["soll_verkaufspreis"] = d.get("soll_vk")
    info["zusatzinfos_vom_team"] = sess["notes"]
    content = [image_block(p) for p in sess["photos"][:4]]
    prompt = "Daten zum Artikel: " + json.dumps(info, ensure_ascii=False)
    if correction:
        prompt += ("\nBisheriger Entwurf: " + json.dumps(sess["draft"], ensure_ascii=False)
                   + f"\nKorrektur: {correction}")
    content.append({"type": "text", "text": prompt})
    return await extract(content, SYSTEM_DRAFT)


def draft_text(sess):
    d = sess["draft"]
    price = num(d.get("verkaufspreis")) or num(sess["data"].get("soll_vk"))
    return (f"Entwurf für {sess['article']}:\n\nTitel: {d.get('titel')}\nPreis: {fmt('money', price)}\n"
            f"Größe: {d.get('groesse') or '–'} · Zustand: {d.get('zustand') or '–'}\n"
            f"Kollektionen: {', '.join(coll_plan(sess)['names']) or 'noch keine gewählt'}\n"
            f"Tags (ergeben sich aus den Kollektionen): {', '.join(coll_plan(sess)['tags']) or '–'}\n"
            f"Fotos: {len(sess['photos'])}\n\n"
            f"{re.sub(r'<[^>]+>', ' ', d.get('beschreibung_html') or '').strip()}\n\n"
            "Zum Ändern einfach schreiben (z. B. „Titel kürzer“). Das Produkt wird als ENTWURF angelegt.")


def create_in_shopify(sess):
    d, art = sess["draft"], sess["article"]
    cp = coll_plan(sess)
    d["tags"] = cp["tags"]            # keine freien Tags mehr, nur was die Kollektionen brauchen
    if cp["type"]:
        d["produkttyp"] = cp["type"]
    if cp["vendor"]:
        d["brand"] = cp["vendor"]
    price = num(d.get("verkaufspreis")) or num(sess["data"].get("soll_vk"))
    if price is None:
        raise RuntimeError("Kein Preis vorhanden")
    urls = [sh.upload_image(p, f"{art}-{i + 1}.jpg") for i, p in enumerate(sess["photos"])]
    pid = sh.create_product(art, d, price, urls)
    row = sheets.find_row(art)
    upd = {"Online": "Ja", "Soll-Verkaufspreis": price, "Tags": ", ".join(d.get("tags") or []),
           "Shopify Titel": d.get("titel"), "Shopify Beschreibung": d.get("beschreibung_html"),
           "Shopify Produkt-ID": pid, "Shopify Status": "Entwurf",
           "Größe": d.get("groesse"), "Zustand": d.get("zustand")}
    sheets.update_cells(row, {k: v for k, v in upd.items() if v not in (None, "")})
    for c in cp["manual"]:
        try:
            sh.add_to_collection(c["id"], pid)
        except Exception:
            log.exception("Kollektion %s konnte nicht gesetzt werden", c["title"])
            cp["warn"].append(f"Zu „{c['title']}“ konnte ich das Produkt nicht hinzufügen – bitte in Shopify nachholen.")
    sess["coll_warn"] = cp["warn"]
    return pid


async def shop_button(q, chat, sess, cmd, reply):
    if cmd == "reset":
        sess["photos"] = []
        await q.answer("Fotos gelöscht.")
        await reply("Alle Fotos gelöscht. Schick neue Produktfotos und tippe dann auf „Fotos fertig“.",
                    PHOTO_KB)
        return
    if cmd in ("later", "cancel"):
        art = sess["article"]
        sessions.pop(chat, None)
        await reply(f"{art} ist im Sheet gespeichert. Shopify später mit /online {art}.", None)
    elif cmd == "done":
        if not sess["photos"]:
            await q.answer("Bitte erst mindestens ein Foto schicken.", show_alert=True)
            return
        await q.answer()
        await reply("Schreibe den Entwurf …", None)
        try:
            sess["draft"] = await make_draft(sess)
        except Exception:
            log.exception("Entwurf fehlgeschlagen")
            await reply("Der Entwurf hat nicht geklappt. Tippe nochmal auf „Fotos fertig“.", PHOTO_KB)
            return
        sess["mode"] = "preview"
        await reply(draft_text(sess), DRAFT_KB)
    elif cmd in ("coll", "cdone") or cmd.startswith("c:"):
        if sess["mode"] != "preview" or not sess["draft"]:
            await q.answer()
            return
        if cmd == "cdone":
            await q.answer()
            await reply(draft_text(sess), DRAFT_KB)
            return
        if sess.get("coll_list") is None:
            try:
                sess["coll_list"] = await asyncio.to_thread(sh.list_collections)
            except Exception:
                log.exception("Kollektionen laden fehlgeschlagen")
                await q.answer("Kollektionen konnten nicht geladen werden (Log).", show_alert=True)
                return
        if sess["colls"] is None:
            sess["colls"] = set()
        if cmd.startswith("c:"):
            cid = sess["coll_list"][int(cmd[2:])]["id"]
            sess["colls"] ^= {cid}
        await q.answer()
        if not sess["coll_list"]:
            await reply("In Shopify gibt es noch keine Kollektionen. Lege dort welche an oder tippe auf Fertig.", coll_kb(sess))
            return
        await reply("In welche Kollektionen soll das Stück? (antippen = an/aus, mehrere möglich)", coll_kb(sess))
    elif cmd == "create":
        if sess["mode"] != "preview" or not sess["draft"]:
            await q.answer()
            return
        if sess["colls"] is None:            # Kollektionen wurden noch nie abgefragt -> erst auswählen lassen
            await shop_button(q, chat, sess, "coll", reply)
            return
        await q.answer()
        await reply("Lege Produkt in Shopify an …", None)
        try:
            pid = await asyncio.to_thread(create_in_shopify, sess)
        except Exception:
            log.exception("Shopify-Anlage fehlgeschlagen")
            await reply("Shopify-Anlage fehlgeschlagen (Details im Log). Nichts wurde geändert, "
                        "du kannst es nochmal versuchen.\n\n" + draft_text(sess), DRAFT_KB)
            return
        art = sess["article"]
        sessions.pop(chat, None)
        warn = "".join("\n⚠️ " + w for w in sess.get("coll_warn") or [])
        await reply(f"✅ {art} liegt in Shopify als Entwurf.\n{sh.admin_link(pid)}\n"
                    "Prüfe ihn dort und schalte ihn auf „Aktiv“, wenn alles passt." + warn, None)


async def cmd_online(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    if msg.from_user.id not in ALLOWED:
        return
    if not SHOPIFY_ON:
        await msg.reply_text("Shopify ist noch nicht eingerichtet (SHOPIFY_* in der .env).")
        return
    if not ctx.args:
        await msg.reply_text("Nutzung: /online VS-0042")
        return
    art = ctx.args[0].upper()
    row = await asyncio.to_thread(sheets.find_row, art)
    if not row:
        await msg.reply_text(f"{art} habe ich im Sheet nicht gefunden.")
        return
    info = await asyncio.to_thread(sheets.row_dict, row)
    if info.get("Shopify Produkt-ID"):
        await msg.reply_text(f"{art} ist schon in Shopify.")
        return
    if info.get("Status", "").lower() == "verkauft":
        await msg.reply_text(f"{art} ist bereits verkauft.")
        return
    data = {k: (num(info.get(h)) if k in MONEY_KEYS else info.get(h, "")) for k, h in KEYMAP.items()}
    sess = new_session()
    sess.update(mode="photos", article=art, data=data)
    sessions[msg.chat_id] = sess
    await msg.reply_text(f"{art} – {info.get('Beschreibung')}\n\nSchick mir eure Produktfotos und optional "
                         "Infos als Text. Dann „Fotos fertig“.", reply_markup=PHOTO_KB)


# ---------------------------------------------------------------- Sonstige Ausgaben (/ausgabe)
EXP_CATS = ["Verpackung", "Porto/Versand", "Miete", "Software/Abos", "Werbung", "Büromaterial",
            "Reinigung", "Sonstiges"]
EXP_FIELDS = [
    dict(key="datum", label="Datum", kind="date", q="Datum? (TT.MM.JJJJ oder „Heute“)"),
    dict(key="beschreibung", label="Beschreibung", kind="text",
         q="Wofür war die Ausgabe? (z. B. „Versandkartons“)"),
    dict(key="betrag", label="Betrag", kind="money", q="Betrag in € (Gesamtbetrag laut Beleg)?"),
    dict(key="kategorie", label="Kategorie", kind="cat", q="Kategorie? Button wählen oder selbst eintippen."),
]
EXP_BY_KEY = {f["key"]: f for f in EXP_FIELDS}
# Stichworte, mit denen die Kategorie aus der Beschreibung erraten wird (sonst „Sonstiges“, im Fenster änderbar)
EXP_KEYWORDS = {
    "Verpackung": ("karton", "verpack", "packband", "klebeband", "versandtasche", "polybag", "folie", "etikett"),
    "Porto/Versand": ("porto", "versand", "dhl", "dpd", "hermes", "ups", "briefmarke", "paket"),
    "Miete": ("miete", "nebenkosten"),
    "Software/Abos": ("software", "abo", "shopify", "sumup", "lizenz", "app"),
    "Werbung": ("werbung", "ads", "anzeige", "flyer", "instagram", "marketing"),
    "Büromaterial": ("büro", "buero", "papier", "drucker", "toner", "stift"),
    "Reinigung": ("reinigung", "putz", "waschen", "reiniger"),
}
EXP_PROMPT = ("Sonstige Ausgabe (keine Kleidung) erfassen.\n\n"
              "Schick mir Betrag und Beschreibung, z. B.:\n"
              "• 100 Essen\n• 24,90 Versandkartons\n• 12,50 DHL Porto\n\n"
              "Im nächsten Schritt schickst du das Foto vom Beleg. Ohne Beleg kann ich nicht speichern.")
BELEG_PROMPT = ("Jetzt das Foto vom Beleg schicken 📎\n"
                "Ohne Beleg kann ich die Ausgabe nicht speichern.")


def exp_session():
    return {"kind": "expense", "mode": "exp_text", "data": {}, "current": None, "image": None}


def exp_parse(text):
    """'100 Essen' / '24,90 € Versandkartons' / 'Essen 100' -> (betrag, beschreibung) oder (None, None)."""
    t = (text or "").strip()
    m = re.search(r"(?<![\w.,])(\d+(?:[.,]\d{1,2})?)\s*(?:€|eur(?:o)?\b)?", t, re.I)
    if not m:
        return None, None
    betrag = num(m.group(1))
    desc = (t[:m.start()] + " " + t[m.end():]).strip(" -–:,;")
    desc = re.sub(r"\s+", " ", desc)
    if betrag is None or betrag <= 0 or not desc:
        return None, None
    return betrag, desc[0].upper() + desc[1:]


def exp_guess_category(desc):
    low = (desc or "").lower()
    for cat, words in EXP_KEYWORDS.items():
        if any(w in low for w in words):
            return cat
    return "Sonstiges"


def exp_kb(f):
    rows = []
    if f["kind"] == "cat":
        btns = [Btn(c, callback_data=f"e:c:{i}") for i, c in enumerate(EXP_CATS)]
        rows += [btns[i:i + 2] for i in range(0, len(btns), 2)]
    elif f["kind"] == "date":
        rows.append([Btn("Heute", callback_data="e:today")])
    rows.append([Btn("❌ Abbrechen", callback_data="e:cancel")])
    return Markup(rows)


EXP_CANCEL_KB = Markup([[Btn("❌ Abbrechen", callback_data="e:cancel")]])
EXP_CONFIRM_KB = Markup([[Btn("✅ Speichern", callback_data="e:save"), Btn("✏️ Ändern", callback_data="e:edit")],
                         [Btn("❌ Abbrechen", callback_data="e:cancel")]])


def exp_summary(sess):
    d = sess["data"]
    lines = ["Das wird in „Sonstige Ausgaben“ gespeichert:"]
    for f in EXP_FIELDS:
        lines.append(f"• {f['label']}: {fmt(f['kind'], d.get(f['key']))}")
    lines.append("Beleg-Foto: " + ("ja" if sess["image"] else "fehlt noch"))
    return "\n".join(lines)


async def exp_advance(sess, reply):
    """Nächster Schritt: erst Betrag/Beschreibung, dann Beleg-Foto (Pflicht), dann Zusammenfassung."""
    d = sess["data"]
    if d.get("datum") in (None, ""):
        d["datum"] = today().isoformat()
    if d.get("beschreibung") in (None, "") or not d.get("betrag"):
        sess["mode"], sess["current"] = "exp_text", None
        await reply(EXP_PROMPT, EXP_CANCEL_KB)
        return
    if d.get("kategorie") in (None, ""):
        d["kategorie"] = exp_guess_category(d["beschreibung"])
    if not sess["image"]:
        sess["mode"], sess["current"] = "exp_beleg", None
        await reply(f"{fmt('money', d['betrag'])} – {d['beschreibung']} ✔️\n\n{BELEG_PROMPT}", EXP_CANCEL_KB)
        return
    sess["mode"], sess["current"] = "exp_confirm", None
    await reply(exp_summary(sess), EXP_CONFIRM_KB)


async def exp_on_message(chat, sess, msg, text, reply):
    mode = sess["mode"]
    if mode in ("exp_text", "exp_beleg", "exp_confirm") and msg.photo:
        sess["image"] = await download_photo(msg)
        if mode == "exp_text":
            await reply("Beleg gespeichert 👍 Jetzt noch Betrag und Beschreibung schicken, z. B. „100 Essen“.",
                        EXP_CANCEL_KB)
        elif mode == "exp_beleg":
            await exp_advance(sess, reply)
        else:
            await reply("Beleg ersetzt 👍\n\n" + exp_summary(sess), EXP_CONFIRM_KB)
    elif mode == "exp_text":
        betrag, desc = exp_parse(text)
        if betrag is None:
            await reply("Das habe ich nicht verstanden. Bitte Betrag und Beschreibung, z. B. „100 Essen“.",
                        EXP_CANCEL_KB)
            return
        sess["data"].update(betrag=betrag, beschreibung=desc, kategorie=exp_guess_category(desc))
        await exp_advance(sess, reply)
    elif mode == "exp_beleg":
        await reply("Ich brauche das Foto vom Beleg, sonst kann ich nicht speichern. Bitte als Foto senden 📎",
                    EXP_CANCEL_KB)
    elif mode == "exp_collect":
        if not text:
            return
        f = EXP_BY_KEY[sess["current"]]
        value = parse_answer(f, text)
        if value is None or (f["kind"] == "money" and value <= 0):
            hint = {"money": "Bitte eine Zahl, z. B. 24,90.", "date": "Bitte TT.MM.JJJJ oder „Heute“."}.get(
                f["kind"], "Bitte nochmal.")
            await reply(f"Das habe ich nicht verstanden. {hint}\n\n{f['q']}", exp_kb(f))
            return
        sess["data"][f["key"]] = value
        await exp_advance(sess, reply)
    elif mode == "exp_confirm":
        await reply("Bitte nutze die Buttons unter der Zusammenfassung (oder „Ändern“).")


async def cmd_ausgabe(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    if msg.from_user.id not in ALLOWED:
        return
    chat = msg.chat_id
    sess = sessions[chat] = exp_session()

    async def reply(t, kb=None):
        await msg.reply_text(t, reply_markup=kb)

    if ctx.args:  # z. B. /ausgabe 100 Essen
        betrag, desc = exp_parse(" ".join(ctx.args))
        if betrag is not None:
            sess["data"].update(betrag=betrag, beschreibung=desc, kategorie=exp_guess_category(desc))
            await exp_advance(sess, reply)
            return
    await reply(EXP_PROMPT, EXP_CANCEL_KB)


async def exp_button(q, chat, sess, cmd, reply):
    if sess.get("kind") != "expense":
        await q.answer("Das ist nicht mehr offen. Starte mit /ausgabe.", show_alert=True)
        return
    mode = sess["mode"]
    if cmd == "cancel":
        await q.answer()
        sessions.pop(chat, None)
        await reply("Abgebrochen.")
    elif cmd == "save" and mode == "exp_confirm":
        d = sess["data"]
        if d.get("beschreibung") in (None, "") or not d.get("betrag"):
            await q.answer("Beschreibung und Betrag fehlen.", show_alert=True)
            return
        if not sess["image"]:
            await q.answer("Ohne Beleg-Foto kann ich nicht speichern.", show_alert=True)
            return
        await q.answer()
        await reply("Speichere …", None)
        try:
            number, row = await asyncio.to_thread(sheets.append_expense, d, sess["image"], str(q.from_user.id))
        except Exception:
            log.exception("Ausgabe speichern fehlgeschlagen")
            await reply("Speichern fehlgeschlagen (Details im Log). Es ist weiterhin offen, "
                        "tippe nochmal auf Speichern.\n\n" + exp_summary(sess), EXP_CONFIRM_KB)
            return
        sessions.pop(chat, None)
        await reply(f"✅ {number} gespeichert (Zeile {row}): {d['beschreibung']}, {fmt('money', d['betrag'])}, "
                    f"{d['kategorie']}.")
    elif cmd == "edit" and mode == "exp_confirm":
        await q.answer()
        btns = [Btn(f["label"], callback_data=f"e:f:{f['key']}") for f in EXP_FIELDS]
        rows = [btns[i:i + 2] for i in range(0, len(btns), 2)]
        rows.append([Btn("📎 Beleg neu senden", callback_data="e:beleg")])
        rows.append([Btn("↩︎ Zurück", callback_data="e:back")])
        await reply("Welches Feld ändern?", Markup(rows))
    elif cmd == "beleg" and mode == "exp_confirm":
        await q.answer()
        await reply("Schick das neue Foto vom Beleg 📎", EXP_CANCEL_KB)
    elif cmd == "back" and mode == "exp_confirm":
        await q.answer()
        await exp_advance(sess, reply)
    elif cmd.startswith("f:") and mode == "exp_confirm":
        await q.answer()
        f = EXP_BY_KEY[cmd[2:]]
        sess["mode"], sess["current"] = "exp_collect", f["key"]
        await reply(f"{f['q']}\n(aktuell: {fmt(f['kind'], sess['data'].get(f['key']))})", exp_kb(f))
    elif mode == "exp_collect" and sess["current"] and (cmd == "today" or cmd.startswith("c:")):
        await q.answer()
        k = sess["current"]
        sess["data"][k] = today().isoformat() if cmd == "today" else EXP_CATS[int(cmd[2:])]
        await exp_advance(sess, reply)
    else:
        await q.answer()


# ---------------------------------------------------------------- Buttons
async def on_button(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    if q.from_user.id not in ALLOWED:
        await q.answer()
        return
    chat = q.message.chat_id
    sess = sessions.get(chat)

    async def reply(t, kb=None):
        await safe_edit(q, t, kb)

    if sess is None:
        await q.answer("Das ist nicht mehr offen. Starte mit /neu.", show_alert=True)
        return
    kind, _, cmd = q.data.partition(":")
    if kind == "e":
        await exp_button(q, chat, sess, cmd, reply)
        return
    if sess.get("kind") == "expense":
        await q.answer("Das ist eine Ausgabe – bitte die Buttons dort nutzen oder /abbrechen.", show_alert=True)
        return
    if kind == "s":
        await shop_button(q, chat, sess, cmd, reply)
        return
    if kind == "k":
        await q.answer()
        if cmd == "skip" and sess["mode"] == "link":
            art = sess["article"]
            sessions.pop(chat, None)
            await reply(f"{art} ist gespeichert, aber noch nicht mit Shopify verknüpft. Die Produkt-ID kannst "
                        "du im Sheet in der Spalte „Shopify Produkt-ID“ nachtragen.")
        return

    if cmd == "cancel":
        sessions.pop(chat, None)
        await q.answer()
        await reply("Abgebrochen.")
    elif cmd == "manual":
        await q.answer()
        await advance(sess, reply)
    elif cmd == "ok" and sess["mode"] == "review":
        await q.answer()
        sess["auto"].clear()
        sess["unsure"].clear()
        await advance(sess, reply)
    elif cmd == "save" and sess["mode"] == "confirm":
        await save_item(q, chat, sess, reply)
    elif cmd == "edit" and sess["mode"] in ("confirm", "review"):
        await q.answer()
        sess["edit_from"] = sess["mode"]
        btns = [Btn(f["label"], callback_data=f"w:f:{f['key']}") for f in FIELDS if applies(sess, f)]
        rows = [btns[i:i + 2] for i in range(0, len(btns), 2)] + [[Btn("↩︎ Zurück", callback_data="w:back")]]
        await reply("Welches Feld ändern?", Markup(rows))
    elif cmd == "back" and sess["mode"] in ("confirm", "review"):
        await q.answer()
        await advance(sess, reply)
    elif cmd.startswith("f:") and sess["mode"] in ("confirm", "review"):
        await q.answer()
        f = BY_KEY[cmd[2:]]
        sess["mode"], sess["current"] = "collect", f["key"]
        cur = fmt(f["kind"], sess["data"].get(f["key"]))
        await reply(f"{f['q']}\n(aktuell: {cur})", question_kb(sess, f))
    elif sess["mode"] == "collect" and sess["current"]:
        f = BY_KEY[sess["current"]]
        value, ok = None, True
        if cmd == "skip" and not is_required(sess, f):
            value = None
        elif cmd == "zero":
            value = 0.0
        elif cmd == "today":
            value = today().isoformat()
        elif cmd.startswith("c:"):
            value = f["choices"][int(cmd[2:])]
        elif cmd.startswith("b:"):
            value = cmd[2:] == "1"
        else:
            ok = False
        await q.answer()
        if ok:
            set_value(sess, f["key"], value)
            await advance(sess, reply)
    else:
        await q.answer()


def main():
    missing = sheets.missing_columns()
    if missing:
        raise SystemExit(f"Im Sheet fehlen Spalten: {', '.join(missing)}. Hast du setup_sheet.py ausgeführt?")
    missing_exp = sheets.missing_expense_columns()
    if missing_exp:
        raise SystemExit(f"Im Tab „{sheets.EXPENSE_WORKSHEET}“ fehlen Spalten: {', '.join(missing_exp)}.")
    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler(["start", "hilfe", "help"], cmd_start))
    app.add_handler(CommandHandler("neu", cmd_neu))
    app.add_handler(CommandHandler("ausgabe", cmd_ausgabe))
    app.add_handler(CommandHandler("online", cmd_online))
    app.add_handler(CommandHandler("abbrechen", cmd_abbrechen))
    app.add_handler(MessageHandler((filters.PHOTO | filters.TEXT) & ~filters.COMMAND, on_message))
    app.add_handler(CallbackQueryHandler(on_button))
    app.run_polling()


if __name__ == "__main__":
    main()
