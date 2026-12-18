"""Richtet das Master-Sheet ein: Tab "Artikel" (Master) + abgeleitete Tabs per Formel.

NUR für ein neues, leeres Sheet. Vorher: leere Google-Tabelle anlegen, mit dem Service-Account teilen
(Bearbeiter), ID in .env bei GOOGLE_SHEET_ID eintragen. Dann einmalig: python setup_sheet.py
Für ein Sheet mit Daten (nach einer Programmänderung) gibt es update_sheet.py – das ändert keine Daten.
"""
import os
import sys

import gspread
from dotenv import load_dotenv

import layout
from schema import MASTER_COLS, col_letter, formula_separator

load_dotenv()
gc = layout.patient(gspread.service_account(filename=os.getenv("GOOGLE_CREDENTIALS_FILE", "service_account.json")))
sh = gc.open_by_key(os.environ["GOOGLE_SHEET_ID"])
LOCALE = sh.fetch_sheet_metadata().get("properties", {}).get("locale", "en_US")
print(f"Sheet-Sprache: {LOCALE} -> Formel-Trenner \"{formula_separator(LOCALE)}\"")

TITLE = os.getenv("WORKSHEET_NAME", "Artikel")
existing = sh.worksheets()
if not any(w.title == TITLE for w in existing):
    existing[0].update_title(TITLE)
art = layout.loc_batch(sh.worksheet(TITLE), LOCALE)
if art.acell("A2").value:
    sys.exit(f'Der Tab "{TITLE}" enthält schon Daten – Abbruch, damit nichts überschrieben wird.\n'
             "Für ein Sheet mit Daten: python3 update_sheet.py")

art.resize(rows=2000, cols=len(MASTER_COLS))
# Reste eines früheren Aufbaus (Formate, Auswahllisten an verschobenen Spalten) entfernen
sh.batch_update({"requests": [{"updateCells": {"range": {"sheetId": art.id},
                                               "fields": "userEnteredFormat,dataValidation"}}]})
art.batch_update([{"range": f"A1:{col_letter(len(MASTER_COLS))}1", "values": [MASTER_COLS]}],
                 value_input_option="RAW")
layout.format_master(sh, art, MASTER_COLS)
layout.ensure_data_tabs(sh, LOCALE)
layout.build_derived(sh, TITLE, MASTER_COLS, LOCALE)
print("Fertig. Tabs:", ", ".join(x.title for x in sh.worksheets()))
