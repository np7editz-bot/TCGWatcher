"""Naruto on the marketplaces: finds Bandai's NARUTO CARD GAME on CardTrader and Cardmarket the moment they list it, and
reports sealed offers within our guide prices (config/alerts.yaml `naruto_preorder`).

On 2026-12-27 neither had it (probe: CardTrader no 'naruto' game, Cardmarket ids 1–40 no Naruto product), so discovery is
automatic: nothing has to be configured on the day it appears. CardTrader is asked on every run (2-hourly), Cardmarket's
public catalogue once a day. Once the game exists, singles and slabs flow through the normal nightly pipeline.
State: data/state/naruto_markets.json, written only for messages that were delivered."""
import datetime as dt
import html
import logging
import re
import requests
from . import store, USER_AGENT
from .retail import NOT_BANDAI_NARUTO, naruto_band, LANG_JP

log = logging.getLogger("tcgwatcher.markets")
OURS = re.compile(r"(\b(NT|DP)-?\s?\d{2}\b|enter\W+(here comes\s+)?naruto uzumaki)", re.I)      # ST-01 alone is ambiguous with Dragon Ball
CM_FIRST = re.compile(r"enter\W+(here comes\s+)?naruto uzumaki|naruto.*\bNT-?\s?01\b|\bNT-?\s?01\b.*naruto", re.I)   # One Piece also has a 'DP-01'
NARUTO_ST = re.compile(r"\bST-?\s?0\d\b", re.I)
SITE_URL = "https://np7editz-bot.github.io/TCGWatcher/"
CDN = "https://downloads.s3.cardmarket.com/productCatalog"
CM_IDS = range(1, 81)


def _kind(name):
    if re.search(r"\bcase\b", name, re.I):
        return "case"
    if re.search(r"(deck|starter)", name, re.I):
        return None if re.search(r"display", name, re.I) else "deck"     # a display of 6 decks has no guide price
    if re.search(r"(booster\s*box|display)", name, re.I):
        return "box"
    return None


def cardtrader_offers(ct, landed):
    """(game found?, sealed offers) for Bandai's Naruto on CardTrader; English, EU sellers, price incl. shipping/fee."""
    from .cardtrader import EU
    ids = {g["id"] for g in ct.get("/games") if re.search("naruto", g.get("display_name") or g.get("name") or "", re.I)
           and not NOT_BANDAI_NARUTO.search(g.get("display_name") or g.get("name") or "")}
    if not ids:
        return False, []
    out, found = [], False
    for e in ct.get("/expansions"):
        label = f"{e.get('code') or ''} {e.get('name') or ''}"
        if e["game_id"] not in ids or NOT_BANDAI_NARUTO.search(label) or not (OURS.search(label) or NARUTO_ST.search(label)):
            continue
        found = True
        names = {str(b["id"]): b.get("name") or "" for b in ct.get("/blueprints/export", {"expansion_id": e["id"]})}
        for bid, rows in ct.get("/marketplace/products", {"expansion_id": e["id"], "language": "en"}, sleep=1.2).items():
            name = names.get(str(bid), "")
            kind = _kind(name)
            if not kind and not re.search(r"double\s*pack|starter\s*set", name, re.I):
                continue
            prices = [p["price"]["cents"] / 100 + (landed.get("zero_fee_eur", 6) if (p.get("user") or {}).get("can_sell_via_hub") else landed.get("seller_shipping_eur", 15))
                      for p in rows if (p.get("price") or {}).get("currency") == "EUR" and not p.get("graded") and not p.get("on_vacation")
                      and (p.get("bundle_size") or 1) == 1 and ((p.get("user") or {}).get("country_code") or "").upper() in EU]
            if prices:
                out.append({"source": "CardTrader", "id": f"ct:{bid}", "name": name, "kind": kind, "price": round(min(prices), 2), "n": len(prices),
                            "url": f"https://www.cardtrader.com/cards/{bid}", "note": "incl. verzending/fee"})
    return found, out


def _ours(products, known):
    """Finding the game needs a product that is unmistakably Naruto; inside the known game set codes are enough."""
    name = lambda p: p.get("name") or ""
    if not known and not any(CM_FIRST.search(name(p)) and not NOT_BANDAI_NARUTO.search(name(p)) for p in products):
        return []
    return [p for p in products if (OURS.search(name(p)) or NARUTO_ST.search(name(p))) and not NOT_BANDAI_NARUTO.search(name(p))]


def cardmarket_offers(http_json, game_id, landed):
    """(Cardmarket game id or None, sealed offers). Without a known id the public catalogue files are scanned."""
    prods = []
    for i in ([game_id] if game_id else CM_IDS):
        doc = http_json(f"{CDN}/productList/products_nonsingles_{i}.json")
        prods = _ours((doc or {}).get("products", []), bool(game_id))
        if prods:
            game_id = i
            break
    if not prods:
        return game_id, []
    guide = {p["idProduct"]: p for p in (http_json(f"{CDN}/priceGuide/price_guide_{game_id}.json") or {}).get("priceGuides", [])}
    out = []
    for p in prods:
        low = (guide.get(p["idProduct"]) or {}).get("low")
        kind = _kind(p["name"])
        if low and kind and not LANG_JP.search(p["name"]):
            out.append({"source": "Cardmarket", "id": f"cm:{p['idProduct']}", "name": p["name"], "kind": kind,
                        "price": round(low + landed.get("cardmarket_shipping_eur", 18), 2), "n": None, "url": "https://www.cardmarket.com/en",
                        "note": "incl. ±€18 verzending; laagste prijs over alle talen, controleer of het Engels is"})
    return game_id, out


def _get_json(url):
    try:
        r = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=60)
        return r.json() if r.status_code == 200 else None
    except (requests.RequestException, ValueError):
        return None


def card_list_message(state):
    """First time numbered cards of a Naruto booster/starter set appear in the catalogue: the real valuation can start."""
    groups = store.read_json(store.groups_path(93), {"results": []})["results"]
    for g in groups:
        abbr = g.get("abbreviation") or ""
        if not re.match(r"^(NT|ST)\d{2}$", abbr) or abbr in state.get("card_lists", {}):
            continue
        prods = store.read_json(store.DATA / "catalog" / "93" / f"{g['groupId']}.json", {"results": []})["results"]
        cards = [p for p in prods if any(e.get("name") == "Number" and e.get("value") for e in p.get("extendedData") or [])]
        if len(cards) >= 10:
            yield abbr, len(cards), g


def run(send=True, ct=None, http_json=_get_json, day=None, sender=None):
    from .config import load_alerts
    from .cardtrader import CardTrader
    from . import telegram
    sender = sender or telegram.send
    day = day or dt.date.today().isoformat()
    cfg = load_alerts()
    bands, landed = cfg.get("naruto_preorder") or {}, cfg.get("eu_landed") or {}
    path = store.state_path("naruto_markets")
    state = store.read_json(path, {})
    if state.get("v") != 2:                    # 2026-12-27: game 18 was taken for Naruto because of a 'DP-01' product
        for k in ("cardmarket", "cardmarket_game_id", "cm_checked"):
            state.pop(k, None)
        state["v"] = 2
    msgs, offers = [], []
    ct = ct or CardTrader()
    if ct.token:
        try:
            found, rows = cardtrader_offers(ct, landed)
            offers += rows
            if found and not state.get("cardtrader"):
                msgs.append((f"🍥 <b>NARUTO · nu op CardTrader</b>\nBandai's NARUTO CARD GAME staat in de catalogus ({len(rows)} sealed aanbiedingen). "
                             "Vanaf nu meld ik goede prijzen.", [[("CardTrader", "https://www.cardtrader.com")]], lambda: state.update(cardtrader=day)))
        except Exception as e:  # noqa: BLE001 — a marketplace hiccup must not stop the shop monitor
            log.warning("cardtrader naruto: %s", e)
    if state.get("cm_checked") != day:
        gid, rows = cardmarket_offers(http_json, state.get("cardmarket_game_id"), landed)
        offers += rows
        state["cm_checked"] = day
        if gid and not state.get("cardmarket_game_id"):
            state["cardmarket_game_id"] = gid                 # used by cardmarket.fetch_day: singles prices from the next night on
        if gid and not state.get("cardmarket"):
            msgs.append(("🍥 <b>NARUTO · nu op Cardmarket</b>\nBandai's NARUTO CARD GAME staat in de catalogus. Vanaf nu meld ik goede prijzen.",
                         [[("Cardmarket", "https://www.cardmarket.com/en")]], lambda: state.update(cardmarket=day)))
    alerted = state.setdefault("alerted", {})
    for o in sorted(offers, key=lambda x: x["price"]):
        verdict, worth = naruto_band(o["name"], o["kind"], o["price"], bands)
        last = alerted.get(o["id"])
        if not worth or (last and o["price"] > last * 0.95):          # again only when at least 5% cheaper
            continue
        price = f"€{o['price']:.2f}".replace(".", ",")
        msgs.append((f"🍥 NARUTO · 🛒 <b>{o['source']}</b>\n{html.escape(o['name'][:90])}\n<b>{price}</b> ({o['note']})"
                     + (f" · {o['n']} aanbieders" if o["n"] else "") + f"\n{verdict}\n🟢 marktplaats met kopersbescherming; kies een verkoper met goede reviews",
                     [[(f"🛒 {o['source']}", o["url"]), ("📊 Radar", SITE_URL)]], lambda o=o: alerted.update({o["id"]: o["price"]})))
    for abbr, n, g in card_list_message(state):
        msgs.append((f"🍥 <b>NARUTO · kaartenlijst {abbr} staat online</b>\n{html.escape(g.get('name') or '')}: {n} kaarten.\n"
                     "Kaartprijzen en slabs worden vanaf nu gevolgd. Koopsignalen op waarde volgen zodra de rarities en pull rates zijn ingesteld.",
                     [[("📊 Radar", SITE_URL)]], lambda a=abbr: state.setdefault("card_lists", {}).update({a: day})))
    if send:
        for text, buttons, delivered in msgs[:8]:
            if sender(text, buttons=buttons):
                delivered()
    store.write_json(path, state, compact=False)
    log.info("naruto markets: %d offers, %d message(s)", len(offers), len(msgs))
    return {"offers": offers, "messages": [m[0] for m in msgs]}
