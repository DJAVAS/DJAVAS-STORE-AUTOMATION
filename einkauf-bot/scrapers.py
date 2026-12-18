"""Abruf und Auswertung der Suchergebnisse von Vinted und Kleinanzeigen (neueste zuerst).
Ändert eine Seite ihr Layout, muss nur parse_vinted bzw. parse_kleinanzeigen angepasst werden."""
import json
import re
from dataclasses import dataclass
from urllib.parse import quote, urlencode

from bs4 import BeautifulSoup

try:  # gibt sich als echter Chrome aus -> wird deutlich seltener blockiert
    from curl_cffi.requests import AsyncSession
except ImportError:
    AsyncSession = None
    import httpx

HEADERS = {"Accept": "text/html,application/xhtml+xml,*/*;q=0.8", "Accept-Language": "de-DE,de;q=0.9"}
VINTED = "https://www.vinted.de"
KA = "https://www.kleinanzeigen.de"
BUYEE = "https://buyee.jp"
# Umrechnung Yen -> Euro, falls Buyee keinen Euro-Preis mitschickt (in .env anpassbar)
EUR_JPY = float(__import__("os").getenv("EUR_JPY", "163"))


class Blocked(Exception):
    """Die Seite lehnt Anfragen gerade ab (403/429)."""


@dataclass
class Item:
    platform: str
    id: int | str
    title: str
    url: str
    price: float | None
    price_text: str
    image: str = ""
    info: str = ""   # Marke · Größe · Zustand bzw. Ort · Zeit
    promoted: bool = False  # Werbung/Shop-Empfehlung, kein normaler neuer Treffer


class Client:
    def __init__(self):
        if AsyncSession:
            self.s = AsyncSession(headers=HEADERS, timeout=30, impersonate="chrome")
        else:
            self.s = httpx.AsyncClient(headers={**HEADERS, "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X "
                                       "10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"},
                                       timeout=30, follow_redirects=True)

    async def get(self, url: str) -> str:
        r = await self.s.get(url)
        if r.status_code in (403, 429):
            raise Blocked(str(r.status_code))
        r.raise_for_status()
        return r.text

    async def close(self):
        await (self.s.close() if AsyncSession else self.s.aclose())


def num(text: str) -> float | None:
    """'1.234,50 €' -> 1234.5 · '30.00 €' -> 30.0 · '1.200 €' -> 1200.0"""
    m = re.search(r"\d[\d.,]*", text or "")
    if not m:
        return None
    t = m.group(0)
    if "," in t:
        t = t.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"\d{1,3}(\.\d{3})+", t):
        t = t.replace(".", "")
    try:
        return float(t)
    except ValueError:
        return None


def euro(v: float) -> str:
    return (f"{v:,.2f} €").replace(",", "X").replace(".", ",").replace("X", ".").replace(",00 €", " €")


# ------------------------------------------------------------------ Vinted
# Kategorien: Name in der Suchliste -> (Vinted-Katalog-IDs, Kleinanzeigen-Kategorie-IDs)
CATEGORIES = {
    "kleidung herren": ([2050], [160]),
    "kleidung damen": ([4], [154]),
    "kleidung": ([2050, 4], [160, 154]),
    "schuhe herren": ([1231], [158]),
    "schuhe damen": ([16], [159]),
    "schuhe": ([1231, 16], [158, 159]),
    "schmuck": ([95, 21], [157]),
    "taschen": ([94, 19], [156]),
    "accessoires": ([82, 1187], [156]),
}


def vinted_url(query: str, lo, hi, cats=None) -> str:
    q = [("search_text", query), ("order", "newest_first"), ("currency", "EUR")]
    q += [("catalog[]", c) for c in (cats or [])]
    if lo is not None:
        q.append(("price_from", f"{lo:g}"))
    if hi is not None:
        q.append(("price_to", f"{hi:g}"))
    return f"{VINTED}/catalog?{urlencode(q)}"


def parse_vinted(html: str) -> list[Item]:
    soup = BeautifulSoup(html, "html.parser")
    out = []
    for img in soup.find_all("img", attrs={"data-testid": re.compile(r"^product-item-id-\d+--image--img$")}):
        iid = int(re.search(r"\d+", img["data-testid"]).group(0))
        a = soup.find("a", attrs={"data-testid": f"product-item-id-{iid}--overlay-link"})
        href = (a.get("href") if a else f"/items/{iid}").split("?")[0]
        # alt = "Titel, marke: X, zustand: Y, größe: Z, 30.00 €, 32.20 €"
        parts = img.get("alt", "").split(", ")
        title, info, prices = [], {}, []
        for p in parts:
            m = re.match(r"(marke|zustand|größe):\s*(.*)", p, re.I)
            if m:
                info[m.group(1).lower()] = m.group(2)
            elif "€" in p:
                prices.append(p)
            elif not info:
                title.append(p)
        price = num(prices[0]) if prices else None
        # Gesponserte Shop-Blöcke ("closet-promotion") schreiben "Marke:" groß – normale Treffer "marke:"
        promo = ", Marke:" in img.get("alt", "") or img.find_parent(
            attrs={"data-testid": re.compile(r"closet-promotion")}) is not None
        extra = [info.get("marke"), info.get("größe") and f"Gr. {info['größe']}", info.get("zustand")]
        out.append(Item("vinted", iid, ", ".join(title), VINTED + href, price,
                        euro(price) if price is not None else "", img.get("src", ""),
                        " · ".join(x for x in extra if x), promo))
    return out


# ------------------------------------------------------------ Kleinanzeigen
def ka_url(query: str, lo, hi, cat=None) -> str:
    """cat: eine Kleinanzeigen-Kategorie-ID (z. B. 160 = Herrenbekleidung) oder None"""
    slug = quote(re.sub(r"\W+", "-", query.lower().strip()).strip("-_") or "suche")
    seg = (f"preis:{'' if lo is None else int(lo)}:{'' if hi is None else int(hi)}/"
           if lo is not None or hi is not None else "")
    return f"{KA}/s-{seg}{slug}/k0{f'c{cat}' if cat else ''}?sortingField=SORTING_DATE"


def parse_kleinanzeigen(html: str) -> list[Item]:
    soup = BeautifulSoup(html, "html.parser")
    out = []
    for art in soup.select("article[data-adid]"):
        try:
            iid = int(art["data-adid"])
        except (KeyError, ValueError):
            continue
        meta = {}
        ld = art.find("script", attrs={"type": "application/ld+json"})
        if ld and ld.string:
            try:
                meta = json.loads(ld.string)
            except ValueError:
                pass
        h = art.find(["h2", "h3"])
        title = meta.get("title") or (h.get_text(" ", strip=True) if h else "")
        spans = [s.get_text(" ", strip=True) for s in art.find_all("span")]
        place = next((t for t in spans if re.match(r"^\d{5}\s", t)), "")
        when = next((t for t in spans if re.match(r"^(Heute|Gestern|\d{2}\.\d{2}\.\d{4})", t)), "")
        price_text = next((t for t in (p.get_text(" ", strip=True) for p in art.find_all("p"))
                           if re.fullmatch(r"\d[\d.]*\s*€(\s*VB)?|VB|Zu verschenken", t)), "")
        img = art.find("img")
        out.append(Item("kleinanzeigen", iid, title, KA + (art.get("data-href") or ""),
                        0.0 if price_text == "Zu verschenken" else num(price_text), price_text,
                        meta.get("contentUrl") or (img.get("src", "") if img else ""),
                        " · ".join(x for x in (place, when) if x),
                        promoted=not re.match(r"^(Heute|Gestern)", when)))
    return out


# ------------------------------------------------------- Buyee (Yahoo-Auktionen)
def buyee_url(query: str, lo=None, hi=None) -> str:
    # item_type=auction: nur Yahoo-Auktionen (ohne PayPay-Flohmarkt)
    # sort=end&order=d entspricht "Zeit: Neu eingestellt" (längste Restlaufzeit zuerst)
    q = {"item_type": "auction", "sort": "end", "order": "d", "translationType": "98"}
    if lo is not None:
        q["aucminprice"] = int(lo * EUR_JPY)
    if hi is not None:
        q["aucmaxprice"] = int(hi * EUR_JPY) + 1
    return f"{BUYEE}/item/search/query/{quote(query)}?{urlencode(q)}"


def parse_buyee(html: str) -> list[Item]:
    soup = BeautifulSoup(html, "html.parser")
    out = []
    for card in soup.select("li.itemCard"):
        a = card.select_one(".itemCard__itemName a") or card.find("a", href=True)
        if not a:
            continue
        href = a["href"].split("?")[0]
        m = re.search(r"/auction/([a-z]?\d+)", href)
        if not m:
            continue
        yen_el = card.select_one(".g-price")
        fx_el = card.select_one(".g-priceFx")
        yen = num((yen_el.get_text() if yen_el else "").replace(",", ""))
        fx = fx_el.get_text(" ", strip=True) if fx_el else ""
        eur = num(fx) if "€" in fx else (round(yen / EUR_JPY, 2) if yen is not None else None)
        img = card.find("img")
        image = (img.get("data-src") or img.get("src") or "") if img else ""
        info = [li.get_text(" ", strip=True) for li in card.select(".itemCard__infoItem")]
        rest = next((t.replace("Verbleibende Zeit", "noch").strip() for t in info if "Verbleibende" in t), "")
        price_text = (f"{int(yen):,} ¥".replace(",", ".") if yen is not None else "")
        if eur is not None:
            price_text += f" (≈ {euro(eur)})"
        out.append(Item("buyee", m.group(1), a.get_text(" ", strip=True), BUYEE + href, eur, price_text,
                        image if "spacer.gif" not in image else "", rest))
    return out


async def search(client: Client, platform: str, query: str, lo, hi) -> list[Item]:
    if platform == "vinted":
        return parse_vinted(await client.get(vinted_url(query, lo, hi)))
    return parse_kleinanzeigen(await client.get(ka_url(query, lo, hi)))
