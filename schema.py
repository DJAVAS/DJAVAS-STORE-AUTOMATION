"""Spaltendefinitionen und reine Hilfsfunktionen (kein Netzwerk, kein Google, kein Telegram)."""
import re
from datetime import date

# Reihenfolge = Reihenfolge im Tab "Artikel". Die Bots finden Spalten über diese Namen.
MASTER_COLS = [
    "Artikelnummer", "Alte Artikelnummer", "Status", "Kaufdatum", "Beschreibung", "Brand", "Kategorie",
    "Größe", "Zustand", "Einkaufstyp", "Rechnungs-/Bestellnr",
    "Einkaufspreis",  # = EK gesamt: Ware + Versand + Zoll + Gebühren (keine eigenen Spalten dafür)
    "Soll-Verkaufspreis", "Soll-Gewinn", "Bemerkung",
    "Verkaufsdatum", "Verkaufspreis", "Verkaufskanal", "Verkauf-Transaktionsnr",
    "Gebühren Shopify", "Gebühren SumUp", "Verkaufsversand", "Marge", "USt Differenzbesteuerung",
    "Ist-Gewinn", "Belegnummer",
    "Online", "Shopify Titel", "Shopify Beschreibung", "Tags", "Shopify Produkt-ID", "Shopify Status",
    "Erfasst von", "Erfasst am",
    # ab hier: Gutscheine, Tausch, Ausbuchen (immer hinten angehängt, damit nichts verrutscht)
    "Gutschein-Code", "Gutschein-Betrag", "Tausch-Nr", "Tausch-Anrechnung", "Ausgebucht am", "Ausbuch-Grund",
]

# Zusätzliche Tabs (von Bots gefüllt, werden von update_sheet.py nie geleert). Spaltenreihenfolge fix.
TAB_GUTSCHEINE = "Gutscheine"
GS_COLS = ["Gutscheincode", "Ausgestellt am", "Betrag", "Zahlungsart", "Notiz", "Eingelöst", "Restwert", "Status"]
TAB_EINLOESUNGEN = "Einlösungen"
EINL_COLS = ["Datum", "Gutscheincode", "Betrag", "Artikel", "Transaktion"]
TAB_TAUSCH = "Tausch"
TAUSCH_COLS = ["Tausch-Nr", "Datum", "Notiz", "Abgegeben", "Wert abgegeben", "Wert Tauschstücke",
               "Zuzahlung Kunde", "Auszahlung an Kunde", "Offene Tauschwerte", "Status"]
TAB_STORNOS = "Stornos"
STORNO_COLS = ["Rückgabedatum", "Artikelnummer", "Beschreibung", "Verkaufsdatum", "Verkaufspreis", "Kanal",
               "Transaktion", "Gebühren Shopify", "Gebühren SumUp", "USt Differenzbesteuerung", "Erstattung",
               "Art", "Grund", "Gutschein-Betrag"]
DATA_TABS = {TAB_GUTSCHEINE: GS_COLS, TAB_EINLOESUNGEN: EINL_COLS, TAB_TAUSCH: TAUSCH_COLS, TAB_STORNOS: STORNO_COLS}
# Status, wenn ein Stück ohne Verkauf aus dem Bestand geht
OUT_STATUS = {"Verschenkt": "Verschenkt (Werbung)", "Defekt": "Defekt/Verlust", "Privat": "Privatentnahme"}

EINKAUFSTYPEN = ["Commission30", "Commission50", "Online", "Cash", "Tausch"]
# Commission = Kommissionsware: nie eingekauft, kein Einkaufspreis. Wir behalten diesen Anteil vom Verkaufspreis
# (Provision), der Rest geht an den Einlieferer.
COMMISSION_SHARES = {"Commission30": 0.30, "Commission50": 0.50}
# Einkaufstyp: Buyee, Vinted und Fleek zählen immer als "Online", Wholesale als "Cash" – eine eigene Quelle gibt es nicht
PURCHASE_WORDS = {"buyee": "Online", "vinted": "Online", "fleek": "Online", "online": "Online",
                  "wholesale": "Cash", "cash": "Cash", "tausch": "Tausch", "commission30": "Commission30",
                  "commission50": "Commission50", "kommission30": "Commission30", "kommission50": "Commission50"}
ALT_RE = re.compile(r"^[Aa]\d{3,5}$")          # alte Inventarnummer: A + Ziffern, z. B. A1260
ALT_FIND_RE = re.compile(r"(?<![A-Za-z0-9])[Aa]\d{3,5}(?![A-Za-z0-9])")


def classify_purchase(text):
    """'BUYEE' -> 'Online', 'wholesale' -> 'Cash', 'Commission 30%' -> 'Commission30', alles andere -> None."""
    return PURCHASE_WORDS.get(re.sub(r"[\s%_\-]", "", (text or "").lower()))


def find_alt_nr(text):
    m = ALT_FIND_RE.search(text or "")
    return m.group(0).upper() if m else None

# interner Schlüssel (Bot) -> Spaltenname (Sheet)
KEYMAP = {
    "beschreibung": "Beschreibung", "brand": "Brand", "kategorie": "Kategorie",
    "groesse": "Größe", "zustand": "Zustand", "einkaufstyp": "Einkaufstyp",
    "rechnung": "Rechnungs-/Bestellnr", "einkaufspreis": "Einkaufspreis", "kaufdatum": "Kaufdatum",
    "soll_vk": "Soll-Verkaufspreis", "bemerkung": "Bemerkung", "online": "Online",
    "alt_nr": "Alte Artikelnummer", "tausch_nr": "Tausch-Nr",
}
MONEY_KEYS = {"einkaufspreis", "soll_vk"}

# Nummern, die wie Zahlen aussehen, werden als Text geschrieben (sonst gehen führende Nullen verloren)
TEXT_COLS = {"Rechnungs-/Bestellnr", "Verkauf-Transaktionsnr", "Belegnummer", "Shopify Produkt-ID",
             "Alte Artikelnummer"}
MONEY_COLS = ["Einkaufspreis", "Soll-Verkaufspreis", "Soll-Gewinn", "Verkaufspreis", "Gebühren Shopify",
              "Gebühren SumUp", "Verkaufsversand", "Marge", "USt Differenzbesteuerung", "Ist-Gewinn",
              "Gutschein-Betrag", "Tausch-Anrechnung"]
DATE_COLS = ["Kaufdatum", "Verkaufsdatum", "Ausgebucht am"]


def col_letter(n: int) -> str:
    s = ""
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def L(name: str) -> str:
    """Spaltenbuchstabe einer Master-Spalte (für Formeln im Setup)."""
    return col_letter(MASTER_COLS.index(name) + 1)


def num(value):
    """Zahl aus '12,50 €', '1.234,56', '12.5', 12 ... – oder None."""
    if value is None or value == "" or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    cleaned = re.sub(r"[^\d,.\-]", "", str(value))
    if "," in cleaned and "." in cleaned:
        if cleaned.rfind(",") > cleaned.rfind("."):   # 1.234,56
            cleaned = cleaned.replace(".", "").replace(",", ".")
        else:                                           # 1,234.56
            cleaned = cleaned.replace(",", "")
    else:
        cleaned = cleaned.replace(",", ".")
    try:
        return float(cleaned)
    except ValueError:
        return None


def parse_date(text: str, today: date):
    """'heute', 'TT.MM.JJJJ', 'JJJJ-MM-TT' -> ISO-String oder None."""
    t = str(text).strip().lower()
    if t in ("heute", "today"):
        return today.isoformat()
    m = re.fullmatch(r"(\d{1,2})\.(\d{1,2})\.(\d{2}|\d{4})", t)
    if m:
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        y += 2000 if y < 100 else 0
    else:
        m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", t)
        if not m:
            return None
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    try:
        return date(y, mo, d).isoformat()
    except ValueError:
        return None


_PRICE_RE = re.compile(r"^\d+(?:[.,]\d{1,2})?€?$")
_NO_TX = {"-", "keine", "kein", "ohne", "n/a"}


SALE_CHANNELS = ["Cash", "SumUp", "Shopify"]            # so wird (der Rest) bezahlt
SALE_CHANNELS_ALL = SALE_CHANNELS + ["Gutschein", "Tausch"]  # alle Werte der Spalte Verkaufskanal
_CHANNEL_WORDS = {"cash": "Cash", "bar": "Cash", "sumup": "SumUp", "karte": "SumUp", "card": "SumUp",
                  "shopify": "Shopify", "online": "Shopify"}


def classify_channel(text):
    """'bar' -> 'Cash', 'SumUp' -> 'SumUp', 'shopify' -> 'Shopify', sonst None (dann wird gefragt)."""
    return _CHANNEL_WORDS.get(re.sub(r"[\s_\-]", "", (text or "").lower()))


def fee_for(channel, price, settings):
    """Gebühr für einen Verkauf. settings = Werte aus Einstellungen B4:B7 (Shopify %, Fix, SumUp %, Fix)."""
    p, f = {"Shopify": (settings[0], settings[1]), "SumUp": (settings[2], settings[3])}.get(channel, (0, 0))
    return round(price * (p or 0) + (f or 0), 2)


def parse_sale(text: str, prefix: str):
    """'VS-0042 35,00 TX123 [Kanal]' -> dict oder None, wenn keine Artikelnummer erkannt wird.
    Reihenfolge: Artikelnummer, Preis, Transaktionsnummer, optional Kanal."""
    toks = [t for t in re.split(r"[\s;]+", text.strip()) if t and t not in ("€", "EUR")]
    pat = re.compile(rf"^{re.escape(prefix)}\d+$", re.I)
    ai = next((i for i, t in enumerate(toks) if pat.match(t)), None)
    if ai is None:
        return None
    article = toks[ai].upper()
    toks = toks[ai + 1:]  # Wörter vor der Artikelnummer (z. B. „Verkauf“) werden ignoriert
    price = None
    pi = next((i for i, t in enumerate(toks) if _PRICE_RE.match(t)), None)
    if pi is not None:
        price = num(toks.pop(pi))
    tx = channel = None
    if toks:
        tx = "" if toks[0].lower() in _NO_TX else toks[0]
        channel = " ".join(toks[1:]) or None
    return {"article": article, "price": price, "transaktion": tx, "kanal": channel}


# ---- Zeile aus der alten Tabelle (tab-getrennt, aus Numbers/Sheets kopiert) ----
# Reihenfolge der Spalten in der alten Tabelle. "_" = Spalte wird ignoriert. Falls die alte Tabelle
# anders aufgebaut ist, nur diese Liste anpassen (Namen: siehe parse_legacy_line).
LEGACY_LAYOUT = ["beschreibung", "brand", "kauftyp", "rechnung", "bemerkung", "alt_nr",
                 "ek", "ek2", "ek3", "_", "soll_vk", "soll_gewinn", "_", "status"]
LEGACY_COST_KEYS = ("ek", "ek2", "ek3")  # werden zum gesamten Einkaufspreis addiert
LEGACY_STATUS = {"": "Auf Lager", "instock": "Auf Lager"}
LEGACY_MIN_TABS = 6


def _cells_from_lines(text):
    """Die Zeile kam ohne Tabulatoren an (jede Zelle in einer eigenen Zeile). -> (Zellen, Warnungen) oder None."""
    lines = [ln.strip() for ln in text.replace("\r", "").strip().split("\n")]
    if len(lines) < 7:
        return None
    # 1) Leere Zellen sind als leere Zeilen erhalten: gleiche Positionen wie bei Tabulatoren
    if ALT_RE.fullmatch(lines[5]) and num(lines[6]) is not None:
        return lines, []
    # 2) Leere Zeilen wurden zusammengezogen: an der alten Nummer orientieren; die Zahlen werden über
    #    "Soll-VK − Soll-Gewinn = Summe der Kosten" zugeordnet
    i = next((k for k in range(2, len(lines)) if ALT_RE.fullmatch(lines[k])), None)
    if i is None:
        return None
    tail = [ln for ln in lines[i + 1:] if ln]
    status = tail.pop() if tail and num(tail[-1]) is None else ""
    nums = [num(t) for t in tail]
    if len(nums) < 3 or any(n is None for n in nums):
        return None
    warn = ["Die Zeile kam ohne Spaltentrenner an – bitte die Zahlen prüfen"]
    k = next((k for k in range(len(nums) - 2, 0, -1)
              if abs(sum(nums[:k]) - (nums[k] - nums[k + 1])) <= 0.05), None)
    if k is None:
        k = len(nums) - 2
        warn.append("Kosten und Soll-Preise nicht eindeutig zuordenbar")
    costs = [str(x) for x in nums[:k]]
    if len(costs) > 3:
        costs = costs[:2] + [str(round(sum(nums[2:k]), 2))]
    costs += [""] * (3 - len(costs))
    between = [ln for ln in lines[3:i] if ln]
    cells = (lines[:3] + [between[0] if between else "", between[1] if len(between) > 1 else "", lines[i]]
             + costs + ["", str(nums[k]), str(nums[k + 1]), "", status])
    return cells, warn


def parse_legacy_line(text: str):
    """Erkennt eine kopierte Zeile der alten Tabelle (Zellen per Tabulator ODER je Zelle eine Zeile).
    None = keine solche Zeile. Sonst {"error": ...} oder
    {"data": {...}, "parts": [...], "hints": {...}, "warnings": [...]}."""
    text = (text or "").replace("\r", "")
    cands = [ln for ln in text.split("\n") if ln.count("\t") >= LEGACY_MIN_TABS]
    if len(cands) > 1:
        return {"error": "mehrere"}
    warnings = []
    if cands:
        cells = [c.strip() for c in cands[0].split("\t")]
    else:
        got = _cells_from_lines(text)
        if got is None:
            return None
        cells, warnings = got
    raw = {name: cells[i] for i, name in enumerate(LEGACY_LAYOUT) if name != "_" and i < len(cells)}
    status_raw = raw.get("status", "")
    status = LEGACY_STATUS.get(status_raw.lower())
    if status is None:
        return {"error": "status", "status": status_raw}
    typ = classify_purchase(raw.get("kauftyp"))
    parts = []
    for k in LEGACY_COST_KEYS:
        v = raw.get(k, "")
        if v == "":
            continue
        n = num(v)
        if n is None:
            warnings.append(f"Kostenwert „{v}“ nicht lesbar, ignoriert")
        else:
            parts.append(n)
    if typ in COMMISSION_SHARES and parts:
        warnings.append("Bei Commission gibt es keinen Einkaufspreis – die Kosten aus der Zeile habe ich ignoriert")
        parts = []
    ek = round(sum(parts), 2) if parts else None
    sv, sg = num(raw.get("soll_vk")), num(raw.get("soll_gewinn"))
    if ek is not None and sv is not None and sg is not None and abs((sv - sg) - ek) > 0.05:
        warnings.append(f"Soll-VK − Soll-Gewinn = {sv - sg:.2f} €, die Kosten ergeben aber {ek:.2f} € – bitte prüfen")
    if len(cells) > len(LEGACY_LAYOUT) and any(cells[len(LEGACY_LAYOUT):]):
        warnings.append("Es gibt weitere Spalten hinter dem Status, die ich ignoriert habe")
    alt_raw = raw.get("alt_nr", "")
    alt = alt_raw.upper() if ALT_RE.fullmatch(alt_raw) else ""   # nur Nummern im Format AXXXX
    if alt_raw and not alt:
        warnings.append(f"„{alt_raw}“ hat nicht das Format AXXXX und wird nicht als alte Inventarnummer übernommen")
    data = {"beschreibung": raw.get("beschreibung"), "brand": raw.get("brand"), "einkaufstyp": typ,
            "rechnung": raw.get("rechnung"), "bemerkung": raw.get("bemerkung"),
            "alt_nr": alt, "einkaufspreis": ek, "soll_vk": sv}
    data = {k: v for k, v in data.items() if v not in (None, "")}
    data["status"] = status
    hints = {"einkaufstyp": raw["kauftyp"]} if raw.get("kauftyp") and not typ else {}
    return {"data": data, "parts": parts, "hints": hints, "warnings": warnings}


# ---- Formeln einer Artikelzeile ----
def share_expr(typ_cell: str) -> str:
    """Anteil, den wir bei Commission vom Verkaufspreis behalten (sonst 0). Ohne Dezimalpunkt, weil die
    Sheet-Sprache das Dezimalzeichen bestimmt: 30/100 statt 0.3."""
    expr = "0"
    for name, share in reversed(list(COMMISSION_SHARES.items())):
        expr = f'IF({typ_cell}="{name}",{round(share * 100)}/100,{expr})'
    return expr


def row_formulas(a1) -> dict:
    """Formeln für Soll-Gewinn, Marge, USt und Ist-Gewinn. a1(Spaltenname) -> Zelladresse dieser Zeile.
    Marge: normal Verkaufspreis − Einkaufspreis; bei Commission30/50 die Provision (30 %/50 % vom Verkaufspreis).
    USt (Differenzbesteuerung, §25a): Satz auf die Marge je Stück, nie negativ (Satz/„brutto“ im Tab Einstellungen)."""
    ep, soll, vk = a1("Einkaufspreis"), a1("Soll-Verkaufspreis"), a1("Verkaufspreis")
    share = share_expr(a1("Einkaufstyp"))

    def margin(price):
        return f"IF({share}>0,{price}*{share},{price}-N({ep}))"

    def ust(price):
        return (f'MAX(0,{margin(price)})*IF(Einstellungen!$B$2="Ja",'
                f'Einstellungen!$B$1/(1+Einstellungen!$B$1),Einstellungen!$B$1)')

    kanal = a1("Verkaufskanal")

    paid = f'MAX(0,{vk}-N({a1("Gutschein-Betrag")})-N({a1("Tausch-Anrechnung")}))'  # echt bezahlter Teil

    def fee(channel, pct, fix):  # Gebührensätze stehen im Tab Einstellungen (B4:B7), nicht pro Artikel
        return (f'=IF({vk}="","",IF(AND({kanal}="{channel}",{paid}>0),'
                f'{paid}*Einstellungen!$B${pct}+Einstellungen!$B${fix},0))')

    return {
        "Gebühren Shopify": fee("Shopify", 4, 5),
        "Gebühren SumUp": fee("SumUp", 6, 7),
        "Soll-Gewinn": f'=IF({soll}="","",{margin(soll)}-{ust(soll)})',
        "Marge": f'=IF({vk}="","",{margin(vk)})',
        "USt Differenzbesteuerung": f'=IF({vk}="","",{ust(vk)})',
        "Ist-Gewinn": (f'=IF({vk}="","",{a1("Marge")}-{a1("USt Differenzbesteuerung")}-N({a1("Gebühren Shopify")})'
                       f'-N({a1("Gebühren SumUp")})-N({a1("Verkaufsversand")}))'),
    }


# ---- Formeln: Argumenttrenner hängt von der Sprache des Google Sheets ab ----
# Die Sheets-API liest Formeln so, als hätte sie jemand eingetippt: in Sheets mit deutscher
# (oder französischer, spanischer ...) Spracheinstellung braucht es ";" statt ",".
_COMMA_LOCALES = ("en", "ja", "zh", "ko", "th", "he", "hi")


def formula_separator(locale: str) -> str:
    loc = (locale or "en_US").lower().replace("-", "_")
    return "," if loc.split("_")[0] in _COMMA_LOCALES else ";"


def localize_formula(value, locale: str):
    """Ersetzt Kommas außerhalb von Texten ("...") und Tabellennamen ('...') durch den Trenner der Sprache."""
    sep = formula_separator(locale)
    if sep == "," or not isinstance(value, str) or not value.startswith("="):
        return value
    out, dq, sq = [], False, False
    for ch in value:
        if ch == '"' and not sq:
            dq = not dq
        elif ch == "'" and not dq:
            sq = not sq
        elif ch == "," and not dq and not sq:
            ch = sep
        out.append(ch)
    return "".join(out)


def localize_rows(values, locale: str):
    if isinstance(values, list):
        return [localize_rows(v, locale) for v in values]
    return localize_formula(values, locale)
