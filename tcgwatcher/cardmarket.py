"""Cardmarket price guide (official, public, daily) — the EU sales-based price next to CardTrader's asks.

Cardmarket publishes, for every game, three JSON files on its CDN (no key, no bot-wall):
  productCatalog/productList/products_singles_<game>.json     idProduct, name, idExpansion, idMetacard
  productCatalog/productList/products_nonsingles_<game>.json  sealed: boxes, packs, decks, cases
  productCatalog/priceGuide/price_guide_<game>.json           per idProduct: low (cheapest offer), trend, avg1/avg7/avg30
                                                              (average SALE price over 1/7/30 days), *-foil variants
Game 13 = Dragon Ball Super (incl. Fusion World). Cards are joined through CardTrader's blueprint `card_market_ids`;
sealed boxes through the product name. Only the rows we use are kept per day (data/cardmarket/<day>.json, immutable).
"""
import datetime as dt
import logging
import re
import requests
from . import store, USER_AGENT

log = logging.getLogger("tcgwatcher.cardmarket")
CDN = "https://downloads.s3.cardmarket.com/productCatalog"
GAME_IDS = {"dbfw": 13, "dbs": 13, "riftbound": 22}      # fallback; config `cardmarket_game_id` wins
VERIFIED_CARD_URLS = {"dbfw", "dbs", "riftbound"}         # games whose single-page URL pattern was clicked through; others get a search link
# Riftbound labels (clicked 2026-10-23): …/Singles/Spiritforged/Draven-Glorious-Executioner-V2-Showcase,
# …/Radiance/Evelynn-Agonys-Embrace-V3-Signed-Showcase; expansion = plain set name, promos 'Origins Promos'
GAME_VERSION_LABEL = {"riftbound": {"AA": "Showcase", "ON": "Showcase", "SPC": "Showcase", "ULT": "Showcase", "SIG": "Signed Showcase"}}
# Masters parallels: Cardmarket's URL label is its OWN rarity for that printing and varies per card (BT27-001 SLR → 'Uncommon',
# BT30-015 SPR → 'Feature Rare', BT29-002 SLR → 'Alternate Art'; clicked 2026-10-25) — not in the public catalogue, so those
# printings get a search link on the card name (lands on the card with all its versions). Base printings keep the direct link.
UNPREDICTABLE = {"dbs": {"SPR", "SLR", "SCR", "GDR", "SILVER", "GOLDSTAMP", "F", "NF", "MF", "AA", "P"}}
SCHEMA = 15            # bump when join() adds fields: an older day file is then re-joined (the guide is daily anyway)
NOT_EN = re.compile(r"(asia|non-english|japanese|\bjp\b|korean|chinese)", re.I)
NOT_BUNDLE = re.compile(r"(energy marker|sleeve|playmat|deck box|storage|binder|case|display|booster box|championship)", re.I)   # accessories named like a set


def fetch_files(game_id=13, session=None):
    s = session or requests.Session()
    s.headers.update({"User-Agent": USER_AGENT})
    out = {}
    for key, path in (("singles", f"productList/products_singles_{game_id}.json"),
                      ("nonsingles", f"productList/products_nonsingles_{game_id}.json"),
                      ("prices", f"priceGuide/price_guide_{game_id}.json")):
        r = s.get(f"{CDN}/{path}", timeout=120)
        r.raise_for_status()
        out[key] = r.json()
    return out


def slug(name):
    """Cardmarket URL slug: apostrophes, dots and slashes dropped, every other non-alphanumeric run becomes '-'
    ("Saiyan's Pride" → Saiyans-Pride, "(V.3 - God Rare)" → V3-God-Rare, "Son Goten/Trunks : Youth" → Son-GotenTrunks-Youth)."""
    return re.sub(r"[^A-Za-z0-9]+", "-", re.sub(r"['./]", "", name)).strip("-")


def box_url(name, game_slug="DragonBallSuper"):
    """Sealed product page: /Products/Booster-Boxes/<Name-Slug> (name 'Awakened Pulse Booster Box [Fusion World]' →
    Awakened-Pulse-Booster-Box-Fusion-World)."""
    return f"https://www.cardmarket.com/en/{game_slug}/Products/Booster-Boxes/" + slug(name) + "?language=1"   # English listings only


def search_url(name, game_slug="DragonBallSuper"):
    return f"https://www.cardmarket.com/en/{game_slug}/Products/Search?searchString=" + requests.utils.quote(name) + "&language=1"


# A catalogue name with several printings gets "(V.n - <label>)" on EVERY printing, V1 included; the label is Cardmarket's
# rarity of that printing: the card's own rarity for the base printing, "Alternate Art" / "God Rare" for parallels.
# Verified in the browser (2026-10-19): ...-V1-Secret-Rare, ...-V2-Alternate-Art, ...-V3-God-Rare, ...-V2-Special-Rare.
VERSION_LABEL = {"AA": "Alternate Art", "SAA": "God Rare", "BPAA": "Alternate Art", "GOLD": "Alternate Art", "GDR": "God Rare",
                 "SPR": "Special Rare", "SLR": "Special Leader Rare", "SCR": "Secret Rare"}
# Cardmarket's English Fusion World expansion names are '<Set> [Fusion World]' (verified: FB02, FB05, FB07, FB08, FB10, SB01)
# except a few without the suffix (verified: FB03 'Raging Roar', FB04 'Ultra Limit', FB06 'Rivals Clash') — no pattern, so a
# per-set list, extended from clicks. Each set also has a '… Non-English' expansion, which the join avoids by taking the expansion the English box sits in.
EXPANSION_OVERRIDE = {"FB03": "Raging Roar", "FB04": "Ultra Limit", "FB06": "Rivals Clash"}


def expansion_name(gid, code, set_name, box_name=None):
    """Cardmarket expansion name. Fusion World: '<Set> [Fusion World]' (from the box name when we have it).
    Masters: Cardmarket uses Bandai's series numbering, not the subtitle — BT18–BT25 are 'Zenkai Series Set 01'…'08'
    (verified: BT21 → Zenkai-Series-Set-04); later sets keep their name until verified."""
    if code in EXPANSION_OVERRIDE:
        return EXPANSION_OVERRIDE[code]
    if box_name:
        return box_name.replace(" Booster Box", "")
    m = re.fullmatch(r"BT(\d{2})", code or "")
    if gid == "dbs" and m and 18 <= int(m.group(1)) <= 25:
        return f"Zenkai Series Set {int(m.group(1)) - 17:02d}"
    return (set_name or "") + (" [Fusion World]" if gid == "dbfw" else "")


def card_url(expansion_name, product_name, version=1, variant="", rarity="", printings=1, game_slug="DragonBallSuper", gid="dbfw"):
    """Single page: /Products/Singles/<Expansion-Slug>/<Product-Slug>[-V<n>-<Label>].
    Cardmarket keeps one product per printing under the same catalogue name; the 2nd, 3rd … printing gets a
    "(V.n - Label)" suffix in its URL, e.g. Saiyans-Pride-Fusion-World/Son-Goten-FB08-121-Fusion-World-V3-God-Rare
    (verified in the browser 2026-10-19). n = rank of idProduct among the same name in the same expansion; label from our
    variant code (VERSION_LABEL)."""
    label = (GAME_VERSION_LABEL.get(gid) or VERSION_LABEL).get(variant) or rarity
    tail = f" (V.{version} - {label})" if printings > 1 and label else ""
    return f"https://www.cardmarket.com/en/{game_slug}/Products/Singles/{slug(expansion_name)}/{slug(product_name + tail)}?language=1"


def _tokens(text):
    """Lower-case word stems: plural/singular differences ignored (TCGplayer 'Beyond Generations' vs Cardmarket 'Beyond Generation',
    'Legend of the Dragon Balls' vs 'Legends of the Dragon Balls')."""
    return [w[:-1] if w.endswith("s") and len(w) > 3 else w for w in re.findall(r"[a-z0-9]+", text.lower())]


def _name_match(set_name, product_name):
    toks = _tokens(set_name)
    return bool(toks) and all(t in _tokens(product_name) for t in toks)


def _f(row, field):
    """Price-guide value with the foil fallback: Cardmarket keeps `low/trend/avg*` for the non-foil version and
    `*-foil` for the foil one; Fusion World hits are foil-only, so their sales live in the foil fields (0/None elsewhere)."""
    v = row.get(field)
    return v if v else row.get(f"{field}-foil")


def join(files_by_game, latest, ct_doc):
    """Keep only what we use: price-guide rows for our chase cards (via CardTrader card_market_ids) and sealed boxes.
    `files_by_game`: {our game id: catalogue files of its Cardmarket game} (Dragon Ball games share 13, Riftbound is 22)."""
    from .config import load_games
    cfg = load_games()
    cm_ids_by_tcg = {}
    for b in ((ct_doc or {}).get("blueprints") or {}).values():
        if b.get("tcg_player_id") and b.get("card_market_ids"):
            cm_ids_by_tcg[int(b["tcg_player_id"])] = [int(x) for x in b["card_market_ids"] if x]
    cards, boxes, bundles = {}, {}, {}
    for gid, g in latest["games"].items():
        files = files_by_game.get(gid)
        if not files:
            continue
        game_slug = (cfg.get(gid) or {}).get("cardmarket_slug") or "DragonBallSuper"
        c_, b_, u_ = _join_game(files, gid, g, cm_ids_by_tcg, game_slug)
        cards.update(c_); boxes.update(b_); bundles.update(u_)
    return cards, boxes, bundles


def _join_game(files, gid, g, cm_ids_by_tcg, game_slug):
    prices = {p["idProduct"]: p for p in files["prices"].get("priceGuides", [])}
    singles = files["singles"].get("products", [])
    names = {p["idProduct"]: p.get("name") or "" for p in singles}
    siblings = {}                                   # (idExpansion, name) → sorted idProducts: position = Cardmarket "V.n"
    for p in singles:
        siblings.setdefault((p.get("idExpansion"), p.get("name")), []).append(p["idProduct"])
    version, printings = {}, {}
    for ids in siblings.values():
        for n, i in enumerate(sorted(ids), 1):
            version[i] = n; printings[i] = len(ids)
    exp_of = {p["idProduct"]: p.get("idExpansion") for p in singles}
    cards, boxes = {}, {}
    if True:
        sealed = [p for p in files["nonsingles"].get("products", []) if re.search(r"Booster (Box|Display)", p.get("name", ""))]
        for s in g.get("sets", []):
            name = (s.get("name") or "").lower()
            if not name:
                continue
            hits = [p for p in sealed if _name_match(name, p["name"]) and "case" not in p["name"].lower() and not NOT_EN.search(p["name"])]
            if gid == "dbfw":
                hits = [p for p in hits if "fusion world" in p["name"].lower()] or hits
            else:
                hits = [p for p in hits if "fusion world" not in p["name"].lower()]
            rows = [(p, prices.get(p["idProduct"])) for p in hits]
            rows = [(p, r) for p, r in rows if r and r.get("low")]
            if rows:
                p, r = min(rows, key=lambda x: x[1]["low"])
                boxes[s["code"]] = {"idProduct": p["idProduct"], "idExpansion": p.get("idExpansion"), "name": p["name"], "low": r["low"], "trend": r.get("trend"),
                                    "avg7": r.get("avg7"), "avg30": r.get("avg30"),
                                    "url": box_url(p["name"], game_slug)}
        # expansion name per set = box name without "Booster Box" ("Saiyan's Pride Booster Box [Fusion World]" → "Saiyan's Pride [Fusion World]"),
        # else the set name (+ " [Fusion World]" for Fusion World)
        exp_name = {s["code"]: expansion_name(gid, s["code"], s.get("name"), (boxes.get(s["code"]) or {}).get("name") if gid == "dbfw" else None)
                    for s in g.get("sets", [])}
        # Cardmarket lists some printings twice (same name, two expansions, e.g. FB03-139 as 783017 and 790367).
        # Per set: the expansion the booster box sits in, else the expansion that covers most of the set's cards (tie → lowest id).
        set_exp = {}
        for code, b in boxes.items():
            if b.get("idExpansion"):
                set_exp[code] = b["idExpansion"]
        counts = {}
        for c in g.get("cards", []):
            code = c["key"].split(":")[1]
            for i in cm_ids_by_tcg.get(c.get("product_id")) or []:
                if i in prices and exp_of.get(i):
                    counts.setdefault(code, {}).setdefault(exp_of[i], set()).add(c["key"])
        for code, by_exp in counts.items():
            set_exp.setdefault(code, min(by_exp, key=lambda e: (-len(by_exp[e]), e)))
        for c in g.get("cards", []):
            ids = cm_ids_by_tcg.get(c.get("product_id"))
            if not ids:
                continue
            rows = [prices[i] for i in ids if i in prices]
            if not rows:
                continue
            code, variant = c["key"].split(":")[1], c["key"].split(":")[3]
            in_exp = [r for r in rows if exp_of.get(r["idProduct"]) == set_exp.get(code)]
            r = min(in_exp or rows, key=lambda x: _f(x, "low") or 9e9)
            pid = r["idProduct"]
            cards[c["key"]] = {"idProduct": pid, "name": names.get(pid), "version": version.get(pid, 1),
                               "low": _f(r, "low"), "trend": _f(r, "trend"),
                               "avg1": _f(r, "avg1"), "avg7": _f(r, "avg7"), "avg30": _f(r, "avg30"),
                               "foil": not r.get("avg30") and bool(r.get("avg30-foil")),
                               "url": (card_url(exp_name.get(code, ""), names[pid], version.get(pid, 1), variant, c.get("rarity") or "",
                                                printings.get(pid, 1), game_slug, gid)
                                       if gid in VERIFIED_CARD_URLS and variant not in UNPREDICTABLE.get(gid, set()) else search_url(names[pid], game_slug))
                                      if names.get(pid) else None}
    # fixed-content sealed products (anniversary sets, promo packs) by name → lowest ask, for the page's bundle tiles
    bundles = {}
    nons = files["nonsingles"].get("products", [])
    if True:
        for b in g.get("bundles", []):
            label = re.sub(r" Bundle$", "", b["name"])
            hits = [p for p in nons if _name_match(label, p["name"]) and not NOT_EN.search(p["name"]) and not NOT_BUNDLE.search(p["name"])]
            rows = [(p, prices.get(p["idProduct"])) for p in hits]
            rows = [(p, r) for p, r in rows if r and _f(r, "low")]
            if rows:
                p, r = min(rows, key=lambda x: _f(x[1], "low"))
                bundles[str(b["product_id"])] = {"idProduct": p["idProduct"], "name": p["name"], "low": _f(r, "low"), "trend": _f(r, "trend"),
                                                 "avg30": _f(r, "avg30"),
                                                 "url": search_url(p["name"], game_slug)}
    return cards, boxes, bundles


def fetch_day(latest=None, ct_doc=None, day=None, session=None):
    day = day or dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
    path = store.DATA / "cardmarket" / f"{day}.json"
    if path.exists():
        old = store.read_json(path)
        if old.get("schema", 1) >= SCHEMA:
            log.info("cardmarket day file exists for %s; not refetching", day)
            return old
        log.info("cardmarket day file for %s has schema %s < %s; re-joining", day, old.get("schema", 1), SCHEMA)
    from .build import LATEST
    from .cardtrader import latest_day as ct_latest
    latest = latest or store.read_json(LATEST)
    ct_doc = ct_doc if ct_doc is not None else ct_latest()
    from .config import load_games
    cfg = load_games()
    by_id, files_by_game = {}, {}
    for gid, g in cfg.items():
        if not g.get("eu_sources") or gid not in latest.get("games", {}):
            continue
        cm_id = g.get("cardmarket_game_id") or GAME_IDS.get(gid)
        if not cm_id and gid == "naruto":              # found by markets.py once Cardmarket lists the game
            nm = store.read_json(store.state_path("naruto_markets"), {})
            cm_id = nm.get("cardmarket_game_id") if nm.get("v") == 2 else None
        if not cm_id:
            continue
        if cm_id not in by_id:
            by_id[cm_id] = fetch_files(cm_id, session)
        files_by_game[gid] = by_id[cm_id]
    cards, boxes, bundles = join(files_by_game, latest, ct_doc)
    created = {str(k): v["prices"].get("createdAt") for k, v in by_id.items()}
    doc = {"day": day, "schema": SCHEMA, "fetched_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "game_ids": sorted(by_id),
           "guide_created_at": created, "cards": cards, "boxes": boxes, "bundles": bundles,
           "note": "low = cheapest offer; avg30 = average sale price last 30 days (EUR), ALL languages (the public guide has no language "
                   "split). Source: Cardmarket public price guide."}
    store.write_json(path, doc)
    log.info("cardmarket: %d cards, %d boxes joined (guide %s)", len(cards), len(boxes), doc["guide_created_at"])
    return doc


def latest_day():
    d = store.DATA / "cardmarket"
    files = sorted(p.name for p in d.glob("????-??-??.json")) if d.exists() else []
    return store.read_json(d / files[-1]) if files else None
