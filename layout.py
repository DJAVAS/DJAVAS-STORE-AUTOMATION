"""Aussehen und abgeleitete Tabs des Master-Sheets. Wird von setup_sheet.py (neues Sheet) und
update_sheet.py (laufendes Sheet) genutzt. Spaltenbuchstaben kommen immer aus der echten Kopfzeile."""
from datetime import date

from schema import (DATA_TABS, OUT_STATUS, SALE_CHANNELS_ALL, STORNO_COLS, COMMISSION_SHARES, DATE_COLS, EINKAUFSTYPEN, MONEY_COLS, col_letter, localize_rows)

USER = "USER_ENTERED"
EUR = {"type": "NUMBER", "pattern": '#,##0.00" €"'}
DATE_FMT = {"type": "DATE", "pattern": "dd.mm.yyyy"}


def patient(gc):
    """Google erlaubt nur ca. 60 Schreibzugriffe pro Minute. Bei Fehler 429 kurz warten und es nochmal versuchen."""
    import time
    client = getattr(gc, "http_client", None) or getattr(gc, "client", None)
    if client is None or getattr(client, "_patient", False):
        return gc
    orig = client.request

    def request(*a, **kw):
        for wait in (20, 30, 45, 60, 60, None):
            try:
                return orig(*a, **kw)
            except Exception as e:  # APIError mit Status 429
                if wait is None or "429" not in str(e):
                    raise
                print(f"Google-Limit erreicht, warte {wait} Sekunden …")
                time.sleep(wait)

    client.request = request
    client._patient = True
    return gc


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

    sh.batch_update({"requests": [dropdown("Status", ["Auf Lager", "Reserviert", "Verkauft"] + list(OUT_STATUS.values())),
                                  dropdown("Einkaufstyp", EINKAUFSTYPEN),
                                  dropdown("Online", ["Ja", "Nein"]),
                                  dropdown("Verkaufskanal", SALE_CHANNELS_ALL),
                                  dropdown("Shopify Status", ["Entwurf", "Aktiv", "Verkauft"])]})


def ensure_data_tabs(sh, locale):
    """Legt Gutscheine, Einlösungen, Tausch und Stornos an, falls sie fehlen. Vorhandene Tabs werden NIE geleert;
    fehlende Spaltenköpfe kommen hinten dazu."""
    titles = {w.title: w for w in sh.worksheets()}
    for name, cols in DATA_TABS.items():
        w = titles.get(name)
        if w is None:
            w = sh.add_worksheet(title=name, rows=500, cols=len(cols) + 1)
            titles[name] = w
            current = []
        else:
            current = [h.strip() for h in w.row_values(1)]
            while current and not current[-1]:
                current.pop()
        if current[:len(cols)] != cols:
            if current:  # Tab gab es schon mit anderen Spalten: nichts überschreiben
                print(f'Hinweis: Tab "{name}" hat andere Spalten als erwartet – bitte prüfen: {current}')
                continue
            w.batch_update([{"range": f"A1:{col_letter(len(cols))}1", "values": [cols]}], value_input_option="RAW")
        w.format(f"A1:{col_letter(len(cols))}1", {"textFormat": {"bold": True}})
        w.freeze(rows=1)
        if name == "Gutscheine":
            w.format("B2:B", {"numberFormat": DATE_FMT})
            w.format("C2:C", {"numberFormat": EUR})
            w.format("F2:G", {"numberFormat": EUR})
        elif name == "Einlösungen":
            w.format("A2:A", {"numberFormat": DATE_FMT})
            w.format("C2:C", {"numberFormat": EUR})
        elif name == "Tausch":
            w.format("B2:B", {"numberFormat": DATE_FMT})
            w.format("E2:H", {"numberFormat": EUR})
        elif name == "Stornos":
            w.format("A2:A", {"numberFormat": DATE_FMT})
            w.format("D2:D", {"numberFormat": DATE_FMT})
            w.format("E2:E", {"numberFormat": EUR})
            w.format("H2:K", {"numberFormat": EUR})
            w.format("N2:N", {"numberFormat": EUR})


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
            w = titles[name]
            w.clear()
            if w.row_count < rows or w.col_count < cols:  # ein vorhandener Tab kann kleiner sein als nötig
                w.resize(rows=max(w.row_count, rows), cols=max(w.col_count, cols))
            return loc_batch(w, locale)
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
    w = tab("Einstellungen", rows=40, cols=3) if fresh else loc_batch(titles["Einstellungen"], locale)
    if not fresh and w.row_count < 40:
        w.resize(rows=40)
    if fresh:
        w.batch_update([{"range": "A1", "values": [["USt-Satz", 0.19], ["Marge ist Bruttobetrag (Ja/Nein)", "Ja"]]}],
                       value_input_option=USER)
        w.format("B1", {"numberFormat": {"type": "PERCENT", "pattern": "0%"}})
        w.format("A1:A2", {"textFormat": {"bold": True}})

    def keep(cell, default):  # vorhandenen Wert behalten, sonst Standard setzen
        try:
            v = w.acell(cell, value_render_option="UNFORMATTED_VALUE").value
        except Exception:
            v = None
        return default if v in (None, "") else v

    fees = [("Shopify-Gebühr in % vom Verkaufspreis", keep("B4", 0.021)),
            ("Shopify-Gebühr Fixbetrag je Verkauf (€)", keep("B5", 0.30)),
            ("SumUp-Gebühr in % vom Verkaufspreis", keep("B6", 0.0139)),
            ("SumUp-Gebühr Fixbetrag je Verkauf (€)", keep("B7", 0)),
            ("Gutschein-Verkäufe zählen als Einnahme bei (Einlösung/Ausgabe)", keep("B8", "Einlösung"))]
    shares = " und ".join(f"{n} = {round(v * 100)} %" for n, v in COMMISSION_SHARES.items())
    notes = [
        "Gebühren: Kanal Shopify oder SumUp im Verkauf wählen – die Gebühr kommt aus B4:B7 (hier einmal pflegen, gilt für alle Verkäufe).",
        "Kanal Cash: keine Gebühren. Ändert man B4:B7, rechnen alle bisherigen Verkäufe mit den neuen Sätzen neu.",
        "Bitte die Gebührensätze mit deinem Vertrag/Tarif abgleichen (Standardwerte sind nur Platzhalter).",
        "Gutscheine: B8 steuert, ob der Verkauf eines Gutscheins schon bei Ausgabe oder erst bei Einlösung in der EÜR als "
        "Einnahme zählt. Bitte mit dem Steuerberater abstimmen.",
        "Tausch: Das weggegebene Stück ist ein Verkauf (Tauschwert), das erhaltene Stück ein Einkauf in Höhe seines Wertes. "
        "Zuzahlungen/Auszahlungen ergeben sich daraus.",
        "Retoure/Stornos: Tab „Stornos“. Der Verkauf bleibt im Ursprungsmonat Einnahme, die Erstattung zählt im Monat der Rückgabe.",
        "Ausbuchen: Verschenkt/Defekt/Privatentnahme ohne Verkauf. Der Einkauf steht schon im Wareneinkauf. "
        "Privatentnahme zählt als Einnahme in Höhe des Einkaufspreises. Geschenke über 50 € je Empfänger/Jahr sind meist nicht abziehbar.",
        "",
        "Differenzbesteuerung (§25a UStG): Die Steuer wird je Stück auf die Marge berechnet, nie negativ.",
        "Ja: Steuer = Marge × Satz / (1 + Satz) (Marge enthält die Steuer). Nein: Steuer = Marge × Satz.",
        "Der Einkaufspreis ist der gesamte EK (Ware + Versand + Zoll + Gebühren) – dafür gibt es keine eigenen Spalten.",
        f"Commission: nie eingekauft, kein Einkaufspreis. Wir behalten {shares} vom Verkaufspreis (Marge = Provision), "
        "der Rest geht an den Einlieferer (EÜR-Spalte „Auszahlung Kommission“).",
        "Altbestand aus der alten Tabelle hat kein Kaufdatum und zählt daher nicht im Wareneinkauf der EÜR.",
        "Bitte mit dem Steuerberater abstimmen (u. a. die Behandlung von Kommissionsware).",
    ]
    block = ([["Gebühren (Verkaufskanal)", ""]] + [[a, b] for a, b in fees] + [[""]]
             + [[n] for n in notes])
    block += [[""]] * (40 - 2 - len(block))
    w.batch_update([{"range": "A3", "values": block}], value_input_option=USER)
    w.format("A3", {"textFormat": {"bold": True}})
    w.format("B4", {"numberFormat": {"type": "PERCENT", "pattern": "0.00%"}})
    w.format("B6", {"numberFormat": {"type": "PERCENT", "pattern": "0.00%"}})
    w.format("B5", {"numberFormat": EUR})
    w.format("B7", {"numberFormat": EUR})
    w.columns_auto_resize(0, 1)

    # ---------- EÜR (Monatsübersicht, 10 Jahre untereinander) ----------
    YEARS = 10
    start = date.today().year
    if "EÜR" in titles:
        old = (titles["EÜR"].acell("B1").value or "").strip()
        start = int(old) if old.isdigit() else start
    w = tab("EÜR", rows=3 + YEARS * 16, cols=13)
    rows = [["Startjahr", start], []]
    heads = ["Monat", "Einnahmen", "Wareneinkauf", "Auszahlung Kommission", "Erstattungen (Retoure)",
             "Gebühren Shopify", "Gebühren SumUp", "Versand Verkauf", "USt Differenzbesteuerung",
             "Sonstige Ausgaben", "Ausgaben gesamt", "Gewinn"]

    def col(name):
        return f"{A}!{L(name)}:{L(name)}"

    def scol(name):  # Spalte im Tab Stornos
        i = STORNO_COLS.index(name) + 1
        return f"Stornos!{col_letter(i)}:{col_letter(i)}"

    def in_month(date_ref, r):
        return f'{date_ref},">="&$A{r},{date_ref},"<"&EDATE($A{r},1)'

    def sumifs(sum_ref, date_ref, r):
        return f"SUMIFS({sum_ref},{in_month(date_ref, r)})"

    GS_AUSG, GS_BETRAG = "Gutscheine!B:B", "Gutscheine!C:C"
    fmts = []
    for y in range(YEARS):
        r0 = 3 + y * 16            # Zeile mit der Jahreszahl; danach Kopf, 12 Monate, Summe, Leerzeile
        rows.append([f"=$B$1+{y}"])
        rows.append(heads)
        for m in range(1, 13):
            r = r0 + 1 + m
            payout = "+".join(
                f'SUMIFS({col("Verkaufspreis")},{col("Einkaufstyp")},"{name}",{in_month(col("Verkaufsdatum"), r)})'
                f"*(1-{round(share * 100)}/100)" for name, share in COMMISSION_SHARES.items())
            income = (
                f'={sumifs(col("Verkaufspreis"), col("Verkaufsdatum"), r)}'
                f'+{sumifs(scol("Verkaufspreis"), scol("Verkaufsdatum"), r)}'
                # Privatentnahme: Entnahme zum Einkaufspreis
                f'+SUMIFS({col("Einkaufspreis")},{col("Status")},"{OUT_STATUS["Privat"]}",'
                f'{in_month(col("Ausgebucht am"), r)})'
                # Gutscheine: Einnahme erst bei Einlösung (Standard) oder schon bei Ausgabe (Einstellungen B8)
                f'+IF(Einstellungen!$B$8="Ausgabe",{sumifs(GS_BETRAG, GS_AUSG, r)}'
                f'-{sumifs(col("Gutschein-Betrag"), col("Verkaufsdatum"), r)}'
                f'-{sumifs(scol("Gutschein-Betrag"), scol("Verkaufsdatum"), r)},0)')
            rows.append([
                f"=DATE($A${r0},{m},1)",
                income,
                "=" + sumifs(col("Einkaufspreis"), col("Kaufdatum"), r),
                "=" + payout,
                "=" + sumifs(scol("Erstattung"), scol("Rückgabedatum"), r),
                f'={sumifs(col("Gebühren Shopify"), col("Verkaufsdatum"), r)}'
                f'+{sumifs(scol("Gebühren Shopify"), scol("Verkaufsdatum"), r)}',
                f'={sumifs(col("Gebühren SumUp"), col("Verkaufsdatum"), r)}'
                f'+{sumifs(scol("Gebühren SumUp"), scol("Verkaufsdatum"), r)}',
                "=" + sumifs(col("Verkaufsversand"), col("Verkaufsdatum"), r),
                # USt: im Verkaufsmonat anfallend, im Monat der Retoure wieder abgezogen
                f'={sumifs(col("USt Differenzbesteuerung"), col("Verkaufsdatum"), r)}'
                f'+{sumifs(scol("USt Differenzbesteuerung"), scol("Verkaufsdatum"), r)}'
                f'-{sumifs(scol("USt Differenzbesteuerung"), scol("Rückgabedatum"), r)}',
                (f"=SUMIFS('Sonstige Ausgaben'!D:D,'Sonstige Ausgaben'!A:A,\">=\"&$A{r},"
                 f"'Sonstige Ausgaben'!A:A,\"<\"&EDATE($A{r},1))"),
                f"=SUM(C{r}:J{r})",
                f"=B{r}-K{r}",
            ])
        rows.append(["Summe"] + [f"=SUM({c}{r0 + 2}:{c}{r0 + 13})" for c in "BCDEFGHIJKL"])
        rows.append([])
        fmts += [{"range": f"A{r0}", "format": {"numberFormat": {"type": "NUMBER", "pattern": "0"},
                                                  "textFormat": {"bold": True}}},
                 {"range": f"B{r0}:L{r0}", "format": {"textFormat": {"bold": True}}},
                 {"range": f"A{r0 + 1}:L{r0 + 1}", "format": {"textFormat": {"bold": True}}},
                 {"range": f"A{r0 + 2}:A{r0 + 13}", "format": {"numberFormat": {"type": "DATE", "pattern": "mmmm"}}},
                 {"range": f"B{r0 + 2}:L{r0 + 14}", "format": {"numberFormat": EUR}},
                 {"range": f"A{r0 + 14}:L{r0 + 14}", "format": {"textFormat": {"bold": True}}}]
    w.batch_update([{"range": "A1", "values": rows}], value_input_option=USER)
    fmts.append({"range": "A1", "format": {"textFormat": {"bold": True}}})
    w.batch_format(fmts)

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
