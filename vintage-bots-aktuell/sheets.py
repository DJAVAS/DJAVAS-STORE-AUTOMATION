"""Zugriff auf das Master-Sheet (Tab "Artikel"). Wird von allen Bots und vom Sync genutzt."""
import logging
import os
import re
import threading
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import gspread
from dotenv import load_dotenv
from gspread.utils import rowcol_to_a1

from schema import KEYMAP, MASTER_COLS, TEXT_COLS, localize_formula, num, row_formulas  # noqa: F401

load_dotenv()
log = logging.getLogger("sheets")

SHEET_ID = os.environ["GOOGLE_SHEET_ID"]
WORKSHEET = os.getenv("WORKSHEET_NAME", "Artikel")
CREDS_FILE = os.getenv("GOOGLE_CREDENTIALS_FILE", "service_account.json")
ARTICLE_PREFIX = os.getenv("ARTICLE_PREFIX", "VS-")
DEFAULT_STATUS = os.getenv("DEFAULT_STATUS", "Auf Lager")
RECEIPT_DIR = Path(os.getenv("RECEIPT_DIR", "belege"))
RECEIPT_DIR.mkdir(exist_ok=True)
TZ = ZoneInfo(os.getenv("TIMEZONE", "Europe/Berlin"))

_sh = gspread.service_account(filename=CREDS_FILE).open_by_key(SHEET_ID)
ws = _sh.worksheet(WORKSHEET)
LOCALE = _sh.fetch_sheet_metadata().get("properties", {}).get("locale", "en_US")
EXPENSE_WORKSHEET = os.getenv("EXPENSE_WORKSHEET", "Sonstige Ausgaben")
EXPENSE_PREFIX = os.getenv("EXPENSE_PREFIX", "AG-")
EXPENSE_COLS = ["Datum", "Beschreibung", "Kategorie", "Betrag", "Belegnummer"]
lock = threading.RLock()
_cache = {"t": 0.0, "map": {}}


def today_iso() -> str:
    return datetime.now(TZ).date().isoformat()


def colmap(force: bool = False) -> dict:
    """Spaltenname -> Spaltennummer (1-basiert), 30 Sekunden gecacht."""
    with lock:
        if force or time.time() - _cache["t"] > 30 or not _cache["map"]:
            headers = ws.row_values(1)
            _cache["map"] = {h.strip(): i + 1 for i, h in enumerate(headers) if h.strip()}
            _cache["t"] = time.time()
        return _cache["map"]


def missing_columns() -> list:
    col = colmap(True)
    return [c for c in MASTER_COLS if c not in col]


def all_values() -> list:
    with lock:
        return ws.get_all_values()


def find_row(article: str):
    with lock:
        c = colmap()["Artikelnummer"]
        for i, v in enumerate(ws.col_values(c), start=1):
            if v.strip().upper() == article.strip().upper():
                return i
    return None


def find_rows(column: str, value: str) -> list:
    """Alle Zeilen, in denen die Spalte genau diesen Wert hat."""
    with lock:
        c = colmap()[column]
        return [i for i, v in enumerate(ws.col_values(c), start=1)
                if i > 1 and v.strip().lower() == value.strip().lower()]


def row_dict(row: int) -> dict:
    with lock:
        headers = ws.row_values(1)
        vals = ws.row_values(row)
    return {h.strip(): (vals[i] if i < len(vals) else "") for i, h in enumerate(headers) if h.strip()}


def update_many(updates: dict) -> None:
    """updates = {zeile: {spaltenname: wert}} – schreibt nur diese Zellen (keine ganze Zeile)."""
    with lock:
        col = colmap()
        batch = []
        for row, vals in updates.items():
            for name, v in vals.items():
                if name not in col:
                    continue
                if v is None:
                    v = ""
                v = localize_formula(v, LOCALE)  # Formeln: Trenner passend zur Sheet-Sprache
                if name in TEXT_COLS and isinstance(v, str) and v and v[0] in "0123456789+-=":
                    v = "'" + v
                batch.append({"range": rowcol_to_a1(row, col[name]), "values": [[v]]})
        if batch:
            ws.batch_update(batch, value_input_option="USER_ENTERED")


def update_cells(row: int, values: dict) -> None:
    update_many({row: values})


def append_item(data: dict, image, user: str):
    """Neue Zeile am Ende. Gibt (Artikelnummer, Zeile) zurück. Formeln für Kosten/Gewinn werden gesetzt."""
    with lock:
        col = colmap(True)
        row = max(len(ws.col_values(col["Artikelnummer"])),
                  len(ws.col_values(col["Beschreibung"]))) + 1
        pattern = re.compile(rf"^{re.escape(ARTICLE_PREFIX)}(\d+)$", re.I)
        existing = [int(m.group(1)) for v in ws.col_values(col["Artikelnummer"])
                    if (m := pattern.match(v.strip()))]
        article = f"{ARTICLE_PREFIX}{(max(existing, default=0) + 1):04d}"
        if row > ws.row_count:
            ws.add_rows(200)

        def a1(name):
            return rowcol_to_a1(row, col[name])

        # Altbestand (aus der alten Tabelle): Kaufdatum bleibt leer, sonst würde er im neuen Wareneinkauf
        # der EÜR noch einmal als Einkauf von heute zählen.
        kaufdatum = data.get("kaufdatum") or ("" if data.get("legacy") else today_iso())
        values = {
            "Artikelnummer": article,
            "Status": data.get("status") or DEFAULT_STATUS,
            "Kaufdatum": kaufdatum,
            "Online": "Ja" if data.get("online") else "Nein",
            "Erfasst von": user,
            "Erfasst am": datetime.now(TZ).strftime("%Y-%m-%d %H:%M"),
        }
        values.update(row_formulas(a1))  # Soll-Gewinn, Marge, USt, Ist-Gewinn (Commission-fähig)
        for key, header in KEYMAP.items():
            if key in ("kaufdatum", "online"):
                continue
            if data.get(key) not in (None, ""):
                values[header] = data[key]
        update_many({row: values})
        if image:
            (RECEIPT_DIR / f"{article}.jpg").write_bytes(image)
        log.info("Zeile %s angelegt (%s) von %s", row, article, user)
        return article, row


def expense_ws():
    return _sh.worksheet(EXPENSE_WORKSHEET)


def missing_expense_columns() -> list:
    try:
        head = [h.strip() for h in expense_ws().row_values(1)]
    except Exception:
        return EXPENSE_COLS
    return [c for c in EXPENSE_COLS if c not in head]


def append_expense(data: dict, image, user: str):
    """Neue Zeile im Tab "Sonstige Ausgaben" (Datum, Beschreibung, Kategorie, Betrag, Belegnummer).
    Gibt (Belegnummer, Zeile) zurück."""
    with lock:
        w = expense_ws()
        head = [h.strip() for h in w.row_values(1)]
        idx = {h: i for i, h in enumerate(head)}
        cols = {name: w.col_values(idx[name] + 1) for name in ("Datum", "Beschreibung", "Betrag", "Belegnummer")}
        row = max(len(v) for v in cols.values()) + 1
        pattern = re.compile(rf"^{re.escape(EXPENSE_PREFIX)}(\d+)$", re.I)
        existing = [int(m.group(1)) for v in cols["Belegnummer"] if (m := pattern.match(v.strip()))]
        number = f"{EXPENSE_PREFIX}{(max(existing, default=0) + 1):04d}"
        if row > w.row_count:
            w.add_rows(100)
        values = {"Datum": data.get("datum") or today_iso(), "Beschreibung": data.get("beschreibung"),
                  "Kategorie": data.get("kategorie") or "", "Betrag": data.get("betrag"),
                  "Belegnummer": "'" + number if number[0] in "0123456789+-=" else number}
        batch = [{"range": rowcol_to_a1(row, idx[n] + 1), "values": [[v]]}
                 for n, v in values.items() if n in idx]
        w.batch_update(batch, value_input_option="USER_ENTERED")
        if image:
            (RECEIPT_DIR / f"{number}.jpg").write_bytes(image)
        log.info("Ausgabe %s in Zeile %s von %s", number, row, user)
        return number, row
