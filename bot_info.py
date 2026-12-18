"""Bot 3 – Info-Bot (nur lesen). Beantwortet dem Team Fragen zur Tabelle, ohne dass jemand Zugriff aufs Sheet braucht.

Befehle: /suche /artikel /bestand /neuzugang /shop /heute /gestern /woche /monat /jahr /verkauft /ladenhueter
         /gutscheine /gutschein /tausch /todo /tagesabschluss. Freier Text: Frage wird mit Claude aus der Tabelle beantwortet.
Der Bot ändert nie etwas im Sheet.
"""
import asyncio
import logging
import os
import re
import time
from datetime import datetime

import anthropic
from dotenv import load_dotenv
from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters

load_dotenv()
logging.basicConfig(level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("bot-info")

import info_logic as il  # noqa: E402
import sheets  # noqa: E402
from schema import TAB_EINLOESUNGEN, TAB_GUTSCHEINE, TAB_STORNOS, TAB_TAUSCH  # noqa: E402

TOKEN = os.environ["TELEGRAM_TOKEN_INFO"]
ALLOWED = {int(x) for x in (os.getenv("ALLOWED_USER_IDS_INFO") or os.environ["ALLOWED_USER_IDS"]).split(",") if x.strip()}
MODEL = os.getenv("CLAUDE_MODEL", "claude-sonnet-5-5")
claude = anthropic.AsyncAnthropic() if os.getenv("ANTHROPIC_API_KEY") else None
_cache = {"t": 0.0, "recs": []}

START_TEXT = """👋 Info-Bot – ich lese nur, ich ändere nichts. Das kann ich:

🔎 Suchen
/suche Levi's 501 – nach Marke, Beschreibung, Kategorie, Größe
/artikel VS-0042 – alle Details (auch alte Nummer: /artikel A1260)

📦 Bestand
/bestand – Stückzahl, Warenwert, Kategorien, Marken
/neuzugang – zuletzt erfasste Stücke
/shop – was ist in Shopify, was fehlt noch
/ladenhueter – lange auf Lager (Standard 90 Tage, z. B. /ladenhueter 60)

💶 Verkäufe
/heute · /gestern · /woche · /monat · /jahr – Umsatz, Gebühren, Gewinn je Zeitraum
/verkauft VS-0042 – wann, wofür, über welchen Kanal

🎟 Gutscheine und Tausch
/gutscheine – offene Gutscheine mit Restwert
/gutschein GS-0003 – Restwert und Einlösungen
/tausch TS-0003 – welche Tauschstücke noch fehlen

✅ Aufgaben
/todo – was noch zu tun ist (Fotos, Größen, Preise, Shopify, Tauschstücke …)
/tagesabschluss – Kassen-Abgleich: Cash, SumUp, Gutscheine, Retouren

💬 Oder einfach fragen, z. B.:
„Haben wir Lederjacken in M?“
„Was haben wir im November verkauft?“
„Welche Prada-Teile liegen noch bei uns?“"""


def today():
    return datetime.now(sheets.TZ).date()


def load():
    if time.time() - _cache["t"] > 20:
        _cache["recs"] = il.records(sheets.all_values())
        _cache["t"] = time.time()
    return _cache["recs"]


async def recs():
    return await asyncio.to_thread(load)


async def send(msg, text):
    """Telegram erlaubt ca. 4000 Zeichen je Nachricht: längere Antworten in Stücken senden."""
    chunk = ""
    for line in text.split("\n"):
        if len(chunk) + len(line) + 1 > 3800:
            await msg.reply_text(chunk)
            chunk = ""
        chunk += line + "\n"
    if chunk.strip():
        await msg.reply_text(chunk.rstrip())


def guard(fn):
    async def wrapper(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
        if update.message.from_user.id not in ALLOWED:
            return
        try:
            await fn(update.message, ctx.args or [])
        except Exception:
            log.exception("Fehler bei %s", fn.__name__)
            await update.message.reply_text("Das hat leider nicht geklappt (Details im Log). Bitte nochmal versuchen.")
    return wrapper


@guard
async def cmd_start(msg, args):
    await msg.reply_text(START_TEXT)


@guard
async def cmd_suche(msg, args):
    if not args:
        await msg.reply_text("Nutzung: /suche Levi's 501   (Marke, Kategorie, Größe, Stichwort)")
        return
    await send(msg, il.search_text(await recs(), " ".join(args)))


@guard
async def cmd_artikel(msg, args):
    if not args:
        await msg.reply_text("Nutzung: /artikel VS-0042   (oder alte Nummer: /artikel A1260)")
        return
    await send(msg, il.search_text(await recs(), " ".join(args)))


@guard
async def cmd_bestand(msg, args):
    await send(msg, il.bestand_text(await recs()))


@guard
async def cmd_neuzugang(msg, args):
    await send(msg, il.neu_text(await recs()))


@guard
async def cmd_shop(msg, args):
    await send(msg, il.shop_text(await recs()))


def sales_cmd(label):
    @guard
    async def cmd(msg, args):
        await send(msg, il.sales_text(await recs(), label, today()))
    return cmd


@guard
async def cmd_verkauft(msg, args):
    if not args:
        await msg.reply_text("Nutzung: /verkauft VS-0042")
        return
    await send(msg, il.verkauft_text(await recs(), " ".join(args)))


@guard
async def cmd_ladenhueter(msg, args):
    days = int(args[0]) if args and args[0].isdigit() else 90
    await send(msg, il.ladenhueter_text(await recs(), today(), days))


@guard
async def cmd_gutscheine(msg, args):
    rows = await asyncio.to_thread(sheets.open_gutscheine)
    if not rows:
        await msg.reply_text("Es gibt keine offenen Gutscheine.")
        return
    await send(msg, "🎟 Offene Gutscheine:\n" + "\n".join(f"• {c}: {il.eur(r)}" + (f" ({nt})" if nt else "") for c, r, nt in rows)
               + f"\n\nZusammen: {il.eur(sum(r for _, r, _ in rows))}")


@guard
async def cmd_gutschein(msg, args):
    if not args:
        await msg.reply_text("Nutzung: /gutschein GS-0003")
        return
    code = args[0].upper()
    info = await asyncio.to_thread(sheets.gutschein_info, code)
    if not info:
        await msg.reply_text(f"Einen Gutschein {code} gibt es nicht.")
        return
    einl = [e for e in await asyncio.to_thread(sheets.tab_records, TAB_EINLOESUNGEN)
            if str(e.get("Gutscheincode", "")).strip().upper() == code]
    gs = next((g for g in await asyncio.to_thread(sheets.tab_records, TAB_GUTSCHEINE)
               if str(g.get("Gutscheincode", "")).strip().upper() == code), {})
    L = [f"🎟 {code}: {il.eur(info['betrag'])} · eingelöst {il.eur(info['eingeloest'])} · Restwert {il.eur(info['rest'])}",
         f"Ausgestellt {gs.get('Ausgestellt am') or '?'} ({gs.get('Zahlungsart') or '?'})" + (f" · {gs['Notiz']}" if gs.get("Notiz") else "")]
    L += [f"• {e.get('Datum')}: {e.get('Betrag')} bei {e.get('Artikel') or '?'}" for e in einl]
    await send(msg, "\n".join(L))


async def tausch_open():
    out = []
    for r in await asyncio.to_thread(sheets.tab_records, TAB_TAUSCH):
        offen = sheets._parse_offen(r.get("Offene Tauschwerte"))
        if offen:
            out.append((str(r.get("Tausch-Nr")), offen))
    return out


@guard
async def cmd_tausch(msg, args):
    if not args:
        rows = await tausch_open()
        await msg.reply_text("🔄 Offene Tauschstücke:\n" + "\n".join(f"{nr}: {len(v)} Stück ({', '.join(il.eur(x) for x in v)})" for nr, v in rows)
                             if rows else "Alle Tauschstücke sind angelegt.")
        return
    nr = args[0].upper()
    row = next((r for r in await asyncio.to_thread(sheets.tab_records, TAB_TAUSCH) if str(r.get("Tausch-Nr", "")).strip().upper() == nr), None)
    if not row:
        await msg.reply_text(f"Einen Tausch {nr} gibt es nicht.")
        return
    offen = sheets._parse_offen(row.get("Offene Tauschwerte"))
    await msg.reply_text(f"🔄 {nr} vom {row.get('Datum') or '?'}\nAbgegeben: {row.get('Abgegeben') or '–'} ({row.get('Wert abgegeben') or '–'})\n"
                         f"Zurück erhalten (Wert): {row.get('Wert Tauschstücke') or '–'}\n"
                         + (f"Zuzahlung Kunde: {row['Zuzahlung Kunde']}\n" if str(row.get("Zuzahlung Kunde") or "0") not in ("0", "0,00 €", "") else "")
                         + (f"Auszahlung an Kunde: {row['Auszahlung an Kunde']}\n" if str(row.get("Auszahlung an Kunde") or "0") not in ("0", "0,00 €", "") else "")
                         + (f"Noch anzulegen: {len(offen)} Stück ({', '.join(il.eur(x) for x in offen)})" if offen else "Alle Tauschstücke sind angelegt."))


@guard
async def cmd_todo(msg, args):
    await send(msg, il.todo_text(await recs(), await tausch_open()))


@guard
async def cmd_tagesabschluss(msg, args):
    d = today()

    def is_today(row, key):
        return il.to_date(row.get(key)) == d

    gs = [g for g in await asyncio.to_thread(sheets.tab_records, TAB_GUTSCHEINE) if is_today(g, "Ausgestellt am")]
    ei = [e for e in await asyncio.to_thread(sheets.tab_records, TAB_EINLOESUNGEN) if is_today(e, "Datum")]
    st = [s for s in await asyncio.to_thread(sheets.tab_records, TAB_STORNOS) if is_today(s, "Rückgabedatum")]
    await send(msg, il.tagesabschluss_text(await recs(), d, gs, ei, st))


SYSTEM_ASK = """Du bist der interne Info-Assistent eines Vintage-Designer-Stores (Inhaber-Team). Du beantwortest Fragen \
ausschließlich anhand der Tabellendaten unten. Antworte auf Deutsch, kurz und konkret, ohne Markdown-Sonderzeichen. \
Nenne bei Artikeln die Artikelnummer. Erfinde nichts; fehlt etwas oder ist die Liste gekürzt, sag es. Rechne Summen \
genau nach. Hinweise: Einkaufspreis = EK gesamt; bei Commission30/50 gibt es keinen Einkaufspreis und die Marge ist die \
Provision; Verkaufskanäle sind Cash, SumUp, Shopify, Gutschein, Tausch. Du kannst nichts ändern – für Buchungen verweise \
auf die anderen Bots (Verkauf, Erfassen). Wenn die Frage nichts mit der Tabelle zu tun hat, sag das kurz."""


async def ask_claude(question, records):
    if claude is None:
        return "Für freie Fragen fehlt ANTHROPIC_API_KEY in der .env. Die Befehle (/start) funktionieren trotzdem."
    context = il.claude_context(records, today())
    resp = await claude.messages.create(model=MODEL, max_tokens=900, system=SYSTEM_ASK,
                                        messages=[{"role": "user", "content": f"TABELLENDATEN\n{context}\n\nFRAGE: {question}"}])
    return "".join(b.text for b in resp.content if b.type == "text").strip() or "Dazu habe ich keine Antwort."


async def on_message(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    if msg.from_user.id not in ALLOWED:
        return
    text = (msg.text or "").strip()
    try:
        data = await recs()
        if re.fullmatch(rf"(?i){re.escape(sheets.ARTICLE_PREFIX)}\d+|A\d{{3,5}}", text):  # nur eine Artikelnummer
            await send(msg, il.search_text(data, text))
            return
        await msg.chat.send_action("typing")
        await send(msg, await ask_claude(text, data))
    except Exception:
        log.exception("Frage fehlgeschlagen")
        await msg.reply_text("Das hat leider nicht geklappt (Details im Log). Bitte nochmal versuchen.")


def main():
    missing = sheets.missing_columns()
    if missing:
        raise SystemExit(f"Im Sheet fehlen Spalten: {', '.join(missing)}. Bitte python3 update_sheet.py ausführen.")
    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler(["start", "hilfe", "help"], cmd_start))
    for name, fn in (("suche", cmd_suche), ("artikel", cmd_artikel), ("bestand", cmd_bestand), ("neuzugang", cmd_neuzugang),
                     ("shop", cmd_shop), ("verkauft", cmd_verkauft), ("ladenhueter", cmd_ladenhueter),
                     ("gutscheine", cmd_gutscheine), ("gutschein", cmd_gutschein), ("tausch", cmd_tausch),
                     ("todo", cmd_todo), ("tagesabschluss", cmd_tagesabschluss)):
        app.add_handler(CommandHandler(name, fn))
    for label in il.LABELS:
        app.add_handler(CommandHandler(label, sales_cmd(label)))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_message))
    app.run_polling()


if __name__ == "__main__":
    main()
