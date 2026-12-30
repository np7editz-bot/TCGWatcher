"""Paper portfolio: every signal becomes a fictional purchase, so the signals can be checked against reality.

Positions (data/paper/positions.json, append-only):
  box   — 🎯 KOOP: one box at the all-in EU price of the signal; tracked as resale value (what a box sells for) AND EV then/now.
  raw   — 📈 grade-kans top 5: the RAW card bought at TCGplayer market (€); tracked as raw value. No grading assumed.
  slab  — 🏆 slab-koop top 5: the graded card at the EU listing price; tracked as cheapest EU listing of the same grade.
  control — every scored set NOT on a buy signal, one box at its all-in price, opened once per month (cohort): if the
            control group performs as well as the signals, the ratio predicts nothing and thresholds must change.

Monthly review (1st of the month, or `python -m tcgwatcher paper --report`): docs/paper-<YYYY-MM>.md + one Telegram message:
P&L per position type, hit rate, control vs signals, EV-then vs EV-now per box, and what to adjust.
"""
import datetime as dt
import logging
from . import store, ROOT
from .build import LATEST

log = logging.getLogger("tcgwatcher.paper")
PATH = store.DATA / "paper" / "positions.json"
SITE_URL = "https://np7editz-bot.github.io/TCGWatcher/"


def _load():
    return store.read_json(PATH, {"positions": []})


def real_positions():
    """Owner's real purchases (config/real_positions.yaml) as positions of kind 'real', valued like paper boxes/raws."""
    import yaml
    try:
        doc = yaml.safe_load(open(ROOT / "config" / "real_positions.yaml", encoding="utf-8")) or {}
    except FileNotFoundError:
        return []
    out = []
    for i, r in enumerate(doc.get("positions") or []):
        kind = r.get("kind", "box")
        out.append({"kind": "real", "real_kind": kind, "game": r.get("game", "dbfw"), "key": f"real:{i}:{r.get('code')}",
                    "code": r.get("code"), "name": r.get("note") or r.get("code"), "price": float(r.get("price") or 0),
                    "source": r.get("source") or "", "opened": str(r.get("date") or ""), "status": "open", "valuation": "cardmarket",
                    "grade": r.get("grade")})
    return out


def cheapest_raw(g, key):
    """Cheapest EU raw buy for a card, all-in (same options as the slab alert: CardTrader (Zero) / eBay / Cardmarket)."""
    c = next((c for c in g.get("cards", []) if c["key"] == key), None) or {}
    opts = []
    eu = c.get("eu") or {}
    if eu.get("low"):
        z = eu.get("zero_low")
        opts.append((z + 6) if z and z + 6 <= eu["low"] + 5 else eu["low"] + 5)
    if (c.get("raw_ebay") or {}).get("low"):
        opts.append(c["raw_ebay"]["low"])
    if (c.get("cm") or {}).get("low"):
        opts.append(c["cm"]["low"] + 5)
    return min(opts) if opts else None


def _save(doc):
    store.write_json(PATH, doc, compact=False)


def open_positions(day, latest, msgs, active_buy=()):
    """Called after alerts: turn today's signals into positions (idempotent per key+day) and open the monthly control cohort.
    `active_buy` = set codes whose KOOP episode is still active (alerted earlier) — they count as held, never as control."""
    doc = _load()
    live = [p for p in doc["positions"] if p["status"] != "void"]       # a voided position does not block a clean re-open
    have = {(p["kind"], p["key"], p["opened"]) for p in live}
    have_keys = {(p["kind"], p["key"]) for p in live if p["status"] == "open"}
    from .config import load_alerts
    cfg = load_alerts()
    thr0, excl = cfg.get("buy", {}).get("threshold", 0.8), set(cfg.get("exclude_flags", []))
    thr_by = cfg.get("buy", {}).get("threshold_by_game") or {}
    added = []

    def add(pos):
        if (pos["kind"], pos["key"], day) in have or (pos["kind"], pos["key"]) in have_keys:
            return
        pos.update({"opened": day, "status": "open"})
        doc["positions"].append(pos); added.append(pos)

    for gid, g in latest["games"].items():
      if not g.get("sets") or not g.get("paper", True):
        continue                                    # paper: false → watched and alerted, but not part of the test
      sets = {s["code"]: s for s in g.get("sets", [])}
      thr = thr_by.get(gid, thr0)
      # the KOOP rule itself (not the message): silent games build evidence too
      buy_codes = {code for code, s in sets.items() if s.get("best_buy") and (s["best_buy"].get("ratio") or 0) >= thr
                   and not (set(s["flags"]) & excl) and "presale" not in s["flags"]} | {c for c in active_buy if c in sets}
      for code in sorted(buy_codes):
        s = sets.get(code)
        if s and s.get("best_buy"):
            add({"kind": "box", "game": gid, "key": f"buy:{gid}:{code}", "code": code, "name": s["name"], "price": s["best_buy"]["price"],
                 "source": s["best_buy"]["source"], "ev_then": s["ev_eu_excl_saa"], "ratio_then": s["best_buy"]["ratio"],
                 "valuation": s.get("valuation", "tcgplayer")})
      cards = {c["key"]: c for c in g.get("cards", [])}
      for sg in g.get("grade_signals", [])[:5]:
        c = cards.get(sg["key"]) or {}
        eu = c.get("eu") or {}
        cmr = c.get("cm") or {}
        if eu.get("low"):
            price, src = round(eu["low"] + 5, 2), "CardTrader EU laagste ask + €5 verzending"
        elif cmr.get("avg30"):
            price, src = round(cmr["avg30"], 2), "Cardmarket 30d-verkopen"
        elif c.get("price"):
            price, src = round(c["price"] * latest["fx"]["usd_eur"], 2), "TCGplayer market (raw)"
        else:
            continue
        if price > (cfg.get("paper") or {}).get("raw_max_eur", 500):
            continue                                 # thin markets above this: asking prices swing, the position measures noise
        add({"kind": "raw", "game": gid, "key": sg["key"], "code": sg["set"], "name": f"{sg['name']} {sg['number']} {sg['class']}",
             "price": price, "source": src, "tcg_then": sg["raw_eur"], "psa10_then": sg["top_median"], "net_then": sg["net"]})
      for x in g.get("slab_signals", [])[:5]:
        add({"kind": "slab", "game": gid, "key": f"{x['key']}:{x['grade']}", "code": x["set"], "name": f"{x['name']} {x['number']} {x['grader']} {x['grade']:g}",
             "price": x["price"], "source": "eBay EU", "grade": x["grade"], "raw_then": x["raw_eur"], "card_key": x["key"]})
      # control cohort: once per month per game, every scored set without a buy signal
      month = day[:7]
      if not any(p["kind"] == "control" and p["status"] == "open" and p["opened"][:7] == month and p.get("game", "dbfw") == gid for p in doc["positions"]):
        buy_codes |= {p["code"] for p in doc["positions"] if p["kind"] == "box" and p["status"] == "open" and p.get("game", "dbfw") == gid}
        for code, s in sets.items():
            # the control group must be the same universe the KOOP rule picks from: sets it could have chosen but did not
            if code in buy_codes or not s.get("best_buy") or (set(s["flags"]) & excl) or "presale" in s["flags"] or s["best_buy"].get("thin"):
                continue
            # control at a MARKETPLACE price: a shop's fixed price never moves (FB07 €400 collgamers, FB06 €450 breakthecase),
            # so it measured nothing and pulled the control average to 0
            mk = [o for o in s["best_buy"].get("options") or [s["best_buy"]] if o.get("source", "").startswith(("CardTrader", "Cardmarket")) and not o.get("indicative")]
            if not mk:
                continue
            o = min(mk, key=lambda x: x["price"])
            add({"kind": "control", "game": gid, "key": f"control:{gid}:{code}:{month}", "code": code, "name": s["name"], "price": o["price"],
                 "source": o["source"], "ev_then": s["ev_eu_excl_saa"], "ratio_then": round(s["ev_eu_excl_saa"] / o["price"], 3) if o["price"] else None,
                 "valuation": s.get("valuation", "tcgplayer")})
    if added:
        _save(doc)
        log.info("paper: %d new position(s): %s", len(added), ", ".join(f"{p['kind']}:{p['code']}" for p in added))
    return added


def box_price_by_source(s, source):
    """Today's all-in price of a box from the SAME source as the purchase (a source switch is not a market move)."""
    src = (source or "").lower()
    if src.startswith("cardtrader"):
        return ((s.get("box") or {}).get("eu") or {}).get("landed")
    if src.startswith("cardmarket"):
        return (s.get("cm_box") or {}).get("landed")
    if src.startswith("ebay"):
        return (s.get("ebay_box") or {}).get("low")
    for r in s.get("retail", []):                   # a retailer: its own current price, in stock or pre-order
        if r.get("retailer") == source and r.get("price") and r.get("status") in ("in_stock", "preorder") and r.get("kind", "box") == "box":
            return r["price"]
    return None


def value_now(pos, latest, ebay_doc):
    """Current value of a position in €, with the same yardstick as the purchase (same source, same valuation)."""
    g = latest["games"].get(pos.get("game", "dbfw"), {})
    if pos["kind"] == "real":
        pos = dict(pos, kind={"box": "box", "raw": "raw", "slab": "slab"}.get(pos.get("real_kind"), "box"))
        if pos["kind"] == "raw":
            pos["key"] = pos["code"]                   # a raw purchase names the card key
        if pos["kind"] == "slab":
            if not pos.get("grade"):
                return None, None                      # a real slab needs `grade:` in real_positions.yaml to be valued
            pos["card_key"], pos["key"] = pos["code"], f"{pos['code']}:{pos['grade']}"
    if pos["kind"] in ("box", "control"):
        s = next((s for s in g.get("sets", []) if s["code"] == pos["code"]), None)
        if not s:
            return None, None
        val = pos.get("valuation") or "tcgplayer"
        eu_vals = ("cardmarket", "eu-mixed")
        ev_now = s.get("ev_eu_excl_saa") if (val in eu_vals and s.get("valuation") in eu_vals) else (
            s.get("ev_us_excl_saa") if val == "tcgplayer" else None)
        return box_price_by_source(s, pos.get("source")), ev_now
    if pos["kind"] == "raw":
        c = next((c for c in g.get("cards", []) if c["key"] == pos["key"]), None)
        if not c:
            return None, None
        src = pos.get("source", "")
        if src.startswith("CardTrader"):
            return (round(c["eu"]["low"] + 5, 2) if (c.get("eu") or {}).get("low") else None), None
        if src.startswith("Cardmarket"):
            return (round(c["cm"]["avg30"], 2) if (c.get("cm") or {}).get("avg30") else None), None
        return (round(c["price"] * latest["fx"]["usd_eur"], 2) if c.get("price") else None), None
    if pos["kind"] == "slab":
        c = (ebay_doc or {}).get("cards", {}).get(pos["card_key"])
        b = (c or {}).get("best", {}).get(str(float(pos["grade"])))
        return ((b or {}).get("eu_low") or (b or {}).get("low")), None
    return None, None


def report(day, latest=None, send=True):
    from .ebay import latest_day as ebay_latest
    latest = latest or store.read_json(LATEST)
    eb = ebay_latest()
    doc = _load()
    pos = [p for p in doc["positions"] if p["status"] == "open"] + real_positions()
    if not pos:
        log.info("paper: no open positions")
        return None
    from .config import load_alerts
    acfg = load_alerts()
    cap = (acfg.get("paper") or {}).get("raw_max_eur", 500)
    rows, tot = [], {}
    for p in pos:
        if p["kind"] == "raw" and p["price"] > cap:
            p = dict(p, kind="raw_big")                  # opened before the December cap: reported apart, no longer opened
        v, ev_now = value_now(dict(p, kind="raw") if p["kind"] == "raw_big" else p, latest, eb)
        pnl = (v - p["price"]) if v is not None else None
        t = tot.setdefault(p["kind"], {"cost": 0.0, "value": 0.0, "n": 0, "wins": 0, "unknown": 0})
        t["n"] += 1
        if v is None:
            t["unknown"] += 1                       # no price from the purchase source today: out of cost AND value
        else:
            t["cost"] += p["price"]; t["value"] += v; t["wins"] += pnl > 0
        rows.append((p, v, pnl, ev_now))
    lines = [f"# Paper-portfolio · stand {day}", "",
             "Elke melding is een fictieve aankoop; dit rapport vergelijkt de waarde nu met de aankoopprijs (zelfde maatstaf).",
             "Boxen: prijs nu bij DEZELFDE bron als de aankoop (een bronwissel is geen marktbeweging) + EV toen vs nu op dezelfde waardering. "
             "Raw: zelfde maatstaf als de aankoop (CardTrader ask+5 / Cardmarket 30d / TCGplayer). Slabs: goedkoopste EU-listing zelfde grade. "
             "Posities zonder prijs bij hun bron vandaag tellen niet mee in kosten én waarde.", "",
             "| soort | posities | kostprijs | waarde nu | P&L | winnaars |", "|---|---|---|---|---|---|"]
    tg = [f"📒 <b>Paper-portfolio · {day}</b>"]
    label = {"box": "🎯 boxen (koop)", "control": "⚪ controlegroep", "raw": f"📈 raw kaarten ≤ €{cap}", "raw_big": f"📈 raw > €{cap} (oud, niet meer geopend)",
             "slab": "🏆 slabs", "real": "💰 echt ingekocht"}
    for k in ("real", "box", "control", "raw", "raw_big", "slab"):
        t = tot.get(k)
        if not t:
            continue
        known = t["n"] - t["unknown"]
        pnl = t["value"] - t["cost"]
        pct = pnl / t["cost"] * 100 if t["cost"] else 0
        unk = f" · {t['unknown']} zonder prijs" if t["unknown"] else ""
        lines.append(f"| {label[k]} | {known}/{t['n']} | €{t['cost']:.0f} | €{t['value']:.0f} | {pnl:+.0f} ({pct:+.1f}%) | {t['wins']}/{known} |")
        tg.append(f"{label[k]}: {known} pos · €{t['cost']:.0f} → €{t['value']:.0f} · <b>{pct:+.1f}%</b> · {t['wins']}/{known} winnaars{unk}")
    box_pct = next((float(l.split("(")[-1].split("%")[0]) for l in lines if "boxen" in l), None)
    ctl_pct = next((float(l.split("(")[-1].split("%")[0]) for l in lines if "controlegroep" in l), None)
    verdict = ""
    if box_pct is not None and ctl_pct is not None:
        verdict = (f"Koopsignalen {box_pct:+.1f}% vs controlegroep {ctl_pct:+.1f}% → "
                   + ("de ratio voegt iets toe." if box_pct > ctl_pct + 2 else "geen aantoonbaar voordeel; drempel/EV-schatting herzien."))
        lines += ["", f"**Oordeel:** {verdict}"]; tg.append(verdict)
    gname = {"dbfw": "Fusion World", "dbs": "Masters", "riftbound": "Riftbound", "naruto": "Naruto", "solo": "Solo Leveling"}
    # per game: which kind works where (Riftbound boxes and DBS boxes behave differently)
    pg = {}
    for p, v, pnl, ev_now in rows:
        if v is None:
            continue
        t = pg.setdefault(p.get("game", "dbfw"), {}).setdefault(p["kind"], {"cost": 0.0, "value": 0.0, "n": 0, "wins": 0})
        t["cost"] += p["price"]; t["value"] += v; t["n"] += 1; t["wins"] += pnl > 0
    lines += ["", "## Per game", "", "| game | soort | posities | kostprijs | waarde nu | P&L | winnaars |", "|---|---|---|---|---|---|---|"]
    for gid in sorted(pg):
        for k in ("real", "box", "control", "raw", "raw_big", "slab"):
            t = pg[gid].get(k)
            if t:
                pct = (t["value"] - t["cost"]) / t["cost"] * 100 if t["cost"] else 0
                lines.append(f"| {gname.get(gid, gid)} | {label[k]} | {t['n']} | €{t['cost']:.0f} | €{t['value']:.0f} | {t['value'] - t['cost']:+.0f} ({pct:+.1f}%) | {t['wins']}/{t['n']} |")
    # sealed vs opened: what would the same boxes be worth opened today (hits + lottery on Cardmarket, × realisation)
    REAL = 0.8                                           # selling singles: fees, shipping, unsold commons
    SEALED = 0.9                                         # selling a sealed box: marketplace fee + shipping (the price is a buy-side ask)
    so, tg_open = [], {}
    for p, v, pnl, ev_now in rows:
        if p["kind"] not in ("box", "real") or (p["kind"] == "real" and p.get("real_kind", "box") != "box"):
            continue
        st = next((x for x in latest["games"].get(p.get("game", "dbfw"), {}).get("sets", []) if x["code"] == p["code"]), None)
        if not st or not st.get("ev_eu_excl_saa"):
            continue
        if v is None:
            continue                                  # no price at its source today: no comparison
        opened = (st["ev_eu_excl_saa"] + (st.get("ev_lottery_eu") or 0)) * REAL
        sealed = v * SEALED
        so.append(f"| {gname.get(p.get('game', 'dbfw'))} | {p['code']} | €{p['price']:.0f} | €{v:.0f} → €{sealed:.0f} | €{st['ev_eu_excl_saa']:.0f} + €{st.get('ev_lottery_eu') or 0:.0f} → €{opened:.0f} | "
                  + ("sealed" if sealed >= opened else "openen") + " |")
        t = tg_open.setdefault(p.get("game", "dbfw"), {"cost": 0.0, "sealed": 0.0, "open": 0.0})
        t["cost"] += p["price"]; t["sealed"] += sealed; t["open"] += opened
    if so:
        lines += ["", "## Box sealed houden of openen?", "",
                  f"Openen = hits + loterij (Signature/Ultimate/★★, gemiddeld per box) op Cardmarket-verkopen × {REAL} (fees, verzending, onverkochte kaarten). "
                  "Loterij middelt pas uit over meerdere boxen.", "",
                  "| game | set | koop | sealed nu → netto (×0,9) | open: hits + loterij → netto (×0,8) | beter |", "|---|---|---|---|---|---|"] + so
        for gid, t in tg_open.items():
            best = "sealed houden" if t["sealed"] >= t["open"] else "openen"
            lines.append(f"\n**{gname.get(gid, gid)}:** kost €{t['cost']:.0f} · sealed €{t['sealed']:.0f} ({(t['sealed'] - t['cost']) / t['cost'] * 100:+.1f}%) · "
                         f"open €{t['open']:.0f} ({(t['open'] - t['cost']) / t['cost'] * 100:+.1f}%) → {best}")
            tg.append(f"{gname.get(gid, gid)}: sealed {(t['sealed'] - t['cost']) / t['cost'] * 100:+.1f}% · openen {(t['open'] - t['cost']) / t['cost'] * 100:+.1f}%")
    # slab chances sent on Telegram: still profitable today?
    sent = store.read_json(store.state_path("alerts"), {}).get("sent_slabs", {})
    gs = {f"{gid}:{x['key']}": x for gid, g in latest["games"].items() for x in g.get("grade_signals", [])}
    if sent:
        per = {}
        for k, v0 in sent.items():
            gid = k.split(":")[0]
            now = gs.get(k)
            t = per.setdefault(gid, {"n": 0, "still": 0, "net0": 0.0, "net1": 0.0})
            t["n"] += 1; t["net0"] += v0.get("net") or 0
            if now:
                raw_now = cheapest_raw(latest["games"].get(gid, {}), now["key"])
                net_now = now["net"] - ((raw_now - now["raw_eur"]) if raw_now else 0)     # same adjustment the slab alert used
                if net_now >= 50:
                    t["still"] += 1; t["net1"] += net_now
        lines += ["", "## Slab-kansen (verstuurd op Telegram)", "",
                  "Netto = verwachte opbrengst na grading en fees min rawprijs (vraagprijzen, aanname 40% PSA 10). 'Nog rendabel' = vandaag nog ≥ €50 netto.", "",
                  "| game | gemeld | nog rendabel | gem. netto toen | gem. netto nu (rendabele) |", "|---|---|---|---|---|"]
        for gid, t in sorted(per.items()):
            lines.append(f"| {gname.get(gid, gid)} | {t['n']} | {t['still']} ({t['still'] / t['n']:.0%}) | €{t['net0'] / t['n']:.0f} | "
                         + (f"€{t['net1'] / t['still']:.0f}" if t["still"] else "—") + " |")
            tg.append(f"Slabs {gname.get(gid, gid)}: {t['still']}/{t['n']} nog rendabel")
    # the monthly checks of the plan (docs/plan-2026-11.md §5, docs/plan-2026-12.md), computed instead of hand-written
    today = dt.date.fromisoformat(day[:10])
    age = lambda p: (today - dt.date.fromisoformat(p["opened"][:10])).days
    chk = []
    def pct_of(kind, gid=None):
        t = pg.get(gid, {}).get(kind) if gid else tot.get(kind)
        return (t["value"] - t["cost"]) / t["cost"] * 100 if t and t["cost"] else None
    b, c = pct_of("box"), pct_of("control")
    if b is not None and c is not None:
        chk.append(("✅" if b > c + 2 else "❌") + f" **Boxen vs controle:** {b:+.1f}% vs {c:+.1f}% — "
                   + ("selectie voegt iets toe" if b > c + 2 else "geen voordeel: drempel of EV-model herzien"))
    drops = [(p["code"], (ev - p["ev_then"]) / p["ev_then"] * 100, age(p)) for p, v, pnl, ev in rows
             if p["kind"] in ("box", "control") and p.get("ev_then") and ev and age(p) >= 28]
    big = sorted({(code, round(d)) for code, d, a in drops if d < -15})
    chk.append(("✅" if not big else "⚠️") + " **EV-stabiliteit (posities ≥ 4 weken):** "
               + ("geen set > 15% gezakt" if not big else "gezakt: " + ", ".join(f"{c} {d:+d}%" for c, d in big) + " — jong gekocht? dan klopt de young-regel"))
    old_boxes = [(p, pnl) for p, v, pnl, ev in rows if p["kind"] == "box" and pnl is not None and age(p) >= 30]
    if old_boxes:
        ok = sum(1 for _, x in old_boxes if x >= 0)
        chk.append(("✅" if ok / len(old_boxes) >= 0.5 else "❌") + f" **Signaalkwaliteit:** {ok}/{len(old_boxes)} KOOP-signalen ≥ 30 dagen staan ≥ 0%"
                   + ("" if ok / len(old_boxes) >= 0.5 else " — overweeg min_offers ≥ 5"))
    reals = [p for p, *_ in rows if p["kind"] == "real"]
    chk.append(("✅" if reals else "⏳") + f" **Echte posities:** {len(reals)}" + ("" if reals else " — nog geen echte aankoop; zonder test geen bewijs"))
    for gid in sorted(pg):
        gb, gc = pct_of("box", gid), pct_of("control", gid)
        if gb is not None:
            chk.append(f"• **{gname.get(gid, gid)}:** boxen {gb:+.1f}%" + (f" vs controle {gc:+.1f}%" if gc is not None else "")
                       + f" · drempel {(acfg['buy'].get('threshold_by_game') or {}).get(gid, acfg['buy']['threshold'])}"
                       + (" · echte inkoop toegestaan" if gid in (acfg["buy"].get("real") or {}).get("games", []) else " · alleen papier"))
    lines += ["", "## Maandchecks", ""] + [f"- {x}" for x in chk]
    tg += [x.replace("**", "") for x in chk[:3]]
    try:                                                     # what the self-evaluation concludes from the signal log
        from . import evaluate
        ev_lines, ev_tg = evaluate.report_section(evaluate.evaluate(day[:10], latest, acfg))
        lines += ev_lines
        tg += ev_tg
    except Exception as e:  # noqa: BLE001
        log.error("evaluation section failed: %s", e)
    lines += ["", "## Posities", "", "| soort | set/kaart | geopend | koop € | bron | nu € | P&L | EV toen → nu |", "|---|---|---|---|---|---|---|---|"]
    for p, v, pnl, ev_now in sorted(rows, key=lambda r: (r[0]["kind"], r[0]["opened"])):
        ev = f"€{p['ev_then']:.0f} → €{ev_now:.0f}" if p.get("ev_then") is not None and ev_now is not None else "—"
        lines.append(f"| {p['kind']} · {gname.get(p.get('game', 'dbfw'), '')} | {p['code']} {p['name'][:40]} | {p['opened']} | {p['price']:.0f} | {p['source']} | {v if v is None else f'{v:.0f}'} | {'—' if pnl is None else f'{pnl:+.0f}'} | {ev} |")
    md = "\n".join(lines)
    path = ROOT / "docs" / f"paper-{day[:7]}.md"
    path.write_text(md, encoding="utf-8")
    if send:
        from . import telegram
        telegram.send("\n".join(tg), buttons=[[("📄 Rapport", f"https://github.com/np7editz-bot/TCGWatcher/blob/main/docs/paper-{day[:7]}.md"), ("📊 Radar", SITE_URL)]])
    log.info("paper report: %s (%d positions)", path, len(pos))
    return md
