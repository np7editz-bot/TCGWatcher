"""Self-evaluation: does what the tool signals hold up afterwards?

Runs silently every night (no Telegram). It keeps two small logs and turns them into conclusions for the monthly report:

  data/eval/sets.json     per set and day: cheapest EU buy price, ratio, EV (hits), flags — the market as the tool saw it
  data/eval/signals.json  every delivered KOOP / BIJNA / GOEDKOPER / slab message with the numbers at that moment
  data/eval/latest.json   today's findings (what the monthly report and Telegram summary use)

The analyses compare a signal with what happened after it: did the box price hold or rise (good buy), would waiting a
few days have been cheaper, did a near-buy become a KOOP, did a young set's EV keep falling, are slab chances still
profitable a month later, how healthy were the data runs. Each finding carries its sample size; a recommendation to
change a setting is only made with enough samples, otherwise the finding says "te weinig data".
"""
import datetime as dt
import logging
import statistics as st

from . import store

log = logging.getLogger("tcgwatcher")
EVAL = lambda: store.DATA / "eval"                        # noqa: E731 — resolved at call time (tests redirect DATA)
KINDS = ("buy", "near", "drop", "slab")
MIN_N = 4                                                 # fewer samples than this: no recommendation, only "te weinig data"


def _load(name, default):
    return store.read_json(EVAL() / name, default)


def _save(name, doc):
    store.write_json(EVAL() / name, doc, compact=False)


def _d(s):
    return dt.date.fromisoformat(str(s)[:10])


# ---------------------------------------------------------------- recording

def record_day(day, latest, msgs=()):
    """Append today's market view per set and today's delivered signals. Idempotent per day."""
    hist = _load("sets.json", {})
    for gid, g in (latest or {}).get("games", {}).items():
        for s in g.get("sets", []):
            bb = s.get("best_buy") or {}
            if not bb.get("price") and not s.get("ev_eu_excl_saa"):
                continue
            rows = hist.setdefault(f"{gid}:{s['code']}", [])
            row = [day, bb.get("price"), bb.get("ratio"), s.get("ev_eu_excl_saa"), (bb.get("source") or "")[:20],
                   [f for f in s.get("flags", []) if f in ("young", "presale", "no_cards", "thin", "low_coverage")], s.get("published")]
            if rows and rows[-1][0] == day:
                rows[-1] = row
            else:
                rows.append(row)
            del rows[:-400]
    _save("sets.json", hist)

    sig = _load("signals.json", [])
    seen = {(x["day"], x["kind"], x["gid"], x["ref"]) for x in sig}
    sets = {(gid, s["code"]): s for gid, g in (latest or {}).get("games", {}).items() for s in g.get("sets", [])}
    for m in msgs:
        if not m.get("delivered") or m.get("kind") not in KINDS:
            continue
        if m["kind"] == "slab":
            for k, v in (m.get("on_sent") or {}).get("sent_slabs", []):
                gid, ref = k.split(":", 1)
                if (day, "slab", gid, ref) not in seen:
                    sig.append({"day": day, "kind": "slab", "gid": gid, "ref": ref, "raw": v.get("raw"), "net": v.get("net")})
            continue
        parts = m["key"].split(":")
        if len(parts) < 3:
            continue
        gid, code = parts[1], parts[2]
        s = sets.get((gid, code)) or {}
        bb = s.get("best_buy") or {}
        if (day, m["kind"], gid, code) in seen:
            continue
        sig.append({"day": day, "kind": m["kind"], "gid": gid, "ref": code, "price": bb.get("price"), "ratio": bb.get("ratio"),
                    "ev": s.get("ev_eu_excl_saa"), "source": bb.get("source")})
    _save("signals.json", sig)
    return hist, sig


# ---------------------------------------------------------------- analyses

def _series(hist, gid, code):
    return [r for r in hist.get(f"{gid}:{code}", []) if r[1]]


def _at(series, day):
    """Last row on or before `day`."""
    rows = [r for r in series if r[0] <= day]
    return rows[-1] if rows else None


def signal_outcomes(sig, hist, day, horizon=14):
    """For box signals at least `horizon` days old: box price change since the signal, and whether waiting would have paid."""
    out = {}
    for x in sig:
        if x["kind"] not in ("buy", "near", "drop") or not x.get("price"):
            continue
        if (_d(day) - _d(x["day"])).days < horizon:
            continue
        series = _series(hist, x["gid"], x["ref"])
        now = _at(series, day)
        if not now:
            continue
        window = [r[1] for r in series if x["day"] < r[0] <= (_d(x["day"]) + dt.timedelta(days=horizon)).isoformat()]
        o = out.setdefault((x["kind"], x["gid"]), {"n": 0, "up": 0, "chg": [], "wait": 0, "ev_chg": []})
        o["n"] += 1
        chg = now[1] / x["price"] - 1
        o["chg"].append(chg)
        o["up"] += chg >= 0
        o["wait"] += bool(window) and min(window) <= 0.93 * x["price"]
        if x.get("ev") and now[3]:
            o["ev_chg"].append(now[3] / x["ev"] - 1)
    return out


def near_conversion(sig, day, horizon=14):
    near = [x for x in sig if x["kind"] == "near" and (_d(day) - _d(x["day"])).days >= horizon]
    buys = [x for x in sig if x["kind"] == "buy"]
    conv = sum(1 for x in near if any(b["gid"] == x["gid"] and b["ref"] == x["ref"] and 0 <= (_d(b["day"]) - _d(x["day"])).days <= horizon for b in buys))
    return len(near), conv


def young_drift(hist):
    """Per set with a release date in the log: EV in release week 1 vs week 5 (days 28–35) vs week 8 (49–56)."""
    res = []
    for key, rows in hist.items():
        rows = [r for r in rows if r[3] and len(r) > 6 and r[6]]
        if not rows:
            continue
        pub = _d(rows[-1][6])
        age = lambda r: (_d(r[0]) - pub).days                       # noqa: E731
        w1 = [r[3] for r in rows if 0 <= age(r) <= 7]
        w5 = [r[3] for r in rows if 28 <= age(r) <= 35]
        w8 = [r[3] for r in rows if 49 <= age(r) <= 56]
        if w1 and w5:
            res.append({"set": key, "w1_w5": st.median(w5) / st.median(w1) - 1, "w5_w8": (st.median(w8) / st.median(w5) - 1) if w8 else None})
    return res


def slab_hold(sig, latest, day, horizon=30):
    from .paper import cheapest_raw
    gs = {f"{gid}:{x['key']}": x for gid, g in latest.get("games", {}).items() for x in g.get("grade_signals", [])}
    old = [x for x in sig if x["kind"] == "slab" and (_d(day) - _d(x["day"])).days >= horizon]
    still = 0
    for x in old:
        now = gs.get(f"{x['gid']}:{x['ref']}")
        if not now:
            continue
        raw = cheapest_raw(latest["games"].get(x["gid"], {}), now["key"])
        if now["net"] - ((raw - now["raw_eur"]) if raw else 0) >= 50:
            still += 1
    return len(old), still


def source_spread(latest):
    """Sets where CardTrader and a non-indicative Cardmarket price both exist and differ > 25%."""
    out = []
    for gid, g in latest.get("games", {}).items():
        for s in g.get("sets", []):
            opts = (s.get("best_buy") or {}).get("options") or []
            ct = [o["price"] for o in opts if o.get("source", "").startswith("CardTrader")]
            cm = [o["price"] for o in opts if o.get("source") == "Cardmarket" and not o.get("indicative")]
            if ct and cm and abs(min(ct) / min(cm) - 1) > 0.25:
                out.append(f"{gid}:{s['code']}")
    return out


def data_health(day, days=30):
    alerts = store.DATA / "alerts"
    want = [(_d(day) - dt.timedelta(days=i)).isoformat() for i in range(days)]
    have = sum(1 for d in want if (alerts / f"{d}.json").exists())
    news = store.read_json(store.state_path("news"), {}).get("health", {})
    return have, len(want), sorted(news)


def message_volume(day, days=30):
    alerts = store.DATA / "alerts"
    cnt = {}
    for i in range(days):
        d = (_d(day) - dt.timedelta(days=i)).isoformat()
        for m in store.read_json(alerts / f"{d}.json", {}).get("alerts", []):
            if m.get("delivered"):
                cnt[m["kind"]] = cnt.get(m["kind"], 0) + 1
    return cnt


# ---------------------------------------------------------------- conclusions

def evaluate(day, latest, cfg):
    """Findings with a level: ok (works), info (watch), action (change a setting), little (too few samples)."""
    hist, sig = _load("sets.json", {}), _load("signals.json", [])
    buy = cfg.get("buy", {})
    thr = lambda gid: (buy.get("threshold_by_game") or {}).get(gid, buy.get("threshold", 0.8))   # noqa: E731
    gname = {"dbfw": "Fusion World", "dbs": "Masters", "riftbound": "Riftbound", "naruto": "Naruto", "solo": "Solo Leveling"}
    f = []

    oc = signal_outcomes(sig, hist, day)
    for (kind, gid), o in sorted(oc.items()):
        if kind != "buy":
            continue
        g = gname.get(gid, gid)
        avg = st.mean(o["chg"]) * 100
        ev = f", EV {st.mean(o['ev_chg']) * 100:+.0f}%" if o["ev_chg"] else ""
        base = f"{g}: {o['up']}/{o['n']} KOOP-signalen staan na 14 d op of boven de signaalprijs (gem. {avg:+.1f}%{ev})"
        if o["n"] < MIN_N:
            f.append({"area": "signalen", "level": "little", "text": base + f" — te weinig data (n={o['n']})"})
            continue
        hit = o["up"] / o["n"]
        if hit < 0.5:
            f.append({"area": "signalen", "level": "action", "text": base,
                      "advice": f"{g}: meer dan de helft van de KOOP-signalen werd daarna goedkoper — drempel {thr(gid)} → {thr(gid) + 0.05:.2f}",
                      "setting": f"buy.threshold_by_game.{gid}: {thr(gid) + 0.05:.2f}"})
        elif hit >= 0.7 and avg >= 5:
            f.append({"area": "signalen", "level": "action", "text": base,
                      "advice": f"{g}: signalen zijn sterk — drempel {thr(gid)} → {thr(gid) - 0.05:.2f} geeft meer kansen",
                      "setting": f"buy.threshold_by_game.{gid}: {thr(gid) - 0.05:.2f}"})
        else:
            f.append({"area": "signalen", "level": "ok", "text": base})
        if o["wait"] / o["n"] >= 0.5:
            f.append({"area": "timing", "level": "action",
                      "text": f"{g}: bij {o['wait']}/{o['n']} KOOP-signalen was de box binnen 14 d ≥ 7% goedkoper te krijgen",
                      "advice": f"{g}: niet op de eerste dag kopen — wacht op een tweede signaal of een 📉", "setting": "proces: 3 dagen aankijken"})

    n_near, conv = near_conversion(sig, day)
    if n_near:
        f.append({"area": "bijna-koop", "level": "info" if n_near >= MIN_N else "little",
                  "text": f"{conv}/{n_near} bijna-kopen werden binnen 14 d een KOOP" + ("" if n_near >= MIN_N else f" — te weinig data (n={n_near})")})

    yd = young_drift(hist)
    if not yd:
        f.append({"area": "young", "level": "little",
                  "text": "nog geen set met zowel release-week 1 als week 5 in het logboek — de eerste meting volgt automatisch"})
    if yd:
        m15 = st.median(x["w1_w5"] for x in yd) * 100
        later = [x["w5_w8"] for x in yd if x["w5_w8"] is not None]
        txt = f"EV van nieuwe sets: week 1 → week 5 mediaan {m15:+.0f}% (n={len(yd)})" + (f", week 5 → 8 {st.median(later) * 100:+.0f}% (n={len(later)})" if later else "")
        if len(yd) < 3:
            f.append({"area": "young", "level": "little", "text": txt + " — te weinig data"})
        elif later and len(later) >= 3 and st.median(later) < -0.10:
            f.append({"area": "young", "level": "action", "text": txt, "advice": "nieuwe sets zakken ná 4 weken nog > 10% — young-periode 28 → 42 dagen",
                      "setting": "games.<game>.min_set_age_days: 42"})
        elif abs(m15) <= 5:
            f.append({"area": "young", "level": "action", "text": txt, "advice": "EV is na week 1 al stabiel — young-periode 28 → 21 dagen geeft eerder signalen",
                      "setting": "games.<game>.min_set_age_days: 21"})
        else:
            f.append({"area": "young", "level": "ok", "text": txt + " — young-regel (28 d) doet zijn werk"})

    n_sl, still = slab_hold(sig, latest, day)
    if n_sl:
        txt = f"{still}/{n_sl} slab-kansen zijn 30 d na melding nog rendabel"
        if n_sl < 10:
            f.append({"area": "slabs", "level": "little", "text": txt + f" — te weinig data (n={n_sl})"})
        elif still / n_sl < 0.4:
            f.append({"area": "slabs", "level": "action", "text": txt, "advice": "slab-kansen houden geen stand — eis ≥ 4 listings van de topgrade en netto ≥ €80",
                      "setting": "grading.min_top_n: 4"})
        else:
            f.append({"area": "slabs", "level": "ok", "text": txt})

    spread = source_spread(latest)
    if spread:
        f.append({"area": "data", "level": "info" if len(spread) < 5 else "action",
                  "text": f"{len(spread)} sets met > 25% verschil CardTrader ↔ Cardmarket: {', '.join(spread[:6])}",
                  **({"advice": "bronprijzen lopen ver uiteen — Cardmarket-box alleen indicatief tot het verschil < 25% is",
                      "setting": "cardmarket_box_buy: false (per game)"} if len(spread) >= 5 else {})})

    have, want, broken = data_health(day)
    have7, want7, _ = data_health(day, 7)                  # an outage that is already over is history, not an action
    bad = have7 < want7 - 1 or bool(broken)
    f.append({"area": "data", "level": "action" if bad else ("ok" if have >= want - 2 else "info"),
              "text": f"nachtruns met data: {have}/{want} dagen (laatste week {have7}/{want7})" + (f" · bron stuk: {', '.join(broken)}" if broken else ""),
              **({"advice": "nachtrun mist recent dagen of een bron ligt stil — Actions-log nalopen", "setting": "—"} if bad else {})})

    vol = message_volume(day)
    tot = sum(vol.get(k, 0) for k in ("buy", "near", "drop", "slab", "retail"))
    f.append({"area": "berichten", "level": "info", "text": "berichten 30 d: " + (", ".join(f"{k} {v}" for k, v in sorted(vol.items())) or "geen")})
    if tot < 8:
        f[-1].update(level="action", advice="erg weinig koop-/slabberichten — bijna-koopzone verbreden 0,07 → 0,10", setting="buy.near_margin: 0.10")

    doc = {"day": day, "findings": f, "samples": {"signals": len(sig), "sets": len(hist)}}
    _save("latest.json", doc)
    return doc


def report_section(doc):
    """Markdown block for the monthly report + up to 3 Telegram lines."""
    icon = {"ok": "✅", "info": "ℹ️", "action": "🔧", "little": "⏳"}
    lines = ["", "## Wat de data zegt (zelfevaluatie)", "",
             f"*{doc['samples']['signals']} signalen en {doc['samples']['sets']} sets in het logboek. ⏳ = nog te weinig data voor een conclusie.*", ""]
    lines += [f"- {icon[x['level']]} **{x['area']}** — {x['text']}" for x in doc["findings"]]
    acts = [x for x in doc["findings"] if x["level"] == "action"]
    if acts:
        lines += ["", "### Voorgestelde aanpassingen", "", "| wat | instelling |", "|---|---|"]
        lines += [f"| {x['advice']} | `{x['setting']}` |" for x in acts]
    else:
        lines += ["", "*Geen aanpassingen nodig: wat gemeten kan worden, werkt zoals bedoeld.*"]
    tg = [f"🔧 {x['advice']}" for x in acts[:3]] or ["✅ zelfevaluatie: geen aanpassingen nodig"]
    return lines, tg


# ---------------------------------------------------------------- one-off backfill

def backfill(repo_root):
    """Fill sets.json from the git history of site/data/latest.json and signals.json from data/alerts/*.json, so the
    first evaluation already has the months before it existed. Safe to run again (rows per day are replaced)."""
    import json
    import subprocess
    out = subprocess.run(["git", "-C", str(repo_root), "log", "--format=%h %ad", "--date=short", "--", "site/data/latest.json"],
                         capture_output=True, text=True).stdout.split("\n")
    done = set()
    for line in reversed([x for x in out if x.strip()]):
        h, d = line.split()
        if d in done:
            continue
        try:
            latest = json.loads(subprocess.run(["git", "-C", str(repo_root), "show", f"{h}:site/data/latest.json"], capture_output=True, text=True).stdout)
        except ValueError:
            continue
        day = latest.get("day") or d
        done.add(d)
        record_day(day, latest, ())
        # signals of that day from the delivered alerts file, with the numbers of that day's build
        msgs = [m for m in store.read_json(store.DATA / "alerts" / f"{day}.json", {}).get("alerts", []) if m.get("delivered")]
        for m in msgs:
            if m.get("kind") == "slab":
                m["on_sent"] = {"sent_slabs": []}
        record_day(day, latest, [m for m in msgs if m.get("kind") in ("buy", "near", "drop")])
    # slab signals: the alerts state remembers every sent card with its day, raw and net
    sig = _load("signals.json", [])
    have = {(x["day"], x["kind"], x["gid"], x["ref"]) for x in sig}
    for k, v in store.read_json(store.state_path("alerts"), {}).get("sent_slabs", {}).items():
        gid, ref = k.split(":", 1)
        if v.get("day") and (v["day"], "slab", gid, ref) not in have:
            sig.append({"day": v["day"], "kind": "slab", "gid": gid, "ref": ref, "raw": v.get("raw"), "net": v.get("net")})
    sig.sort(key=lambda x: x["day"])
    _save("signals.json", sig)
    return len(done), len(sig)
