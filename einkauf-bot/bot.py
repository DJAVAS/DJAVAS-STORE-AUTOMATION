"""Einkaufs-Bot – schickt neu hochgeladene Artikel von Vinted und Kleinanzeigen per Telegram.

Die Suchen stehen in suchliste.txt (Suchbegriff | Preis). Alle paar Minuten wird geprüft;
gemeldet wird nur, was nach dem Eintragen einer Suche neu hochgeladen wurde, jedes Inserat nur einmal.
Telegram: /start (Meldungen aktivieren), /liste (aktuelle Suchliste), /stopp (Meldungen aus).
"""
import asyncio
import html
import json
import logging
import os
import random
import time

from dotenv import load_dotenv
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.error import TelegramError
from telegram.ext import Application, CommandHandler, ContextTypes

import scrapers

load_dotenv()
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
# Mehrere Bots mit demselben Code: "python bot.py 2" nutzt TELEGRAM_TOKEN_EINKAUF_2, suchliste_2.txt
# und state_2.json. Ohne Nummer (oder mit 1) wie bisher: TELEGRAM_TOKEN_EINKAUF, suchliste.txt, state.json.
import sys  # noqa: E402
NR = sys.argv[1] if len(sys.argv) > 1 and sys.argv[1] != "1" else ""
SUFFIX = f"_{NR}" if NR else ""
log = logging.getLogger(f"einkauf{NR or 1}")

HERE = os.path.dirname(os.path.abspath(__file__))
LIST_FILE = os.path.join(HERE, f"suchliste{SUFFIX}.txt")
STATE_FILE = os.path.join(HERE, f"state{SUFFIX}.json")
TOKEN = os.environ[f"TELEGRAM_TOKEN_EINKAUF{SUFFIX}"]
ALLOWED = {int(x) for x in os.getenv("ALLOWED_USER_IDS", "").split(",") if x.strip()}
INTERVAL = int(os.getenv("CHECK_INTERVAL_SECONDS", "240"))
GAP = 10            # Sekunden Mindestabstand zwischen zwei Abrufen derselben Seite
MAX_ALERTS = 8      # höchstens so viele Meldungen pro Suche und Prüfung
NAMES = {"vinted": "Vinted", "kleinanzeigen": "Kleinanzeigen", "buyee": "Buyee"}
DEFAULT_PLATFORMS = ["vinted", "kleinanzeigen"]  # ohne Angabe in der Liste


# ----------------------------------------------------------------- Liste
def read_list() -> list[dict]:
    """Zeilen 'Suchbegriff | Preis | Plattform' -> Suchen."""
    out = []
    try:
        lines = open(LIST_FILE, encoding="utf-8").read().splitlines()
    except FileNotFoundError:
        return out
    for n, line in enumerate(lines, 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        cols = [c.strip() for c in line.split("|")]
        query = cols[0]
        lo = hi = None
        price = (cols[1] if len(cols) > 1 else "").replace("€", "").replace(" ", "").replace(",", ".")
        try:
            if "-" in price:
                a, b = price.split("-", 1)
                lo, hi = (float(a) if a else None), (float(b) if b else None)
            elif price:
                hi = float(price)
        except ValueError:
            log.warning("suchliste.txt Zeile %d: Preis '%s' nicht lesbar – ignoriere Preis", n, cols[1])
        rest = " ".join(cols[2:]).lower()   # Plattform(en) und Kategorie, Reihenfolge egal
        plats = [p for p in NAMES if p in rest] or DEFAULT_PLATFORMS
        cat = next((c for c in sorted(scrapers.CATEGORIES, key=len, reverse=True)
                    if all(w in rest for w in c.split())), None)
        if query:
            out.append(dict(query=query, lo=lo, hi=hi, platforms=plats, cat=cat))
    return out


def price_label(s: dict) -> str:
    if s["lo"] is None and s["hi"] is None:
        return "Preis egal"
    if s["lo"] is None:
        return f"bis {s['hi']:g} €"
    if s["hi"] is None:
        return f"ab {s['lo']:g} €"
    return f"{s['lo']:g}–{s['hi']:g} €"


# ---------------------------------------------------------------- Zustand
def load_state() -> dict:
    try:
        st = json.load(open(STATE_FILE, encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        st = {}
    st.setdefault("chats", [])
    st.setdefault("baseline", {})
    st.setdefault("seen", {})
    return st


def save_state(st: dict):
    for p, ids in st["seen"].items():
        st["seen"][p] = ids[-20000:]
    tmp = STATE_FILE + ".tmp"
    json.dump(st, open(tmp, "w", encoding="utf-8"))
    os.replace(tmp, STATE_FILE)


state = load_state()


def key(s: dict, platform: str, sub=None) -> str:
    k = f"v2|{platform}|{s['query'].lower()}|{s['lo']}|{s['hi']}"
    if s.get("cat"):
        k += f"|{s['cat']}" + (f"|{sub}" if sub else "")
    return k


def subsearches(s: dict, platform: str) -> list:
    """Kleinanzeigen kann nur eine Kategorie pro Abruf -> je Kategorie ein eigener Abruf."""
    if platform == "kleinanzeigen" and s.get("cat"):
        return scrapers.CATEGORIES[s["cat"]][1]
    return [None]


# ------------------------------------------------------------------ Prüfen
last_fetch: dict[str, float] = {}
paused_until: dict[str, float] = {}
strikes: dict[str, int] = {}


async def fetch(client, platform, s, sub=None):
    wait = last_fetch.get(platform, 0) + GAP + random.uniform(0, 3) - time.time()
    if wait > 0:
        await asyncio.sleep(wait)
    last_fetch[platform] = time.time()
    q, lo, hi = s["query"], s["lo"], s["hi"]
    if platform == "vinted":
        url, parse = scrapers.vinted_url(q, lo, hi, scrapers.CATEGORIES.get(s.get("cat"), ([], []))[0]), \
            scrapers.parse_vinted
    elif platform == "kleinanzeigen":
        url, parse = scrapers.ka_url(q, lo, hi, sub), scrapers.parse_kleinanzeigen
    else:
        url, parse = scrapers.buyee_url(q, lo, hi), scrapers.parse_buyee
    page = await client.get(url)
    return await asyncio.to_thread(parse, page)


async def check(app, client, s, platform, sub=None):
    items = await fetch(client, platform, s, sub)
    if not items:
        log.warning("Prüfung %s / %s: 0 Artikel geladen – Seite evtl. geändert oder blockiert", platform, s["query"])
        return
    k = key(s, platform, sub)
    seen = state["seen"].setdefault(platform, [])
    seen_set = set(seen)
    if k not in state["baseline"]:
        # Neue Suche: alles, was jetzt schon online ist, gilt als alt und wird nie gemeldet
        state["baseline"][k] = int(time.time())
        seen.extend(i.id for i in items if i.id not in seen_set)
        save_state(state)
        log.info("Neue Suche %s: %d vorhandene Artikel als alt markiert", k, len(items))
        return
    # Die Seite ist nach Hochladezeit sortiert (neueste oben). Neu ist, was wir noch nie gesehen haben und
    # OBERHALB der bereits bekannten Artikel steht. Die Artikel-ID taugt dafür nicht: Vinted vergibt sie
    # schon beim Entwurf, ein Artikel kann also eine alte ID haben und trotzdem gerade erst online gehen.
    organic = [i for i in items if not i.promoted]
    known_pos = [n for n, i in enumerate(organic) if i.id in seen_set]
    limit = known_pos[4] if len(known_pos) > 4 else len(organic)  # etwas Spielraum für Umsortierungen
    if platform == "buyee":
        # Buyee sortiert nach Restlaufzeit, nicht nach Einstellzeit: kürzere neue Auktionen landen weiter
        # unten. Auf Seite 1 rutschen aber keine alten Auktionen nach, daher zählt jede unbekannte.
        limit = len(organic)
    new = [i for i in organic[:limit] if i.id not in seen_set]
    hits = [i for i in new if i.price is None
            or ((s["lo"] is None or i.price >= s["lo"]) and (s["hi"] is None or i.price <= s["hi"]))]
    seen.extend(i.id for i in items if i.id not in seen_set)  # alles Sichtbare merken, nichts doppelt
    save_state(state)
    log.info("Prüfung %s: %d Artikel geladen – %d neu, %d im Preisrahmen", k, len(items), len(new), len(hits))
    for it in reversed(hits[:MAX_ALERTS]):  # älteste zuerst senden
        await notify(app, it, s)


async def notify(app, it: scrapers.Item, s: dict):
    text = (f"<b>{html.escape(it.title)}</b>\n💶 <b>{html.escape(it.price_text or '–')}</b>"
            + (f"\n{html.escape(it.info)}" if it.info else "")
            + f"\n\n{NAMES[it.platform]} · „{html.escape(s['query'])}“ ({price_label(s)}"
            + (f", {s['cat'].title()}" if s.get("cat") else "") + ")")
    kb = InlineKeyboardMarkup([[InlineKeyboardButton(f"Auf {NAMES[it.platform]} ansehen", url=it.url)]])
    for chat in state["chats"]:
        try:
            if it.image:
                try:
                    await app.bot.send_photo(chat, it.image, caption=text, parse_mode=ParseMode.HTML, reply_markup=kb)
                    continue
                except TelegramError:
                    pass
            await app.bot.send_message(chat, text, parse_mode=ParseMode.HTML, reply_markup=kb)
        except TelegramError as e:
            log.warning("Senden an %s ging nicht: %s", chat, e)
        await asyncio.sleep(0.4)


async def say(app, text):
    for chat in state["chats"]:
        try:
            await app.bot.send_message(chat, text)
        except TelegramError:
            pass


async def loop(app):
    client = scrapers.Client()
    try:
        while True:
            started = time.time()
            searches = read_list()
            for s in searches:
                for p in s["platforms"]:
                    if paused_until.get(p, 0) > time.time():
                        continue
                    try:
                        for sub in subsearches(s, p):
                            await check(app, client, s, p, sub)
                        if strikes.get(p, 0) >= 2:
                            await say(app, f"✅ {NAMES[p]} antwortet wieder, Prüfung läuft normal.")
                        strikes[p] = 0
                    except scrapers.Blocked as e:
                        strikes[p] = strikes.get(p, 0) + 1
                        pause = min(300 * 2 ** (strikes[p] - 1), 3600)
                        paused_until[p] = time.time() + pause
                        log.warning("%s blockt (%s) – Pause %d min", p, e, pause // 60)
                        if strikes[p] == 2:
                            await say(app, f"⚠️ {NAMES[p]} blockt gerade Abfragen. Ich warte automatisch "
                                           "länger und versuche es weiter.")
                    except Exception:
                        log.exception("Fehler bei %s / %s", p, s["query"])
            # nächste Runde nach dem Prüfabstand, mit etwas Streuung (wirkt weniger nach Bot)
            await asyncio.sleep(max(30, INTERVAL + random.uniform(-30, 30) - (time.time() - started)))
    finally:
        await client.close()


# ---------------------------------------------------------------- Telegram
def allowed(update: Update) -> bool:
    return not ALLOWED or update.effective_user.id in ALLOWED


async def cmd_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not allowed(update):
        await update.message.reply_text(f"Kein Zugriff. Deine Telegram-ID: {update.effective_user.id}")
        return
    chat = update.effective_chat.id
    if chat not in state["chats"]:
        state["chats"].append(chat)
        save_state(state)
    await update.message.reply_text(
        f"✅ Meldungen sind an. Ich prüfe etwa alle {round(INTERVAL / 60)} Minuten und schicke nur Artikel, "
        "die neu hochgeladen wurden.\n/liste zeigt die aktuellen Suchen, /stopp schaltet Meldungen aus.")


async def cmd_stop(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat.id
    if chat in state["chats"]:
        state["chats"].remove(chat)
        save_state(state)
    await update.message.reply_text("Meldungen sind aus. Mit /start wieder an.")


async def cmd_list(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not allowed(update):
        return
    rows = read_list()
    if not rows:
        await update.message.reply_text("Die Suchliste ist leer (suchliste.txt).")
        return
    lines = [f"• {html.escape(s['query'])} – {price_label(s)}"
             + f" ({', '.join(NAMES[p] for p in s['platforms'])}"
             + (f", {s['cat'].title()}" if s.get("cat") else "") + ")" for s in rows]
    await update.message.reply_text("<b>Aktuelle Suchen</b>\n" + "\n".join(lines), parse_mode=ParseMode.HTML)


async def post_init(app):
    await app.bot.set_my_commands([("start", "Meldungen einschalten"), ("liste", "Aktuelle Suchen"),
                                   ("stopp", "Meldungen ausschalten")])
    # Referenz behalten, damit die Prüfschleife nicht vom Garbage Collector beendet wird
    app.bot_data["loop_task"] = asyncio.get_running_loop().create_task(loop(app))


def main():
    app = Application.builder().token(TOKEN).post_init(post_init).build()
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler(["stopp", "stop"], cmd_stop))
    app.add_handler(CommandHandler(["liste", "suchen"], cmd_list))
    log.info("Einkaufs-Bot %s läuft (%s) – %d Suchen, Prüfabstand %ss", NR or 1, os.path.basename(LIST_FILE),
             len(read_list()), INTERVAL)
    app.run_polling()


if __name__ == "__main__":
    main()
