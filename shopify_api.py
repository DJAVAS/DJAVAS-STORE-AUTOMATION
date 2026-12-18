"""Schmaler Shopify-Client (GraphQL Admin API, Dev-Dashboard-App mit Client-Credentials-Token)."""
import logging
import os
import time

import httpx
from dotenv import load_dotenv

load_dotenv()
log = logging.getLogger("shopify")

SHOP = os.environ["SHOPIFY_SHOP"].strip().replace("https://", "").rstrip("/")
CLIENT_ID = os.environ["SHOPIFY_CLIENT_ID"]
CLIENT_SECRET = os.environ["SHOPIFY_CLIENT_SECRET"]
API_VERSION = os.getenv("SHOPIFY_API_VERSION", "2026-10")
LOCATION_ID = os.getenv("SHOPIFY_LOCATION_ID", "").strip()
VENDOR_FALLBACK = os.getenv("SHOPIFY_VENDOR", "Vintage")

_http = httpx.Client(timeout=60)
_token = {"value": None, "exp": 0.0}
_loc = {"id": None}


def _get_token(force: bool = False) -> str:
    if not force and _token["value"] and time.time() < _token["exp"] - 120:
        return _token["value"]
    r = _http.post(f"https://{SHOP}/admin/oauth/access_token", data={
        "grant_type": "client_credentials", "client_id": CLIENT_ID, "client_secret": CLIENT_SECRET})
    r.raise_for_status()
    j = r.json()
    _token["value"] = j["access_token"]
    _token["exp"] = time.time() + int(j.get("expires_in", 82800))
    return _token["value"]


def gql(query: str, variables: dict | None = None, _retry: bool = True) -> dict:
    r = _http.post(f"https://{SHOP}/admin/api/{API_VERSION}/graphql.json",
                   headers={"X-Shopify-Access-Token": _get_token()},
                   json={"query": query, "variables": variables or {}})
    if r.status_code == 401 and _retry:
        _get_token(force=True)
        return gql(query, variables, False)
    r.raise_for_status()
    j = r.json()
    if j.get("errors"):
        raise RuntimeError(f"Shopify GraphQL: {j['errors']}")
    return j["data"]


def _check(payload: dict, name: str) -> dict:
    errs = payload[name].get("userErrors") or []
    if errs:
        raise RuntimeError(f"Shopify {name}: {errs}")
    return payload[name]


def get_location_id() -> str:
    if LOCATION_ID:
        return LOCATION_ID if LOCATION_ID.startswith("gid://") else f"gid://shopify/Location/{LOCATION_ID}"
    if _loc["id"]:
        return _loc["id"]
    data = gql("{ locations(first: 10) { nodes { id name isActive } } }")
    nodes = [n for n in data["locations"]["nodes"] if n.get("isActive", True)]
    if not nodes:
        raise RuntimeError("Keine aktive Shopify-Location gefunden")
    _loc["id"] = nodes[0]["id"]
    log.info("Verwende Shopify-Location %s (%s)", nodes[0]["name"], nodes[0]["id"])
    return _loc["id"]


def upload_image(data: bytes, filename: str) -> str:
    """Lädt ein Bild per Staged Upload hoch und gibt die resourceUrl zurück."""
    q = """mutation($input: [StagedUploadInput!]!) {
      stagedUploadsCreate(input: $input) {
        stagedTargets { url resourceUrl parameters { name value } }
        userErrors { field message } } }"""
    res = gql(q, {"input": [{"filename": filename, "mimeType": "image/jpeg",
                             "httpMethod": "POST", "resource": "IMAGE"}]})
    target = _check(res, "stagedUploadsCreate")["stagedTargets"][0]
    r = _http.post(target["url"], data={p["name"]: p["value"] for p in target["parameters"]},
                   files={"file": (filename, data, "image/jpeg")})
    r.raise_for_status()
    return target["resourceUrl"]


_PRODUCT_SET = """mutation($input: ProductSetInput!, $synchronous: Boolean!) {
  productSet(synchronous: $synchronous, input: $input) {
    product { id handle }
    userErrors { field message } } }"""


def create_product(article: str, d: dict, price: float, image_urls: list) -> str:
    """Legt das Unikat als ENTWURF an (Bestand 1, SKU = Artikelnummer). Gibt die Produkt-GID zurück."""
    size = (d.get("groesse") or "Einheitsgröße").strip()
    title = d["titel"]
    inp = {
        "title": title,
        "descriptionHtml": d.get("beschreibung_html") or "",
        "vendor": d.get("brand") or VENDOR_FALLBACK,
        "productType": d.get("produkttyp") or "",
        "tags": d.get("tags") or [],
        "status": "DRAFT",
        "productOptions": [{"name": "Größe", "values": [{"name": size}]}],
        "variants": [{
            "optionValues": [{"optionName": "Größe", "name": size}],
            "price": f"{price:.2f}",
            "sku": article,
            "inventoryItem": {"tracked": True},
            "inventoryQuantities": [{"locationId": get_location_id(), "name": "available", "quantity": 1}],
        }],
        "files": [{"originalSource": u, "alt": title, "contentType": "IMAGE"} for u in image_urls],
    }
    res = gql(_PRODUCT_SET, {"synchronous": True, "input": inp})
    return _check(res, "productSet")["product"]["id"]


def list_collections() -> list:
    """Alle Kollektionen: [{id, title, smart, rules: [(column, relation, condition)], disjunctive}]."""
    q = """query($after: String) { collections(first: 100, after: $after, sortKey: TITLE) {
      pageInfo { hasNextPage endCursor }
      nodes { id title ruleSet { appliedDisjunctively rules { column relation condition } } } } }"""
    out, after = [], None
    while True:
        data = gql(q, {"after": after})["collections"]
        for n in data["nodes"]:
            rs = n.get("ruleSet")
            out.append({"id": n["id"], "title": n["title"], "smart": bool(rs),
                        "disjunctive": bool(rs and rs.get("appliedDisjunctively")),
                        "rules": [(r["column"], r["relation"], r["condition"]) for r in (rs or {}).get("rules", [])]})
        if not data["pageInfo"]["hasNextPage"]:
            return out
        after = data["pageInfo"]["endCursor"]


def collection_plan(c: dict) -> dict:
    """Was muss am Produkt gesetzt werden, damit es in der Kollektion landet?
    Manuell: Produkt nach dem Anlegen hinzufügen. Automatisch: Tag / Produkttyp / Hersteller passend setzen.
    Gibt {manual: bool, tags: [], type: str|None, vendor: str|None, warn: str|None} zurück."""
    plan = {"manual": False, "tags": [], "type": None, "vendor": None, "warn": None}
    if not c["smart"]:
        plan["manual"] = True
        return plan
    usable, other = [], []
    for col, rel, cond in c["rules"]:
        (usable if col in ("TAG", "TYPE", "VENDOR") and rel == "EQUALS" else other).append((col, cond))
    if c["disjunctive"]:          # ODER-Regeln: eine passende reicht
        usable, other = usable[:1], []
    for col, cond in usable:
        if col == "TAG":
            plan["tags"].append(cond)
        elif col == "TYPE":
            plan["type"] = cond
        else:
            plan["vendor"] = cond
    if other or not usable:
        plan["warn"] = (f"„{c['title']}“ ist automatisch mit Bedingungen, die ich nicht setzen kann "
                        "(z. B. Preis/Titel). Bitte in Shopify prüfen, ob das Produkt dort auftaucht.")
    return plan


def add_to_collection(collection_id: str, product_id: str) -> None:
    q = """mutation($id: ID!, $p: [ID!]!) { collectionAddProducts(id: $id, productIds: $p) {
      userErrors { field message } } }"""
    _check(gql(q, {"id": collection_id, "p": [product_id]}), "collectionAddProducts")


def admin_link(product_gid: str) -> str:
    return f"https://admin.shopify.com/store/{SHOP.split('.')[0]}/products/{product_gid.rsplit('/', 1)[-1]}"


def fetch_products(ids: list) -> dict:
    """{gid: {id, status, variants:[{id, price}]} oder None, wenn nicht gefunden}"""
    q = """query($ids: [ID!]!) { nodes(ids: $ids) { ... on Product {
      id title status variants(first: 1) { nodes { id price } } } } }"""
    out = {}
    for i in range(0, len(ids), 100):
        chunk = ids[i:i + 100]
        for pid, node in zip(chunk, gql(q, {"ids": chunk})["nodes"]):
            out[pid] = node
    return out


def find_by_sku(sku: str) -> list:
    """Produkte, deren Variante genau diese SKU hat: [{id, title, status}]."""
    sku = sku.strip().replace('"', "")
    q = """query($q: String!) { productVariants(first: 10, query: $q) {
      nodes { sku product { id title status } } } }"""
    out, seen = [], set()
    for n in gql(q, {"q": f'sku:"{sku}"'})["productVariants"]["nodes"]:
        p = n["product"]
        if (n.get("sku") or "").strip().lower() == sku.lower() and p["id"] not in seen:
            seen.add(p["id"])
            out.append({"id": p["id"], "title": p["title"], "status": p["status"]})
    return out


def update_price(product_id: str, variant_id: str, price: float) -> None:
    q = """mutation($pid: ID!, $v: [ProductVariantsBulkInput!]!) {
      productVariantsBulkUpdate(productId: $pid, variants: $v) { userErrors { field message } } }"""
    _check(gql(q, {"pid": product_id, "v": [{"id": variant_id, "price": f"{price:.2f}"}]}),
           "productVariantsBulkUpdate")


def archive_product(product_id: str) -> None:
    q = """mutation($product: ProductUpdateInput!) {
      productUpdate(product: $product) { product { id status } userErrors { field message } } }"""
    _check(gql(q, {"product": {"id": product_id, "status": "ARCHIVED"}}), "productUpdate")


def recent_paid_orders(days: int) -> list:
    from datetime import date, timedelta
    since = (date.today() - timedelta(days=days)).isoformat()
    q = """query($q: String!) { orders(first: 100, query: $q, sortKey: CREATED_AT, reverse: true) {
      nodes { name createdAt cancelledAt
        lineItems(first: 20) { nodes { sku quantity
          discountedTotalSet { shopMoney { amount } } } } } } }"""
    return gql(q, {"q": f"created_at:>={since} financial_status:paid"})["orders"]["nodes"]
