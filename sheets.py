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

from schema import (DATA_TABS, EINL_COLS, GS_COLS, KEYMAP, MASTER_COLS, STORNO_COLS, TAB_EINLOESUNGEN,  # noqa: F401
                    TAB_GUTSCHEINE, TAB_STORNOS, TAB_TAUSCH, TAUSCH_COLS, TEXT_COLS, col_letter, localize_formula,
                    num, row_formulas)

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


def fee_settings():
    """[Shopify %, Shopify Fix €, SumUp %, SumUp Fix €] aus dem Tab Einstellungen (B4:B7)."""
    with lock:
        w = _sh.worksheet("Einstellungen")
        vals = w.get("B4:B7", value_render_option="UNFORMATTED_VALUE")
    flat = [r[0] if r else 0 for r in vals] + [0] * 4
    return [num(v) or 0 for v in flat[:4]]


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


# ------------------------------------------------------------------ Zusatz-Tabs (Gutscheine, Tausch, Stornos)
def missing_data_tabs() -> list:
    """Namen der Zusatz-Tabs, die im Sheet fehlen oder falsche Spalten haben (update_sheet.py legt sie an)."""
    bad = []
    names = {w.title: w for w in _sh.worksheets()}
    for name, cols in DATA_TABS.items():
        w = names.get(name)
        if w is None or [h.strip() for h in w.row_values(1)][:len(cols)] != cols:
            bad.append(name)
    return bad


def _records(name: str) -> list:
    """[(zeilennummer, {spalte: wert})] ohne Kopfzeile; Zahlen als Zahlen (nicht formatiert)."""
    with lock:
        vals = _sh.worksheet(name).get_all_values(value_render_option="UNFORMATTED_VALUE")
    if not vals:
        return []
    head = [str(h).strip() for h in vals[0]]
    return [(i, {h: (r[j] if j < len(r) else "") for j, h in enumerate(head) if h})
            for i, r in enumerate(vals[1:], start=2) if any(str(c).strip() for c in r)]


def _append(name: str, values: dict, formulas=None) -> int:
    """Hängt eine Zeile an (Spalte A ist immer gefüllt). formulas: {spalte: f(zeile) -> '=...'}."""
    with lock:
        w = _sh.worksheet(name)
        head = [h.strip() for h in w.row_values(1)]
        row = len(w.col_values(1)) + 1
        if row > w.row_count:
            w.add_rows(100)
        vals = dict(values)
        for col_name, fn in (formulas or {}).items():
            vals[col_name] = fn(row, {h: col_letter(i + 1) for i, h in enumerate(head)})
        batch = []
        for i, h in enumerate(head):
            if h in vals and vals[h] is not None:
                v = localize_formula(vals[h], LOCALE)
                batch.append({"range": rowcol_to_a1(row, i + 1), "values": [[v]]})
        w.batch_update(batch, value_input_option="USER_ENTERED")
        return row


def _next_code(name: str, column: str, prefix: str) -> str:
    pat = re.compile(rf"^{re.escape(prefix)}(\d+)$", re.I)
    nums = [int(m.group(1)) for _, r in _records(name) if (m := pat.match(str(r.get(column, "")).strip()))]
    return f"{prefix}{(max(nums, default=0) + 1):04d}"


# ---- Gutscheine
def gutschein_info(code: str):
    """{'row', 'betrag', 'eingeloest', 'rest'} oder None. Rest = Betrag minus alle Einlösungen."""
    code = code.strip().upper()
    rec = next(((i, r) for i, r in _records(TAB_GUTSCHEINE) if str(r.get("Gutscheincode", "")).strip().upper() == code), None)
    if not rec:
        return None
    used = sum(num(r.get("Betrag")) or 0 for _, r in _records(TAB_EINLOESUNGEN)
               if str(r.get("Gutscheincode", "")).strip().upper() == code)
    betrag = num(rec[1].get("Betrag")) or 0
    return {"row": rec[0], "betrag": betrag, "eingeloest": round(used, 2), "rest": round(betrag - used, 2)}


def open_gutscheine() -> list:
    out = []
    for _, r in _records(TAB_GUTSCHEINE):
        info = gutschein_info(str(r.get("Gutscheincode", "")))
        if info and info["rest"] > 0.004:
            out.append((str(r["Gutscheincode"]), info["rest"], str(r.get("Notiz", ""))))
    return out


def new_gutschein(betrag: float, zahlungsart: str, notiz: str = "") -> str:
    code = _next_code(TAB_GUTSCHEINE, "Gutscheincode", "GS-")
    _append(TAB_GUTSCHEINE,
            {"Gutscheincode": code, "Ausgestellt am": today_iso(), "Betrag": betrag,
             "Zahlungsart": zahlungsart, "Notiz": notiz},
            {"Eingelöst": lambda r, L: f"=SUMIFS('{TAB_EINLOESUNGEN}'!C:C,'{TAB_EINLOESUNGEN}'!B:B,{L['Gutscheincode']}{r})",
             "Restwert": lambda r, L: f"={L['Betrag']}{r}-{L['Eingelöst']}{r}",
             "Status": lambda r, L: (f'=IF({L["Restwert"]}{r}<=0,"eingelöst",IF({L["Eingelöst"]}{r}>0,"teilweise","offen"))')})
    return code


def log_einloesung(code: str, betrag: float, artikel: str, tx: str) -> None:
    _append(TAB_EINLOESUNGEN, {"Datum": today_iso(), "Gutscheincode": code.upper(), "Betrag": betrag,
                               "Artikel": artikel, "Transaktion": ("'" + tx) if tx and tx[0] in "0123456789+-=" else tx})


# ---- Tausch
def _fmt_offen(values: list) -> str:
    return "|".join(f"{v:g}" for v in values) + "|" if values else ""   # Endstrich: bleibt immer Text


def _parse_offen(raw) -> list:
    return [num(x) for x in str(raw or "").split("|") if x.strip() and num(x) is not None]


def new_tausch(abgegeben: list, wert_ab: float, werte_neu: list, zuzahlung: float, auszahlung: float, notiz: str = "") -> str:
    nr = _next_code(TAB_TAUSCH, "Tausch-Nr", "TS-")
    _append(TAB_TAUSCH, {"Tausch-Nr": nr, "Datum": today_iso(), "Notiz": notiz, "Abgegeben": ", ".join(abgegeben),
                         "Wert abgegeben": wert_ab, "Wert Tauschstücke": round(sum(werte_neu), 2),
                         "Zuzahlung Kunde": zuzahlung, "Auszahlung an Kunde": auszahlung,
                         "Offene Tauschwerte": _fmt_offen(werte_neu),
                         "Status": "offen" if werte_neu else "komplett"})
    return nr


def tausch_info(nr: str):
    """{'row', 'offen': [werte]} oder None."""
    nr = nr.strip().upper()
    for i, r in _records(TAB_TAUSCH):
        if str(r.get("Tausch-Nr", "")).strip().upper() == nr:
            return {"row": i, "offen": _parse_offen(r.get("Offene Tauschwerte"))}
    return None


def claim_tauschwert(nr: str, wert) -> int:
    """Ein Tauschstück wurde angelegt: Wert aus der Liste der offenen entfernen. Gibt die Restzahl zurück."""
    info = tausch_info(nr)
    if not info:
        return 0
    offen = list(info["offen"])
    if wert is not None:
        hit = next((v for v in offen if abs(v - wert) < 0.005), None)
        if hit is not None:
            offen.remove(hit)
        elif offen:
            offen.pop(0)
    elif offen:
        offen.pop(0)
    with lock:
        w = _sh.worksheet(TAB_TAUSCH)
        head = [h.strip() for h in w.row_values(1)]
        w.batch_update([
            {"range": rowcol_to_a1(info["row"], head.index("Offene Tauschwerte") + 1), "values": [[_fmt_offen(offen)]]},
            {"range": rowcol_to_a1(info["row"], head.index("Status") + 1), "values": [["offen" if offen else "komplett"]]},
        ], value_input_option="USER_ENTERED")
    return len(offen)


# ---- Stornos (Retoure)
def append_storno(values: dict) -> int:
    v = dict(values)
    if v.get("Transaktion") and str(v["Transaktion"])[0] in "0123456789+-=":
        v["Transaktion"] = "'" + str(v["Transaktion"])
    return _append(TAB_STORNOS, {"Rückgabedatum": today_iso(), **v})
