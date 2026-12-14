import datetime as dt

import tcgwatcher.store as store
from tcgwatcher import evaluate


def _latest(price, ev=150.0, ratio=None, code="BT31", gid="dbs"):
    return {"games": {gid: {"sets": [{"code": code, "flags": [], "published": "2026-07-03", "ev_eu_excl_saa": ev,
                                       "best_buy": {"price": price, "ratio": ratio or round(ev / price, 3), "source": "CardTrader Zero"}}],
                             "grade_signals": []}}}


def test_record_day_logs_market_and_delivered_signals(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DATA", tmp_path)
    msgs = [{"key": "buy:dbs:BT31", "kind": "buy", "delivered": True}, {"key": "near:dbs:BT31", "kind": "near", "delivered": False},
            {"key": "slab_new:2026-12-01", "kind": "slab", "delivered": True, "on_sent": {"sent_slabs": [("dbfw:dbfw:FB05:FB05-120:SAA", {"raw": 605, "net": 1040})]}}]
    hist, sig = evaluate.record_day("2026-12-01", _latest(152.0), msgs)
    assert hist["dbs:BT31"][-1][:4] == ["2026-12-01", 152.0, round(150 / 152, 3), 150.0]
    assert [(x["kind"], x["ref"]) for x in sig] == [("buy", "BT31"), ("slab", "dbfw:FB05:FB05-120:SAA")]   # undelivered near not logged
    hist, sig = evaluate.record_day("2026-12-01", _latest(150.0), msgs)                                       # same day again: replaced, not doubled
    assert len(hist["dbs:BT31"]) == 1 and hist["dbs:BT31"][0][1] == 150.0 and len(sig) == 2


def test_bad_buy_signals_lead_to_a_stricter_threshold(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DATA", tmp_path)
    start = dt.date(2026, 11, 1)
    for i in range(30):                                   # four KOOPs on four sets, all 15% cheaper two weeks later
        day = (start + dt.timedelta(days=i)).isoformat()
        latest = {"games": {"dbs": {"grade_signals": [], "sets": [
            {"code": c, "flags": [], "published": "2026-06-01", "ev_eu_excl_saa": 150.0,
             "best_buy": {"price": 150.0 if i < 3 else 127.5, "ratio": 1.0, "source": "CardTrader Zero"}} for c in ("A", "B", "C", "D")]}}}
        evaluate.record_day(day, latest, [{"key": f"buy:dbs:{c}", "kind": "buy", "delivered": True} for c in "ABCD"] if i == 0 else ())
    doc = evaluate.evaluate("2026-11-30", latest, {"buy": {"threshold": 0.8, "threshold_by_game": {"dbs": 0.85}}})
    acts = {x["area"]: x for x in doc["findings"] if x["level"] == "action"}
    assert acts["signalen"]["setting"] == "buy.threshold_by_game.dbs: 0.90"
    assert "timing" in acts                                # waiting would have been cheaper
    lines, tg = evaluate.report_section(doc)
    assert any("Voorgestelde aanpassingen" in l for l in lines) and tg[0].startswith("🔧")


def test_too_few_signals_give_no_advice(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DATA", tmp_path)
    evaluate.record_day("2026-11-01", _latest(150.0), [{"key": "buy:dbs:BT31", "kind": "buy", "delivered": True}])
    evaluate.record_day("2026-11-20", _latest(120.0), ())
    doc = evaluate.evaluate("2026-11-20", _latest(120.0), {"buy": {"threshold": 0.8}})
    sig = [x for x in doc["findings"] if x["area"] == "signalen"]
    assert sig and sig[0]["level"] == "little" and "te weinig data (n=1)" in sig[0]["text"]
