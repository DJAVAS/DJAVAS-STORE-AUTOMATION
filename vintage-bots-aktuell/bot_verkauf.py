"""Bot 2 – Verkauf buchen (z. B. im Laden).

Nachricht im Format:  ARTIKELNUMMER PREIS TRANSAKTIONSNUMMER [KANAL]
Beispiel:             VS-0042 35,00 TX48213
Ohne Transaktionsnummer: „-“ schreiben. Der Bot gleicht den Artikel im Master-Sheet ab,
zeigt eine Zusammenfassung und bucht nach „Speichern“. Ist der Artikel in Shopify,
wird er sofort archiviert (Unikat kann nicht doppelt verkauft werden).
"""
import asyncio
import logging
import os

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
from schema import COMMISSION_SHARES, num, parse_sale  # noqa: E402

TOKEN = os.getenv("TELEGRAM_TOKEN_VERKAUF") or os.environ["TELEGRAM_TOKEN"]
ALLOWED = {int(x) for x in (os.getenv("ALLOWED_USER_IDS_VERKAUF") or os.environ["ALLOWED_USER_IDS"]).split(",")
           if x.strip()}
DEFAULT_CHANNEL = os.getenv("DEFAULT_SALE_CHANNEL", "Laden")
SHOPIFY_ON = bool(os.getenv("SHOPIFY_SHOP"))
if SHOPIFY_ON:
    import shopify_api as sh

HELP = ("So buche ich einen Verkauf:\n\nARTIKELNUMMER PREIS TRANSAKTIONSNUMMER\n"
        f"z. B.  {sheets.ARTICLE_PREFIX}0042 35,00 TX48213\n\n"
        "• Ohne Transaktionsnummer: „-“ schreiben\n"
        f"• Anderer Kanal als „{DEFAULT_CHANNEL}“: als letztes Wort anhängen (z. B. … Vinted)")
KB = Markup([[Btn("✅ Speichern", callback_data="v:save"), Btn("❌ Abbrechen", callback_data="v:cancel")]])
pending: dict[int, dict] = {}


def eur(v):
    return "–" if v is None else f"{v:.2f}".replace(".", ",") + " €"


async def on_message(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    if msg.from_user.id not in ALLOWED:
        return
    parsed = parse_sale(msg.text or "", sheets.ARTICLE_PREFIX)
    if not parsed:
        await msg.reply_text("Ich finde keine Artikelnummer in deiner Nachricht.\n\n" + HELP)
        return
    problems = []
    if parsed["price"] is None:
        problems.append("Preis fehlt")
    if parsed["transaktion"] is None:
        problems.append("Transaktionsnummer fehlt (ohne: „-“)")
    if problems:
        await msg.reply_text(f"{parsed['article']}: " + ", ".join(problems) + ".\n\n" + HELP)
        return

    article = parsed["article"]
    row = await asyncio.to_thread(sheets.find_row, article)
    if not row:
        await msg.reply_text(f"{article} gibt es im Sheet nicht. Tippfehler?")
        return
    info = await asyncio.to_thread(sheets.row_dict, row)
    if info.get("Status", "").strip().lower() == "verkauft" or info.get("Verkaufsdatum"):
        await msg.reply_text(
            f"⚠️ {article} ist schon als verkauft gebucht: {info.get('Verkaufsdatum') or '?'}, "
            f"{info.get('Verkaufspreis') or '?'}, Kanal {info.get('Verkaufskanal') or '?'}, "
            f"Transaktion {info.get('Verkauf-Transaktionsnr') or '–'}.\nIch habe nichts geändert. "
            "Korrekturen bitte direkt im Sheet.")
        return

    channel = parsed["kanal"] or DEFAULT_CHANNEL
    tx = parsed["transaktion"]
    price = parsed["price"]
    ep = num(info.get("Einkaufspreis"))
    soll = num(info.get("Soll-Verkaufspreis"))
    lines = [f"{article} – {info.get('Beschreibung') or '?'}",
             f"Verkaufspreis: {eur(price)}" + (f" (Soll: {eur(soll)})" if soll is not None else ""),
             f"Kanal: {channel}", f"Transaktion: {tx or '–'}"]
    share = COMMISSION_SHARES.get(info.get("Einkaufstyp", "").strip())
    if share:  # Kommissionsware: wir behalten den Anteil, der Rest geht an den Einlieferer
        lines.append(f"Commission {round(share * 100)} %: Provision {eur(price * share)} · "
                     f"Auszahlung an Einlieferer {eur(price * (1 - share))}")
    elif ep is not None:
        lines.append(f"Marge (Verkaufspreis − Einkaufspreis): {eur(price - ep)}")
    if info.get("Shopify Produkt-ID") and info.get("Shopify Status", "").lower() != "verkauft":
        lines.append("🛍 Ist in Shopify gelistet und wird beim Speichern archiviert.")
    if tx:
        dupes = [r for r in await asyncio.to_thread(sheets.find_rows, "Verkauf-Transaktionsnr", tx) if r != row]
        if dupes:
            lines.append(f"⚠️ Diese Transaktionsnummer steht schon bei Zeile {dupes[0]}!")
    pending[msg.chat_id] = {"article": article, "row": row, "price": price, "tx": tx,
                            "channel": channel, "pid": info.get("Shopify Produkt-ID", ""), "share": share}
    await msg.reply_text("\n".join(lines), reply_markup=KB)


async def on_button(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if q.from_user.id not in ALLOWED:
        return
    chat = q.message.chat_id
    item = pending.pop(chat, None)
    if not item:
        await q.edit_message_text("Das ist nicht mehr offen. Schick die Daten bitte nochmal.")
        return
    if q.data == "v:cancel":
        await q.edit_message_text("Verworfen.")
        return
    try:
        await asyncio.to_thread(sheets.update_cells, item["row"], {
            "Status": "Verkauft", "Verkaufsdatum": sheets.today_iso(), "Verkaufspreis": item["price"],
            "Verkaufskanal": item["channel"], "Verkauf-Transaktionsnr": item["tx"]})
    except Exception:
        log.exception("Buchen fehlgeschlagen")
        pending[chat] = item
        await q.edit_message_text("Buchen fehlgeschlagen (Details im Log). Es ist weiterhin offen, "
                                  "tippe nochmal auf Speichern.", reply_markup=KB)
        return
    text = f"✅ {item['article']} verkauft für {eur(item['price'])} ({item['channel']})."
    if item["pid"] and SHOPIFY_ON:
        try:
            await asyncio.to_thread(sh.archive_product, item["pid"])
            await asyncio.to_thread(sheets.update_cells, item["row"], {"Shopify Status": "Verkauft"})
            text += "\nIn Shopify archiviert."
        except Exception:
            log.exception("Shopify-Archivierung fehlgeschlagen")
            text += "\n⚠️ Shopify-Archivierung hat nicht geklappt – der Sync versucht es erneut."
    try:
        res = await asyncio.to_thread(sheets.row_dict, item["row"])
        text += (f"\nMarge: {res.get('Marge') or '–'} · USt (Differenzbesteuerung): "
                 f"{res.get('USt Differenzbesteuerung') or '–'} · Gewinn nach USt: {res.get('Ist-Gewinn') or '–'}")
        if item.get("share"):
            text += (f"\n💸 Auszahlung an den Einlieferer: {eur(item['price'] * (1 - item['share']))} "
                     f"({round((1 - item['share']) * 100)} % vom Verkaufspreis).")
        if item["channel"].lower() == "laden":
            text += "\nSumUp-Gebühr bitte bei Gelegenheit im Sheet nachtragen."
    except Exception:
        log.exception("Ergebnis konnte nicht gelesen werden")
    await q.edit_message_text(text)


async def cmd_help(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if update.message.from_user.id in ALLOWED:
        await update.message.reply_text(HELP)


def main():
    missing = sheets.missing_columns()
    if missing:
        raise SystemExit(f"Im Sheet fehlen Spalten: {', '.join(missing)}. Hast du setup_sheet.py ausgeführt?")
    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler(["start", "hilfe", "help"], cmd_help))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_message))
    app.add_handler(CallbackQueryHandler(on_button))
    app.run_polling()


if __name__ == "__main__":
    main()
