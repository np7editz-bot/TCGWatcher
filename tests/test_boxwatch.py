"""Solo Leveling (Union Arena UE17BT): English boxes per edition, slabs, and nothing Japanese."""
import pytest
from tcgwatcher import boxwatch, retail, store
from tcgwatcher.config import load_alerts, load_games
from tcgwatcher.ebay import parse_listing, ua_stars

CFG = load_alerts()["box_watch"]["ue17bt"]
MARKS = {"first": {"market": 207, "good": 228, "fair": 276}, "second": {"market": 103, "good": 113, "fair": 150}}


def _it(title, price, loc="US", pct="99.5", n=500, cur="USD", i=None):
    return {"itemId": i or title, "title": title, "price": {"value": str(price), "currency": cur}, "itemLocation": {"country": loc},
            "seller": {"username": "s", "feedbackPercentage": pct, "feedbackScore": n}, "itemWebUrl": "https://e/x"}


class Ebay:
    configured = True

    def __init__(self, items): self.items = items

    def search(self, q, mp, extra_filter=None):
        assert extra_filter == "deliveryCountry:NL"
        return self.items


def test_editions_and_verdict():
    assert boxwatch.edition("Booster Box 1st Edition") == "first" and boxwatch.edition("Box (2nd Edition)") == "second" and boxwatch.edition("Booster Box UE17BT") is None
    assert boxwatch.verdict(220, "first", MARKS)[0] == "✅" and boxwatch.verdict(140, "second", MARKS)[0] == "🟠"
    assert boxwatch.verdict(220, None, MARKS)[0] == "⛔"            # unknown edition is judged as the cheap second edition


def test_ebay_boxes_only_english_sealed_and_landed():
    items = [_it("Union Arena Solo Leveling UE17BT BOOSTER BOX Factory Sealed 16 Packs English", 200),
             _it("Union Arena Solo Leveling Booster BOX Japanese", 98), _it("Union Arena Solo Leveling Box UA58BT English seller", 98),
             _it("Lot (31) Union Arena Solo Leveling UE17BT English Sleeved Booster Packs", 300), _it("Union Arena Solo Leveling UE17BT Booster Box Case", 3000),
             _it("Solo Leveling Ascended Display English", 60), _it("Union Arena Solo Leveling UE17BT box English", 210, pct="90"),
             _it("Union Arena Solo Leveling UE17BT English 2nd Edition box", 150, loc="DE", cur="EUR")]
    out = boxwatch.ebay_boxes(Ebay(items), dict(CFG, queries=["q"]), 0.935, MARKS)
    assert [(o["price"], o["edition"]) for o in out] == [(231.27, None), (150.0, "second")]


def test_message_once_then_only_when_better(monkeypatch):
    box = {}
    latest = {"fx": {"usd_eur": 0.935}, "games": {}}
    monkeypatch.setattr(boxwatch.store, "read_json", lambda p, d=None: latest if str(p).endswith("latest.json") else box.get(str(p), d))
    monkeypatch.setattr(boxwatch.store, "write_json", lambda p, v, **k: box.__setitem__(str(p), v))
    monkeypatch.setattr(boxwatch, "benchmarks", lambda *a: MARKS)
    monkeypatch.setattr("tcgwatcher.ebay.latest_day", lambda: None)
    class CT: token = None
    sent = []
    go = lambda price, ok=True: boxwatch.run("2026-12-30", ebay=Ebay([_it("Union Arena Solo Leveling UE17BT English 1st Edition box", price, loc="DE", cur="EUR")]),
                                             ct=CT(), sender=lambda t, **k: (sent.append(t), ok)[1])["messages"]
    assert go(260, ok=False) == 0 and go(260) == 1 and go(255) == 0
    assert go(225) == 1 and "Goede prijs" in sent[-1] and "1e editie" in sent[-1]


def test_slabs_are_landed_and_compared_with_raw():
    doc = {"cards": {"solo:UE17BT:UE17BT/SLG-1-022:S2": {"name": "Sung Jinwoo", "number": "SLG-1-022", "class": "S2", "raw_eur": 1000, "image": None,
                                                        "best": {"10.0": {"low": 900, "url": "u", "n": 2, "grader": "PSA", "eu_low": 1100, "eu_url": "eu"}}},
                     "dbfw:x": {"raw_eur": 1, "best": {}}}}
    s = boxwatch.slab_offers(doc, CFG, "solo")
    assert len(s) == 1 and s[0]["price"] == 1094 and s[0]["ratio"] == 1.09 and "SR★★" in boxwatch._slab_line(s[0])


@pytest.mark.parametrize("title,stars", [("Sung Jinwoo SR*** SLG-1-022 PSA 10", 3), ("Sung Jinwoo SR ★★ SLG-1-022", 2), ("Jinwoo 2 Star SLG-1-022", 2),
                                         ("Jinwoo Signed SR SLG-1-022", 3), ("Iron C* SLG-1-027", 1), ("Sung Jinwoo SR SLG-1-022 PSA 10", 0)])
def test_stars(title, stars):
    assert ua_stars(title) == stars


def test_graded_listing_matches_print_and_language():
    ok = _it("PSA 10 Sung Jinwoo SR** SLG-1-022 Union Arena English", 1500)
    assert parse_listing(ok, "SLG-1-022", 0.935, "S2") and not parse_listing(ok, "SLG-1-022", 0.935, "S3") and not parse_listing(ok, "SLG-1-022", 0.935, "")
    assert not parse_listing(_it("PSA 10 Sung Jinwoo SR** UA58BT/SLG-1-022", 900), "SLG-1-022", 0.935, "S2")


def test_shop_box_message_not_for_japanese(monkeypatch):
    monkeypatch.setattr(boxwatch, "benchmarks", lambda *a: MARKS)
    t = lambda title, shop="fantasiacards": {"kind": "new_listing", "status": "in_stock", "retailer": shop, "title": title, "price": 139.99, "product_kind": "box",
                                             "url": "https://x/p", "trusted": True}
    f = lambda x: retail.format_alerts([x], False, latest={"fx": {"usd_eur": 0.935}, "day": "d", "games": {}}, box_watch={"ue17bt": CFG})
    assert "SOLO LEVELING" in f(t("Union Arena - Solo Leveling - Display [ENG]"))[0]["text"]
    assert f(t("Union Arena - Solo Leveling - Display [JP]")) == [] and f(t("Epoch Con-X - Solo Leveling - Ascended - Display")) == []
    assert f(t("Union Arena - Solo Leveling - Display [ENG]", "cardcollector")) == []          # shop not reviewed


def test_only_solo_groups_are_fetched_and_classified():
    import re
    from tcgwatcher.model import classify, variant_of
    g = load_games()["solo"]
    assert re.search(g["only_groups"], "UE17BT: SOLO LEVELING") and not re.search(g["only_groups"], "UE26BT: GURREN LAGANN")
    assert classify(g, "Sung Jinwoo (022) (SR***)", "SR***") == "S3" and variant_of(g, "Sung Jinwoo (022) (SR**)") == "S2" and classify(g, "Iron (C*)", "C*") == "S1"
