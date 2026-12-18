"""Aussehen und abgeleitete Tabs des Master-Sheets. Wird von setup_sheet.py (neues Sheet) und
update_sheet.py (laufendes Sheet) genutzt. Spaltenbuchstaben kommen immer aus der echten Kopfzeile."""
from datetime import date

from schema import (COMMISSION_SHARES, DATE_COLS, EINKAUFSTYPEN, MONEY_COLS, col_letter, localize_rows)

USER = "USER_ENTERED"
EUR = {"type": "NUMBER", "pattern": '#,##0.00" €"'}
DATE_FMT = {"type": "DATE", "pattern": "dd.mm.yyyy"}


def loc_batch(ws, locale):
    """Schreibt Formeln mit dem Trenner der Sheet-Sprache (sonst: #ERROR! bei deutschem Sheet)."""
    if getattr(ws, "_loc_wrapped", False):
        return ws
    orig = ws.batch_update

    def batch_update(data, **kw):
        for d in data:
            d["values"] = localize_rows(d["values"], locale)
        return orig(data, **kw)

    ws.batch_update = batch_update
    ws._loc_wrapped = True
    return ws


def letter_of(header):
    return lambda name: col_letter(header.index(name) + 1)


def format_master(sh, art, header):
    """Kopfzeile, Zahlen-/Datumsformate und Auswahllisten für den Tab Artikel (ändert keine Daten)."""
    L = letter_of(header)
    last = col_letter(len(header))
    art.format(f"A1:{last}1", {"textFormat": {"bold": True}, "backgroundColor": {"red": .9, "green": .9, "blue": .9}})
    art.freeze(rows=1, cols=1)
    for name in MONEY_COLS:
        if name in header:
            art.format(f"{L(name)}2:{L(name)}", {"numberFormat": EUR})
    for name in DATE_COLS:
        if name in header:
            art.format(f"{L(name)}2:{L(name)}", {"numberFormat": DATE_FMT})

    def dropdown(name, values):
        i = header.index(name)
        return {"setDataValidation": {
            "range": {"sheetId": art.id, "startRowIndex": 1, "startColumnIndex": i, "endColumnIndex": i + 1},
            "rule": {"condition": {"type": "ONE_OF_LIST", "values": [{"userEnteredValue": v} for v in values]},
                     "showCustomUi": True, "strict": False}}}

    sh.batch_update({"requests": [dropdown("Status", ["Auf Lager", "Reserviert", "Verkauft"]),
                                  dropdown("Einkaufstyp", EINKAUFSTYPEN),
                                  dropdown("Online", ["Ja", "Nein"]),
                                  dropdown("Shopify Status", ["Entwurf", "Aktiv", "Verkauft"])]})


def build_derived(sh, title, header, locale):
    """Baut die abgeleiteten Tabs (nur Formeln) neu. Manuell gepflegte Daten bleiben unangetastet:
    „Sonstige Ausgaben“ wird nur angelegt, wenn es fehlt; in „Einstellungen“ bleiben USt-Satz und Auswahl
    erhalten; im EÜR-Tab bleibt das eingestellte Jahr."""
    L = letter_of(header)
    last = col_letter(len(header))
    A = title
    titles = {w.title: w for w in sh.worksheets()}

    def tab(name, rows=1000, cols=12):
        if name in titles:
            titles[name].clear()
            return loc_batch(titles[name], locale)
        w = sh.add_worksheet(title=name, rows=rows, cols=cols)
        titles[name] = w
        return loc_batch(w, locale)

    # ---------- Einnahmen ----------
    cols_in = ["Verkaufsdatum", "Artikelnummer", "Beschreibung", "Einkaufstyp", "Einkaufspreis", "Verkaufspreis",
               "Marge", "USt Differenzbesteuerung", "Verkaufskanal", "Verkauf-Transaktionsnr", "Belegnummer"]
    q_in = ("select " + ", ".join(L(n) for n in cols_in)
            + f" where {L('Verkaufsdatum')} is not null order by {L('Verkaufsdatum')}")
    w = tab("Einnahmen")
    w.batch_update([{"range": "A1", "values": [[f'=QUERY({A}!A1:{last}, "{q_in}", 1)']]}], value_input_option=USER)
    w.format("A2:A", {"numberFormat": DATE_FMT})
    w.format("E2:H", {"numberFormat": EUR})

    # ---------- Wareneinkauf ----------
    cols_out = ["Kaufdatum", "Artikelnummer", "Beschreibung", "Einkaufstyp", "Rechnungs-/Bestellnr", "Einkaufspreis"]
    q_out = ("select " + ", ".join(L(n) for n in cols_out)
             + f" where {L('Kaufdatum')} is not null order by {L('Kaufdatum')}")
    w = tab("Wareneinkauf")
    w.batch_update([{"range": "A1", "values": [[f'=QUERY({A}!A1:{last}, "{q_out}", 1)']]}], value_input_option=USER)
    w.format("A2:A", {"numberFormat": DATE_FMT})
    w.format("F2:F", {"numberFormat": EUR})

    # ---------- Sonstige Ausgaben (manuell + Ausgaben-Bot): nie überschreiben ----------
    if "Sonstige Ausgaben" not in titles:
        w = loc_batch(sh.add_worksheet(title="Sonstige Ausgaben", rows=1000, cols=6), locale)
        w.batch_update([{"range": "A1:E1", "values": [["Datum", "Beschreibung", "Kategorie", "Betrag", "Belegnummer"]]}],
                       value_input_option="RAW")
        w.format("A1:E1", {"textFormat": {"bold": True}})
        w.format("A2:A", {"numberFormat": DATE_FMT})
        w.format("D2:D", {"numberFormat": EUR})
        w.freeze(rows=1)
        titles["Sonstige Ausgaben"] = w

    # ---------- Einstellungen: Werte bleiben, Erklärtexte werden aktualisiert ----------
    fresh = "Einstellungen" not in titles
    w = tab("Einstellungen", rows=20, cols=3) if fresh else loc_batch(titles["Einstellungen"], locale)
    if fresh:
        w.batch_update([{"range": "A1", "values": [["USt-Satz", 0.19], ["Marge ist Bruttobetrag (Ja/Nein)", "Ja"]]}],
                       value_input_option=USER)
        w.format("B1", {"numberFormat": {"type": "PERCENT", "pattern": "0%"}})
        w.format("A1:A2", {"textFormat": {"bold": True}})
    shares = " und ".join(f"{n} = {round(v * 100)} %" for n, v in COMMISSION_SHARES.items())
    notes = [
        "Differenzbesteuerung (§25a UStG): Die Steuer wird je Stück auf die Marge berechnet, nie negativ.",
        "Ja: Steuer = Marge × Satz / (1 + Satz) (Marge enthält die Steuer). Nein: Steuer = Marge × Satz.",
        "Der Einkaufspreis ist der gesamte EK (Ware + Versand + Zoll + Gebühren) – dafür gibt es keine eigenen Spalten.",
        f"Commission: nie eingekauft, kein Einkaufspreis. Wir behalten {shares} vom Verkaufspreis (Marge = Provision), "
        "der Rest geht an den Einlieferer (EÜR-Spalte „Auszahlung Kommission“).",
        "Altbestand aus der alten Tabelle hat kein Kaufdatum und zählt daher nicht im Wareneinkauf der EÜR.",
        "Bitte mit dem Steuerberater abstimmen (u. a. die Behandlung von Kommissionsware).",
    ]
    w.batch_update([{"range": "A4", "values": [[n] for n in notes] + [[""]] * 4}], value_input_option="RAW")
    w.columns_auto_resize(0, 1)

    # ---------- EÜR (Monatsübersicht, 10 Jahre untereinander) ----------
    YEARS = 10
    start = date.today().year
    if "EÜR" in titles:
        old = (titles["EÜR"].acell("B1").value or "").strip()
        start = int(old) if old.isdigit() else start
    w = tab("EÜR", rows=3 + YEARS * 16, cols=12)
    rows = [["Startjahr", start], []]
    heads = ["Monat", "Einnahmen (Verkäufe, brutto)", "Wareneinkauf", "Auszahlung Kommission", "Gebühren Shopify",
             "Gebühren SumUp", "Versand Verkauf", "USt Differenzbesteuerung", "Sonstige Ausgaben",
             "Ausgaben gesamt", "Gewinn"]

    def col(name):
        return f"{A}!{L(name)}:{L(name)}"

    def in_month(date_col, r):
        return f'{col(date_col)},">="&$A{r},{col(date_col)},"<"&EDATE($A{r},1)'

    def sumifs(sum_col, date_col, r):
        return f"=SUMIFS({col(sum_col)},{in_month(date_col, r)})"

    bold, sums = [], []
    for y in range(YEARS):
        r0 = 3 + y * 16            # Zeile mit der Jahreszahl; danach Kopf, 12 Monate, Summe, Leerzeile
        rows.append([f"=$B$1+{y}"])
        rows.append(heads)
        for m in range(1, 13):
            r = r0 + 1 + m
            payout = "+".join(
                f'SUMIFS({col("Verkaufspreis")},{col("Einkaufstyp")},"{name}",{in_month("Verkaufsdatum", r)})'
                f"*(1-{round(share * 100)}/100)" for name, share in COMMISSION_SHARES.items())
            rows.append([
                f"=DATE($A${r0},{m},1)",
                sumifs("Verkaufspreis", "Verkaufsdatum", r),
                sumifs("Einkaufspreis", "Kaufdatum", r),
                "=" + payout,
                sumifs("Gebühren Shopify", "Verkaufsdatum", r),
                sumifs("Gebühren SumUp", "Verkaufsdatum", r),
                sumifs("Verkaufsversand", "Verkaufsdatum", r),
                sumifs("USt Differenzbesteuerung", "Verkaufsdatum", r),
                (f"=SUMIFS('Sonstige Ausgaben'!D:D,'Sonstige Ausgaben'!A:A,\">=\"&$A{r},"
                 f"'Sonstige Ausgaben'!A:A,\"<\"&EDATE($A{r},1))"),
                f"=SUM(C{r}:I{r})",
                f"=B{r}-J{r}",
            ])
        rows.append(["Summe"] + [f"=SUM({c}{r0 + 2}:{c}{r0 + 13})" for c in "BCDEFGHIJK"])
        rows.append([])
        bold += [f"A{r0}:K{r0}", f"A{r0 + 1}:K{r0 + 1}", f"A{r0 + 14}:K{r0 + 14}"]
        w.format(f"A{r0}", {"numberFormat": {"type": "NUMBER", "pattern": "0"}})
        w.format(f"A{r0 + 2}:A{r0 + 13}", {"numberFormat": {"type": "DATE", "pattern": "mmmm"}})
        w.format(f"B{r0 + 2}:K{r0 + 14}", {"numberFormat": EUR})
    w.batch_update([{"range": "A1", "values": rows}], value_input_option=USER)
    w.format("A1", {"textFormat": {"bold": True}})
    for rng_ in bold:
        w.format(rng_, {"textFormat": {"bold": True}})

    # ---------- Bestand ----------
    w = tab("Bestand", rows=20, cols=3)
    st, ek = col("Status"), col("Einkaufspreis")
    w.batch_update([{"range": "A1", "values": [
        ["Kennzahl", "Wert"],
        ["Artikel auf Lager", f'=COUNTIFS({st},"Auf Lager")'],
        ["Warenwert auf Lager (Einkaufspreis)", f'=SUMIFS({ek},{st},"Auf Lager")'],
        ["Soll-Umsatz auf Lager", f'=SUMIFS({col("Soll-Verkaufspreis")},{st},"Auf Lager")'],
        ["Artikel verkauft", f'=COUNTIFS({st},"Verkauft")'],
        ["Ist-Gewinn gesamt (verkaufte Artikel)", f'=SUM({col("Ist-Gewinn")})'],
        ["In Shopify als Entwurf", f'=COUNTIFS({col("Shopify Status")},"Entwurf")'],
        ["In Shopify aktiv", f'=COUNTIFS({col("Shopify Status")},"Aktiv")'],
    ]}], value_input_option=USER)
    w.format("A1:B1", {"textFormat": {"bold": True}})
    w.format("B3:B4", {"numberFormat": EUR})
    w.format("B6", {"numberFormat": EUR})
    w.columns_auto_resize(0, 1)

    # ---------- Shopify-Export (Fallback für den CSV-Import) ----------
    def rng(name):
        return f"{A}!{L(name)}2:{L(name)}"

    cond = f'({rng("Online")}="Ja")*({rng("Shopify Titel")}<>"")*({rng("Status")}<>"Verkauft")'

    def const(v):
        val = v if isinstance(v, (int, float)) else f'"{v}"'
        return f'ARRAYFORMULA(IF({rng("Artikelnummer")}<>"",{val},""))'

    export = [
        ("Handle", f'ARRAYFORMULA(LOWER(REGEXREPLACE({rng("Shopify Titel")}&"-"&{rng("Artikelnummer")},"[^A-Za-z0-9]+","-")))'),
        ("Title", rng("Shopify Titel")),
        ("Body (HTML)", rng("Shopify Beschreibung")),
        ("Vendor", rng("Brand")),
        ("Type", rng("Kategorie")),
        ("Tags", rng("Tags")),
        ("Published", const("FALSE")),
        ("Option1 Name", const("Größe")),
        ("Option1 Value", rng("Größe")),
        ("Variant SKU", rng("Artikelnummer")),
        ("Variant Inventory Tracker", const("shopify")),
        ("Variant Inventory Qty", const(1)),
        ("Variant Inventory Policy", const("deny")),
        ("Variant Price", rng("Soll-Verkaufspreis")),
        ("Variant Requires Shipping", const("TRUE")),
        ("Status", const("draft")),
    ]
    w = tab("Shopify-Export", rows=1000, cols=len(export) + 1)
    w.batch_update([{"range": "A1", "values": [[n for n, _ in export]]}], value_input_option="RAW")
    w.format(f"A1:{col_letter(len(export))}1", {"textFormat": {"bold": True}})
    w.batch_update([{"range": f"{col_letter(i + 1)}2", "values": [[f'=IFERROR(FILTER({expr},{cond}),"")']]}
                    for i, (_, expr) in enumerate(export)], value_input_option=USER)
