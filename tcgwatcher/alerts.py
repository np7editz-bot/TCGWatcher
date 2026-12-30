"""Alerts v3 — only things you can act on now.

  🎯 KOOP        EV€ of hits (excl. ★★) ÷ cheapest EU buy option (CardTrader EU ask or a retailer with stock/pre-order)
                 ≥ buy.threshold. One card per episode; repeats only when the best price drops ≥ buy.rearm_improvement.
  🆕 productlijn new set in the TCGplayer catalogue (= the moment EU pre-orders open), new sealed product.
  🏪 retail      handled in retail.py: only box/case → in stock / pre-order, and only when it is worth buying
                 (ratio ≥ buy.near) or the set is not released yet.
  📋 briefing    weekly (Sunday) by default — `briefing: daily|weekly|off` in config/alerts.yaml.
  ⚠️ quality     only on FAIL (page not updated). Everything else stays in data/ and on the page.
Muting: send `/mute FB10` (or `/mute all`, `/unmute FB10`, `/status`) to the bot; read at the start of each run.
State (data/state/alerts.json): active episodes, seen groups/sealed, muted sets, previous ranking, quality fingerprint.
"""
import datetime as dt
import json
import logging
from .config import load_alerts, load_games
from . import store, telegram
from .build import LATEST

log = logging.getLogger("tcgwatcher.alerts")
SITE_URL = "https://np7editz-bot.github.io/TCGWatcher/"
MAX_PER_RUN = 8        # safety net: a run never floods the chat; the rest stays in data/alerts/<day>.json


def run(day, quality=None, send=True):
    cfg = load_alerts()
    games = load_games()
    latest = store.read_json(LATEST)
    if latest:
        FX["rate"] = latest.get("fx", {}).get("usd_eur", 0.9)
    quality = quality or store.read_json(store.quality_path(day), {})
    state = store.read_json(store.state_path("alerts"), {})
    for k, v in {"active": {}, "seen_groups": {}, "seen_sealed": {}, "muted": [], "prev_ranking": {}, "quality_fp": ""}.items():
        state.setdefault(k, v)
    msgs = []   # each: {"key","kind","text","photo","buttons"}

    # 0. bot commands
    for cmd, arg in (telegram.commands() if send else []):
        if cmd == "mute" and arg:
            state["muted"] = sorted(set(state["muted"]) | {arg})
        elif cmd == "unmute" and arg:
            state["muted"] = [m for m in state["muted"] if m != arg] if arg != "ALL" else []
        elif cmd == "status":
            msgs.append(_m(f"status:{day}", "status", f"🤖 TCGWatcher draait. Gemute sets: {', '.join(state['muted']) or 'geen'}. Laatste data-dag: {day}."))
    muted = set(state["muted"])

    # 1. data quality: only when the set of findings changes, or on fail
    fp = "|".join(sorted(f"{g}:{f['code']}:{','.join(f.get('ids', [])[:5])}" for g, v in quality.get("games", {}).items() for f in v.get("findings", [])))
    q_mode = cfg.get("quality_issues")
    if q_mode and quality.get("status") == "fail" or (q_mode is True and quality.get("status") == "warn" and fp != state["quality_fp"]):
        findings = [f"{g}: {f['code']}" for g, v in quality.get("games", {}).items() for f in v.get("findings", [])]
        lvl = "FAIL — pagina niet bijgewerkt" if quality["status"] == "fail" else "gewijzigd"
        msgs.append(_m(f"quality:{day}", "quality", f"⚠️ <b>Datakwaliteit {lvl}</b>\n" + "\n".join("• " + x for x in findings[:8])
                       + f"\n<i>Bekende TCGplayer-catalogusfouten; details in data/quality/{day}.json</i>",
                       buttons=[[("Rapport", f"https://github.com/np7editz-bot/TCGWatcher/blob/main/data/quality/{day}.json")]]))
    state["quality_fp"] = fp

    # 2. new product lines (earliest pre-order signal)
    for gid, g in games.items():
        cat = g["tcgcsv_category"]
        groups = store.read_json(store.groups_path(cat), {"results": []})["results"]
        seen = state["seen_groups"].setdefault(str(cat), {})
        first_run = not seen
        for grp in groups:
            k = str(grp["groupId"])
            if k not in seen:
                seen[k] = {"abbr": grp.get("abbreviation"), "name": grp.get("name"), "published": (grp.get("publishedOn") or "")[:10], "seen": day}
                if cfg.get("new_group") and not first_run:
                    msgs.append(_m(f"new_group:{cat}:{k}", "new_group",
                                   f"🆕 <b>{g['short']} · nieuwe productlijn</b>\n<b>{grp.get('name')}</b> ({grp.get('abbreviation') or '—'})\n"
                                   f"Release {(grp.get('publishedOn') or '')[:10]} · nu in de TCGplayer-catalogus — pre-orders bij EU-shops openen meestal rond dit moment.",
                                   buttons=[[("TCGplayer", f"https://www.tcgplayer.com/search/{ {'dbfw': 'dragon-ball-super-fusion-world', 'dbs': 'dragon-ball-super-ccg', 'solo': 'union-arena', 'riftbound': 'riftbound-league-of-legends-trading-card-game'}.get(gid, 'naruto-card-game')}/product?q={grp.get('name','').replace(' ', '%20')}"), ("Radar", SITE_URL)]]))

    # 2b. new expansions on CardTrader (they list sets months ahead: Riftbound 'Legacy' for Jan 2027) — earliest 'what is coming'
    try:
        from .cardtrader import latest_day as ct_latest
        ctd = ct_latest() or {}
        seen_x = state.setdefault("seen_expansions", {})
        first_x = not seen_x
        for code, e in (ctd.get("expansions") or {}).items():
            if code not in seen_x:
                seen_x[code] = {"name": e.get("name"), "seen": day}
                if not first_x:
                    msgs.append(_m(f"new_expansion:{code}", "news",
                                   f"📰 <b>Nieuwe set bij CardTrader</b>\n<b>{e.get('name')}</b> ({code}) staat nu in de catalogus — "
                                   f"meestal maanden vóór release; pre-orders volgen.",
                                   buttons=[[("TCGplayer", "https://www.tcgplayer.com/search/all/product?q=" + str(e.get("name") or "").replace(" ", "%20")), ("Radar", SITE_URL)]]))
    except Exception as e:  # noqa: BLE001
        log.warning("expansion watch: %s", e)

    if latest:
        for gid, gdata in latest["games"].items():
            # 3. new sealed products
            seen_s = state["seen_sealed"].setdefault(gid, {})
            first = not seen_s
            for s in gdata["sets"] + gdata.get("starters", []):
                sealed = [s[k] for k in ("box", "case", "pack") if s.get(k)] if "box" in s else s.get("products", [])
                for sp in sealed:
                    k = str(sp["product_id"])
                    if k not in seen_s:
                        seen_s[k] = {"name": sp["name"], "seen": day}
                        if cfg.get("new_sealed_product") and not first:
                            msgs.append(_m(f"new_sealed:{gid}:{k}", "new_sealed",
                                           f"📦 <b>{gdata['short']} · nieuw sealed product</b>\n<b>{sp['name']}</b>"
                                           + (f"\n{_usd(sp['price'])} ({sp['price_src']})" if sp.get("price") else "") + ("\n🟡 presale" if sp.get("presale") else ""),
                                           photo=sp.get("image"), buttons=[[("TCGplayer", sp.get("url") or SITE_URL), ("Radar", SITE_URL)]]))
            # 4. buy signal on the EU ratio: EV€ ÷ cheapest EU buy option (see build.best_buy)
            if not gdata.get("alerts", True):
                continue                                   # silent game: page + paper portfolio only
            ranked = [s for s in gdata["sets"] if s.get("ratio_eu") is not None or s.get("best_buy")]
            ranked.sort(key=lambda s: -((s.get("best_buy") or {}).get("ratio") or 0))
            buy = dict(cfg.get("buy", {"threshold": 0.8, "rearm_improvement": 0.1}))
            buy["threshold"] = (buy.get("threshold_by_game") or {}).get(gid, buy["threshold"])   # uncalibrated games: wider margin
            for pos, s in enumerate(ranked, 1):
                key = f"buy:{gid}:{s['code']}"
                bb = s.get("best_buy")
                if not bb or set(s["flags"]) & set(cfg.get("exclude_flags", [])) or "presale" in s["flags"] or s["code"] in muted or "ALL" in muted:
                    state["active"].pop(key, None)
                    continue
                ratio = bb["ratio"] or 0
                # price history per set (last 10 days) for the 📉 drop signal and the weekly overview
                hist = state.setdefault("box_hist", {}).setdefault(f"{gid}:{s['code']}", [])
                if not hist or hist[-1][0] != day:
                    hist.append([day, bb["price"]]); del hist[:-10]
                week = [p for d, p in hist if (dt.date.fromisoformat(day) - dt.date.fromisoformat(d)).days <= 7]
                if ratio >= 0.6 and len(week) >= 3 and bb["price"] <= 0.9 * max(week):
                    dkey = f"drop:{gid}:{s['code']}:{dt.date.fromisoformat(day).isocalendar()[1]}"
                    if dkey not in state.setdefault("drops", {}):
                        m = drop_card(gid, gdata, s, max(week), buy["threshold"])
                        m["on_sent"] = {"drops": (dkey, day)}
                        msgs.append(m)
                if ratio < buy["threshold"]:
                    state["active"].pop(key, None)
                    nkey = f"near:{gid}:{s['code']}"
                    if ratio >= buy["threshold"] - buy.get("near_margin", 0.07):
                        if nkey not in state.setdefault("near", {}):
                            m = near_card(gid, gdata, s, buy["threshold"])
                            m["on_sent"] = {"near": (nkey, {"since": day, "price": bb["price"]})}
                            msgs.append(m)
                    else:
                        state.setdefault("near", {}).pop(nkey, None)    # left the zone: a later approach alerts again
                    continue
                state.setdefault("near", {}).pop(f"near:{gid}:{s['code']}", None)
                ep = state["active"].get(key)
                if ep and not (isinstance(ep, dict) and bb["price"] <= ep["price"] * (1 - buy.get("rearm_improvement", 0.1))):
                    continue        # already alerted this episode and the price did not improve enough
                m = buy_card(gid, gdata, s, pos, len(ranked), buy, again=bool(ep))
                m["on_sent"] = {"active": (key, {"since": (ep or {}).get("since", day) if isinstance(ep, dict) else day, "price": bb["price"], "ratio": ratio})}
                msgs.append(m)

            # 4a. pack bundles with a computed EV (Gift of the Rift): same threshold, one episode per bundle
            for b in gdata.get("bundles", []):
                if b.get("kind") != "packs" or not b.get("buy") or not b.get("ratio"):
                    continue
                if b.get("presale") or b.get("code") in muted or "ALL" in muted:
                    continue                                # not released yet (young by definition) or muted
                if b["buy"]["source"] == "Cardmarket" and not gdata.get("cardmarket_box_buy", True):
                    continue                                # all-language Cardmarket low (Riftbound has a Chinese edition)
                key = f"buy_bundle:{gid}:{b.get('code') or b['name']}"
                if b["ratio"] < buy["threshold"] or b["priced"] < b["n"] - 1:      # at most one unpriced part (the promo)
                    state["active"].pop(key, None)
                    continue
                ep = state["active"].get(key)
                if ep and not b["buy"]["price"] <= ep["price"] * (1 - buy.get("rearm_improvement", 0.1)):
                    continue
                parts = ", ".join(f"{c['name']} {_eur(c['price_eur'])}" for c in b["contents"] if c.get("price_eur"))
                msgs.append(dict(_m(key, "buy",
                                    f"🎯 <b>KOOP · {gdata['short']} · {b['name']}</b>\n"
                                    f"Inhoud-EV <b>{_eur(b['sum_eur'])}</b> vs prijs <b>{_eur(b['buy']['price'])}</b> ({b['buy']['source']}) → ratio <b>{b['ratio']:.2f}</b>"
                                    f"{' · pre-order' if b.get('presale') else ''}\n<i>{parts}</i>\n{b.get('note', '')}",
                                    photo=b.get("image"), buttons=[[("🛒 " + b["buy"]["source"].split(" (")[0], b["buy"]["url"]), ("📊 Radar", SITE_URL)]]),
                                on_sent={"active": (key, {"since": (ep or {}).get("since", day), "price": b["buy"]["price"], "ratio": b["ratio"]})}))

        # 4b. slabs: the 5 best cards to buy now for graded value — one card per message (photo, where-to-buy comparison,
        #     one button per shop). Each run: up to 5 cards not sent before; a sent card again only when net ≥ +25% or raw ≤ −10%.
        buy_min = cfg.get("grading", {}).get("min_profit_eur", 50)
        all_items = []                                     # one top 5 across games (Fusion World, Riftbound, …), by net
        for gid, gdata in latest["games"].items():
            if not gdata.get("alerts", True):
                continue
            cards = {c["key"]: c for c in gdata.get("cards", [])}
            slabs = {x["key"]: x for x in gdata.get("slab_signals", [])}
            items = []
            for g in gdata.get("grade_signals", []):
                if g["set"] in muted:
                    continue
                c = cards.get(g["key"]) or {}
                opts = []                                   # raw: where is it cheapest, all-in?
                eu = c.get("eu") or {}
                if eu.get("low"):
                    zero = eu.get("zero_low")
                    use_zero = bool(zero) and zero + 6 <= eu["low"] + 5
                    opts.append({"src": "CardTrader" + (" Zero" if use_zero else ""),
                                 "price": round((zero + 6) if use_zero else (eu["low"] + 5), 2), "url": eu["url"]})
                re_ = c.get("raw_ebay") or {}
                if re_.get("low"):
                    opts.append({"src": f"eBay ({re_['n']} EU)", "price": re_["low"], "url": re_["url"]})
                cmc = c.get("cm") or {}
                if cmc.get("low"):
                    opts.append({"src": "Cardmarket", "price": round(cmc["low"] + 5, 2),
                                 "url": cmc.get("url") or "https://www.cardmarket.com/en/DragonBallSuper/Products/Search?searchString=" + g["number"]})
                opts.sort(key=lambda o: o["price"])
                if not opts:
                    continue                            # nothing to buy in the EU today → page only (with a Cardmarket search), no message
                raw_price = opts[0]["price"]
                net = round(g["net"] - (raw_price - g["raw_eur"]), 2)
                if net < buy_min:
                    continue
                items.append({"gid": gid, "short": gdata.get("short", gid), "key": g["key"], "g": g, "c": c, "opts": opts, "raw": raw_price, "net": net, "slab": slabs.get(g["key"])})
            all_items += items
            for key in [k for k in state["active"] if k.startswith(f"slab:{gid}:")]:
                state["active"].pop(key, None)             # legacy episodes: rotation is tracked in sent_slabs now
        all_items.sort(key=lambda i: -i["net"])
        # ONE message a day with 5 slab chances that were NOT sent before (owner 2026-11-12: sent ones live on the radar,
        # next day brings new ones). Every game with an unsent candidate gets a slot, then by net with at most 2 per game.
        # A sent card never comes back; the page keeps all of them, marked 📨.
        sent = state.setdefault("sent_slabs", {})
        # a card already sent comes back only when it got ≥ 20% cheaper than when it was sent: that is a new chance
        def _fresh(i):
            prev = sent.get(f"{i['gid']}:{i['key']}")
            if not prev:
                return True
            if prev.get("raw") and i["raw"] <= 0.8 * prev["raw"]:
                i["cheaper_than"] = prev["raw"]
                return True
            return False
        fresh = [i for i in all_items if _fresh(i)]
        top = pick_top5(fresh)
        if top:
            keys = [f"{i['gid']}:{i['key']}" for i in top]
            lines, btns = [], []
            for rank, i in enumerate(top, 1):
                g, o = i["g"], i["opts"][0]
                cls = "Gold (Manga)" if i["key"].endswith(":GOLD") else g["class"].replace("_AA", " AA")
                thin = " · ⚠️ dunne markt" if g["top_n"] < cfg.get("grading", {}).get("min_top_n", 3) else ""
                lines.append(f"<b>#{rank} · {_card(g['name'], g['number'])} {cls}</b> · {i['short']} {g['set']}"
                             + (f" · 🔻 was €{i['cheaper_than']:.0f} bij melding" if i.get("cheaper_than") else "") + "\n"
                             f"raw <b>€{i['raw']:.0f}</b> ({o['src'].split(' (')[0]}) → {g['service']} {g['top_grade']} €{g['top_median']:.0f} "
                             f"({g['top_n']} listings{thin}) · netto <b>€{i['net']:.0f}</b>"
                             + (f"\n⚠️ {1 - i['raw'] / g['raw_eur']:.0%} onder marktwaarde — check verkoper" if i["raw"] < 0.5 * g["raw_eur"] else ""))
                btns.append([(f"🛒 #{rank} €{i['raw']:.0f} · {o['src'].split(' (')[0]}", o["url"])])
            games = " · ".join(dict.fromkeys(i["short"] for i in top))
            left = len(fresh) - len(top)
            txt = (f"🏆 <b>{len(top)} nieuwe slab-kansen · {games}</b>\n\n" + "\n\n".join(lines)
                   + f"\n\n<i>Raw all-in naar NL; netto na grading en fees, aanname 40% PSA 10, vraagprijzen als proxy. "
                     f"Eerder gemelde ({len(sent)}) staan op de radar met 📨{f'; nog {left} nieuwe voor de komende dagen' if left > 0 else ''}.</i>")
            # one card: its picture on the message itself (an album needs ≥ 2 photos); more: album first, then this text
            m = _m(f"slab_new:{day}", "slab", txt, photo=_big(top[0]["c"].get("image")) if len(top) == 1 else None,
                   buttons=btns + [[("📊 Alle slabs", SITE_URL)]])
            m["album"] = [(_big(i["c"].get("image")),
                           f"<b>#{r} · {_card(i['g']['name'], i['g']['number'])} {i['g']['class'].replace('_AA', ' AA')}</b> · {i['short']} {i['g']['set']}\n"
                           f"raw €{i['raw']:.0f} → netto €{i['net']:.0f}") for r, i in enumerate(top, 1)]
            m["on_sent"] = {"sent_slabs": [(k, {"day": day, "net": i["net"], "raw": i["raw"], "rank": r}) for r, (k, i) in enumerate(zip(keys, top), 1)]}
            msgs.append(m)

        # 5. briefing: daily | weekly (Sunday) | off
        mode = cfg.get("briefing", "weekly")
        if mode == "daily" or (mode == "weekly" and dt.date.fromisoformat(day).weekday() == 6):
            msgs.append(weekly_overview(day, latest, state, cfg))
        else:
            _remember_ranking(latest, state)

    if not msgs:
        quiet = quiet_status(day, latest, state)
        if quiet:
            msgs.append(quiet)

    # Episodes and sent_slabs are recorded only for messages that were actually delivered: a capped or failed send must
    # not suppress the card next run. --no-send records nothing.
    log.info("%d message(s) for %s (muted: %s)", len(msgs), day, ",".join(sorted(muted)) or "-")
    if len(msgs) > MAX_PER_RUN:
        log.warning("%d messages, capping at %d (rest only in data/alerts)", len(msgs), MAX_PER_RUN)
    # cap by importance, not by construction order: a flood of news must never push a KOOP/SLAB past the cap
    prio = {"buy": 0, "drop": 1, "slab": 2, "near": 3, "retail": 4, "briefing": 5, "quality": 6, "news": 7, "new_sealed": 8, "new_group": 9, "status": 10}
    msgs.sort(key=lambda m: prio.get(m["kind"], 9))
    for m in msgs:
        m["delivered"] = False
    if send:
        for m in msgs[:MAX_PER_RUN]:
            photo = m.get("photo")
            if m.get("album") and len(m["album"]) > 1 and not telegram.send_album(m["album"]):
                photo = photo or m["album"][0][0]           # album failed: at least the #1 picture on the text
            ok = telegram.send(m["text"], photo=photo, buttons=m.get("buttons"))
            m["delivered"] = bool(ok)
            if ok:
                state["last_message"] = day
            if ok and m.get("on_sent"):
                for bucket, kv in m["on_sent"].items():
                    for k, v in (kv if isinstance(kv, list) else [kv]):
                        state.setdefault(bucket, {})[k] = v
    store.write_json(store.alerts_path(day), {"day": day, "alerts": [{k: v for k, v in m.items() if k not in ("buttons", "on_sent")} | {"buttons": m.get("buttons")} for m in msgs]}, compact=False)
    store.write_json(store.state_path("alerts"), state, compact=False)
    return msgs


def quiet_status(day, latest, state, after=2):
    """✅ short sign of life after `after` nights without any message. Two silent nights (28–29 Dec) looked like a broken
    tool to the owner while every run was fine and box prices simply had not moved. None = nothing to say yet."""
    last = state.get("last_message")
    if not last:
        state["last_message"] = day                      # first run with this rule: start counting now
        return None
    if not latest or (dt.date.fromisoformat(day) - dt.date.fromisoformat(last)).days < after:
        return None
    thr = load_alerts().get("buy", {})
    rows = []
    for gid, g in latest["games"].items():
        t = (thr.get("threshold_by_game") or {}).get(gid, thr.get("threshold", 0.8))
        for s in g.get("sets", []):
            bb = s.get("best_buy") or {}
            if (bb.get("ratio") or 0) >= t and not set(s.get("flags") or []) & {"young", "presale", "no_cards", "manga", "story", "thin", "low_coverage"}:
                rows.append((bb["ratio"], f"🎯 {g['short']} {s['code']} · ratio {bb['ratio']:.2f} · €{bb['price']:.0f} {bb['source']}"))
    rows = [r for _, r in sorted(rows, reverse=True)[:4]]
    return _m(f"quiet:{day}", "status",
              f"✅ <b>Alles draait, geen nieuws</b>\nSinds {last[8:]}-{last[5:7]} geen nieuwe koopkans, prijsdaling of slab.\n"
              + ("\n<b>Nog steeds koopwaardig</b>\n" + "\n".join(rows) if rows else "Geen set staat nu boven de koopgrens."),
              buttons=[[("📊 Radar", SITE_URL)]])


def real_buy_checks(gid, gdata, s, buy):
    """The rules for a REAL purchase (config buy.real; plan 2026-11 §2, review 2026-12) checked on this set, so a KOOP message
    says at once whether it is a real buy or a paper signal. Returns ([(ok, label)], verdict line)."""
    import datetime as dt
    from .paper import real_positions
    r = buy.get("real") or {}
    bb = s["best_buy"]
    day = dt.date.today()
    try:
        age = (day - dt.date.fromisoformat((s.get("published") or "")[:10])).days
    except ValueError:
        age = None
    month = day.strftime("%Y-%m")
    held = sum(1 for p in real_positions() if p.get("game") == gid and p.get("code") == s["code"] and str(p.get("opened", ""))[:7] == month)
    checks = [
        ((bb.get("ratio") or 0) >= r.get("min_ratio", 0.85), f"ratio ≥ {r.get('min_ratio', 0.85)}"),
        (age is not None and age >= r.get("min_age_days", 28), f"≥ {r.get('min_age_days', 28) // 7} wk uit" + (f" ({age} d)" if age is not None else "")),
        (s.get("valuation") == r.get("valuation", "cardmarket"), "Cardmarket-waardering"),
        ((bb.get("offers") or 0) >= r.get("min_offers", 3) and not bb.get("indicative"), f"≥ {r.get('min_offers', 3)} aanbieders"),
        (held < r.get("max_per_set_per_month", 1), "nog geen box deze maand"),
        (gid in r.get("games", []), f"{gdata.get('short', gid)} vrijgegeven"),
    ]
    if all(c[0] for c in checks):
        verdict = "🟢 <b>Voldoet aan alle inkoopregels</b> → echte aankoop mag (max 1 box per set per maand; zet hem in real_positions.yaml)"
    else:
        verdict = "📝 <b>Papiersignaal</b> — niet alle inkoopregels gehaald:"
    return checks, verdict


def buy_card(gid, gdata, s, pos, n, buy, again=False):
    bb = s["best_buy"]
    comp = s["composition"]
    short = {"SR_AA": "SR-AA", "SCR": "SCR", "SCR_AA": "★", "SAA": "★★", "OTHER_AA": "AA", "CR": "CR", "SPR": "SPR", "SLR": "SLR", "GDR": "GDR",
             "EPIC": "Epic", "AA": "Alt-Art", "SPC": "Showcase", "ON": "Overnum.", "SIG": "★ Sig", "ULT": "Ultimate"}
    compo = " · ".join(f"{comp[k]['n']} {short[k]}" for k in short if k in comp) or "—"
    st = {"in_stock": "op voorraad", "preorder": "pre-order"}
    real = [o for o in bb.get("options", []) if not o.get("indicative")]
    where = "\n".join((f"• €{o['price']:,.2f} {o['source']} ({st.get(o['status'], o['status'])})".replace(",", "X").replace(".", ",").replace("X", ".")
                       + (f" <i>{o['note']}</i>" if o.get("note") else ""))
                      for o in real[:3])
    ind = [o for o in bb.get("options", []) if o.get("indicative")]
    if ind:
        where += "\n" + "\n".join(f"<i>◦ Cardmarket €{o['price']:.0f} — indicatie ({'uitschieter' if 'uitschieter' in o.get('note', '') else 'alle talen'})</i>" for o in ind[:1])
    us = f" · US-ratio {s['ratio_excl_saa']:.2f}" if s.get("ratio_excl_saa") is not None else ""
    checks, verdict = real_buy_checks(gid, gdata, s, buy)
    ok = all(c[0] for c in checks)
    head = ("🟢" if ok else "🎯") + " <b>KOOP" + (" · goedkoper geworden" if again else "") + f" · {s['code']} {s['name']}</b>"
    txt = (f"{head}\n"
           f"Hits per box <b>€{s['ev_eu_excl_saa']:.0f}</b> / box vanaf <b>€{bb['price']:.0f}</b> → ratio <b>{bb['ratio']:.2f}</b> (drempel {buy['threshold']})\n"
           f"#{pos} van {n}{us}\n"
           f"{verdict}\n" + "  ".join(("✅ " if c[0] else "❌ ") + c[1] for c in checks) + "\n\n"
           f"🛒 <b>Waar kopen</b> ({bb.get('offers', '?')} EU-listings)\n{where}\n\n"
           f"Samenstelling: {compo}\n"
           + (f"Box openen: hits €{s['ev_eu_excl_saa']:.0f} + loterij (Signature/Ultimate/★★) gemiddeld €{s['ev_lottery_eu']:.0f} per box"
              f" — de loterij middelt pas uit over meerdere boxen\n" if s.get("ev_lottery_eu") else "")
           + (f"Top hit: {_card(s['top_hit']['name'], s['top_hit']['number'])} {s['top_hit']['class'].replace('_AA',' AA')} {_usd(s['top_hit']['price'])}\n" if s.get("top_hit") else "")
           + (f"<i>Waardering {'Cardmarket-verkopen 30d' if s.get('valuation') == 'cardmarket' else 'EU (Cardmarket/CardTrader)'} · {s.get('cm_coverage')} hits · US-referentie €{s.get('ev_us_excl_saa') or 0:.0f}</i>"
              if s.get("valuation") in ("cardmarket", "eu-mixed") else
              f"<i>Waardering TCGplayer-verkopen in € · {s['hits_market_priced']}/{s['hits_total']} hits met marktprijs</i>"))
    st_short = {"in_stock": "voorraad", "preorder": "pre-order"}
    o = (real or [{"source": bb["source"], "price": bb["price"], "status": "in_stock", "url": bb.get("url") or SITE_URL}])[0]   # button = the real cheapest
    btn = [[(f"🛒 Koop €{o['price']:.0f} · {o['source']} · {st_short.get(o['status'], o['status'])}", o["url"]), ("📊 Radar", SITE_URL)]]
    return _m(f"buy:{gid}:{s['code']}", "buy", txt, photo=_big((s.get("box") or {}).get("image") or s["top_hit"].get("image")), buttons=btn)


def pick_top5(items, n=5, per_game=2):
    """Top n by net across games: the best card of every game first, then the rest by net, at most per_game per game."""
    items = sorted(items, key=lambda i: -i["net"])
    picked, seen_games = [], set()
    for i in items:                                         # one slot per game that has a candidate
        if i["gid"] not in seen_games:
            picked.append(i); seen_games.add(i["gid"])
    picked = picked[:n]
    for i in items:
        if len(picked) >= n:
            break
        if i not in picked and sum(1 for p in picked if p["gid"] == i["gid"]) < per_game:
            picked.append(i)
    return sorted(picked, key=lambda i: -i["net"])


def pick_slabs(items, sent, gid=None, n=5):
    """Up to n slab candidates (sorted by net, across games) not sent before; a sent one again only when net ≥ +25% or raw ≤ −10%."""
    picked = []
    for i in items:
        prev = sent.get(f"{i.get('gid', gid)}:{i['key']}")
        if prev and not (i["net"] >= prev["net"] * 1.25 or i["raw"] <= prev["raw"] * 0.9):
            continue
        picked.append(i)
        if len(picked) == n:
            break
    return picked


def _remember_ranking(latest, state):
    g = latest["games"].get("dbfw") or next(iter(latest["games"].values()))
    state["prev_ranking"] = {s["code"]: (s.get("best_buy") or {}).get("ratio") for s in g["sets"] if s.get("best_buy")}


def _cheapest_button(bb):
    return [(f"🛒 €{bb['price']:.0f} · {bb['source'].split(' (')[0]}", bb.get("url") or SITE_URL)]


def near_card(gid, gdata, s, thr):
    """👀 a set close under the buy threshold: what price makes it a KOOP."""
    bb = s["best_buy"]
    target = s["ev_eu_excl_saa"] / thr
    return _m(f"near:{gid}:{s['code']}", "near",
              f"👀 <b>BIJNA KOOP · {gdata.get('short', gid)} · {s['code']} {s['name']}</b>\n"
              f"Ratio <b>{bb['ratio']:.2f}</b> (drempel {thr}) · nu €{bb['price']:.0f} bij {bb['source']}\n"
              f"→ <b>KOOP vanaf €{target:.0f}</b> (hits €{s['ev_eu_excl_saa']:.0f} per box)\n"
              f"<i>Je krijgt een 🎯/🟢 zodra de prijs daaronder zakt.</i>",
              photo=s.get("image"), buttons=[_cheapest_button(bb), [("📊 Radar", SITE_URL)]])


def drop_card(gid, gdata, s, was, thr):
    """📉 a box got ≥ 10% cheaper within a week."""
    bb = s["best_buy"]
    return _m(f"drop:{gid}:{s['code']}", "drop",
              f"📉 <b>GOEDKOPER · {gdata.get('short', gid)} · {s['code']} {s['name']}</b>\n"
              f"€{was:.0f} → <b>€{bb['price']:.0f}</b> ({bb['price'] / was - 1:+.0%} in 7 dagen) bij {bb['source']}\n"
              f"Ratio nu <b>{bb['ratio']:.2f}</b> (drempel {thr}) · KOOP vanaf €{s['ev_eu_excl_saa'] / thr:.0f}",
              photo=s.get("image"), buttons=[_cheapest_button(bb), [("📊 Radar", SITE_URL)]])


def weekly_overview(day, latest, state, cfg):
    """📋 Sunday overview across games: live KOOPs, near-buys with their target price, the week's price moves, unsent slab
    chances, the coming dates (config/calendar.yaml) and the week's official news — so a quiet week still says where things stand."""
    import yaml
    from . import ROOT
    buy0 = cfg.get("buy", {})
    lines, btns = [f"📋 <b>Weekoverzicht · {_nl_date(day)}</b>"], []
    koop, near, moves = [], [], []
    for gid, g in latest["games"].items():
        if not g.get("alerts", True):
            continue
        thr = (buy0.get("threshold_by_game") or {}).get(gid, buy0.get("threshold", 0.8))
        for s in g.get("sets", []):
            bb = s.get("best_buy") or {}
            r = bb.get("ratio") or 0
            if not bb or set(s["flags"]) & set(cfg.get("exclude_flags", [])) or "presale" in s["flags"]:
                continue
            tag = f"{g.get('short', gid)} {s['code']}"
            if r >= thr:
                koop.append((r, f"🎯 {tag} · ratio {r:.2f} · €{bb['price']:.0f} {bb['source']}", bb))
            elif r >= thr - 0.12:
                near.append((r, f"👀 {tag} · {r:.2f} · nu €{bb['price']:.0f} → koop vanaf €{s['ev_eu_excl_saa'] / thr:.0f}"))
            hist = (state.get("box_hist") or {}).get(f"{gid}:{s['code']}", [])
            old = [p for d, p in hist if 6 <= (dt.date.fromisoformat(day) - dt.date.fromisoformat(d)).days <= 8]
            if old and bb.get("price") and abs(bb["price"] / old[0] - 1) >= 0.05:
                moves.append((bb["price"] / old[0] - 1, f"{'📉' if bb['price'] < old[0] else '📈'} {tag} €{old[0]:.0f} → €{bb['price']:.0f} ({bb['price'] / old[0] - 1:+.0%})"))
    lines.append("\n<b>Koop-signalen</b>\n" + ("\n".join(t for _, t, _ in sorted(koop, key=lambda x: -x[0])) or "geen"))
    for _, _, bb in sorted(koop, key=lambda x: -x[0])[:3]:
        btns.append(_cheapest_button(bb))
    lines.append("\n<b>Bijna (binnen 0,12 van de drempel)</b>\n" + ("\n".join(t for _, t in sorted(near, key=lambda x: -x[0])[:6]) or "geen"))
    if moves:
        lines.append("\n<b>Prijzen deze week (≥ 5%)</b>\n" + "\n".join(t for _, t in sorted(moves)[:6]))
    sent = state.get("sent_slabs", {})
    pool = [(gid, x) for gid, g in latest["games"].items() for x in g.get("grade_signals", [])]
    fresh = [x for gid, x in pool if f"{gid}:{x['key']}" not in sent]
    lines.append(f"\n<b>Slabs</b>\n{len(pool)} rendabele kandidaten · {len(fresh)} nog niet gemeld"
                 + (f" · beste nieuwe: {_card(max(fresh, key=lambda x: x['net'])['name'], '')} netto €{max(x['net'] for x in fresh):.0f}" if fresh else ""))
    try:
        cal = yaml.safe_load(open(ROOT / "config" / "calendar.yaml", encoding="utf-8")) or {}
    except FileNotFoundError:
        cal = {}
    today = dt.date.fromisoformat(day)
    soon = sorted((e for e in cal.get("events", []) if 0 <= (dt.date.fromisoformat(str(e["date"])) - today).days <= 21), key=lambda e: str(e["date"]))
    if soon:
        lines.append("\n<b>Agenda (3 weken)</b>\n" + "\n".join(f"📅 {_nl_date(str(e['date']))}{' ' + e['time'] if e.get('time') else ''} · {e['title']}" for e in soon))
    try:
        ns = json.load(open(store.state_path("news"), encoding="utf-8")).get("seen", {})
    except (FileNotFoundError, ValueError):
        ns = {}
    wk = [v for v in ns.values() if v.get("seen") and 0 <= (today - dt.date.fromisoformat(v["seen"])).days < 7 and v.get("title")]
    if wk:
        lines.append(f"\n<b>Officieel nieuws deze week ({len(wk)})</b>\n" + "\n".join("• " + v["title"][:80] for v in wk[:6]))
    return _m(f"briefing:{day}", "briefing", "\n".join(lines), buttons=btns + [[("📊 Open radar", SITE_URL)]])


def briefing(day, latest, state, quality):
    g = latest["games"].get("dbfw") or next(iter(latest["games"].values()))
    ranked = sorted((s for s in g["sets"] if s.get("best_buy") and "no_cards" not in s["flags"]),
                    key=lambda s: -(s["best_buy"]["ratio"] or 0))
    prev = state.get("prev_ranking", {})
    lines = []
    for i, s in enumerate(ranked[:6], 1):
        r = s["best_buy"]["ratio"] or 0
        d = r - prev[s["code"]] if prev.get(s["code"]) is not None else None
        arrow = "" if d is None or abs(d) < 0.005 else (f" ↑{d:+.2f}" if d > 0 else f" ↓{d:.2f}")
        flag = " ⚠" if "low_coverage" in s["flags"] else ""
        lines.append(f"{i}. {s['code']} {s['name'][:20]} <code>{r:.2f}</code>{arrow}{flag} · €{s['best_buy']['price']:.0f} {s['best_buy']['source']}")
    _remember_ranking(latest, state)
    movers = sorted((c for c in g["cards"] if c.get("chg7") is not None and c["price"] and c["price"] >= 20 and c["price_src"] == "market" and abs(c["chg7"]) >= 20),
                    key=lambda c: -abs(c["chg7"]))[:5]
    mv = [f"{'▲' if c['chg7']>0 else '▼'} {c['chg7']:+.0f}% {_card(c['name'], c['number'])[:30]} {c['class'].replace('_AA',' AA')} → {_usd(c['price'])}" for c in movers]
    boxes = [f"{s['code']} €{s['best_buy']['price']:.0f} {s['best_buy']['source']}" for s in ranked[:5]]
    retail = [r for s in g["sets"] for r in s.get("retail", []) if r["status"] in ("in_stock", "preorder") and r.get("price")]
    pre = [r for r in retail if r["status"] == "preorder"]; ins = [r for r in retail if r["status"] == "in_stock"]
    rtxt = (f"{len(pre)} pre-order(s) open · {len(ins)} op voorraad" if retail else "nog geen retail-data") if any(s.get("retail") for s in g["sets"]) else "retail-monitor nog niet actief"
    nar = latest["games"].get("naruto", {})
    ntxt = f"{len(nar.get('all_sets', []))} productlijn(en) in catalogus, geen nieuwe" if nar else "—"
    q = quality.get("status", "?")
    nq = sum(len(v.get("findings", [])) for v in quality.get("games", {}).values())
    text = (f"📋 <b>TCGWatcher · {_nl_date(day)}</b>\n"
            f"<i>{len(g['sets'])} sets · {len(g['cards'])} chase cards · data {'✔' if q == 'ok' else '⚠'} ({nq} bekende bronfout(en))</i>\n\n"
            f"<b>Ranking (hits € ÷ goedkoopste EU-box, excl. ★★)</b>\n" + "\n".join(lines) + "\n\n"
            + (f"<b>Bewegingen (7d, ≥20%)</b>\n" + "\n".join(mv) + "\n\n" if mv else "<b>Bewegingen</b> geen kaart ≥20% in 7d\n\n")
            + f"<b>Boxen EU all-in</b> " + " · ".join(boxes) + "\n\n"
            + f"<b>Retail</b> {rtxt}\n<b>Naruto</b> {ntxt}"
            + (f"\n<b>Gemute</b> {', '.join(state['muted'])}" if state.get("muted") else ""))
    return _m(f"briefing:{day}", "briefing", text, buttons=[[("📊 Open radar", SITE_URL)]])


def _m(key, kind, text, photo=None, buttons=None):
    return {"key": key, "kind": kind, "text": text, "photo": photo, "buttons": buttons,
            "at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}


FX = {"rate": 0.9}


def _eur(v):
    return f"€{v:,.0f}".replace(",", ".")


def _usd(v):
    """TCGplayer USD shown as EUR (ECB rate of the day); the page keeps both."""
    return "—" if v is None else f"€{v * FX['rate']:,.0f}".replace(",", ".")


def _big(image_url):
    """TCGplayer serves 200w thumbnails in the catalogue; the CDN also has 718×1000 — a slab message deserves the big one."""
    return image_url.replace("_200w.jpg", "_in_1000x1000.jpg") if image_url else None


def _card(name, number=""):
    base = name.split(" - ")[0]
    base = __import__("re").sub(r"\s*\((Super |Bonus Pack )?Alternate Art\)|\s*\(Gold\)", "", base)
    return f"{base} {number}".strip()


def _nl_date(day):
    d = dt.date.fromisoformat(day)
    days = ["maandag", "dinsdag", "woensdag", "donderdag", "vrijdag", "zaterdag", "zondag"]
    months = ["januari", "februari", "maart", "april", "mei", "juni", "juli", "augustus", "september", "oktober", "november", "december"]
    return f"{days[d.weekday()]} {d.day} {months[d.month-1]}"
