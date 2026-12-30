"""One-off discovery for a new game, run in the Action (the container here has no network): what does each source call it?
Writes data/probe/<slug>.json with TCGplayer groups + rarity/name samples, CardTrader game + expansions, the Cardmarket
game id (scan of the public catalogue), and the raw HTML head of candidate news pages — enough to write the config block.
`python -m tcgwatcher probe --category 89 --slug riftbound --cm-name Riftbound --news https://riftbound.com/en-us/news`"""
import collections
import logging
import re
import requests
from . import store, USER_AGENT

log = logging.getLogger("tcgwatcher.probe")
TCGCSV = "https://tcgcsv.com/tcgplayer"


def shops(needle):
    """Where do our retailers sell this game? Shopify: /collections.json handles; Woo: Store API search count."""
    from . import ROOT
    import yaml
    from urllib.parse import urlparse
    s = requests.Session(); s.headers.update({"User-Agent": USER_AGENT})
    cfg = yaml.safe_load(open(ROOT / "config" / "retailers.yaml"))["retailers"]
    out = {}
    for r in cfg:
        if r.get("enabled") is False:
            continue
        origin = "{0.scheme}://{0.netloc}".format(urlparse(r["category"]))
        try:
            if r.get("platform") == "shopify":
                cols = []
                for page in (1, 2, 3):
                    d = s.get(f"{origin}/collections.json?limit=250&page={page}", timeout=30).json().get("collections", [])
                    cols += d
                    if len(d) < 250:
                        break
                hits = [{"handle": c["handle"], "title": c.get("title"), "n": c.get("products_count")} for c in cols if needle in (c.get("handle", "") + " " + (c.get("title") or "")).lower()]
                out[r["id"]] = {"platform": "shopify", "collections": hits, "total_collections": len(cols)}
            elif r.get("platform") == "woo":
                d = s.get(f"{origin}/wp-json/wc/store/v1/products?search={needle}&per_page=50", timeout=30).json()
                out[r["id"]] = {"platform": "woo", "n": len(d) if isinstance(d, list) else None, "sample": [p.get("name") for p in d[:8]] if isinstance(d, list) else str(d)[:120]}
            else:
                d = s.get(f"{origin}", timeout=30)
                out[r["id"]] = {"platform": r.get("platform"), "home_mentions": d.text.lower().count(needle)}
        except Exception as e:  # noqa: BLE001
            out[r["id"]] = {"error": str(e)[:120]}
    return out


def detail(s, category, groups, name, ct_name):
    """Prices of the groups whose name contains `name`, their CardTrader blueprints/offers and the shops' own search hits:
    what is needed to set guide prices and matching rules for a new game."""
    from .cardtrader import CardTrader, EU
    from .retail import load_retailers
    from urllib.parse import urlparse, quote
    out = {"products": [], "cardtrader": [], "shops": {}}
    for g in groups:
        if name.lower() not in (g.get("name") or "").lower():
            continue
        prices = {}
        for r in s.get(f"{TCGCSV}/{category}/{g['groupId']}/prices", timeout=60).json().get("results", []):
            prices.setdefault(r["productId"], []).append({k: r.get(k) for k in ("subTypeName", "marketPrice", "lowPrice", "midPrice")})
        for p in s.get(f"{TCGCSV}/{category}/{g['groupId']}/products", timeout=60).json().get("results", []):
            ext = {e["name"]: e["value"] for e in p.get("extendedData", [])}
            out["products"].append({"id": p["productId"], "name": p["name"], "rarity": ext.get("Rarity"), "number": ext.get("Number"), "group": g.get("abbreviation"), "prices": prices.get(p["productId"])})
    ct = CardTrader()
    if ct.token:
        ids = {g["id"] for g in ct.get("/games") if ct_name.lower() in (g.get("display_name") or g.get("name") or "").lower()}
        for e in ct.get("/expansions"):
            if e["game_id"] not in ids or name.lower() not in (e.get("name") or "").lower():
                continue
            bp = {str(b["id"]): b for b in ct.get("/blueprints/export", {"expansion_id": e["id"]})}
            for bid, rows in ct.get("/marketplace/products", {"expansion_id": e["id"], "language": "en"}, sleep=1.2).items():
                b = bp.get(str(bid), {})
                eu = [p for p in rows if ((p.get("user") or {}).get("country_code") or "").upper() in EU]
                out["cardtrader"].append({"id": bid, "exp": e.get("code"), "name": b.get("name"), "version": b.get("version"), "tcg": b.get("tcg_player_id"), "n": len(rows), "n_eu": len(eu),
                                          "eu": sorted([p["price"]["cents"] / 100, bool((p.get("user") or {}).get("can_sell_via_hub")), bool(p.get("graded"))] for p in eu)[:4]})
    for r in load_retailers()["retailers"]:
        if r.get("platform") != "shopify" or r.get("enabled") is False:
            continue
        o = "{0.scheme}://{0.netloc}".format(urlparse(r["category"]))
        try:
            d = requests.get(f"{o}/search/suggest.json?q={quote(name)}&resources[type]=product&resources[limit]=10", timeout=30,
                             headers={"User-Agent": USER_AGENT}, cookies={"localization": "NL", "cart_currency": "EUR"}).json()
            out["shops"][r["id"]] = [(x["title"][:110], x["price"], x["available"]) for x in d["resources"]["results"]["products"]]
        except Exception as e:  # noqa: BLE001
            out["shops"][r["id"]] = str(e)[:80]
    return out


def boxwatch_check(out):
    """Live eBay test of the box watch and the slab matching, no messages: what is found, and what the filters throw away."""
    from .boxwatch import ebay_boxes, cardtrader_boxes, is_solo
    from .config import load_alerts
    from .cardtrader import CardTrader
    from .ebay import EbayClient, parse_listing
    acfg, c, res = load_alerts(), EbayClient(), {}
    if not c.configured or not (out.get("detail") or {}).get("products"):
        return {"skipped": True}
    price = {p["id"]: max([x["marketPrice"] or 0 for x in p["prices"] or []] or [0]) for p in out["detail"]["products"]}
    for name, cfg in (acfg.get("box_watch") or {}).items():
        rate = 0.935
        marks = {ed: {"market": round(price[i] * rate), "good": round(price[i] * rate * cfg["good_pct"]), "fair": round(price[i] * rate * (1 + cfg["vat"]) + cfg["import_shipping_eur"])}
                 for ed, i in cfg["editions"].items() if price.get(i)}
        try:
            seen = [(i.get("title"), (i.get("price") or {}).get("value"), (i.get("price") or {}).get("currency"), (i.get("itemLocation") or {}).get("country"))
                    for q in cfg["queries"] for i in c.search(q, "EBAY_DE", extra_filter="deliveryCountry:NL")]
            boxes = ebay_boxes(c, cfg, rate, marks)
            slabs = {}
            for num, nm in (("SLG-1-022", "Sung Jinwoo"), ("SLG-1-021", "Sung Jinwoo"), ("SLG-1-058", "Cha Hae-in"), ("SLG-1-028", "Igris")):
                items = c.search(f"{nm} {num} PSA", "EBAY_DE")
                slabs[num] = {"titles": [(i.get("title"), (i.get("price") or {}).get("value")) for i in items][:15],
                              "matched": {v or "base": [(p["title"], p["grade"], p["price"]) for p in (parse_listing(i, num, rate, v) for i in items) if p] for v in ("S3", "S2", "S1", "")}}
            tries = {}
            for mp in ("EBAY_DE", "EBAY_NL", "EBAY_US", "EBAY_GB"):
                for flt in (None, "deliveryCountry:NL"):
                    for q in ("Union Arena Solo Leveling UE17BT booster box", "Union Arena Solo Leveling", "Sung Jinwoo SLG-1-022 PSA", "Union Arena Sung Jinwoo PSA 10"):
                        try:
                            it = c.search(q, mp, extra_filter=flt)
                            tries[f"{mp}|{flt}|{q}"] = [len(it)] + [(i.get("title"), (i.get("price") or {}).get("value"), (i.get("price") or {}).get("currency"),
                                (i.get("itemLocation") or {}).get("country"), ((i.get("shippingOptions") or [{}])[0].get("shippingCost") or {}).get("value"), (i.get("seller") or {}).get("feedbackPercentage")) for i in it[:25]]
                        except Exception as e:  # noqa: BLE001
                            tries[f"{mp}|{flt}|{q}"] = str(e)[:160]
            res["tries"] = tries
            res[name] = {"marks": marks, "seen": seen[:60], "boxes": boxes, "slabs": slabs, "ct": cardtrader_boxes(CardTrader(), cfg, acfg.get("eu_landed") or {})}
        except Exception as e:  # noqa: BLE001
            res[name] = {"error": f"{type(e).__name__} {e}"[:200]}
    return res


def currencies():
    """Shopify shops quote in the visitor's currency; the Action runs in the US. What do we get, with and without a Dutch
    localization cookie?"""
    from .retail import load_retailers
    from urllib.parse import urlparse
    out = {}
    for r in load_retailers()["retailers"]:
        if r.get("platform") != "shopify" or r.get("enabled") is False:
            continue
        o = "{0.scheme}://{0.netloc}".format(urlparse(r["category"]))
        row = {}
        for label, ck in (("plain", {}), ("nl", {"localization": "NL", "cart_currency": "EUR"})):
            try:
                h = {"User-Agent": USER_AGENT}
                cart = requests.get(f"{o}/cart.js", headers=h, cookies=ck, timeout=30).json()
                d = requests.get(f"{o}/search/suggest.json?q=booster&resources[type]=product&resources[limit]=3", headers=h, cookies=ck, timeout=30).json()
                p = requests.get(f"{o}/products.json?limit=3", headers=h, cookies=ck, timeout=30).json()
                row[label] = {"currency": cart.get("currency"), "search": [(x["title"][:50], x["price"]) for x in d["resources"]["results"]["products"]],
                              "collection": [(x["title"][:50], x["variants"][0]["price"]) for x in p.get("products", [])]}
            except Exception as e:  # noqa: BLE001
                row[label] = {"error": str(e)[:100]}
        out[r["id"]] = row
    return out


def run(category, slug, cm_name=None, news_urls=(), ct_name=None):
    s = requests.Session(); s.headers.update({"User-Agent": USER_AGENT})
    out = {"category": category}
    try:
        out["shops"] = shops(slug.lower())
    except Exception as e:  # noqa: BLE001
        out["shops_error"] = str(e)[:120]
    groups = s.get(f"{TCGCSV}/{category}/groups", timeout=60).json().get("results", [])
    out["groups"] = [{"groupId": g["groupId"], "abbreviation": g.get("abbreviation"), "name": g.get("name"), "publishedOn": (g.get("publishedOn") or "")[:10]} for g in groups]
    rar, samples, sealed = collections.Counter(), collections.defaultdict(list), []
    for g in groups:
        prods = s.get(f"{TCGCSV}/{category}/{g['groupId']}/products", timeout=60).json().get("results", [])
        for p in prods:
            ext = {e["name"]: e["value"] for e in p.get("extendedData", [])}
            if ext.get("Number"):
                key = (g.get("abbreviation") or g["name"], ext.get("Rarity") or "?")
                rar[key] += 1
                if len(samples[key]) < 4:
                    samples[key].append({"name": p["name"], "number": ext.get("Number")})
            else:
                sealed.append({"group": g.get("abbreviation") or g["name"], "name": p["name"], "productId": p["productId"]})
    out["rarities"] = [{"group": k[0], "rarity": k[1], "n": v, "samples": samples[k]} for k, v in sorted(rar.items())]
    out["sealed"] = sealed
    # name suffix variants: '(…)' at the end of card names
    suf = collections.Counter()
    for g in groups:
        for p in s.get(f"{TCGCSV}/{category}/{g['groupId']}/products", timeout=60).json().get("results", []):
            m = re.search(r"\(([^()]+)\)\s*$", p["name"])
            if m and any(e["name"] == "Number" for e in p.get("extendedData", [])):
                suf[m.group(1)] += 1
    out["name_suffixes"] = suf.most_common(40)
    # CardTrader: game + expansions
    try:
        from .cardtrader import CardTrader
        ct = CardTrader()
        if ct.token:
            games = ct.get("/games")
            hits = [g for g in games if (ct_name or slug).lower() in (g.get("display_name") or g.get("name") or "").lower()]
            out["cardtrader_games"] = [{"id": g["id"], "name": g.get("display_name") or g.get("name")} for g in hits]
            if hits:
                exps = [e for e in ct.get("/expansions") if e["game_id"] in {g["id"] for g in hits}]
                out["cardtrader_expansions"] = [{"id": e["id"], "code": e.get("code"), "name": e.get("name")} for e in exps]
    except Exception as e:  # noqa: BLE001
        out["cardtrader_error"] = str(e)
    # Cardmarket: which game id has this name in its sealed catalogue?
    if cm_name:
        found = {}
        for gid in range(1, 81):
            try:
                r = s.get(f"https://downloads.s3.cardmarket.com/productCatalog/productList/products_nonsingles_{gid}.json", timeout=60)
                if r.status_code != 200:
                    continue
                prods = r.json().get("products", [])
                names = [p["name"] for p in prods if cm_name.lower() in p["name"].lower()]
                if names or any(cm_name.lower() in (p.get("categoryName") or "").lower() for p in prods[:50]):
                    found[gid] = {"n_products": len(prods), "matches": names[:15], "category_sample": (prods[0].get("categoryName") if prods else None)}
            except Exception as e:  # noqa: BLE001
                found[gid] = {"error": str(e)[:80]}
        out["cardmarket_candidates"] = found
    if cm_name and out.get("cardmarket_candidates"):
        out["cardmarket_ours"] = {}
        from .markets import OURS
        for gid in out["cardmarket_candidates"]:
            r = s.get(f"https://downloads.s3.cardmarket.com/productCatalog/productList/products_nonsingles_{gid}.json", timeout=60)
            out["cardmarket_ours"][gid] = [p["name"] for p in r.json().get("products", []) if OURS.search(p.get("name") or "")][:15]
    if cm_name:
        try:
            out["detail"] = detail(s, category, groups, cm_name, ct_name or slug)
        except Exception as e:  # noqa: BLE001
            out["detail"] = {"error": f"{type(e).__name__} {e}"[:200]}
    out["boxwatch"] = boxwatch_check(out)
    out["currency"] = currencies()
    # news pages: raw head so the item regex can be written from it
    out["news"] = {}
    for u in news_urls:
        try:
            r = s.get(u, timeout=60)
            from .news import _visible_lines
            out["news"][u] = {"status": r.status_code, "head": r.text[:6000], "lines": _visible_lines(r.text)[:1500]}
        except Exception as e:  # noqa: BLE001
            out["news"][u] = {"error": str(e)[:120]}
    store.write_json(store.DATA / "probe" / f"{slug}.json", out, compact=False)
    log.info("probe %s: %d groups, %d rarity buckets, %d sealed, cm candidates %s", slug, len(groups), len(rar), len(sealed), list((out.get("cardmarket_candidates") or {}).keys()))
    return out
