"""Auswertungen für den Info-Bot (reine Funktionen, kein Netzwerk): Eingabe sind Zeilen aus dem Tab Artikel."""
import re
from collections import Counter, defaultdict
from datetime import date, timedelta

from schema import num, parse_date

LIMIT = 10


def eur(v):
    return "–" if v is None else f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".") + " €"


def to_date(text):
    """'03.12.2026', '2026-12-03' oder '2026-12-03 14:31' -> date oder None."""
    t = str(text or "").strip().split(" ")[0]
    iso = parse_date(t, date.today()) if t else None
    return date.fromisoformat(iso) if iso else None


def records(values):
    """Tab-Zeilen -> Liste von dicts (mit '_row'). Zeilen ohne Artikelnummer entfallen."""
    if not values:
        return []
    head = [str(h).strip() for h in values[0]]
    out = []
    for i, r in enumerate(values[1:], start=2):
        rec = {h: (str(r[j]).strip() if j < len(r) else "") for j, h in enumerate(head) if h}
        if rec.get("Artikelnummer"):
            rec["_row"] = i
            out.append(rec)
    return out


def sold(r):
    return r.get("Status", "").lower() == "verkauft" or bool(r.get("Verkaufsdatum"))


def in_stock(r):
    return r.get("Status", "").lower() == "auf lager" and not r.get("Verkaufsdatum")


def n(r, key):
    return num(r.get(key)) or 0.0


def paid_part(r):
    """Echt bezahlter Teil (Verkaufspreis ohne Gutschein und Tausch-Anrechnung)."""
    return max(0.0, n(r, "Verkaufspreis") - n(r, "Gutschein-Betrag") - n(r, "Tausch-Anrechnung"))


def title(r):
    alt = f" (alt {r['Alte Artikelnummer']})" if r.get("Alte Artikelnummer") else ""
    return f"{r['Artikelnummer']}{alt}"


def short(r):
    parts = [r.get("Beschreibung") or "?", r.get("Größe"), eur(num(r.get("Soll-Verkaufspreis"))) if r.get("Soll-Verkaufspreis") else None,
             r.get("Status")]
    return f"{r['Artikelnummer']} · " + " · ".join(p for p in parts if p)


def item_text(r):
    L = [f"📦 {title(r)} – {r.get('Beschreibung') or '?'}"]
    L.append(" · ".join(x for x in (r.get("Brand"), r.get("Kategorie"), r.get("Größe"), r.get("Zustand")) if x) or "–")
    L.append(f"Status: {r.get('Status') or '?'}" + (f" · Online: {r['Online']}" if r.get("Online") else "")
             + (f" · Shopify: {r['Shopify Status']}" if r.get("Shopify Status") else ""))
    ek = "kein Einkaufspreis (Commission)" if r.get("Einkaufstyp", "").startswith("Commission") else f"EK {r.get('Einkaufspreis') or '–'}"
    L.append(f"Einkauf: {r.get('Einkaufstyp') or '?'} · {ek}" + (f" · Beleg {r['Rechnungs-/Bestellnr']}" if r.get("Rechnungs-/Bestellnr") else "")
             + (f" · Kauf {r['Kaufdatum']}" if r.get("Kaufdatum") else ""))
    if r.get("Soll-Verkaufspreis"):
        L.append(f"Soll-VK {r['Soll-Verkaufspreis']}" + (f" · Soll-Gewinn {r['Soll-Gewinn']}" if r.get("Soll-Gewinn") else ""))
    if sold(r):
        L.append(f"✅ Verkauft {r.get('Verkaufsdatum') or '?'} für {r.get('Verkaufspreis') or '?'} ({r.get('Verkaufskanal') or '?'}), "
                 f"Transaktion {r.get('Verkauf-Transaktionsnr') or '–'}")
        if r.get("Gutschein-Betrag"):
            L.append(f"   davon Gutschein {r.get('Gutschein-Code')}: {r['Gutschein-Betrag']}")
        if r.get("Tausch-Anrechnung"):
            L.append(f"   davon Tausch {r.get('Tausch-Nr')}: {r['Tausch-Anrechnung']}")
        L.append(f"   Marge {r.get('Marge') or '–'} · USt {r.get('USt Differenzbesteuerung') or '–'} · Gewinn nach USt {r.get('Ist-Gewinn') or '–'}")
    elif r.get("Ausgebucht am"):
        L.append(f"🚫 Ausgebucht am {r['Ausgebucht am']}: {r.get('Ausbuch-Grund') or r.get('Status')}")
    if r.get("Bemerkung"):
        L.append(f"📝 {r['Bemerkung'][:300]}")
    return "\n".join(L)


def find(recs, query):
    """Exakte Artikelnummer / alte Nummer -> [rec]; sonst alle Zeilen, die alle Suchwörter enthalten."""
    q = query.strip().lower()
    exact = [r for r in recs if q in (r["Artikelnummer"].lower(), r.get("Alte Artikelnummer", "").lower())]
    if exact:
        return exact
    toks = q.split()
    keys = ("Artikelnummer", "Alte Artikelnummer", "Beschreibung", "Brand", "Kategorie", "Größe", "Bemerkung", "Zustand")
    out = [r for r in recs if all(t in " ".join(r.get(k, "") for k in keys).lower() for t in toks)]
    out.sort(key=lambda r: (not in_stock(r), r["_row"]))
    return out


def search_text(recs, query):
    hits = find(recs, query)
    if not hits:
        return f"Zu „{query}“ finde ich nichts."
    if len(hits) == 1 or hits[0]["Artikelnummer"].lower() == query.strip().lower() or \
            hits[0].get("Alte Artikelnummer", "").lower() == query.strip().lower():
        return item_text(hits[0])
    lines = [f"{len(hits)} Treffer für „{query}“" + (f" (die ersten {LIMIT})" if len(hits) > LIMIT else "") + ":"]
    lines += [short(r) for r in hits[:LIMIT]]
    lines.append("\nDetails: /artikel VS-0042")
    return "\n".join(lines)


def bestand_text(recs):
    st = Counter(r.get("Status") or "?" for r in recs)
    stock = [r for r in recs if in_stock(r)]
    L = ["📊 Bestand", f"Auf Lager: {len(stock)} Stück"]
    others = [f"{k}: {v}" for k, v in st.most_common() if k.lower() != "auf lager"]
    if others:
        L.append("Sonst: " + " · ".join(others))
    ek = sum(n(r, "Einkaufspreis") for r in stock)
    soll = sum(n(r, "Soll-Verkaufspreis") for r in stock)
    L.append(f"Warenwert (EK): {eur(ek)} · Soll-Umsatz: {eur(soll)} · Soll-Gewinn (vor USt) etwa {eur(soll - ek)}")
    ohne_soll = sum(1 for r in stock if not r.get("Soll-Verkaufspreis"))
    if ohne_soll:
        L.append(f"({ohne_soll} Stück ohne Soll-Preis)")
    cats = Counter(r.get("Kategorie") or "ohne Kategorie" for r in stock)
    if cats:
        L.append("\nNach Kategorie: " + " · ".join(f"{k} {v}" for k, v in cats.most_common(12)))
    brands = Counter(r.get("Brand") or "ohne Marke" for r in stock)
    if brands:
        L.append("Top-Marken: " + " · ".join(f"{k} {v}" for k, v in brands.most_common(8)))
    return "\n".join(L)


def neu_text(recs, k=LIMIT):
    def key(r):
        return (r.get("Erfasst am") or "", r["_row"])
    last = sorted(recs, key=key, reverse=True)[:k]
    return "🆕 Zuletzt erfasst:\n" + "\n".join(short(r) + (f" · {r['Erfasst am'][:10]}" if r.get("Erfasst am") else "") for r in last)


def shop_text(recs):
    st = Counter(r.get("Shopify Status") or "–" for r in recs if r.get("Shopify Produkt-ID"))
    stock = [r for r in recs if in_stock(r)]
    online_ja = [r for r in stock if r.get("Online", "").lower() == "ja"]
    fehlt = [r for r in online_ja if not r.get("Shopify Produkt-ID")]
    L = ["🛍 Shopify", "In Shopify: " + (" · ".join(f"{k} {v}" for k, v in st.most_common()) or "noch nichts verknüpft")]
    L.append(f"Auf Lager und online geplant: {len(online_ja)} · davon noch nicht in Shopify: {len(fehlt)}")
    L.append(f"Auf Lager, nur im Laden: {len(stock) - len(online_ja)}")
    if fehlt:
        L.append("\nNoch hochzuladen:\n" + "\n".join(short(r) for r in fehlt[:LIMIT]) + ("\n…" if len(fehlt) > LIMIT else ""))
    return "\n".join(L)


# ---------------------------------------------------------------- Verkäufe
def period(label, today):
    label = label.lower()
    if label == "heute":
        return today, today
    if label == "gestern":
        d = today - timedelta(days=1)
        return d, d
    if label == "woche":
        return today - timedelta(days=today.weekday()), today
    if label == "monat":
        return today.replace(day=1), today
    if label == "jahr":
        return today.replace(month=1, day=1), today
    raise ValueError(label)


def sales_in(recs, start, end):
    out = []
    for r in recs:
        d = to_date(r.get("Verkaufsdatum"))
        if d and start <= d <= end and sold(r):
            out.append(r)
    return out


LABELS = {"heute": "Heute", "gestern": "Gestern", "woche": "Diese Woche", "monat": "Dieser Monat", "jahr": "Dieses Jahr"}


def sales_text(recs, label, today):
    start, end = period(label, today)
    rows = sales_in(recs, start, end)
    head = f"💶 {LABELS[label]} (" + (f"{start:%d.%m.%Y}" if start == end else f"{start:%d.%m.}–{end:%d.%m.%Y}") + ")"
    if not rows:
        return head + "\nKeine Verkäufe."
    umsatz = sum(n(r, "Verkaufspreis") for r in rows)
    fees = sum(n(r, "Gebühren Shopify") + n(r, "Gebühren SumUp") for r in rows)
    gewinn = sum(n(r, "Ist-Gewinn") for r in rows)
    by = defaultdict(lambda: [0, 0.0])
    for r in rows:
        k = r.get("Verkaufskanal") or "?"
        by[k][0] += 1
        by[k][1] += n(r, "Verkaufspreis")
    L = [head, f"{len(rows)} Artikel · Umsatz {eur(umsatz)} · Gebühren {eur(fees)} · Gewinn nach USt {eur(gewinn)}",
         "Kanäle: " + " · ".join(f"{k} {c}× {eur(v)}" for k, (c, v) in sorted(by.items(), key=lambda x: -x[1][1]))]
    rows.sort(key=lambda r: to_date(r.get("Verkaufsdatum")), reverse=True)
    L.append("")
    L += [f"{r['Artikelnummer']} · {r.get('Beschreibung') or '?'} · {r.get('Verkaufspreis')} · {r.get('Verkaufskanal') or '?'}"
          for r in rows[:LIMIT]]
    if len(rows) > LIMIT:
        L.append(f"… und {len(rows) - LIMIT} weitere")
    return "\n".join(L)


def verkauft_text(recs, query):
    hits = find(recs, query)
    if not hits:
        return f"„{query}“ finde ich nicht."
    r = hits[0]
    if not sold(r):
        return f"{title(r)} ist nicht verkauft (Status: {r.get('Status') or '?'})."
    return item_text(r)


def age_days(r, today):
    d = to_date(r.get("Kaufdatum")) or to_date(r.get("Erfasst am"))
    return (today - d).days if d else None


def ladenhueter_text(recs, today, days=90):
    stock = [r for r in recs if in_stock(r)]
    aged = [(age_days(r, today), r) for r in stock]
    old = sorted([(a, r) for a, r in aged if a is not None and a >= days], key=lambda x: -x[0])
    unknown = sum(1 for a, _ in aged if a is None)
    if not old:
        return f"Keine Stücke, die länger als {days} Tage auf Lager liegen." + (f"\n({unknown} ohne Datum, nicht bewertbar)" if unknown else "")
    L = [f"🕸 Ladenhüter (über {days} Tage auf Lager): {len(old)} Stück"]
    L += [f"{r['Artikelnummer']} · {r.get('Beschreibung') or '?'} · {a} Tage · {r.get('Soll-Verkaufspreis') or 'ohne Soll-VK'}" for a, r in old[:15]]
    if len(old) > 15:
        L.append(f"… und {len(old) - 15} weitere")
    if unknown:
        L.append(f"\n({unknown} Stück ohne Datum, z. B. Altbestand, nicht bewertbar)")
    L.append("Andere Grenze: /ladenhueter 60")
    return "\n".join(L)


def todo_text(recs, tausch_offen=None):
    stock = [r for r in recs if in_stock(r)]
    sections = []

    def add(titel, rows, fmt=short):
        if rows:
            sections.append(f"{titel} ({len(rows)}):\n" + "\n".join(fmt(r) for r in rows[:5]) + ("\n…" if len(rows) > 5 else ""))

    add("📷 Online geplant, noch nicht in Shopify", [r for r in stock if r.get("Online", "").lower() == "ja" and not r.get("Shopify Produkt-ID")])
    add("📏 Ohne Größe", [r for r in stock if not r.get("Größe")])
    add("🏷 Ohne Soll-Verkaufspreis", [r for r in stock if not r.get("Soll-Verkaufspreis")])
    add("🧾 Ohne Einkaufspreis (kein Commission/Tausch)",
        [r for r in stock if not r.get("Einkaufspreis") and not r.get("Einkaufstyp", "").startswith("Commission")])
    add("🔎 Verkauft ohne Transaktionsnummer",
        [r for r in recs if sold(r) and not r.get("Verkauf-Transaktionsnr") and r.get("Verkaufskanal") not in ("Cash",)],
        lambda r: f"{r['Artikelnummer']} · {r.get('Verkaufsdatum')} · {r.get('Verkaufspreis')} · {r.get('Verkaufskanal') or '?'}")
    if tausch_offen:
        sections.append("🔄 Tauschstücke noch anzulegen:\n" + "\n".join(f"{nr}: {len(v)} Stück ({', '.join(eur(x) for x in v)})" for nr, v in tausch_offen))
    return "✅ Aufgaben\n\n" + "\n\n".join(sections) if sections else "✅ Nichts offen – alles sauber."


def tagesabschluss_text(recs, today, gs_ausgestellt=(), einloesungen=(), stornos=()):
    rows = sales_in(recs, today, today)
    L = [f"🧾 Tagesabschluss {today:%d.%m.%Y}"]
    if rows:
        L.append(f"{len(rows)} Verkäufe · Umsatz {eur(sum(n(r, 'Verkaufspreis') for r in rows))}")
    else:
        L.append("Keine Verkäufe.")
    paid = defaultdict(float)
    for r in rows:
        paid[r.get("Verkaufskanal") or "?"] += paid_part(r)
    gs_sold = sum(num(g.get("Betrag")) or 0 for g in gs_ausgestellt if g.get("Zahlungsart") != "Retoure")
    cash_gs = sum(num(g.get("Betrag")) or 0 for g in gs_ausgestellt if g.get("Zahlungsart") == "Cash")
    sumup_gs = sum(num(g.get("Betrag")) or 0 for g in gs_ausgestellt if g.get("Zahlungsart") == "SumUp")
    L.append("\nKasse zum Abgleich (nur echt bezahlter Teil):")
    L.append(f"💶 Cash: {eur(paid.get('Cash', 0) + cash_gs)}" + (f" (davon Gutscheinverkäufe {eur(cash_gs)})" if cash_gs else ""))
    L.append(f"💳 SumUp: {eur(paid.get('SumUp', 0) + sumup_gs)}" + (f" (davon Gutscheinverkäufe {eur(sumup_gs)})" if sumup_gs else ""))
    if paid.get("Shopify"):
        L.append(f"🛍 Shopify: {eur(paid['Shopify'])}")
    tausch = [r for r in rows if r.get("Tausch-Nr")]
    if tausch:
        L.append(f"🔄 Tausch: {len(tausch)} Stück weggegeben, Anrechnung {eur(sum(n(r, 'Tausch-Anrechnung') for r in tausch))}")
    if gs_ausgestellt:
        L.append(f"🎟 Gutscheine ausgestellt: {len(gs_ausgestellt)} über {eur(gs_sold)} (ohne Retoure-Gutscheine)")
    if einloesungen:
        L.append(f"🎟 Gutscheine eingelöst: {eur(sum(num(e.get('Betrag')) or 0 for e in einloesungen))}")
    if stornos:
        L.append(f"↩️ Retouren: {len(stornos)} · erstattet {eur(sum(num(s.get('Erstattung')) or 0 for s in stornos))}")
    return "\n".join(L)


# ---------------------------------------------------------------- Kontext für freie Fragen
def monthly_summary(recs):
    m = defaultdict(lambda: [0, 0.0, 0.0])
    for r in recs:
        d = to_date(r.get("Verkaufsdatum"))
        if d and sold(r):
            k = f"{d:%Y-%m}"
            m[k][0] += 1
            m[k][1] += n(r, "Verkaufspreis")
            m[k][2] += n(r, "Ist-Gewinn")
    return "\n".join(f"{k}: {c} Artikel, Umsatz {eur(u)}, Gewinn nach USt {eur(g)}" for k, (c, u, g) in sorted(m.items()))


CONTEXT_COLS = ["Artikelnummer", "Alte Artikelnummer", "Status", "Beschreibung", "Brand", "Kategorie", "Größe", "Zustand",
                "Einkaufstyp", "Einkaufspreis", "Soll-Verkaufspreis", "Kaufdatum", "Verkaufsdatum", "Verkaufspreis",
                "Verkaufskanal", "Marge", "Ist-Gewinn", "Online", "Shopify Status", "Bemerkung"]


def claude_context(recs, today, recent_days=120, max_rows=1500):
    keep = [r for r in recs if not sold(r) or (to_date(r.get("Verkaufsdatum")) or date.min) >= today - timedelta(days=recent_days)]
    cut = len(keep) > max_rows
    keep = keep[:max_rows]
    lines = ["|".join(CONTEXT_COLS)]
    for r in keep:
        lines.append("|".join((r.get(c, "")[:60] if c in ("Beschreibung", "Bemerkung") else r.get(c, "")).replace("|", "/")
                              for c in CONTEXT_COLS))
    return (f"Heute: {today:%d.%m.%Y}\n\n{bestand_text(recs)}\n\nVerkäufe je Monat (vollständig):\n{monthly_summary(recs)}\n\n"
            f"Artikelliste (Bestand und Verkäufe der letzten {recent_days} Tage{', GEKÜRZT' if cut else ''}; "
            f"{len(keep)} von {len(recs)} Zeilen):\n" + "\n".join(lines))
