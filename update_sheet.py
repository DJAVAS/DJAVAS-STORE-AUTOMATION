"""Bringt ein laufendes Sheet nach einer Programmänderung auf den neuesten Stand – OHNE Daten anzufassen.

Was passiert:
1. Fehlende Spalten werden hinten an die Kopfzeile angehängt (nichts wird verschoben oder gelöscht).
2. Die Formelspalten (Soll-Gewinn, Marge, USt, Ist-Gewinn) werden in allen Artikelzeilen neu geschrieben.
3. Formate und Auswahllisten werden aufgefrischt.
4. Die abgeleiteten Tabs (Einnahmen, Wareneinkauf, EÜR, Bestand, Shopify-Export) werden neu aufgebaut.
   „Sonstige Ausgaben“ und die Werte in „Einstellungen“ bleiben unberührt, ebenso das Jahr in der EÜR.
Aufruf:  python3 update_sheet.py      (vorher am besten Datei → Kopie erstellen)
"""
import os

import gspread
from dotenv import load_dotenv

import layout
from schema import MASTER_COLS, col_letter, formula_separator, row_formulas

load_dotenv()
gc = layout.patient(gspread.service_account(filename=os.getenv("GOOGLE_CREDENTIALS_FILE", "service_account.json")))
sh = gc.open_by_key(os.environ["GOOGLE_SHEET_ID"])
LOCALE = sh.fetch_sheet_metadata().get("properties", {}).get("locale", "en_US")
print(f"Sheet-Sprache: {LOCALE} -> Formel-Trenner \"{formula_separator(LOCALE)}\"")
TITLE = os.getenv("WORKSHEET_NAME", "Artikel")
art = layout.loc_batch(sh.worksheet(TITLE), LOCALE)

# 1) fehlende Spalten hinten anhängen
header = [h.strip() for h in art.row_values(1)]
while header and not header[-1]:
    header.pop()
missing = [c for c in MASTER_COLS if c not in header]
if missing:
    start = len(header) + 1
    if art.col_count < start + len(missing) - 1:
        art.resize(cols=start + len(missing) - 1)
    art.batch_update([{"range": f"{col_letter(start)}1:{col_letter(start + len(missing) - 1)}1",
                       "values": [missing]}], value_input_option="RAW")
    header += missing
    print("Neue Spalten hinten angehängt:", ", ".join(missing))
else:
    print("Alle Spalten sind vorhanden.")

# 2) Formelspalten aller Artikelzeilen neu schreiben
col_no = {h: i + 1 for i, h in enumerate(header)}
skus = art.col_values(col_no["Artikelnummer"])
rows = [r for r, v in enumerate(skus, start=1) if r > 1 and v.strip()]
formula_cols = ["Gebühren Shopify", "Gebühren SumUp", "Soll-Gewinn", "Marge", "USt Differenzbesteuerung", "Ist-Gewinn"]
# Von Hand eingetragene Gebühren (feste Zahlen) bleiben stehen, nur leere/Formelzellen werden gesetzt
manual = {}
for name in ("Gebühren Shopify", "Gebühren SumUp"):
    cells = art.col_values(col_no[name], value_render_option="FORMULA")
    manual[name] = {r for r, v in enumerate(cells, start=1) if r > 1 and str(v).strip() and not str(v).startswith("=")}
kept = sorted(set().union(*manual.values()))
data = []
for r in rows:
    f = row_formulas(lambda name, r=r: f"{col_letter(col_no[name])}{r}")
    for name in formula_cols:
        if r in manual.get(name, ()):
            continue
        data.append({"range": f"{col_letter(col_no[name])}{r}", "values": [[f[name]]]})
for i in range(0, len(data), 400):
    art.batch_update(data[i:i + 400], value_input_option="USER_ENTERED")
print(f"Formeln in {len(rows)} Artikelzeile(n) aktualisiert.")
if kept:
    print("Hinweis: von Hand eingetragene Gebühren in Zeile(n) " + ", ".join(map(str, kept))
          + " habe ich nicht überschrieben. Zelle leeren und update_sheet.py erneut starten, um die Formel zu übernehmen.")

# 3) + 4) Formate, Auswahllisten, abgeleitete Tabs
layout.format_master(sh, art, header)
layout.ensure_data_tabs(sh, LOCALE)
layout.build_derived(sh, TITLE, header, LOCALE)
print("Fertig. Deine Daten wurden nicht verändert.")
