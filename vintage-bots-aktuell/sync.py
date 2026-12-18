"""Shopify <-> Master-Sheet Abgleich (läuft als Dauerprozess, Intervall SYNC_INTERVAL_SECONDS).

1. Shopify-Bestellungen (bezahlt) -> Artikel im Sheet als verkauft buchen (Kanal "Shopify").
2. Verkaufte Artikel (auch im Laden gebucht) -> in Shopify archivieren.
3. Preis im Sheet geändert -> Preis in Shopify aktualisieren.
4. Status des Shopify-Produkts (Entwurf/Aktiv) -> Spalte "Shopify Status".
Meldungen gehen per Telegram an die erlaubten Nutzer (über den Verkaufs-Bot).
"""
import logging
import os
import time
from datetime import datetime

from dotenv import load_dotenv

load_dotenv()
logging.basicConfig(level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("sync")

import schema  # noqa: E402
import sheets  # noqa: E402
import shopify_api as sh  # noqa: E402

INTERVAL = int(os.getenv("SYNC_INTERVAL_SECONDS", "300"))
LOOKBACK_DAYS = int(os.getenv("SYNC_ORDER_DAYS", "14"))
TOKEN = (os.getenv("TELEGRAM_TOKEN_VERKAUF") or os.getenv("TELEGRAM_TOKEN_NEU")
         or os.getenv("TELEGRAM_TOKEN", ""))
ALLOWED = [int(x) for x in os.getenv("ALLOWED_USER_IDS", "").split(",") if x.strip()]
SOLD = "verkauft"
STATUS_MAP = {"DRAFT": "Entwurf", "ACTIVE": "Aktiv", "ARCHIVED": "Archiviert"}
REQUIRED = ["Artikelnummer", "Status", "Verkaufsdatum", "Verkaufspreis", "Verkaufskanal",
            "Verkauf-Transaktionsnr", "Soll-Verkaufspreis", "Shopify Produkt-ID", "Shopify Status"]
_warned: set = set()


def notify(text: str) -> None:
    if not TOKEN or not ALLOWED:
        return
    import httpx
    for uid in ALLOWED:
        try:
            httpx.post(f"https://api.telegram.org/bot{TOKEN}/sendMessage",
                       json={"chat_id": uid, "text": text}, timeout=20)
        except Exception:
            log.warning("Telegram-Benachrichtigung an %s fehlgeschlagen", uid)


def run_once() -> list:
    msgs: list = []
    values = sheets.all_values()
    if len(values) < 2:
        return msgs
    header = [h.strip() for h in values[0]]
    col = {h: i for i, h in enumerate(header) if h}
    missing = [c for c in REQUIRED if c not in col]
    if missing:
        log.error("Spalten fehlen im Sheet: %s", missing)
        return msgs

    def orig(n, name):
        r = values[n - 1]
        i = col[name]
        return r[i].strip() if i < len(r) else ""

    updates: dict = {}

    def get(n, name):
        return updates.get(n, {}).get(name, orig(n, name))

    def put(n, name, v):
        updates.setdefault(n, {})[name] = v

    def is_sold(n):
        return str(get(n, "Status")).lower() == SOLD or str(get(n, "Verkaufsdatum")) != ""

    rownums = range(2, len(values) + 1)
    by_sku = {orig(n, "Artikelnummer").upper(): n for n in rownums if orig(n, "Artikelnummer")}
    if "Alte Artikelnummer" in col:  # Altbestand: in Shopify steht oft noch die alte Nummer als SKU
        for n in rownums:
            alt = orig(n, "Alte Artikelnummer").upper()
            if alt:
                by_sku.setdefault(alt, n)

    # 1) Shopify-Bestellungen -> Sheet
    for order in sh.recent_paid_orders(LOOKBACK_DAYS):
        if order.get("cancelledAt"):
            continue
        when = (order.get("createdAt") or "")[:10] or sheets.today_iso()
        for li in order["lineItems"]["nodes"]:
            sku = (li.get("sku") or "").strip().upper()
            n = by_sku.get(sku)
            if not n:
                continue
            amount = schema.num(li["discountedTotalSet"]["shopMoney"]["amount"])
            if is_sold(n):
                if str(get(n, "Verkaufskanal")).lower() == "shopify":
                    continue
                key = (sku, order["name"])
                if key not in _warned:
                    _warned.add(key)
                    msgs.append(f"⚠️ {sku} wurde in Shopify verkauft ({order['name']}), steht im Sheet aber "
                                f"schon als verkauft ({get(n, 'Verkaufskanal') or '?'}). Bitte prüfen: "
                                "Doppelverkauf?")
                continue
            put(n, "Status", "Verkauft")
            put(n, "Verkaufsdatum", when)
            put(n, "Verkaufspreis", amount)
            put(n, "Verkaufskanal", "Shopify")
            put(n, "Verkauf-Transaktionsnr", order["name"])
            msgs.append(f"🛍 Shopify-Verkauf: {sku} für {amount:.2f} € ({order['name']})".replace(".", ",", 1)
                        if amount is not None else f"🛍 Shopify-Verkauf: {sku} ({order['name']})")

    # 2) + 3) + 4) Sheet -> Shopify
    cands = [n for n in rownums if orig(n, "Shopify Produkt-ID")
             and not (is_sold(n) and orig(n, "Shopify Status").lower() == SOLD)]
    if cands:
        products = sh.fetch_products([orig(n, "Shopify Produkt-ID") for n in cands])
        for n in cands:
            pid = orig(n, "Shopify Produkt-ID")
            prod = products.get(pid)
            sku = orig(n, "Artikelnummer")
            if not prod:
                key = ("missing", pid)
                if key not in _warned:
                    _warned.add(key)
                    msgs.append(f"⚠️ Shopify-Produkt zu {sku} nicht gefunden (gelöscht?). Spalte "
                                "„Shopify Produkt-ID“ im Sheet prüfen.")
                continue
            try:
                if is_sold(n):
                    if prod["status"] != "ARCHIVED":
                        sh.archive_product(pid)
                        msgs.append(f"📦 {sku} in Shopify archiviert (verkauft).")
                    put(n, "Shopify Status", "Verkauft")
                    continue
                variant = (prod.get("variants") or {}).get("nodes") or []
                want = schema.num(get(n, "Soll-Verkaufspreis"))
                have = schema.num(variant[0]["price"]) if variant else None
                if variant and want is not None and have is not None and abs(want - have) > 0.004:
                    sh.update_price(pid, variant[0]["id"], want)
                    msgs.append(f"💶 Preis {sku} in Shopify auf {want:.2f} € gesetzt.".replace(".", ",", 1))
                label = STATUS_MAP.get(prod["status"])
                if label and label != orig(n, "Shopify Status"):
                    put(n, "Shopify Status", label)
            except Exception:
                log.exception("Abgleich für %s fehlgeschlagen", sku)

    if updates:
        sheets.update_many(updates)
    return msgs


def main():
    missing = sheets.missing_columns()
    if missing:
        raise SystemExit(f"Im Sheet fehlen Spalten: {', '.join(missing)}. Hast du setup_sheet.py ausgeführt?")
    log.info("Sync läuft alle %s Sekunden", INTERVAL)
    while True:
        try:
            for m in run_once():
                log.info(m)
                notify(m)
        except Exception:
            log.exception("Sync-Lauf fehlgeschlagen")
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()
