"""Box and slab watch for a set we want to own, for games whose English edition is hardly sold in Europe (Solo Leveling,
Union Arena UE17BT). The normal KOOP signal does not fit: there is no EU market price, and the value of the set sits in a
few very rare cards, so EV ÷ price says little about a sealed box.

Benchmark per edition = TCGplayer market price × ECB rate (config/alerts.yaml `box_watch`):
  ✅ good   ≤ good_pct × market
  🟠 fair   ≤ what importing one yourself costs: market × (1 + VAT) + shipping
  ⛔        above that
Sources: eBay US and NL (EBAY_DE shows none of it; deliverable to NL, price incl. shipping, and VAT for sellers outside the EU), CardTrader (EU sellers) and —
through retail.py, on every shop run — the shops. First run reports the best offer per edition; after that only when it is
≥ 5% cheaper or its verdict improves. State: data/state/boxwatch.json, written for delivered messages only."""
import datetime as dt
import html
import logging
import re
import statistics
from . import store

log = logging.getLogger("tcgwatcher.boxwatch")
SITE_URL = "https://np7editz-bot.github.io/TCGWatcher/"
JP = re.compile(r"(japan|\bjap\b|\bjpn?\b|\[j[ap]\]|giapponese|日本|korean|\bkor\b|chinese|\b(UA|EX)\d{2}BT\b)", re.I)
NOT_BOX = re.compile(r"(\bcase\b(?!\s*fresh)|\blot\b|sleeved|single|empty|opened|playmat|\bdeck\b|break\b|\brip\b|topper|promo|\bx\s?[2-9]\b|\b[2-9]\s?x\b|acrylic|protector|ascended|epoch|kayou)", re.I)
NEW_SET = re.compile(r"(\bvol(ume)?\.?\s*[2-9]\b|\bUEX\d{2}BT\b|\bUE(?!17)\d{2}BT\b)", re.I)      # a later Solo Leveling set, not UE17BT
RANK = {"✅": 0, "🟠": 1, "⛔": 2}


def is_solo(title):
    """Union Arena's Solo Leveling, not one of the other Solo Leveling card lines (Epoch Ascended, Mapniverse, Yu-Gi-Oh!)."""
    t = title or ""
    return bool(re.search(r"UE17BT", t, re.I) or (re.search(r"solo\s*level", t, re.I) and re.search(r"union\s*arena", t, re.I)))


def edition(title):
    t = title or ""
    if re.search(r"(\b2nd\b|second|zweite|tweede|\b2e?\s*ed)", t, re.I):
        return "second"
    if re.search(r"(\b1st\b|first|erste|eerste|\b1e?\s*ed)", t, re.I):
        return "first"
    return None


def new_products(cfg, state, day):
    """Sealed products that are new in the TCGplayer catalogue for our Solo Leveling groups: a third edition, a starter deck or a
    second set is listed there months before release (the second edition was)."""
    first, seen, out = "products" not in state, state.setdefault("products", {}), []
    for g in store.read_json(store.groups_path(cfg["category"]), {"results": []})["results"]:
        for p in (store.read_json(store.catalog_path(cfg["category"], g["groupId"])) or {}).get("results", []):
            if any(e.get("name") == "Number" and e.get("value") for e in p.get("extendedData") or []) or str(p["productId"]) in seen:
                continue
            if first:
                seen[str(p["productId"])] = day
            else:
                out.append({"id": str(p["productId"]), "name": p["name"], "set": g.get("name"), "date": (g.get("publishedOn") or "")[:10], "url": p.get("url"), "image": p.get("imageUrl")})
    return out


def benchmarks(cfg, day, rate):
    """edition → {market, good, fair} in €; an edition without a market price is left out."""
    doc = store.read_json(store.prices_path(cfg["category"], day), {"results": []})
    rows = {r["productId"]: r.get("marketPrice") for r in doc["results"] if r.get("marketPrice")}
    out = {}
    for ed, pid in cfg["editions"].items():
        if rows.get(pid):
            m = rows[pid] * rate
            out[ed] = {"market": round(m), "good": round(m * cfg.get("good_pct", 1.1)), "fair": round(m * (1 + cfg["vat"]) + cfg["import_shipping_eur"])}
    return out


def going_rate(offers, n=5, need=4):
    """edition → median of its cheapest offers right now, landed in NL. Shown as information only, never a reason for ✅: sellers keep
    asking the old price while the market falls (second edition: $188 → $110 in December 2026, eBay still asked ±€220)."""
    out = {}
    for ed in ("first", "second"):
        ps = sorted(o["price"] for o in offers if o["edition"] == ed)[:n]
        if len(ps) >= need:
            out[ed] = round(statistics.median(ps))
    return out


def with_going(marks, going):
    return {ed: dict(m, going=going[ed]) if (going or {}).get(ed) else m for ed, m in marks.items()}


def verdict(price, ed, marks):
    """Unknown edition is judged as the cheaper second edition: never call a possible reprint a bargain at first-edition price."""
    b = marks.get(ed or "second") or marks.get("first")
    if not b:
        return "⚪ geen marktprijs bekend"
    if price <= b["good"]:
        return f"✅ Goede prijs (markt VS €{b['market']}, goed t/m €{b['good']})"
    if price <= b["fair"]:
        return f"🟠 Redelijk: marktprijs plus import is ±€{b['fair']}, goed is t/m €{b['good']}"
    return f"⛔ Duur: Amerikaanse marktprijs €{b['market']}, met import ±€{b['fair']}" + (f"; andere aanbieders nu ±€{b['going']}" if b.get("going") else "")


ED_LABEL = {"first": "1e editie", "second": "2e editie", None: "editie niet vermeld, vraag het na"}


def landed(price, country, cfg, eu):
    """eBay price incl. shipping → what it costs in NL: sellers outside the EU add import VAT and handling (estimate)."""
    return round(price, 2) if (country or "").upper() in eu else round(price * (1 + cfg["vat"]) + cfg["handling_eur"], 2)


def ebay_boxes(client, cfg, rate, marks):
    from .ebay import EU, _price_eur
    floor = 0.5 * min((b["market"] for b in marks.values()), default=0)
    out, seen = [], set()
    for mp, q in [(m, q) for m in cfg["marketplaces"] for q in cfg["queries"]]:
        for it in client.search(q, mp, limit=100, extra_filter="deliveryCountry:NL"):
            t, loc = it.get("title") or "", ((it.get("itemLocation") or {}).get("country") or "").upper()
            s = it.get("seller") or {}
            if (it.get("itemId") in seen or not is_solo(t) or not re.search(r"(box|display)", t, re.I) or NOT_BOX.search(t) or NEW_SET.search(t) or JP.search(t) or loc in ("JP", "KR", "CN", "HK")
                    or not re.search(r"(UE17BT|engl)", t, re.I)):
                continue
            if float(s.get("feedbackPercentage") or 0) < cfg["min_feedback_pct"] or int(s.get("feedbackScore") or 0) < cfg["min_feedback_n"]:
                continue
            p = _price_eur(it, rate)
            if not p or p < floor:                      # a €30 'box' is a pack or a scam
                continue
            seen.add(it.get("itemId"))
            out.append({"source": "eBay", "title": t, "edition": edition(t), "price": landed(p, loc, cfg, EU), "country": loc, "url": it.get("itemWebUrl"),
                        "note": f"verkoper {s.get('username', '?')} ({s.get('feedbackPercentage')}%, {s.get('feedbackScore')})"
                                + ("" if loc in EU else " · incl. geschatte 21% btw")})
    return out


def cardtrader_boxes(ct, cfg, eu_cfg):
    from .cardtrader import EU
    out = []
    for e in ct.get("/expansions"):
        if (e.get("code") or "").lower() != cfg["cardtrader_expansion"]:
            continue
        names = {str(b["id"]): b.get("name") or "" for b in ct.get("/blueprints/export", {"expansion_id": e["id"]})}
        for bid, rows in ct.get("/marketplace/products", {"expansion_id": e["id"], "language": "en"}, sleep=1.2).items():
            n = names.get(str(bid), "")
            if not re.search(r"(booster\s*box|display)", n, re.I) or re.search(r"\bcase\b", n, re.I):
                continue
            ps = [p["price"]["cents"] / 100 + (eu_cfg.get("zero_fee_eur", 6) if (p.get("user") or {}).get("can_sell_via_hub") else eu_cfg.get("seller_shipping_eur", 15))
                  for p in rows if (p.get("price") or {}).get("currency") == "EUR" and not p.get("graded") and not p.get("on_vacation")
                  and ((p.get("user") or {}).get("country_code") or "").upper() in EU]
            if ps:
                out.append({"source": "CardTrader", "title": n, "edition": edition(n), "price": round(min(ps), 2), "country": "EU",
                            "url": f"https://www.cardtrader.com/cards/{bid}", "note": f"{len(ps)} aanbieder(s), incl. verzending"})
    return out


CARD_NO = re.compile(r"SLG-1-(\d{3})|(?<![\d/-])#?(0\d{2})(?![\d/])", re.I)
NOT_SLAB = re.compile(r"(winner|release\s*event|tournament|promo|UEPR|action\s*point|\bAP\s?-?0?\d{0,2}\b|\blot\b|proxy|custom|digital)", re.I)


def slab_offers(client, cfg, cards, rate):
    """Cheapest graded copy per star print and grade, landed in NL. Sellers write '048 … 1 STAR' or 'SLG-1-048 SR*', so a title
    is matched on Solo Leveling + card number + number of stars. Compared with doing it yourself: raw market price + grading."""
    from .ebay import EU, GRADE, _price_eur, ua_stars
    by = {(c["number"].split("-")[-1], {"S1": 1, "S2": 2, "S3": 3}[c["class"]]): c for c in cards if c.get("class") in ("S1", "S2", "S3") and c.get("price")}
    best, seen = {}, set()
    for mp, q in [(m, q) for m in cfg["marketplaces"] for q in cfg["slab_queries"]]:
        for it in client.search(q, mp, limit=200, extra_filter="deliveryCountry:NL"):
            t, loc = it.get("title") or "", ((it.get("itemLocation") or {}).get("country") or "").upper()
            g, no = GRADE.search(t), CARD_NO.search(t)
            if it.get("itemId") in seen or not g or not no or not re.search(r"solo\s*level", t, re.I) or JP.search(t) or NOT_SLAB.search(t) or loc in ("JP", "KR", "CN", "HK"):
                continue
            seen.add(it.get("itemId"))
            c = by.get((no.group(1) or no.group(2), ua_stars(t)))
            s = it.get("seller") or {}
            p = _price_eur(it, rate)
            if not c or not p or p < 0.5 * c["price"] * rate or float(s.get("feedbackPercentage") or 0) < cfg["min_feedback_pct"]:
                continue
            price, self_made = landed(p, loc, cfg, EU), round(c["price"] * rate + cfg["grading_eur"], 2)
            k = f"{c['key']}@{g.group(1).upper()}{float(g.group(2)):g}"
            n = (best.get(k) or {}).get("n", 0) + 1
            if k not in best or price < best[k]["price"]:
                best[k] = {"id": k, "key": c["key"], "name": re.sub(r"\s*\(.*", "", c["name"]), "number": c["number"].split("/")[-1], "class": c["class"], "grade": float(g.group(2)),
                           "grader": g.group(1).upper(), "price": price, "raw": round(c["price"] * rate, 2), "self": self_made, "ratio": round(price / self_made, 2),
                           "url": it.get("itemWebUrl"), "image": c.get("image"), "country": loc}
            best[k]["n"] = n
    return sorted(best.values(), key=lambda x: x["ratio"])


STARS = {"S3": "SR★★★", "S2": "SR★★", "S1": "★"}
NOT_RAW = re.compile(r"(\bPSA\b|\bBGS\b|\bCGC\b|\bSGC\b|\bTAG\b|\bACE\b|graded|slab|\bset of\b|play\s?set|\bx\s?[2-9]\b|\b[2-9]\s?x\b|bundle|booster|\bbox\b|damaged|\bHP\b|\bLP\b|\bMP\b|played|choose|pick|complete)", re.I)


def raw_offers(client, cfg, cards, slabs, rate):
    """Ungraded copies worth grading yourself. Only cards with at least `min_top_n` PSA 10 offers, because without those nobody knows
    what the graded card brings. net = (share_10 × cheapest PSA 10 + rest × PSA 9) × (1 − fee) − grading − landed raw price."""
    from .ebay import EU, _price_eur, ua_stars
    psa = {(s["key"], s["grade"]): s for s in slabs if s["grader"] == "PSA"}
    out = []
    for c in cards:
        top = psa.get((c["key"], 10.0))
        if c.get("class") not in STARS or not c.get("price") or not top or top["n"] < cfg["min_top_n"]:
            continue
        no, want, best = c["number"].split("-")[-1], {"S1": 1, "S2": 2, "S3": 3}[c["class"]], None
        for mp in cfg["marketplaces"]:
            for it in client.search(f"Union Arena Solo Leveling SLG-1-{no}", mp, limit=100, extra_filter="deliveryCountry:NL"):
                t, loc, s = it.get("title") or "", ((it.get("itemLocation") or {}).get("country") or "").upper(), it.get("seller") or {}
                n = CARD_NO.search(t)
                if (not n or (n.group(1) or n.group(2)) != no or ua_stars(t) != want or not re.search(r"(solo\s*level|UE17BT)", t, re.I) or NOT_RAW.search(t) or NOT_SLAB.search(t)
                        or JP.search(t) or loc in ("JP", "KR", "CN", "HK") or str(it.get("conditionId")) == "2750"):       # 2750 = graded
                    continue
                p = _price_eur(it, rate)
                if not p or p < 0.5 * c["price"] * rate or float(s.get("feedbackPercentage") or 0) < cfg["min_feedback_pct"] or int(s.get("feedbackScore") or 0) < cfg["min_feedback_n"]:
                    continue
                price = landed(p, loc, cfg, EU)
                if not best or price < best["price"]:
                    best = {"price": price, "url": it.get("itemWebUrl"), "country": loc, "title": t}
        if not best:
            continue
        nine = (psa.get((c["key"], 9.0)) or {}).get("price") or cfg["nine_vs_ten"] * top["price"]
        nine = min(nine, top["price"])
        net9, net10 = (round(x * (1 - cfg["fee_pct"] / 100) - cfg["grading_eur"] - best["price"]) for x in (nine, top["price"]))
        net = round(cfg["share_10"] * net10 + (1 - cfg["share_10"]) * net9)
        out.append({**best, "key": c["key"], "name": re.sub(r"\s*\(.*", "", c["name"]), "number": c["number"].split("/")[-1], "class": c["class"], "image": c.get("image"),
                    "market": round(c["price"] * rate), "psa10": round(top["price"]), "n10": top["n"], "net": net, "net9": net9, "net10": net10})
    return sorted([r for r in out if r["net"] >= cfg["min_net_eur"]], key=lambda r: -r["net"])


def _raw_line(r):
    return (f"<b>{html.escape(r['name'])} {STARS[r['class']]}</b> {r['number']}\n"
            f"Los <b>€{r['price']:.0f}</b> ({r['country']}, marktprijs VS €{r['market']}) · PSA 10 vanaf €{r['psa10']} ({r['n10']}× te koop)\n"
            f"PSA 10: {r['net10']:+d} · PSA 9: {r['net9']:+d} · verwacht gemiddeld <b>€{r['net']:+d}</b>")


def _market(cat, day):
    return {(r["productId"], r.get("subTypeName")): r["marketPrice"] for r in store.read_json(store.prices_path(cat, day), {"results": []})["results"] if r.get("marketPrice")} if day else {}


def movers(cfg, day, back=7):
    """Boxes and valuable cards against `back` days ago (nearest price day, at most 3 days older): [{name, usd, pct, box}], dearest first."""
    cat, d0 = cfg["category"], dt.date.fromisoformat(day)
    before = lambda n, slack: next((d for d in reversed(store.list_price_days(cat)) if n <= (d0 - dt.date.fromisoformat(d)).days <= n + slack), None)
    now, old, month, boxes, out = _market(cat, day), _market(cat, before(back, 3)), _market(cat, before(28, 7)), set(cfg["editions"].values()), {}
    for g in store.read_json(store.groups_path(cat), {"results": []})["results"]:
        for p in (store.read_json(store.catalog_path(cat, g["groupId"])) or {}).get("results", []):
            card = any(e.get("name") == "Number" and e.get("value") for e in p.get("extendedData") or [])
            for (pid, sub), usd in now.items():
                if pid == p["productId"] and (pid in boxes or card and usd >= cfg["movers"]["min_usd"]) and usd > out.get(pid, {}).get("usd", 0):
                    o, m = old.get((pid, sub)), month.get((pid, sub))
                    out[pid] = {"id": str(pid), "name": p["name"].replace("SOLO LEVELING - ", ""), "usd": usd, "pct": round(100 * (usd / o - 1)) if o else None, "pct30": round(100 * (usd / m - 1)) if m else None, "box": pid in boxes}
    return sorted(out.values(), key=lambda m: (not m["box"], -m["usd"]))


def market_message(cfg, st, day, rate):
    """Once per price day: big week moves at once; every 7 days the overview (boxes, supply, dearest cards). Returns (text, commit)."""
    if st.get("market_day") == day:
        return None, None
    rows, sup = movers(cfg, day), st.get("supply") or {}
    chg = lambda m: ", ".join(f"{v:+d}% {n}" for v, n in ((m["pct"], "week"), (m["pct30"], "maand")) if v is not None)
    line = lambda m: f"{'📦' if m['box'] else '•'} {html.escape(m['name'])} <b>€{m['usd'] * rate:.0f}</b>" + (f" ({chg(m)})" if chg(m) else "")
    since = lambda k: (dt.date.fromisoformat(day) - dt.date.fromisoformat(k)).days if k else 999
    if not rows:
        return None, None
    if since(st.get("overview_day")) >= 7:
        last = sup[max(sup)] if sup else {}
        old = next((sup[d] for d in sorted(sup, reverse=True) if since(d) >= 6), None)
        txt = (f"📊 <b>{cfg['short']} · weekoverzicht</b>\n" + "\n".join(line(m) for m in rows if m["box"])
               + (f"\nAanbod Engelse boxen: {last['n']} aanbiedingen" + (f" (vorige week {old['n']})" if old else "") + "".join(f"\nVraagprijs nu {ED_LABEL[e]}: ±€{v}" for e, v in (last.get("going") or {}).items()) if last else "")
               + "\n\n<b>Duurste kaarten</b>\n" + "\n".join(line(m) for m in [m for m in rows if not m["box"]][:10]) + "\n<i>Amerikaanse marktprijs, ongegradeerd.</i>")
        return txt, {"market_day": day, "overview_day": day}
    said = st.get("moved") or {}
    hit = [m for m in rows if m["pct"] is not None and abs(m["pct"]) >= cfg["movers"]["box_pct" if m["box"] else "card_pct"] and since(said.get(m["id"])) >= 7][:8]
    if not hit:
        return None, {"market_day": day}
    return (f"{'📈' if sum(m['pct'] for m in hit) > 0 else '📉'} <b>{cfg['short']} · prijs beweegt</b>\n" + "\n".join(line(m) for m in hit) + "\n<i>Amerikaanse marktprijs. Weinig verkopen, dus een uitschieter kan.</i>",
            {"market_day": day, "moved": {**said, **{m["id"]: day for m in hit}}})


def attach(game, state):
    """Page: tonight's best box offer and slabs on the game's own tab (build.py; read from the state so shop runs keep it)."""
    f = (state or {}).get("found") or {}
    for s in game.get("sets", []):
        o = sorted(f.get("boxes") or [], key=lambda o: o["price"])
        if o and not s.get("best_buy"):
            opt = [{"price": x["price"], "source": f"{x['source']} {x['country']} ({ED_LABEL[x['edition']]})", "url": x["url"], "status": "in_stock", "n": 1, "note": x["note"]} for x in o[:5]]
            s["best_buy"] = {**opt[0], "ratio": round((s.get("ev_eu_excl_saa") or 0) / opt[0]["price"], 3), "options": opt, "offers": len(o), "thin": False}
    slabs = {}
    for x in f.get("slabs") or []:
        g = slabs.setdefault(x["key"], {})
        k = str(float(x["grade"]))
        if k not in g or x["price"] < g[k]["low"]:
            g[k] = {"low": x["price"], "n": x["n"], "url": x["url"], "grader": x["grader"]}
    for c in game.get("cards", []):
        if slabs.get(c["key"]):
            c["slabs"] = slabs[c["key"]]


def run(day, send=True, ebay=None, ct=None, sender=None, today=None):
    from . import telegram
    from .build import LATEST
    from .cardtrader import CardTrader
    from .config import load_alerts
    from .ebay import EbayClient
    acfg = load_alerts()
    sender = sender or telegram.send
    latest = store.read_json(LATEST) or {}
    rate = (latest.get("fx") or {}).get("usd_eur")
    path = store.state_path("boxwatch")
    state = store.read_json(path, {})
    sent, today = 0, today or dt.datetime.now(dt.timezone.utc).date().isoformat()
    if not rate:
        return {"messages": 0}
    for name, cfg in (acfg.get("box_watch") or {}).items():
        marks = benchmarks(cfg, day, rate)
        st = state.setdefault(name, {"boxes": {}, "slabs": {}})
        offers, slabs, raws = [], [], []
        ebay = ebay or EbayClient()
        ct = ct or CardTrader()
        try:
            offers += ebay_boxes(ebay, cfg, rate, marks) if ebay.configured else []
        except Exception as e:  # noqa: BLE001
            log.warning("%s ebay: %s", name, e)
        try:
            slabs = slab_offers(ebay, cfg, ((latest.get("games") or {}).get(cfg["game"]) or {}).get("cards") or [], rate) if ebay.configured else []
        except Exception as e:  # noqa: BLE001
            log.warning("%s slabs: %s", name, e)
        try:
            raws = raw_offers(ebay, cfg, ((latest.get("games") or {}).get(cfg["game"]) or {}).get("cards") or [], slabs, rate) if slabs else []
        except Exception as e:  # noqa: BLE001
            log.warning("%s raw cards: %s", name, e)
        try:
            offers += cardtrader_boxes(ct, cfg, acfg.get("eu_landed") or {}) if ct.token else []
        except Exception as e:  # noqa: BLE001
            log.warning("%s cardtrader: %s", name, e)
        log.info("%s: benchmarks %s, %d box offers, %d slabs (prices only), %d raw cards worth grading", name, marks, len(offers), len(slabs), len(raws))
        if offers:
            going = going_rate(offers)
            marks = with_going(marks, going)
            st["supply"] = {d: v for d, v in sorted({**(st.get("supply") or {}), today: {"n": len(offers), "low": min(o["price"] for o in offers), "going": going}}.items())[-90:]}
        if offers or slabs:
            st["found"] = {"day": day, "boxes": sorted(offers, key=lambda o: o["price"])[:10], "slabs": slabs[:40]}
        best = {}
        for o in sorted(offers, key=lambda o: o["price"]):
            best.setdefault(o["edition"] or "unknown", o)
        news = []
        for ed, o in best.items():
            v, prev = verdict(o["price"], o["edition"], marks), st["boxes"].get(ed)
            again = prev and v[0] in "✅🟠" and (dt.date.fromisoformat(today) - dt.date.fromisoformat(prev["day"])).days >= 7      # a good price a week later is news again
            if prev and not again and o["price"] > 0.95 * prev["price"] and RANK.get(v[0], 3) >= RANK.get(prev["verdict"], 3):
                continue
            news.append((ed, o, v))
        if news:
            txt = f"⚔️ <b>{cfg['title']}</b>\n" + "\n\n".join(
                f"<b>{ED_LABEL[o['edition']]} · €{o['price']:.0f}</b> · {o['source']} ({o['country']})\n{v}\n<i>{html.escape(o['title'][:80])} · {html.escape(o['note'])}</i>" for _, o, v in news)
            if send and sender(txt, buttons=[[(f"🛒 {ED_LABEL[o['edition']][:10]} €{o['price']:.0f}", o["url"])] for _, o, _ in news] + [[("📊 Radar", SITE_URL)]]):
                sent += 1
                for ed, o, v in news:
                    st["boxes"][ed] = {"price": o["price"], "verdict": v[0], "day": today}
        fresh_products = new_products(cfg, st, day)[:5]
        if fresh_products:
            txt = (f"🆕 <b>{cfg['short']} · nieuw product aangekondigd</b>\n" + "\n".join(f"• <b>{html.escape(p['name'])}</b>" for p in fresh_products)
                   + f"\nSet: {html.escape(fresh_products[0]['set'] or '')}, release {fresh_products[0]['date']}\n"
                   "<i>Staat nu in de TCGplayer-catalogus. Bij UE17BT verkocht Bandai zelf via Premium Bandai VS (pre-order en loting, dagen open): kijk daar nu.</i>")
            if send and sender(txt, photo=fresh_products[0]["image"], buttons=[[("Premium Bandai VS", "https://p-bandai.com/us/"), ("TCGplayer", fresh_products[0]["url"] or SITE_URL)]]):
                sent += 1
                st["products"].update({p["id"]: day for p in fresh_products})
        txt, commit = market_message(cfg, st, day, rate)
        if send and commit and (not txt or sender(txt, buttons=[[("📊 Radar", SITE_URL)]])):
            sent += bool(txt)
            st.update(commit)
        # ungraded cards worth grading (owner 2026-12-30: no slabs in the messages); max 5 a day, back only when ≥ 10% cheaper
        said = st.setdefault("raws", {})
        quota = cfg.get("raws_per_day", 5) - (st.get("raw_count") or {}).get(today, 0)
        fresh = [r for r in raws if r["key"] not in said or r["price"] <= 0.9 * said[r["key"]]][:max(0, quota)]
        if fresh:
            txt = (f"💎 <b>{cfg['short']} · losse kaarten om te laten graden</b>\n\n" + "\n\n".join(_raw_line(r) for r in fresh)
                   + f"\n\n<i>Kaartprijs in NL incl. verzending en geschatte btw. Schatting: {cfg['share_10']:.0%} kans op PSA 10, graden €{cfg['grading_eur']}, 13% verkoopkosten. PSA 10-prijs is wat verkopers vragen, niet wat er betaald is. Vraag om scherpe foto's van hoeken en centrering.</i>")
            if send and sender(txt, photo=fresh[0]["image"], buttons=[[(f"🛒 {r['name'][:18]} {r['number'][-3:]} €{r['price']:.0f}", r["url"])] for r in fresh] + [[("📊 Radar", SITE_URL)]]):
                sent += 1
                said.update({r["key"]: r["price"] for r in fresh})
                st["raw_count"] = {today: (st.get("raw_count") or {}).get(today, 0) + len(fresh)}
    if send:
        store.write_json(path, state, compact=False)
    return {"messages": sent}
