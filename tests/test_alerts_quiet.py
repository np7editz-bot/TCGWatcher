"""✅ sign of life after two nights without a message."""
from tcgwatcher.alerts import quiet_status

LATEST = {"games": {"dbs": {"short": "Masters", "sets": [
    {"code": "BT31", "flags": [], "best_buy": {"ratio": 1.29, "price": 156.64, "source": "CardTrader Zero"}},
    {"code": "BT28", "flags": [], "best_buy": {"ratio": 0.74, "price": 126.54, "source": "CardTrader Zero"}},
    {"code": "BT33", "flags": ["young"], "best_buy": {"ratio": 1.5, "price": 100.0, "source": "CardTrader"}}]}}}


def test_quiet_status_only_after_two_silent_nights():
    state = {}
    assert quiet_status("2026-12-27", LATEST, state) is None and state["last_message"] == "2026-12-27"
    assert quiet_status("2026-12-28", LATEST, state) is None
    m = quiet_status("2026-12-29", LATEST, state)
    assert "Alles draait" in m["text"] and "BT31" in m["text"] and "BT28" not in m["text"] and "BT33" not in m["text"]
