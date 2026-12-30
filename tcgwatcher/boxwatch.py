"""Box and slab watch for a set we want to own, for games whose English edition is hardly sold in Europe (Solo Leveling,
Union Arena UE17BT). The normal KOOP signal does not fit: there is no EU market price, and the value of the set sits in a
few very rare cards, so EV ÷ price says little about a sealed box.

Benchmark per edition = TCGplayer market price × ECB rate (config/alerts.yaml `box_watch`):
  ✅ good   ≤ good_pct × market
  🟠 fair   ≤ what importing one yourself costs: market × (1 + VAT) + shipping
  ⛔        above that
Sources: eBay (deliverable to NL, price incl. shipping, and VAT for sellers outside the EU), CardTrader (EU sellers) and —
through retail.py, on every shop run — the shops. First run reports the best offer per edition; after that only when it is
≥ 5% cheaper or its verdict improves. State: data/state/boxwatch.json, written for delivered messages only."""
import datetime as dt
import html
import logging
import re
from . import store

log = logging.getLogger("tcgwatcher.boxwatch")
SITE_URL = "https://np7editz-bot.github.io/TCGWatcher/"
JP = re.compile(r"(japan|\bjap\b|\bjpn?\b|\[j[ap]\]|giapponese|日本|korean|\bkor\b|chinese|\b(UA|EX)\d{2}BT\b)", re.I)
NOT_BOX = re.compile(r"(\bcase\b(?!\s*fresh)|\blot\b|sleeved|single|empty|opened|playmat|\bdeck\b|break\b|\brip\b|topper|promo|\bx\s?[2-9]\b|\b[2-9]\s?x\b|acrylic|protector|ascended|epoch|kayou)", re.I)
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


def verdict(price, ed, marks):
    """Unknown edition is judged as the cheaper second edition: never call a possible reprint a bargain at first-edition price."""
    b = marks.get(ed or "second") or marks.get("first")
    if not b:
        return "⚪ geen marktprijs bekend"
    if price <= b["good"]:
        return f"✅ Goede prijs (markt VS €{b['market']}, goed t/m €{b['good']})"
    if price <= b["fair"]:
        return f"🟠 Redelijk: goedkoper dan zelf importeren (±€{b['fair']}), goed is t/m €{b['good']}"
    return f"⛔ Te duur: zelf importeren kost ±€{b['fair']}"


ED_LABEL = {"first": "1e editie", "second": "2e editie", None: "editie niet vermeld, vraag het na"}


def landed(price, country, cfg, eu):
    """eBay price incl. shipping → what it costs in NL: sellers outside the EU add import VAT and handling (estimate)."""
    return round(price, 2) if (country or "").upper() in eu else round(price * (1 + cfg["vat"]) + cfg["handling_eur"], 2)


def ebay_boxes(client, cfg, rate, marks):
    from .ebay import EU, _price_eur
    floor = 0.5 * min((b["market"] for b in marks.values()), default=0)
    out, seen = [], set()
    for q in cfg["queries"]:
        for it in client.search(q, "EBAY_DE", extra_filter="deliveryCountry:NL"):
            t, loc = it.get("title") or "", ((it.get("itemLocation") or {}).get("country") or "").upper()
            s = it.get("seller") or {}
            if (it.get("itemId") in seen or not is_solo(t) or not re.search(r"(box|display)", t, re.I) or NOT_BOX.search(t) or JP.search(t) or loc in ("JP", "KR", "CN", "HK")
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


def slab_offers(ebay_doc, cfg, game):
    """Cheapest graded copy per card and grade from the nightly eBay data, landed in NL, against the raw market price."""
    out = []
    for key, c in ((ebay_doc or {}).get("cards") or {}).items():
        if not key.startswith(game + ":") or not c.get("raw_eur"):
            continue
        for g in ("10.0", "9.5", "9.0"):
            b = (c.get("best") or {}).get(g)
            if not b:
                continue
            opts = [(round(b["low"], 2) if b.get("eu_low") == b["low"] else round(b["low"] * (1 + cfg["vat"]) + cfg["handling_eur"], 2), b["url"])]
            if b.get("eu_low"):
                opts.append((b["eu_low"], b["eu_url"]))
            price, url = min(opts)
            out.append({"id": f"{key}@{g}", "name": c["name"], "number": c["number"], "class": c["class"], "grade": g, "grader": b["grader"], "n": b["n"],
                        "price": price, "raw": c["raw_eur"], "ratio": round(price / c["raw_eur"], 2), "url": url, "image": c.get("image")})
    return sorted(out, key=lambda x: x["ratio"])


def _slab_line(s):
    v = "✅ voor de prijs van een losse kaart" if s["ratio"] <= 1.15 else "🟠 beperkte meerprijs" if s["ratio"] <= 1.6 else f"{s['ratio']:.1f}× de losse kaart"
    return (f"<b>{html.escape(s['name'])} {s['class'].replace('S3', 'SR★★★').replace('S2', 'SR★★').replace('S1', '★')}</b> {s['number']}\n"
            f"{s['grader']} {float(s['grade']):g} <b>€{s['price']:.0f}</b> · los €{s['raw']:.0f} · {v}")


def run(day, send=True, ebay=None, ct=None, sender=None):
    from . import telegram
    from .build import LATEST
    from .cardtrader import CardTrader
    from .config import load_alerts
    from .ebay import EbayClient, latest_day as ebay_latest
    acfg = load_alerts()
    sender = sender or telegram.send
    latest = store.read_json(LATEST) or {}
    rate = (latest.get("fx") or {}).get("usd_eur")
    path = store.state_path("boxwatch")
    state = store.read_json(path, {})
    sent = 0
    if not rate:
        return {"messages": 0}
    for name, cfg in (acfg.get("box_watch") or {}).items():
        marks = benchmarks(cfg, day, rate)
        st = state.setdefault(name, {"boxes": {}, "slabs": {}})
        offers = []
        ebay = ebay or EbayClient()
        ct = ct or CardTrader()
        try:
            offers += ebay_boxes(ebay, cfg, rate, marks) if ebay.configured else []
        except Exception as e:  # noqa: BLE001
            log.warning("%s ebay: %s", name, e)
        try:
            offers += cardtrader_boxes(ct, cfg, acfg.get("eu_landed") or {}) if ct.token else []
        except Exception as e:  # noqa: BLE001
            log.warning("%s cardtrader: %s", name, e)
        log.info("%s: benchmarks %s, %d box offers", name, marks, len(offers))
        best = {}
        for o in sorted(offers, key=lambda o: o["price"]):
            best.setdefault(o["edition"] or "unknown", o)
        news = []
        for ed, o in best.items():
            v, prev = verdict(o["price"], o["edition"], marks), st["boxes"].get(ed)
            if prev and o["price"] > 0.95 * prev["price"] and RANK.get(v[0], 3) >= RANK.get(prev["verdict"], 3):
                continue
            news.append((ed, o, v))
        if news:
            txt = f"⚔️ <b>{cfg['title']}</b>\n" + "\n\n".join(
                f"<b>{ED_LABEL[o['edition']]} · €{o['price']:.0f}</b> · {o['source']} ({o['country']})\n{v}\n<i>{html.escape(o['title'][:80])} · {html.escape(o['note'])}</i>" for _, o, v in news)
            if send and sender(txt, buttons=[[(f"🛒 {ED_LABEL[o['edition']][:10]} €{o['price']:.0f}", o["url"])] for _, o, _ in news] + [[("📊 Radar", SITE_URL)]]):
                sent += 1
                for ed, o, v in news:
                    st["boxes"][ed] = {"price": o["price"], "verdict": v[0], "day": day}
        # slabs: max 5 a day; a card/grade comes back only when at least 10% cheaper
        fresh = [s for s in slab_offers(ebay_latest(), cfg, cfg["game"]) if s["id"] not in st["slabs"] or s["price"] <= 0.9 * st["slabs"][s["id"]]][:5]
        if fresh:
            txt = f"🏆 <b>{cfg['short']} · slabs</b>\n\n" + "\n\n".join(_slab_line(s) for s in fresh) + "\n\n<i>Prijs in NL, buiten de EU incl. geschatte btw. Controleer titel, taal (Engels) en foto.</i>"
            if send and sender(txt, photo=fresh[0]["image"], buttons=[[(f"🛒 {s['name'][:18]} {s['grader']} {float(s['grade']):g} €{s['price']:.0f}", s["url"])] for s in fresh]):
                sent += 1
                st["slabs"].update({s["id"]: s["price"] for s in fresh})
    if send:
        store.write_json(path, state, compact=False)
    return {"messages": sent}
