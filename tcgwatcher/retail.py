"""Retailer monitor (fase 3a): price / availability / pre-order status of sealed product at EU web shops.

Strategy per shop (config/retailers.yaml):
  shopify  → <collection>/products.json (public JSON: title, handle, variants[].available, price)
  woo      → /wp-json/wc/store/v1/products?search=<q> (public Store API: prices, is_in_stock, is_purchasable)
  generic  → category HTML: links that look like Fusion World products; product HTML: OG price + status keywords
Each fetched product becomes a row in data/retail/<day>.json; data/state/retail.json keeps the last known status
per product URL so transitions (sold_out → in_stock, new listing, price drop) become alerts.
All fetched content is untrusted data: we only extract numbers and a few keywords from it.
"""
import datetime as dt
import html
import json
import logging
import re
import time
from urllib.parse import urljoin, urlparse
import requests
import yaml
from . import store, CONFIG, USER_AGENT

log = logging.getLogger("tcgwatcher.retail")

# Only Bandai's NARUTO CARD GAME (launch June 2027) is tracked. Naruto Mythos TCG (Cicaboom), Kayou's Heaven Scroll and
# other licensed Naruto card lines are different games and never produce a message (owner, 2026-11-18 and 2026-11-23).
NOT_BANDAI_NARUTO = re.compile(r"(mythos|cicaboom|kayou|heaven\s*scroll|konoha\s*shid[oō]|shinobi\s*shiren|ninja\s*card|boruto)", re.I)
MATCH = re.compile(r"(fb\s?-?\d{2}|fs\s?-?\d{2}|sb\s?-?\d{2}|st\s?-?\d{2}|fusion[\s-]?world|dragon[\s-]?ball|naruto|riftbound|league of legends|UE17BT|union[\s-]?arena.*solo[\s-]?level|solo[\s-]?level.*union[\s-]?arena)", re.I)
# Launch products: nothing is out before June 2027, so an orderable one is a pre-order whatever the title says.
NARUTO_UNRELEASED = re.compile(r"(NT-?\s?01|ST-?\s?0[123]|DP-?\s?01)", re.I)


def naruto_band(title, kind, price, bands, case_n=12):
    """(verdict, worth a message) for a Bandai Naruto pre-order. Guide prices from config (alerts.yaml `naruto_preorder`);
    products without a guide price (Limited Starter Set, playmat …) always count."""
    t = title or ""
    if re.search(r"NT-?\s?\d{2}", t, re.I) and not re.search(r"(double\s*pack|\bdeck\b)", t, re.I) and price >= 60:
        kind = "case" if price >= 600 or re.search(r"\bcase\b", t, re.I) else "box"      # '[NT-01] [ENG]' without the word box
    key = ("double_pack" if re.search(r"(double\s*pack|DP-?\s?01)", t, re.I)
           else None if re.search(r"(limited|starter\s*set)", t, re.I)
           else "box" if kind in ("box", "case") else "deck" if kind == "deck" else None)
    b = (bands or {}).get(key)
    if not b:
        return "Nog geen richtprijs voor dit product", True
    per = price / case_n if kind == "case" else price
    each = f" (€{per:.0f} per box)" if kind == "case" else ""
    if per <= b["good"]:
        return f"✅ Goede prijs{each}: richtprijs ≤ €{b['good']}", True
    if per <= b["max"]:
        return f"🟠 Kan, maar niet goedkoop{each}: goed is ≤ €{b['good']}, maximum €{b['max']}", True
    return f"⛔ Te duur{each}: maximum €{b['max']}", False


# Riftbound sets carry no code in shop titles: name → our set code (TCGplayer abbreviations)
RIFT_SETS = {"origins": "OGN", "spiritforged": "SFD", "unleashed": "UNL", "vendetta": "VEN", "radiance": "RAD", "legacy": "LGC"}


def set_code_of(title, url=""):
    """Set code from a product title/url: Dragon Ball codes (FB10, BT26 …) or a Riftbound set name."""
    hay = f"{title or ''} {url or ''}"
    m = re.search(r"\b(FB|SB|ST|FS|BT|BE|SD|EB)\s?-?(\d{2})\b", hay, re.I)
    if m:
        return f"{m.group(1).upper()}{m.group(2)}"
    m = re.search(r"\bB\s?-?(\d{2})\b", hay, re.I)             # Masters shops write 'B32' / '[B31]' for BT32 / BT31
    if m and re.search(r"(dragon\s*ball|masters|zenkai|ultra.?bout)", hay, re.I):
        return f"BT{m.group(1)}"
    if re.search(r"(riftbound|league of legends)", hay, re.I):
        for name, code in RIFT_SETS.items():
            if re.search(r"\b" + name + r"\b", hay, re.I):
                return code
    return None
BOX = re.compile(r"(booster\s*box|display|booster\s*display|case|starter\s*deck|box)", re.I)
SOLD = re.compile(r"(uitverkocht|sold\s*out|ausverkauft|esaurito|agotado|épuisé|niet\s*(meer\s*)?(op\s*voorraad|leverbaar)|nicht\s*(mehr\s*)?verfügbar|out\s*of\s*stock|non\s*disponibile)", re.I)
PRE = re.compile(r"(pre-?\s?order|voorverkoop|vorbestell|pr[ée]-?commande|preordine|pre-?venta|coming\s*soon|binnenkort)", re.I)
INSTOCK = re.compile(r"(op\s*voorraad|in\s*stock|auf\s*lager|disponibile|en\s*stock|add\s*to\s*cart|in\s*winkelwagen|in\s*den\s*warenkorb)", re.I)
PRICE_META = re.compile(r'property="(?:product:price:amount|og:price:amount)"\s+content="([\d.,]+)"|content="([\d.,]+)"\s+property="(?:product:price:amount|og:price:amount)"', re.I)
KIND_BOX = re.compile(r"(booster\s*box|\bdisplay\b|bo[iî]te de 2\d|box of 2\d|\bbox\b|\bboxes\b|\bcaja\b)", re.I)
KIND_CASE = re.compile(r"\bcase\b", re.I)
KIND_SINGLE = re.compile(r"(\b(FB|SB|ST|FS|BT|BE|SD|EB)\d{2}-\d{3}[a-z]?\b|\b\d{3}[a-z*]?/\d{3}\b)", re.I)   # a card number: a single card, never sealed
KIND_DECK = re.compile(r"(starter|\bdeck\b)", re.I)
KIND_PACK = re.compile(r"(booster\s*pack|\bpacks?\b|sleeved|blister|\bbooster\b)", re.I)
KIND_OTHER = re.compile(r"(sleeves?\b|playmat|promo|binder|bundle|lot\b|collector'?s?\b|\b[A-Z]{1,2}\d{2}-C\b|mystery|pre-?release"
                        r"|proving grounds|jumbo|\bkit\b|gift box|box set|vault|showdown|chin[oe]s?e?\b|\bchino\b|acrylic|card\s*case|deck\s*case|storage)", re.I)   # not a booster box
# English market only: Japanese-language product is a different market (and much cheaper) → never a box/case for us
LANG_JP = re.compile(r"(\[\s*j[ap]\s*\]|\bjp\b|japan(ese|isch|s)?\b|\bjap\b|日本|-jp(-|$)|\(jp\))", re.I)


def kind_with_price(title, url, price):
    """Shops call a box 'Booster' (NL) or a pack 'Box' (IT): let the price break the tie."""
    k = kind_of(title, url)
    if price:
        if k == "pack" and price >= 60:
            return "box"
        if k == "box" and price < 25:
            return "pack"
    return k


def kind_of(title, url=""):
    """Classify a listing from its title (URL only as fallback). Order matters: accessories → case → deck → pack → box."""
    t = title or ""
    if not t.strip():
        t = url.rsplit("/", 1)[-1].replace("-", " ")
    if KIND_OTHER.search(t) or LANG_JP.search(t) or LANG_JP.search(url.rstrip("/").rsplit("/", 1)[-1]):
        return "other"
    if KIND_SINGLE.search(t) and not re.search(r"(booster\s*box|display|\bcase\b|\bbox\b)\s*$", t, re.I):
        return "other"                       # 'Ginyu SB02-049 C … Manga Booster 02 EN' is a single card (Break the Case lists them per set)
    if KIND_CASE.search(t):
        return "case"
    if KIND_DECK.search(t):
        return "deck"
    if KIND_BOX.search(t):
        return "box"
    if KIND_PACK.search(t):
        return "pack"
    slug = url.rstrip("/").rsplit("/", 1)[-1].replace("-", " ")
    if slug and slug != t:          # title without a product word ('FB12 Reach the God (ENG)'): let the URL slug decide
        return kind_of(slug)
    return "other"


BUY_BTN = re.compile(r"<button\b([^>]*(?:add[-_ ]?to[-_ ]?cart|cart[-_]?btn|buy|acquista|kopen|warenkorb|panier|carrito)[^>]*)>(.*?)</button>", re.I | re.S)
PRICE_TXT = re.compile(r"(?:€|EUR|£)\s?(\d{1,4}(?:[.,]\d{3})*(?:[.,]\d{2})?)|(\d{1,4}(?:[.,]\d{2}))\s?(?:€|EUR)")


def load_retailers():
    with open(CONFIG / "retailers.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


class Http:
    def __init__(self, sleep=1.0):
        self.s = requests.Session()
        self.s.headers.update({"User-Agent": USER_AGENT, "Accept-Language": "nl,en;q=0.8,de;q=0.6"})
        self.sleep = sleep

    def get(self, url, json_=False):
        try:
            r = self.s.get(url, timeout=40)
            time.sleep(self.sleep)
            if r.status_code != 200:
                return None, f"http {r.status_code}"
            return (r.json() if json_ else r.text), None
        except Exception as e:  # noqa: BLE001
            return None, f"error {type(e).__name__}"


def _num(s):
    if s is None:
        return None
    s = str(s).strip().replace(" ", "")
    if re.match(r"^\d{1,3}(\.\d{3})+(,\d{2})?$", s):      # 1.234,56
        s = s.replace(".", "").replace(",", ".")
    elif re.match(r"^\d+,\d{2}$", s):                       # 134,99
        s = s.replace(",", ".")
    else:
        s = s.replace(",", "")
    try:
        return round(float(s), 2)
    except ValueError:
        return None


NOTIFY = re.compile(r"(benachrichtige mich|notify me|e-?mail me when|houd mij op de hoogte|laat het me weten|avvisami|avísame|prévenez-moi|back in stock notification)", re.I)


def status_from_text(text):
    t = text[:200000]
    if NOTIFY.search(t):                      # 'notify me when available' form = the shop itself says: not buyable now
        return "sold_out"
    if SOLD.search(t) and not INSTOCK.search(t):
        return "sold_out"
    so, ins = SOLD.search(t), INSTOCK.search(t)
    if so and ins and so.start() < ins.start():   # product's own 'sold out' comes before the related products' 'add to cart'
        return "sold_out"
    if PRE.search(t):
        return "preorder"
    if INSTOCK.search(t):
        return "in_stock"
    if SOLD.search(t):
        return "sold_out"
    return "unknown"


# --- platform extractors -------------------------------------------------------------------------
def shopify_naruto(http, retailer):
    """Shopify's public product search for 'naruto card game': finds launch products wherever the shop files them.
    The Dragon Ball collections polled above never contain them (missed the December 2026 pre-orders)."""
    origin = "{0.scheme}://{0.netloc}".format(urlparse(retailer["category"]))
    data, err = http.get(f"{origin}/search/suggest.json?q=naruto%20card%20game&resources[type]=product&resources[limit]=10", json_=True)
    if not isinstance(data, dict):
        return [], err or "no search"
    rows = []
    for p in (((data.get("resources") or {}).get("results") or {}).get("products") or []):
        title, handle = p.get("title", ""), p.get("handle")
        if not handle or not re.search(r"naruto", title, re.I):
            continue
        status = "sold_out"
        if p.get("available"):
            status = "preorder" if PRE.search(title + " " + " ".join(p.get("tags") or [])) or NARUTO_UNRELEASED.search(title) else "in_stock"
        rows.append(_row(retailer, f"{origin}/products/{handle}", title, _num(p["price"]) if p.get("price") else None, status, "shopify"))
    return rows, None


def shopify_solo(http, retailer):
    """Union Arena's Solo Leveling through the same public product search."""
    from .boxwatch import is_solo
    origin = "{0.scheme}://{0.netloc}".format(urlparse(retailer["category"]))
    data, _ = http.get(f"{origin}/search/suggest.json?q=union%20arena%20solo%20leveling&resources[type]=product&resources[limit]=10", json_=True)
    rows = []
    for p in ((((data if isinstance(data, dict) else {}).get("resources") or {}).get("results") or {}).get("products") or []):
        title, handle = p.get("title", ""), p.get("handle")
        if handle and is_solo(title):
            status = "sold_out" if not p.get("available") else "preorder" if PRE.search(title + " " + " ".join(p.get("tags") or [])) else "in_stock"
            rows.append(_row(retailer, f"{origin}/products/{handle}", title, _num(p["price"]) if p.get("price") else None, status, "shopify"))
    return rows


def _dutch_prices(http, retailer):
    """Shopify quotes in the visitor's country; our Action runs in the US (Team-Samuringer: €24.99 came back as 28, dollars
    without a sign, 2026-12-27). Ask for the Netherlands and verify the currency. Returns an error text or None."""
    if retailer.get("currency", "EUR") != "EUR":
        return None
    u = urlparse(retailer["category"])
    if hasattr(http, "s"):
        for k, v in (("localization", "NL"), ("cart_currency", "EUR")):
            http.s.cookies.set(k, v, domain=u.netloc)
    cart, _ = http.get(f"{u.scheme}://{u.netloc}/cart.js", json_=True)
    cur = cart.get("currency") if isinstance(cart, dict) else None
    want = retailer.get("charges", "EUR")
    return f"prices in {cur}, not {want}" if cur and cur != want else None


def shopify_collection(http, retailer):
    wrong = _dutch_prices(http, retailer)
    if wrong:
        return None, wrong
    if retailer.get("charges"):                    # EU shop that only charges its own currency (Aquitaz: SEK) → prices stored in €
        from .fx import to_eur
        rate = to_eur(retailer["charges"])
        if not rate:
            return None, f"no {retailer['charges']} rate"
        retailer = dict(retailer, _fx=rate)
    rows, err = shopify_naruto(http, retailer)
    rows += shopify_solo(http, retailer)
    if retailer.get("naruto_only"):
        return (rows, None) if rows or not err else (None, err)
    err, known = None, {r["url"] for r in rows}
    for cat in [retailer["category"]] + list(retailer.get("categories") or []):
        got, e = _shopify_one(http, dict(retailer, category=cat))
        if got:
            rows += [x for x in got if x["url"] not in known]
        err = err or e
    return (rows, None) if rows else (None, err)


def _shopify_one(http, retailer):
    base = retailer["category"].split("?")[0].rstrip("/")
    m = re.match(r"^(https?://[^/]+(?:/[a-z]{2}(?:-[a-z]{2})?)?/collections/[^/]+)", base, re.I)
    if m:
        base = m.group(1)
    rows = []
    for page in (1, 2):
        data, err = http.get(f"{base}/products.json?limit=250&page={page}", json_=True)
        if not isinstance(data, dict) or not data.get("products"):
            if page == 1:
                return None, err or "not shopify"
            break
        origin = "{0.scheme}://{0.netloc}".format(urlparse(base))
        for p in data["products"]:
            title = p.get("title", "")
            if not MATCH.search(title):
                continue
            avail = any(v.get("available") for v in p.get("variants", []))
            prices = [_num(v.get("price")) for v in p.get("variants", []) if v.get("price")]
            url = f"{origin}/products/{p.get('handle')}"
            status = "in_stock" if avail else "sold_out"
            if avail and PRE.search(title + " " + (p.get("tags") and " ".join(p["tags"]) or "")):
                status = "preorder"
            rows.append(_row(retailer, url, title, min(prices) if prices else None, status, "shopify"))
        if len(data["products"]) < 250:
            break
    return rows, None


def woo_store(http, retailer):
    origin = "{0.scheme}://{0.netloc}".format(urlparse(retailer["category"]))
    rows = []
    seen = set()
    for q in ("fusion world", "dragon ball", "naruto", "riftbound", "solo leveling"):
        data, err = http.get(f"{origin}/wp-json/wc/store/v1/products?search={q.replace(' ', '%20')}&per_page=100", json_=True)
        if not isinstance(data, list):
            if err and q == "fusion world":
                return None, err
            continue
        for p in data:
            url = p.get("permalink") or ""
            if url in seen or not MATCH.search(p.get("name", "")):
                continue
            seen.add(url)
            pr = p.get("prices") or {}
            minor = int(pr.get("currency_minor_unit", 2))
            price = _num(pr.get("price")) / (10 ** minor) if pr.get("price") else None
            if p.get("is_in_stock") and p.get("is_purchasable"):
                status = "preorder" if PRE.search(p.get("name", "") + " " + str(p.get("short_description", ""))) else "in_stock"
            else:
                status = "sold_out"
            rows.append(_row(retailer, url, html.unescape(p.get("name", "")), price, status, "woo"))
    return rows, None


def generic_category(http, retailer):
    text, err = http.get(retailer["category"])
    if text is None:
        return None, err
    base = retailer["category"]
    links = {}
    for m in re.finditer(r'<a\s[^>]*href="([^"#]+)"[^>]*>(.*?)</a>', text, re.I | re.S):
        href, inner = m.group(1), re.sub(r"<[^>]+>", " ", m.group(2))
        url = urljoin(base, html.unescape(href))
        if urlparse(url).netloc != urlparse(base).netloc:
            continue
        label = html.unescape(" ".join(inner.split()))[:160]
        hay = label + " " + url
        if MATCH.search(hay) and BOX.search(hay) and url != base:
            links.setdefault(url, label)
    rows = []
    for url, label in list(links.items())[:40]:
        rows.append(_row(retailer, url, label or url, None, "unknown", "generic-category"))
    return rows, None


def generic_product(http, row, retailer=None):
    text, err = http.get(row["url"])
    if text is None:
        row["error"] = err
        return row
    m = PRICE_META.search(text)
    price = _num(m.group(1) or m.group(2)) if m else None
    if price is None:
        m = PRICE_TXT.search(re.sub(r"<[^>]+>", " ", text))
        price = _num(m.group(1) or m.group(2)) if m else None
    t = re.search(r"<title>(.*?)</title>", text, re.I | re.S)
    if t and (not row.get("title") or row["title"] == row["url"]):
        row["title"] = html.unescape(" ".join(t.group(1).split()))[:160]
    mult = (retailer or {}).get("price_multiplier")
    price = None if (price is not None and price <= 0) else price
    row["price"] = round(price * mult, 2) if (price is not None and mult) else price
    av = re.search(r'(?:product:availability|og:availability)"\s+content="([^"]+)"|"availability"\s*:\s*"(?:https?://schema\.org/)?(\w+)"', text, re.I)
    val = ((av.group(1) or av.group(2)) if av else "").lower()
    if "instock" in val or val == "in stock":
        row["status"] = "in_stock"
    elif "preorder" in val or "pre-order" in val:
        row["status"] = "preorder"
    elif "outofstock" in val or "out of stock" in val or "soldout" in val:
        row["status"] = "sold_out"
    else:
        row["status"] = status_from_text(re.sub(r"<script.*?</script>|<style.*?</style>|<nav.*?</nav>|<header.*?</header>|<footer.*?</footer>", " ", text, flags=re.S | re.I))
    # The buy button is the truth: a shop can keep schema.org 'PreOrder' while the button says 'Out of stock' (Ony TCG FB11).
    for attrs, inner in BUY_BTN.findall(text):
        label = re.sub(r"<[^>]+>", " ", inner)
        if re.search(r"\bdisabled\b", attrs, re.I) or SOLD.search(label):
            row["status"] = "sold_out"
            break
    ot = re.search(r'property="og:title"\s+content="([^"]+)"', text, re.I)
    if ot:
        row["title"] = html.unescape(ot.group(1))[:160]
    row["source"] = "generic-product"
    row["kind"] = kind_with_price(row.get("title") or "", row["url"], row.get("price"))
    return row


def _row(retailer, url, title, price, status, source):
    mult = retailer.get("price_multiplier")          # e.g. 1.21 when a shop exposes ex-VAT prices in meta tags
    if price is not None and mult and source.startswith("generic"):
        price = round(price * mult, 2)
    if price is not None and retailer.get("_fx"):
        price = round(price * retailer["_fx"], 2)
    return {"retailer": retailer["id"], "country": retailer.get("country"), "url": url, "title": title,
            "price": price, "currency": retailer.get("currency", "EUR"), "status": status, "source": source,
            "kind": kind_with_price(title or "", url, price)}


# --- orchestration -------------------------------------------------------------------------------
def run(day=None, http=None, retailer_ids=None):
    cfg = load_retailers()
    http = http or Http()
    day = day or dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
    now = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    rows, errors = [], {}
    for r in cfg["retailers"]:
        if retailer_ids and r["id"] not in retailer_ids:
            continue
        if not r.get("category") or (r.get("enabled", True) is False and not retailer_ids):
            continue          # an explicit selection (CLI/tests) may still poll a disabled shop
        platform = r.get("platform", "auto")
        got, err = None, None
        if platform in ("shopify", "auto"):
            got, err = shopify_collection(http, r)
            if err and "not EUR" in err:
                errors[r["id"]] = err          # never store or report a price in another currency
                log.warning("%s: %s", r["id"], err)
                continue
        if not got and platform in ("woo", "auto"):
            got, err = woo_store(http, r)
        if not got:
            got, err = generic_category(http, r)
            if got:
                got = [generic_product(http, x, r) for x in got[:15]]   # bounded per shop
        if got is None:
            errors[r["id"]] = err or "no data"
            log.warning("%s: %s", r["id"], err)
            continue
        for x in got:
            x["fetched_at"] = now
            x["trusted"] = bool(r.get("enabled", True)) and r.get("trust") != "C" and not x.get("source", "").startswith("generic")
        rows.extend(got)
        log.info("%s: %d products (%s)", r["id"], len(got), got[0]["source"] if got else "-")
    doc = {"day": day, "fetched_at": now, "errors": errors, "results": rows}
    path = store.DATA / "retail" / f"{day}.json"
    prev = store.read_json(path, {"results": []})
    # append-only within a day: keep earlier fetches of the same day, newest observation per url wins in state
    doc["results"] = prev.get("results", []) + rows
    store.write_json(path, doc)
    transitions = update_state(rows, now, succeeded={r["retailer"] for r in rows})
    return {"day": day, "rows": len(rows), "errors": errors, "transitions": transitions}


def update_state(rows, now, succeeded=()):
    state = store.read_json(store.state_path("retail"), {"products": {}})
    prods = state["products"]
    seen_urls = {r["url"] for r in rows}
    for url in [u for u, p in prods.items() if p["retailer"] in succeeded and u not in seen_urls
                and not re.search(r"(naruto|solo\s*level)", p.get("title") or "", re.I)]:   # found by search: one failed search must not re-alert it
        prods.pop(url)          # listing disappeared from a shop that answered → drop (no alert; sold_out is the signal)
    transitions = []
    for r in rows:
        key = r["url"]
        old = prods.get(key)
        new = {"retailer": r["retailer"], "title": r["title"], "price": r["price"], "status": r["status"], "seen": now, "product_kind": r.get("kind"),
               "trusted": r.get("trusted", False),
               "first_seen": old["first_seen"] if old else now,
               "price_obs": ((old.get("price_obs") or 1) + 1) if old and old.get("price") == r["price"] else 1}   # how often this price was seen
        if old is None:
            transitions.append({"kind": "new_listing", **new, "url": key})
        else:
            if old["status"] != new["status"] and new["status"] != "unknown":
                transitions.append({"kind": f"{old['status']}->{new['status']}", "old_price": old.get("price"), **new, "url": key})
            elif old.get("price") and new["price"] and new["price"] < old["price"] * 0.9 and (old.get("price_obs") or 1) >= 2:
                transitions.append({"kind": "price_drop", "old_price": old["price"], **new, "url": key})
            elif old.get("price") and new["price"] and new["price"] > old["price"] * 1.1:
                transitions.append({"kind": "price_rise", "old_price": old["price"], **new, "url": key})
        prods[key] = new
    store.write_json(store.state_path("retail"), state, compact=False)
    return transitions


KIND_TEXT = {
    "new_listing": "🆕 nieuw gelist",
    "sold_out->in_stock": "✅ terug op voorraad",
    "sold_out->preorder": "🟡 pre-order open",
    "unknown->in_stock": "✅ op voorraad",
    "unknown->preorder": "🟡 pre-order open",
    "in_stock->sold_out": "⛔ uitverkocht",
    "preorder->sold_out": "⛔ pre-order dicht / uitverkocht",
    "preorder->in_stock": "✅ geleverd, op voorraad",
    "price_drop": "📉 prijs omlaag",
    "price_rise": "📈 prijs omhoog",
}


TRUST = {"A": "🟢 betrouwbare winkel", "B": "🟡 kleine winkel: max 1 box, betaal met kopersbescherming"}


def _normal_box(latest, gid, n=4):
    """Median best buy price of the game's last n settled booster sets: what a box normally costs once it is out."""
    sets = [s for s in ((latest or {}).get("games", {}).get(gid) or {}).get("sets", [])
            if (s.get("best_buy") or {}).get("price") and not set(s.get("flags") or []) & {"young", "presale", "no_cards", "manga", "story", "thin"}]
    prices = sorted(s["best_buy"]["price"] for s in sorted(sets, key=lambda s: s.get("published") or "")[-n:])
    if len(prices) < 3:
        return None
    m = len(prices) // 2
    return prices[m] if len(prices) % 2 else (prices[m - 1] + prices[m]) / 2


def _solo_message(t, kind, cheaper, latest, cfg, shop, trust_line):
    """English Solo Leveling box at a checked shop: always a message, the verdict judges the price. Japanese boxes never."""
    from .boxwatch import benchmarks, with_going, verdict, edition, ED_LABEL, NEW_SET, JP as JP_SET
    if not cfg or kind != "box" or shop.get("trust") not in ("A", "B") or shop.get("currency", "EUR") != "EUR" or JP_SET.search(t["title"]) or LANG_JP.search(t["title"]):
        return None
    rate = (latest.get("fx") or {}).get("usd_eur")
    marks = benchmarks(cfg, latest.get("day") or "", rate) if rate else {}
    supply = (store.read_json(store.state_path("boxwatch"), {}).get("ue17bt") or {}).get("supply") or {}
    marks = with_going(marks, supply[max(supply)].get("going") if supply else None)
    new = bool(NEW_SET.search(t["title"]))
    ed = edition(t["title"])
    label = "📉 GOEDKOPER" if cheaper else {"preorder": "🟡 PRE-ORDER OPEN", "in_stock": "✅ OP VOORRAAD"}[t["status"]]
    return {"text": f"⚔️ SOLO LEVELING · {label}\n{html.escape(t['title'][:90])}\n<b>€{t['price']:.2f}</b> bij {t['retailer']} · {'nieuwe set' if new else ED_LABEL[ed]}\n{'🆕 Nieuwe set: nog geen marktprijs (UE17BT kostte bij Bandai zelf $79,84)' if new else verdict(t['price'], ed, marks)}\n{trust_line}\n"
                    "<i>Controleer of het de Engelse versie is.</i>",
            "buttons": [[(f"🛒 {t['retailer']}", t["url"]), ("📊 Radar", "https://np7editz-bot.github.io/TCGWatcher/")]]}


def _naruto_digest(items):
    """Many Naruto hits in one run (a new shop, an opening wave) → one message, cheapest first."""
    lines = [f"• {html.escape(i['title'][:70])}\n  <b>€{i['price']:.2f}</b> · {i['trust'][0]} {i['shop']} · {i['verdict']}" for i in items[:12]]
    return {"text": f"🍥 <b>NARUTO · {len(items)} pre-orders open</b>\n" + "\n".join(lines),
            "buttons": [[(f"🛒 {i['shop']} €{i['price']:.0f}", i["url"])] for i in items[:6]]}


def format_alerts(transitions, first_run, muted=(), latest=None, buy=None, naruto_bands=None, box_watch=None):
    """Only actionable messages: a box/case that becomes buyable (in stock or pre-order) and is worth it.

    worth it = EV€ of hits ÷ this price ≥ buy.near, or the set is not released/scored yet (new set, Naruto).
    Sold-out, price rises and plain new listings stay in data/retail/<day>.json and on the page.
    """
    if first_run:
        return [{"text": f"🏪 Retailer-monitor gestart: {len(transitions)} producten gevonden bij "
                         f"{len({t['retailer'] for t in transitions})} shops. Vanaf nu meld ik alleen koopwaardige voorraad en pre-orders.", "buttons": None}]
    import re as _re
    buy = buy or {"threshold": 0.8, "near": 0.7}
    sets, silent, game_of = {}, set(), {}
    if latest:
        for gid, g in latest.get("games", {}).items():
            for st in g.get("sets", []):
                sets[st["code"]] = st
                game_of[st["code"]] = (gid, g)
                if not g.get("alerts", True):
                    silent.add(st["code"])                 # silent game (Masters): no retail messages either
    thr_by = buy.get("threshold_by_game") or {}
    shops = {r["id"]: r for r in load_retailers()["retailers"]}
    currency = {i: r.get("currency", "EUR") for i, r in shops.items()}
    trust = lambda i: TRUST.get((shops.get(i) or {}).get("trust"), "⚪ winkel nog niet beoordeeld")
    from .boxwatch import is_solo
    out, naruto_items = [], []
    enabled = {r["id"] for r in load_retailers()["retailers"] if r.get("enabled", True)}
    for t in transitions:
        if not t.get("trusted") or t.get("retailer") not in enabled:
            continue          # HTML-heuristic shops: data only, never a message (Comic Planet 'pre-order' on a dead page)
        hay = (t.get("title") or "") + " " + t["url"]
        naruto = bool(re.search(r"naruto", hay, re.I)) and bool(re.search(r"(card ?game|\btcg\b|booster|\bdeck\b|starter|display|\bpack)", hay, re.I)) \
            and not re.search(r"(funko|\bpop!?\b|figur|plush|knuffel|manga\b|poster|keychain|shirt|\bmug\b|statue|nendoroid|blu-?ray|dvd)", hay, re.I) \
            and not NOT_BANDAI_NARUTO.search(hay)   # a Bandai NARUTO CARD GAME product: no merchandise, no other publishers' Naruto TCGs
        if re.search(r"naruto", hay, re.I) and not naruto:
            continue
        k = kind_with_price(t.get("title") or "", t["url"], t.get("price")) if t.get("product_kind") is not None else None   # recomputed: stored kind may predate a rule fix
        if not naruto and k not in (None, "box", "case"):
            continue                                   # Naruto: every product counts (decks, packs, boxes) — launch lineup
        if not t.get("price"):
            continue
        becomes_buyable = t["status"] in ("in_stock", "preorder") and (t["kind"] == "new_listing" or t["kind"].endswith(f"->{t['status']}"))
        cheaper = t["kind"] == "price_drop"
        if not (becomes_buyable or cheaper):
            continue
        if re.search(r"solo\s*level", t.get("title") or "", re.I) and not is_solo(t["title"]):
            continue                                   # Epoch Ascended, Mapniverse …: other Solo Leveling card lines
        if is_solo(t.get("title")):
            m = _solo_message(t, k, cheaper, (latest or {}), (box_watch or {}).get("ue17bt"), (shops.get(t["retailer"]) or {}), trust(t["retailer"]))
            if m:
                out.append(m)
            continue
        code = set_code_of(t.get("title"), t["url"])
        if code and (code in muted or code in silent):
            continue
        if currency.get(t.get("retailer"), "EUR") != "EUR":
            continue                                   # UK shops (GBP, import VAT): never a buy message
        if naruto:
            if LANG_JP.search(t.get("title") or ""):
                continue                               # Japanese edition: other market
            if (shops.get(t["retailer"]) or {}).get("trust") not in ("A", "B"):
                continue                               # Naruto: only shops we checked (owner 2026-12-27)
            verdict, _ = naruto_band(t.get("title"), k, t["price"], naruto_bands)
            naruto_items.append({"title": t["title"], "price": t["price"], "shop": t["retailer"], "url": t["url"], "verdict": verdict, "trust": trust(t["retailer"]),
                                     "label": "🍥 NARUTO · " + ("📉 GOEDKOPER" if cheaper else {"preorder": "🟡 PRE-ORDER OPEN", "in_stock": "✅ OP VOORRAAD"}[t["status"]])})   # always: stock at a checked shop is worth knowing, the verdict judges the price
            continue
        st = sets.get(code)
        gid, gd = game_of.get(code, (None, {}))
        thr = thr_by.get(gid, buy["threshold"])        # same per-game threshold as the KOOP signal
        case_n = (gd.get("box") or {}).get("case_boxes") or 12
        ratio = None
        if st and st.get("ev_eu_excl_saa") and "no_cards" not in st["flags"] and "young" not in st["flags"]:
            per_box = t["price"] / case_n if t.get("product_kind") == "case" else t["price"]
            ratio = st["ev_eu_excl_saa"] / per_box
            if ratio < buy["near"] or any(f in st["flags"] for f in ("manga", "story", "low_coverage")):
                continue          # buyable, but not worth a message
            if cheaper and ratio < thr:
                continue
        elif cheaper:
            continue              # price drop on an unscored set: not actionable
        proxy = (st or {}).get("ev_proxy") if ratio is None else None
        if ratio is None and st and "young" in st["flags"] and st.get("ev_eu_excl_saa") and not proxy:
            proxy = {"ev": st["ev_eu_excl_saa"], "from": ["eerste verkopen (set < 4 weken)"], "low": st["ev_eu_excl_saa"], "high": st["ev_eu_excl_saa"]}
        label = {"preorder": "🟡 PRE-ORDER OPEN", "in_stock": "✅ OP VOORRAAD"}[t["status"]] if becomes_buyable else "📉 GOEDKOPER"
        price = f"€{t['price']:.2f}".replace(".", ",")
        old = f" (was €{t['old_price']:.2f})".replace(".", ",") if cheaper and t.get("old_price") else ""
        per_box = t["price"] / case_n if t.get("product_kind") == "case" else t["price"]
        if ratio is not None:
            verdict = f"Ratio <b>{ratio:.2f}</b> → {'koopwaardig' if ratio >= thr else 'bijna koopwaardig'} (hits €{st['ev_eu_excl_saa']:.0f} per box, drempel {thr})"
        elif proxy:
            verdict = (f"Nog geen kaartenlijst. <b>Indicatie</b> op basis van {', '.join(proxy['from'])}: EV ~€{proxy['ev']:.0f} per box "
                       f"(spreiding €{proxy['low']:.0f}–€{proxy['high']:.0f}) → ratio ~<b>{proxy['ev'] / per_box:.2f}</b>.\n"
                       f"<i>Nieuwe sets zakken de eerste weken (FB11: EV −24% in een maand); echte ratio volgt zodra de kaarten geprijsd zijn.</i>")
        else:
            verdict = "Nog geen waardering (set niet uit) — pre-order = eerste kans"
        normal = _normal_box(latest, gid) if ratio is None and becomes_buyable else None
        if normal:
            verdict += f"\n{'✅ Onder' if per_box <= normal else '🟠 Boven'} de normale boxprijs van dit spel (€{normal:.0f}, laatste sets)"
        out.append({"text": f"{label} · <b>{code or 'sealed'}</b>\n{t['title'][:90]}\n<b>{price}</b> bij {t['retailer']}{old}\n{verdict}\n{trust(t['retailer'])}",
                    "buttons": [[(f"🛒 {t['retailer']}", t["url"]), ("📊 Radar", "https://np7editz-bot.github.io/TCGWatcher/")]]})
    naruto_items.sort(key=lambda i: ({"✅": 0, "🟠": 1, "⛔": 3}.get(i["verdict"][0], 2), i["price"]))
    if len(naruto_items) > 3:
        return [_naruto_digest(naruto_items)] + out
    single = [{"text": f"{i['label']}\n{html.escape(i['title'][:90])}\n<b>€{i['price']:.2f}</b> bij {i['shop']}\n{i['verdict']}\n{i['trust']}\n<i>Allocatie is nooit gegarandeerd: check annuleren en betaalmoment.</i>",
               "buttons": [[(f"🛒 {i['shop']}", i["url"]), ("📊 Radar", "https://np7editz-bot.github.io/TCGWatcher/")]]} for i in naruto_items]
    return single + out
