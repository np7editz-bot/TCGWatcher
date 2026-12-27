"""Naruto on CardTrader/Cardmarket: found automatically, only good prices, state only after delivery."""
import re
import pytest
from tcgwatcher import markets, store, build
from tcgwatcher.model import Product

US = {"country_code": "US"}; DE = {"country_code": "DE", "can_sell_via_hub": True}


class CT:
    token = "x"

    def __init__(self, listed=True, price=11000):
        self.listed, self.price = listed, price

    def get(self, path, params=None, sleep=0):
        eur = lambda c, u: {"price": {"cents": c, "currency": "EUR"}, "user": u, "bundle_size": 1}
        return {"/games": [{"id": 1, "name": "Naruto Mythos"}, {"id": 9, "name": "Dragon Ball Super"}] + ([{"id": 2, "name": "Naruto Card Game"}] if self.listed else []),
                "/expansions": [{"id": 5, "game_id": 1, "code": "km", "name": "Konoha Shido"}, {"id": 6, "game_id": 2, "code": "nt01", "name": "Enter: Naruto Uzumaki"},
                                {"id": 7, "game_id": 9, "code": "st01", "name": "Story Booster 01"}],
                "/blueprints/export": [{"id": 100, "name": "Enter: Naruto Uzumaki Booster Box"}, {"id": 101, "name": "Naruto Uzumaki"}],
                "/marketplace/products": {"100": [eur(5000, US), eur(self.price, DE)], "101": [eur(100, DE)]}}[path]


@pytest.fixture
def state(monkeypatch):
    box = {}
    monkeypatch.setattr(markets.store, "read_json", lambda p, d=None: box.get(str(p), d))
    monkeypatch.setattr(markets.store, "write_json", lambda p, v, **k: box.__setitem__(str(p), v))
    return box


def test_not_listed_yet_is_silent(state):
    assert markets.run(ct=CT(False), http_json=lambda u: None, sender=lambda *a, **k: True, day="2027-01-01")["messages"] == []


def test_found_and_good_price_once_and_again_when_cheaper(state):
    go = lambda price, ok=True: markets.run(ct=CT(price=price), http_json=lambda u: None, sender=lambda *a, **k: ok, day="2027-01-01")["messages"]
    assert len(go(11000, ok=False)) == 2                                  # not delivered → tried again
    m = go(11000)
    assert "nu op CardTrader" in m[0] and "€116,00" in m[1] and "Goede prijs" in m[1]     # US seller ignored, Zero fee added
    assert go(11000) == [] and go(10900) == []
    assert "€101,00" in go(9500)[0]


def test_too_expensive_market_offer_is_no_message(state):
    assert len(markets.run(ct=CT(price=30000), http_json=lambda u: None, sender=lambda *a, **k: True, day="2027-01-01")["messages"]) == 1


def test_cardmarket_is_discovered_by_scanning(state):
    def http(u):
        if u.endswith("nonsingles_44.json"):
            return {"products": [{"idProduct": 7, "name": "Enter: Naruto Uzumaki Booster Box"}, {"idProduct": 8, "name": "Naruto Mythos Booster Box"}]}
        return {"priceGuides": [{"idProduct": 7, "low": 100.0}]} if u.endswith("price_guide_44.json") else None
    m = markets.run(ct=CT(False), http_json=http, sender=lambda *a, **k: True, day="2027-01-01")["messages"]
    assert "nu op Cardmarket" in m[0] and "€118,00" in m[1] and "Engels" in m[1]
    assert state[str(store.state_path("naruto_markets"))]["cardmarket_game_id"] == 44


def test_naruto_cards_are_followed_without_classes():
    from tcgwatcher.config import load_games
    g = load_games()["naruto"]
    m = {"sets": {"NT01": {"kind": "booster"}, "PR": {"kind": "promo"}}}
    P = lambda set_, name, price, var="": Product("naruto", set_, 1, 1, name, "?", "NT01-001", var, None, None, False, price=price)
    assert build.auto_chase(g, m, P("NT01", "Jiraiya", 80)) and build.auto_chase(g, m, P("NT01", "Jiraiya (Alternate Art)", 80, "AA"))
    assert not build.auto_chase(g, m, P("NT01", "Jiraiya", 10)) and not build.auto_chase(g, m, P("NT01", "Jiraiya (Stamped)", 80))
    assert not build.auto_chase(g, m, P("PR", "Chakra Card (Gen Con)", 900))
    assert re.match(g["group_kinds"]["booster"], "NT01") and not re.match(g["group_kinds"]["booster"], "ST01")


def test_one_piece_double_pack_is_not_naruto(state):
    state[str(store.state_path("naruto_markets"))] = {"cardmarket": "2026-12-27", "cardmarket_game_id": 18, "cm_checked": "2026-12-27", "alerted": {}}
    http = lambda u: {"products": [{"idProduct": 1, "name": "Double Pack Set Vol.1 DP-01"}]} if u.endswith("nonsingles_18.json") else None
    assert markets.run(ct=CT(False), http_json=http, sender=lambda *a, **k: True, day="2026-12-27")["messages"] == []
    assert "cardmarket_game_id" not in state[str(store.state_path("naruto_markets"))]


def test_comparison_page_reports_only_checked_shops_that_open():
    import yaml
    from tcgwatcher import news
    src = next(x for x in yaml.safe_load(open("config/news.yaml"))["sources"] if x["id"] == "watch_naruto_shops")
    page = lambda st: ("<div>Dracoon</div><p>(Netherlands, Zaltbommel): Booster Display (NT-01) · %s</p><div>TCG Haven</div>"
                       "<p>(Netherlands): Booster Display (NT-01) · €157.95 · pre-order</p>") % st
    s = {}
    assert news.watch_page(src, page("listed, no price"), s, "d1") is None
    assert news.watch_page(src, page("listed, no price"), s, "d2") is None
    m = news.watch_page(src, page("€129.95 · pre-order"), s, "d3")
    assert "Dracoon" in m["text"] and "129.95" in m["text"] and "TCG Haven" not in m["text"]
