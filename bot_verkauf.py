"""Bot 2 – Verkauf, Gutscheine, Tausch, Retoure, Ausbuchen.

Verkauf:   ARTIKELNUMMER PREIS TRANSAKTIONSNUMMER [KANAL]   (mehrere Artikel: eine Zeile pro Artikel)
           Danach: Kanal wählen (Cash/SumUp/Shopify), optional Gutschein anrechnen, speichern.
/gutschein BETRAG [Notiz]   Gutschein ausstellen      /gutscheine   offene Gutscheine
/tausch                     Kunde tauscht Stücke (mehrere Stücke, Zuzahlung oder Auszahlung möglich)
/retoure ARTIKEL [BETRAG] [GRUND]   Rückgabe          /ausbuchen ARTIKEL [GRUND]   verschenkt, defekt, privat
"""
import asyncio
import logging
import os
import re
from datetime import date

from dotenv import load_dotenv
from telegram import InlineKeyboardButton as Btn
from telegram import InlineKeyboardMarkup as Markup
from telegram import Update
from telegram.ext import (Application, CallbackQueryHandler, CommandHandler, ContextTypes,
                          MessageHandler, filters)

load_dotenv()
logging.basicConfig(level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("bot-verkauf")

import sheets  # noqa: E402
from schema import (COMMISSION_SHARES, OUT_STATUS, SALE_CHANNELS, classify_channel, fee_for,  # noqa: E402
                    num, parse_date, parse_sale)

TOKEN = os.getenv("TELEGRAM_TOKEN_VERKAUF") or os.environ["TELEGRAM_TOKEN"]
ALLOWED = {int(x) for x in (os.getenv("ALLOWED_USER_IDS_VERKAUF") or os.environ["ALLOWED_USER_IDS"]).split(",")
           if x.strip()}
SHOPIFY_ON = bool(os.getenv("SHOPIFY_SHOP"))
if SHOPIFY_ON:
    import shopify_api as sh

HELP = ("So buche ich einen Verkauf:\n\nARTIKELNUMMER PREIS TRANSAKTIONSNUMMER\n"
        f"z. B.  {sheets.ARTICLE_PREFIX}0042 35,00 TX48213\n\n"
        "• Ohne Transaktionsnummer: „-“ schreiben\n"
        "• Mehrere Artikel: eine Zeile pro Artikel (gleiche Transaktionsnummer darf weggelassen werden)\n"
        "• Danach fragt der Bot, wie bezahlt wurde: Cash, SumUp oder Shopify – oder gleich als letztes Wort "
        "anhängen (… SumUp). Gebühren stehen im Tab „Einstellungen“ (Cash: keine)\n"
        "• Gutschein anrechnen: Button „🎟 Gutschein“ vor dem Speichern\n\n"
        "Weitere Befehle:\n"
        "/gutschein 50 – Gutschein ausstellen (mit Notiz: /gutschein 50 für Anna)\n"
        "/gutscheine – offene Gutscheine\n"
        "/tausch – Kunde tauscht Stücke\n"
        "/retoure VS-0042 [Betrag] [Grund] – Rückgabe\n"
        "/ausbuchen VS-0042 [Grund] – verschenkt (Werbung), defekt/verloren oder privat entnommen")
START_TEXT = """👋 Verkaufs-Bot – das kann ich

1️⃣ Verkauf buchen
  ARTIKELNUMMER PREIS TRANSAKTIONSNUMMER
  Beispiel: VS-0042 35,00 TX48213
  Ohne Transaktionsnummer: VS-0042 35,00 -
  Danach wählst du den Kanal per Button: Cash (keine Gebühr), SumUp oder Shopify (Gebühr aus dem Tab Einstellungen). Oder gleich dazuschreiben: VS-0042 35,00 TX48213 SumUp

2️⃣ Mehrere Artikel in einer Zahlung – eine Zeile pro Artikel
  VS-0042 35,00 TX48213
  VS-0043 20,00

3️⃣ Mit Gutschein bezahlen
  Beim Verkauf auf „🎟 Gutschein anrechnen“ tippen, dann z. B. GS-0003 25 (ohne Betrag: so viel wie möglich). Den Rest bezahlt der Kunde per Cash/SumUp/Shopify.

4️⃣ Gutschein ausstellen: /gutschein 50
  Mit Notiz: /gutschein 50 für Anna → Zahlungsart wählen → Code (GS-0004) auf den Gutschein schreiben
  Offene Gutscheine ansehen: /gutscheine

5️⃣ Tausch: /tausch
  Zeilen für die Stücke, die der Kunde bekommt: VS-0042 80
  Dann den Wert dessen, was er gibt: 30 20 (oder - für nichts)
  Zuzahlung des Kunden oder Auszahlung an ihn berechne ich selbst. Die Tauschstücke legst du danach im Erfassen-Bot an (Einkaufstyp Tausch, Tausch-Nr).

6️⃣ Retoure: /retoure VS-0042
  Mit Erstattungsbetrag und Grund: /retoure VS-0042 35 passt nicht
  Erstattung als Geld oder als Gutschein wählen; der Artikel ist wieder auf Lager.

7️⃣ Ausbuchen ohne Verkauf: /ausbuchen VS-0042
  Mit Empfänger/Grund: /ausbuchen VS-0042 Influencer Anna
  Wählen: Verschenkt (Werbung), Defekt/verloren oder Privat entnommen

Abbrechen geht immer mit dem Button „❌ Abbrechen“."""
sessions: dict[int, dict] = {}


def eur(v):
    return "–" if v is None else f"{v:.2f}".replace(".", ",") + " €"


def btns(*rows):
    return Markup([[Btn(label, callback_data=data) for label, data in row] for row in rows])


CANCEL = ("❌ Abbrechen", "v:cancel")
KB_CHANNEL = btns([("💶 Cash", "v:ch:Cash"), ("💳 SumUp", "v:ch:SumUp"), ("🛍 Shopify", "v:ch:Shopify")],
                  [("🎟 Gutschein anrechnen", "v:gs"), CANCEL])
KB = btns([("✅ Speichern", "v:save"), CANCEL], [("🎟 Gutschein anrechnen", "v:gs")])
KB_SAVE_ONLY = btns([("✅ Speichern", "v:save"), CANCEL])
KB_GS_PAY = btns([("💶 Cash", "g:pay:Cash"), ("💳 SumUp", "g:pay:SumUp"), ("🛍 Shopify", "g:pay:Shopify")], [CANCEL])
KB_T_PAY = btns([("💶 Cash", "t:ch:Cash"), ("💳 SumUp", "t:ch:SumUp"), ("🛍 Shopify", "t:ch:Shopify")], [CANCEL])
KB_T_SAVE = btns([("✅ Tausch buchen", "t:save"), CANCEL])
KB_RET = btns([("💶 Geld zurück", "r:geld"), ("🎟 Gutschein", "r:gs")], [CANCEL])
KB_OUT = btns([("🎁 Verschenkt (Werbung)", "o:Verschenkt")], [("🗑 Defekt / verloren", "o:Defekt")],
              [("🏠 Privat entnommen", "o:Privat")], [CANCEL])


def allocate(prices, amount):
    """Verteilt einen Betrag im Verhältnis der Preise auf die Artikel (Cent-genau, Rest auf den letzten)."""
    total, out, left = sum(prices), [], round(amount, 2)
    for i, p in enumerate(prices):
        a = left if i == len(prices) - 1 else round(amount * p / total, 2)
        out.append(a)
        left = round(left - a, 2)
    return out


def iso_date(text):
    """'03.12.2026' (Anzeige im Sheet) -> '2026-12-03', damit es in jeder Sheet-Sprache als Datum ankommt."""
    return parse_date(str(text), date.today()) or text


def allowed(update) -> bool:
    q = update.callback_query or update.message
    return q.from_user.id in ALLOWED


async def archive_in_shopify(pid, row, status="Verkauft"):
    if not pid or not SHOPIFY_ON:
        return ""
    try:
        await asyncio.to_thread(sh.archive_product, pid)
        await asyncio.to_thread(sheets.update_cells, row, {"Shopify Status": status})
        return "In Shopify archiviert."
    except Exception:
        log.exception("Shopify-Archivierung fehlgeschlagen")
        return "⚠️ Shopify-Archivierung hat nicht geklappt – bitte in Shopify prüfen."


# ============================================================ Verkauf
async def load_item(article):
    """(row, info) oder (None, Fehlertext)."""
    row = await asyncio.to_thread(sheets.find_row, article)
    if not row:
        return None, f"{article} gibt es im Sheet nicht. Tippfehler?"
    info = await asyncio.to_thread(sheets.row_dict, row)
    status = info.get("Status", "").strip().lower()
    if status == "verkauft" or info.get("Verkaufsdatum"):
        return None, (f"⚠️ {article} ist schon als verkauft gebucht: {info.get('Verkaufsdatum') or '?'}, "
                      f"{info.get('Verkaufspreis') or '?'}, Kanal {info.get('Verkaufskanal') or '?'}, "
                      f"Transaktion {info.get('Verkauf-Transaktionsnr') or '–'}.\nIch habe nichts geändert. "
                      "Korrekturen bitte direkt im Sheet – oder /retoure, wenn der Artikel zurückkam.")
    if status in {v.lower() for v in OUT_STATUS.values()}:
        return None, f"⚠️ {article} ist ausgebucht ({info.get('Status')}) und nicht mehr im Bestand."
    return (row, info), None


async def start_sale(msg, text):
    lines = [ln for ln in text.splitlines() if ln.strip()]
    parsed, prev_tx, kanal = [], None, None
    for ln in lines:
        p = parse_sale(ln, sheets.ARTICLE_PREFIX)
        if not p:
            await msg.reply_text(f"Ich finde keine Artikelnummer in „{ln}“.\n\n{HELP}")
            return
        if p["transaktion"] is None and prev_tx is not None:
            p["transaktion"] = prev_tx          # gleiche Zahlung: Transaktionsnummer der Zeile davor
        prev_tx = p["transaktion"] if p["transaktion"] is not None else prev_tx
        kanal = p["kanal"] or kanal
        problems = []
        if p["price"] is None:
            problems.append("Preis fehlt")
        if p["transaktion"] is None:
            problems.append("Transaktionsnummer fehlt (ohne: „-“)")
        if problems:
            await msg.reply_text(f"{p['article']}: " + ", ".join(problems) + ".\n\n" + HELP)
            return
        parsed.append(p)
    if len({p["article"] for p in parsed}) != len(parsed):
        await msg.reply_text("Ein Artikel steht doppelt in der Nachricht.")
        return
    items = []
    for p in parsed:
        res, err = await load_item(p["article"])
        if err:
            await msg.reply_text(err)
            return
        row, info = res
        items.append({"article": p["article"], "row": row, "info": info, "price": p["price"], "tx": p["transaktion"]})
    sess = {"mode": "sale", "items": items, "channel": classify_channel(kanal), "gs": []}
    sessions[msg.chat_id] = sess
    text, kb = await sale_view(sess)
    await msg.reply_text(text, reply_markup=kb)


async def sale_view(sess):
    items = sess["items"]
    total = round(sum(i["price"] for i in items), 2)
    gs_total = round(sum(a for _, a in sess["gs"]), 2)
    due = round(total - gs_total, 2)
    lines = []
    for it in items:
        info, price = it["info"], it["price"]
        soll = num(info.get("Soll-Verkaufspreis"))
        lines.append(f"{it['article']} – {info.get('Beschreibung') or '?'}: {eur(price)}"
                     + (f" (Soll: {eur(soll)})" if soll is not None else ""))
        share = COMMISSION_SHARES.get(info.get("Einkaufstyp", "").strip())
        ep = num(info.get("Einkaufspreis"))
        if share:  # Kommissionsware: wir behalten den Anteil, der Rest geht an den Einlieferer
            lines.append(f"   Commission {round(share * 100)} %: Provision {eur(price * share)} · "
                         f"Auszahlung an Einlieferer {eur(price * (1 - share))}")
        elif ep is not None:
            lines.append(f"   Marge (Verkaufspreis − Einkaufspreis): {eur(price - ep)}")
        if info.get("Shopify Produkt-ID") and info.get("Shopify Status", "").lower() != "verkauft":
            lines.append("   🛍 Ist in Shopify gelistet und wird beim Speichern archiviert.")
    if len(items) > 1:
        lines.append(f"Summe: {eur(total)}")
    txs = {i["tx"] for i in items}
    lines.append(f"Transaktion: {', '.join(sorted(t or '–' for t in txs))}")
    rows_in_batch = {i["row"] for i in items}
    for tx in txs:
        if tx:
            dupes = [r for r in await asyncio.to_thread(sheets.find_rows, "Verkauf-Transaktionsnr", tx)
                     if r not in rows_in_batch]
            if dupes:
                lines.append(f"⚠️ Die Transaktionsnummer {tx} steht schon bei Zeile {dupes[0]}!")
    for code, amount in sess["gs"]:
        lines.append(f"🎟 Gutschein {code}: −{eur(amount)}")
    if sess["gs"]:
        lines.append(f"Noch zu zahlen: {eur(due)}")
    if due <= 0.004:
        sess["effective"] = "Gutschein"
        lines.append("Kanal: Gutschein (komplett damit bezahlt)")
        return "\n".join(lines), KB_SAVE_ONLY
    ch = sess["channel"]
    sess["effective"] = ch
    if ch is None:
        return "\n".join(lines) + "\n\nWie wurde " + ("der Rest " if sess["gs"] else "") + "bezahlt?", KB_CHANNEL
    lines.append(f"Kanal: {ch}")
    if ch == "Cash":
        lines.append("Gebühren: keine (Cash)")
    else:
        st = await asyncio.to_thread(sheets.fee_settings)
        sess["fee"] = fee_for(ch, due, st)
        lines.append(f"Gebühr {ch}: {eur(sess['fee'])} (Sätze im Tab Einstellungen)")
    return "\n".join(lines), KB


def parse_gs_input(text):
    toks = text.replace(";", " ").split()
    if not toks:
        return None, None
    m = re.match(r"^(?:GS|gs)-?(\d+)$", toks[0])
    if not m:
        return None, None
    amount = num(toks[1]) if len(toks) > 1 else None
    return f"GS-{int(m.group(1)):04d}", amount


async def gs_input(msg, sess, text):
    code, amount = parse_gs_input(text)
    if not code:
        await msg.reply_text("Bitte Gutscheincode und optional den Betrag, z. B. GS-0003 25 – "
                             "ohne Betrag nehme ich so viel wie möglich.")
        return
    info = await asyncio.to_thread(sheets.gutschein_info, code)
    if not info:
        await msg.reply_text(f"Einen Gutschein {code} finde ich nicht (Tab „Gutscheine“). Nochmal versuchen?")
        return
    used_here = sum(a for c, a in sess["gs"] if c == code)
    available = round(info["rest"] - used_here, 2)
    total = round(sum(i["price"] for i in sess["items"]), 2)
    due = round(total - sum(a for _, a in sess["gs"]), 2)
    if available <= 0.004:
        await msg.reply_text(f"{code} hat keinen Restwert mehr (eingelöst: {eur(info['eingeloest'])} von {eur(info['betrag'])}).")
        return
    if amount is not None and amount > available + 0.004:
        await msg.reply_text(f"{code} hat nur noch {eur(available)} Restwert. Betrag kleiner oder weglassen.")
        return
    use = round(min(amount if amount is not None else available, available, due), 2)
    sess["gs"].append((code, use))
    sess["mode"] = "sale"
    text, kb = await sale_view(sess)
    await msg.reply_text(f"🎟 {code}: {eur(use)} angerechnet (Restwert danach {eur(available - use)}).\n\n" + text,
                         reply_markup=kb)


async def save_sale(q, chat, sess):
    items = sess["items"]
    prices = [i["price"] for i in items]
    gs_total = round(sum(a for _, a in sess["gs"]), 2)
    gs_parts = allocate(prices, gs_total) if gs_total > 0 else [0] * len(items)
    channel = sess["effective"]
    codes = ", ".join(c for c, _ in sess["gs"])
    try:
        for it, g in zip(items, gs_parts):
            await asyncio.to_thread(sheets.update_cells, it["row"], {
                "Status": "Verkauft", "Verkaufsdatum": sheets.today_iso(), "Verkaufspreis": it["price"],
                "Verkaufskanal": channel, "Verkauf-Transaktionsnr": it["tx"],
                "Gutschein-Code": codes if g > 0 else "", "Gutschein-Betrag": g if g > 0 else ""})
    except Exception:
        log.exception("Buchen fehlgeschlagen")
        sessions[chat] = sess
        await q.edit_message_text("Buchen fehlgeschlagen (Details im Log). Es ist weiterhin offen, "
                                  "tippe nochmal auf Speichern.", reply_markup=KB_SAVE_ONLY)
        return
    sessions.pop(chat, None)
    names = ", ".join(i["article"] for i in items)
    out = [f"✅ {names} verkauft für {eur(sum(prices))} ({channel})."
           if len(items) == 1 else f"✅ {len(items)} Artikel verkauft ({names}) – zusammen {eur(sum(prices))} ({channel})."]
    for code, amount in sess["gs"]:
        try:
            await asyncio.to_thread(sheets.log_einloesung, code, amount, names, items[0]["tx"] or "")
            info = await asyncio.to_thread(sheets.gutschein_info, code)
            out.append(f"🎟 {code}: {eur(amount)} eingelöst, Restwert {eur(info['rest']) if info else '?'}.")
        except Exception:
            log.exception("Einlösung konnte nicht protokolliert werden")
            out.append(f"⚠️ Einlösung von {code} ({eur(amount)}) bitte im Tab „Einlösungen“ nachtragen.")
    for it in items:
        note = await archive_in_shopify(it["info"].get("Shopify Produkt-ID", ""), it["row"])
        if note:
            out.append(f"{it['article']}: {note}")
        try:
            res = await asyncio.to_thread(sheets.row_dict, it["row"])
            share = COMMISSION_SHARES.get(it["info"].get("Einkaufstyp", "").strip())
            line = (f"{it['article']}: Marge {res.get('Marge') or '–'} · USt (Differenzbesteuerung) "
                    f"{res.get('USt Differenzbesteuerung') or '–'} · Gewinn nach USt {res.get('Ist-Gewinn') or '–'}")
            fees = [res.get(k) for k in ("Gebühren Shopify", "Gebühren SumUp") if res.get(k) not in (None, "", "0", "0,00 €")]
            if fees:
                line += f" · Gebühr {fees[0]}"
            out.append(line)
            if share:
                out.append(f"💸 Auszahlung an den Einlieferer ({it['article']}): {eur(it['price'] * (1 - share))} "
                           f"({round((1 - share) * 100)} % vom Verkaufspreis).")
        except Exception:
            log.exception("Ergebnis konnte nicht gelesen werden")
    await q.edit_message_text("\n".join(out))


# ============================================================ Gutscheine
async def cmd_gutschein(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not allowed(update):
        return
    msg = update.message
    args = ctx.args or []
    amount = num(args[0]) if args else None
    if not args or amount is None or amount <= 0:
        await cmd_gutscheine(update, ctx)
        await msg.reply_text("Neuen Gutschein ausstellen: /gutschein 50   (optional mit Notiz: /gutschein 50 für Anna)")
        return
    sessions[msg.chat_id] = {"mode": "gs_new", "amount": amount, "notiz": " ".join(args[1:])}
    await msg.reply_text(f"Gutschein über {eur(amount)}. Wie wurde er bezahlt?", reply_markup=KB_GS_PAY)


async def cmd_gutscheine(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not allowed(update):
        return
    rows = await asyncio.to_thread(sheets.open_gutscheine)
    if not rows:
        await update.message.reply_text("Es gibt keine offenen Gutscheine.")
        return
    total = sum(r for _, r, _ in rows)
    await update.message.reply_text("Offene Gutscheine:\n" + "\n".join(
        f"• {c}: {eur(r)}" + (f" ({n})" if n else "") for c, r, n in rows) + f"\n\nZusammen: {eur(total)}")


# ============================================================ Tausch
async def cmd_tausch(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not allowed(update):
        return
    msg = update.message
    sessions[msg.chat_id] = {"mode": "t_out"}
    await msg.reply_text("🔄 Tausch\nWelche Stücke bekommt der Kunde? Eine Zeile pro Stück:\n"
                         f"ARTIKELNUMMER TAUSCHWERT   z. B. {sheets.ARTICLE_PREFIX}0042 80", reply_markup=btns([CANCEL]))


async def tausch_out(msg, sess, text):
    out = []
    for ln in [ln for ln in text.splitlines() if ln.strip()]:
        p = parse_sale(ln, sheets.ARTICLE_PREFIX)
        if not p or p["price"] is None:
            await msg.reply_text(f"„{ln}“ verstehe ich nicht. Format: ARTIKELNUMMER TAUSCHWERT, eine Zeile pro Stück.")
            return
        res, err = await load_item(p["article"])
        if err:
            await msg.reply_text(err)
            return
        out.append({"article": p["article"], "row": res[0], "info": res[1], "price": p["price"]})
    if not out or len({o["article"] for o in out}) != len(out):
        await msg.reply_text("Bitte mindestens ein Stück, jedes nur einmal.")
        return
    sess.update(mode="t_in", out=out)
    await msg.reply_text("Was gibt der Kunde dafür? Wert je Stück in €, durch Leerzeichen getrennt "
                         "(z. B. 30 20). Nichts: -", reply_markup=btns([CANCEL]))


async def tausch_in(msg, sess, text):
    t = text.strip()
    values = []
    if t not in ("-", "0", "nichts", "kein", "keins"):
        values = [num(x) for x in t.replace(";", " ").split()]
        if not values or any(v is None or v <= 0 for v in values):
            await msg.reply_text("Bitte nur Zahlen, z. B. 30 20 (ein Wert pro Tauschstück), oder - für nichts.")
            return
    sess["in"] = values
    out_total = round(sum(o["price"] for o in sess["out"]), 2)
    diff = round(out_total - sum(values), 2)
    sess.update(diff=diff, channel=None)
    if diff > 0.004:
        sess["mode"] = "t_pay"
        await msg.reply_text(f"Der Kunde gibt weniger Wert ({eur(sum(values))}) als er bekommt ({eur(out_total)}): "
                             f"Zuzahlung {eur(diff)}. Wie zahlt er?", reply_markup=KB_T_PAY)
        return
    sess["mode"] = "t_confirm"
    await msg.reply_text(await tausch_view(sess), reply_markup=KB_T_SAVE)


async def tausch_view(sess):
    out_total = round(sum(o["price"] for o in sess["out"]), 2)
    vals, diff = sess["in"], sess["diff"]
    lines = ["🔄 Tausch", "Kunde bekommt: " + ", ".join(f"{o['article']} ({eur(o['price'])})" for o in sess["out"])
             + f" – zusammen {eur(out_total)}",
             "Kunde gibt: " + (", ".join(eur(v) for v in vals) + f" – zusammen {eur(sum(vals))}" if vals else "nichts")]
    if diff > 0.004:
        st = await asyncio.to_thread(sheets.fee_settings) if sess["channel"] != "Cash" else None
        fee = f", Gebühr {eur(fee_for(sess['channel'], diff, st))}" if st else ", keine Gebühr"
        lines.append(f"Zuzahlung Kunde: {eur(diff)} per {sess['channel']}{fee}")
    elif diff < -0.004:
        lines.append(f"💸 Wir zahlen dem Kunden {eur(-diff)} aus (zusätzlich zu den Stücken).")
    else:
        lines.append("Wertgleich – keine Zuzahlung.")
    for o in sess["out"]:
        ep = num(o["info"].get("Einkaufspreis"))
        if ep is not None:
            lines.append(f"   {o['article']}: Marge {eur(o['price'] - ep)}")
    if vals:
        lines.append(f"Die {len(vals)} Tauschstück(e) legst du danach mit /neu im Erfassen-Bot an "
                     "(Einkaufstyp Tausch, Wert = Tauschwert).")
    return "\n".join(lines)


async def save_tausch(q, chat, sess):
    out, vals, diff = sess["out"], sess["in"], sess["diff"]
    prices = [o["price"] for o in out]
    cash = allocate(prices, diff) if diff > 0.004 else [0] * len(out)
    kanal = sess["channel"] if diff > 0.004 else "Tausch"
    try:
        nr = await asyncio.to_thread(sheets.new_tausch, [o["article"] for o in out], round(sum(prices), 2), vals,
                                     diff if diff > 0 else 0, -diff if diff < 0 else 0)
        for o, c in zip(out, cash):
            await asyncio.to_thread(sheets.update_cells, o["row"], {
                "Status": "Verkauft", "Verkaufsdatum": sheets.today_iso(), "Verkaufspreis": o["price"],
                "Verkaufskanal": kanal, "Verkauf-Transaktionsnr": nr, "Tausch-Nr": nr,
                "Tausch-Anrechnung": round(o["price"] - c, 2)})
    except Exception:
        log.exception("Tausch buchen fehlgeschlagen")
        await q.edit_message_text("Tausch buchen fehlgeschlagen (Details im Log). Bitte Tab „Tausch“ und die Artikel "
                                  "prüfen, bevor du es nochmal versuchst.")
        sessions.pop(chat, None)
        return
    sessions.pop(chat, None)
    text = [f"✅ Tausch {nr} gebucht: " + ", ".join(o["article"] for o in out) + " an den Kunden."]
    for o in out:
        note = await archive_in_shopify(o["info"].get("Shopify Produkt-ID", ""), o["row"])
        if note:
            text.append(f"{o['article']}: {note}")
    if vals:
        text.append(f"Jetzt die Tauschstücke im Erfassen-Bot anlegen: /neu → Einkaufstyp „Tausch“ → Tausch-Nr {nr}. "
                    "Werte: " + ", ".join(eur(v) for v in vals) + ".")
    await q.edit_message_text("\n".join(text))


# ============================================================ Retoure
async def cmd_retoure(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not allowed(update):
        return
    msg, args = update.message, ctx.args or []
    if not args:
        await msg.reply_text("Rückgabe: /retoure VS-0042   (optional Erstattungsbetrag und Grund: "
                             "/retoure VS-0042 20 Passt nicht)")
        return
    article = args[0].upper()
    row = await asyncio.to_thread(sheets.find_row, article)
    if not row:
        await msg.reply_text(f"{article} gibt es im Sheet nicht.")
        return
    info = await asyncio.to_thread(sheets.row_dict, row)
    if info.get("Status", "").strip().lower() != "verkauft" and not info.get("Verkaufsdatum"):
        await msg.reply_text(f"{article} steht nicht als verkauft im Sheet – es gibt nichts zurückzubuchen.")
        return
    price = num(info.get("Verkaufspreis"))
    amount, rest = price, args[1:]
    if rest and num(rest[0]) is not None and re.match(r"^\d+(?:[.,]\d{1,2})?€?$", rest[0]):
        amount, rest = num(rest[0]), rest[1:]
    sessions[msg.chat_id] = {"mode": "ret", "article": article, "row": row, "info": info,
                             "amount": amount, "grund": " ".join(rest)}
    lines = [f"↩️ Retoure {article} – {info.get('Beschreibung') or '?'}",
             f"Verkauft am {info.get('Verkaufsdatum') or '?'} für {eur(price)} ({info.get('Verkaufskanal') or '?'}), "
             f"Transaktion {info.get('Verkauf-Transaktionsnr') or '–'}",
             f"Erstattung: {eur(amount)}" + (f" · Grund: {' '.join(rest)}" if rest else "")]
    if info.get("Tausch-Nr"):
        lines.append(f"⚠️ Das war ein Tausch ({info['Tausch-Nr']}). Die dabei erhaltenen Stücke bitte selbst prüfen.")
    if info.get("Gutschein-Code"):
        lines.append(f"ℹ️ Teilweise mit Gutschein bezahlt ({info['Gutschein-Code']}). Der Gutschein wird nicht wiederbelebt; "
                     "wähle ggf. „Gutschein“ als Erstattung.")
    lines.append("\nWie wird erstattet? (Erstattungsbetrag ändern: /retoure " + article + " BETRAG GRUND)")
    await msg.reply_text("\n".join(lines), reply_markup=KB_RET)


async def save_retoure(q, chat, sess, art):
    info, article, row = sess["info"], sess["article"], sess["row"]
    amount = sess["amount"]
    try:
        values = {"Artikelnummer": article, "Beschreibung": info.get("Beschreibung", ""),
                  "Verkaufsdatum": iso_date(info.get("Verkaufsdatum", "")), "Verkaufspreis": num(info.get("Verkaufspreis")),
                  "Kanal": info.get("Verkaufskanal", ""), "Transaktion": info.get("Verkauf-Transaktionsnr", ""),
                  "Gebühren Shopify": num(info.get("Gebühren Shopify")), "Gebühren SumUp": num(info.get("Gebühren SumUp")),
                  "USt Differenzbesteuerung": num(info.get("USt Differenzbesteuerung")), "Erstattung": amount,
                  "Art": "Gutschein" if art == "gs" else "Geld", "Grund": sess["grund"],
                  "Gutschein-Betrag": num(info.get("Gutschein-Betrag"))}
        await asyncio.to_thread(sheets.append_storno, values)
        code = None
        if art == "gs":
            code = await asyncio.to_thread(sheets.new_gutschein, amount, "Retoure", f"Retoure {article}")
        await asyncio.to_thread(sheets.update_cells, row, {
            "Status": "Auf Lager", "Verkaufsdatum": "", "Verkaufspreis": "", "Verkaufskanal": "",
            "Verkauf-Transaktionsnr": "", "Gutschein-Code": "", "Gutschein-Betrag": "", "Tausch-Nr": "",
            "Tausch-Anrechnung": ""})
    except Exception:
        log.exception("Retoure fehlgeschlagen")
        sessions.pop(chat, None)
        await q.edit_message_text("Retoure fehlgeschlagen (Details im Log). Bitte Tab „Stornos“ und die Artikelzeile prüfen, "
                                  "bevor du es nochmal versuchst.")
        return
    sessions.pop(chat, None)
    text = [f"✅ {article} ist zurück auf Lager. Verkauf im Tab „Stornos“ festgehalten."]
    text.append(f"Gutschein {code} über {eur(amount)} ausgestellt." if code else f"Erstattung: {eur(amount)} (Geld).")
    if info.get("Shopify Produkt-ID") and SHOPIFY_ON:
        text.append("ℹ️ In Shopify ist das Produkt archiviert – wenn es wieder verkauft werden soll, dort neu aktivieren.")
    await q.edit_message_text("\n".join(text))


# ============================================================ Ausbuchen
async def cmd_ausbuchen(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not allowed(update):
        return
    msg, args = update.message, ctx.args or []
    if not args:
        await msg.reply_text("Ausbuchen: /ausbuchen VS-0042 [Grund]   z. B. /ausbuchen VS-0042 Influencer Anna")
        return
    article = args[0].upper()
    res, err = await load_item(article)
    if err:
        await msg.reply_text(err)
        return
    row, info = res
    sessions[msg.chat_id] = {"mode": "out", "article": article, "row": row, "info": info, "grund": " ".join(args[1:])}
    await msg.reply_text(f"Was passiert mit {article} – {info.get('Beschreibung') or '?'} "
                         f"(EK {info.get('Einkaufspreis') or '–'})?" + (f"\nGrund: {' '.join(args[1:])}" if args[1:] else ""),
                         reply_markup=KB_OUT)


async def save_ausbuchen(q, chat, sess, kind):
    info, article, row = sess["info"], sess["article"], sess["row"]
    status = OUT_STATUS[kind]
    grund = sess["grund"] or status
    try:
        await asyncio.to_thread(sheets.update_cells, row, {"Status": status, "Ausgebucht am": sheets.today_iso(),
                                                           "Ausbuch-Grund": grund})
    except Exception:
        log.exception("Ausbuchen fehlgeschlagen")
        await q.edit_message_text("Ausbuchen fehlgeschlagen (Details im Log). Es ist weiterhin offen.", reply_markup=KB_OUT)
        return
    sessions.pop(chat, None)
    ep = num(info.get("Einkaufspreis"))
    text = [f"✅ {article} ausgebucht: {status}."]
    note = await archive_in_shopify(info.get("Shopify Produkt-ID", ""), row, status="Archiviert")
    if note:
        text.append(note)
    if kind == "Verschenkt":
        text.append("Der Einkauf steht schon im Wareneinkauf der EÜR. Steuerlich: Geschenke an Geschäftspartner/Kunden über "
                    "50 € je Empfänger und Jahr sind meist nicht abziehbar – Empfänger im Grund notieren "
                    "(Steuerberater fragen).")
        if not sess["grund"]:
            text.append("Tipp: Empfänger beim nächsten Mal mitschreiben: /ausbuchen VS-0042 Influencer Anna")
    elif kind == "Privat":
        text.append(f"Privatentnahme zählt in der EÜR als Einnahme in Höhe des Einkaufspreises ({eur(ep)}). "
                    "Bitte mit dem Steuerberater abstimmen.")
    else:
        text.append("Kein Verkauf – der Einkauf bleibt als Ausgabe stehen.")
    await q.edit_message_text("\n".join(text))


# ============================================================ Routing
async def on_message(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    if msg.from_user.id not in ALLOWED:
        return
    sess = sessions.get(msg.chat_id)
    mode = sess["mode"] if sess else None
    text = msg.text or ""
    if mode == "gs_input":
        await gs_input(msg, sess, text)
    elif mode == "t_out":
        await tausch_out(msg, sess, text)
    elif mode == "t_in":
        await tausch_in(msg, sess, text)
    else:
        await start_sale(msg, text)


async def on_button(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if q.from_user.id not in ALLOWED:
        return
    chat = q.message.chat_id
    data = q.data
    sess = sessions.get(chat)
    if data == "v:cancel":
        sessions.pop(chat, None)
        await q.edit_message_text("Verworfen.")
        return
    if not sess:
        await q.edit_message_text("Das ist nicht mehr offen. Schick die Daten bitte nochmal.")
        return
    mode = sess["mode"]
    if data.startswith("v:") and mode in ("sale", "gs_input"):
        if data.startswith("v:ch:"):
            sess["channel"] = data.split(":", 2)[2]
            text, kb = await sale_view(sess)
            await q.edit_message_text(text, reply_markup=kb)
        elif data == "v:gs":
            sess["mode"] = "gs_input"
            await q.edit_message_text("🎟 Welcher Gutschein? Code und optional Betrag, z. B. GS-0003 25 – "
                                      "ohne Betrag nehme ich so viel wie möglich.", reply_markup=btns([CANCEL]))
        elif data == "v:save":
            if sess.get("effective") is None:
                await q.edit_message_text("Bitte zuerst den Kanal wählen.", reply_markup=KB_CHANNEL)
                return
            sessions.pop(chat, None)
            await save_sale(q, chat, sess)
    elif data.startswith("g:pay:") and mode == "gs_new":
        pay = data.split(":", 2)[2]
        try:
            code = await asyncio.to_thread(sheets.new_gutschein, sess["amount"], pay, sess["notiz"])
        except Exception:
            log.exception("Gutschein anlegen fehlgeschlagen")
            await q.edit_message_text("Gutschein anlegen fehlgeschlagen (Details im Log). Tab „Gutscheine“ vorhanden? "
                                      "Dann /gutschein nochmal versuchen.")
            sessions.pop(chat, None)
            return
        sessions.pop(chat, None)
        await q.edit_message_text(f"🎟 Gutschein {code} über {eur(sess['amount'])} ausgestellt ({pay}).\n"
                                  "Code auf den Gutschein schreiben. Einlösen: beim Verkauf „Gutschein anrechnen“.")
    elif data.startswith("t:ch:") and mode == "t_pay":
        sess["channel"] = data.split(":", 2)[2]
        sess["mode"] = "t_confirm"
        await q.edit_message_text(await tausch_view(sess), reply_markup=KB_T_SAVE)
    elif data == "t:save" and mode == "t_confirm":
        await save_tausch(q, chat, sess)
    elif data in ("r:geld", "r:gs") and mode == "ret":
        await save_retoure(q, chat, sess, data.split(":")[1])
    elif data.startswith("o:") and mode == "out":
        await save_ausbuchen(q, chat, sess, data.split(":")[1])
    else:
        await q.edit_message_text("Das ist nicht mehr offen. Schick die Daten bitte nochmal.")


async def cmd_help(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if update.message.from_user.id in ALLOWED:
        await update.message.reply_text(START_TEXT)


def main():
    missing = sheets.missing_columns()
    if missing:
        raise SystemExit(f"Im Sheet fehlen Spalten: {', '.join(missing)}. Bitte python3 update_sheet.py ausführen.")
    missing_tabs = sheets.missing_data_tabs()
    if missing_tabs:
        raise SystemExit(f"Im Sheet fehlen Tabs: {', '.join(missing_tabs)}. Bitte python3 update_sheet.py ausführen.")
    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler(["start", "hilfe", "help"], cmd_help))
    app.add_handler(CommandHandler("gutschein", cmd_gutschein))
    app.add_handler(CommandHandler("gutscheine", cmd_gutscheine))
    app.add_handler(CommandHandler("tausch", cmd_tausch))
    app.add_handler(CommandHandler("retoure", cmd_retoure))
    app.add_handler(CommandHandler("ausbuchen", cmd_ausbuchen))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_message))
    app.add_handler(CallbackQueryHandler(on_button))
    app.run_polling()


if __name__ == "__main__":
    main()
