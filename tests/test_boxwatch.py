"""Solo Leveling (Union Arena UE17BT): English boxes per edition, slabs, and nothing Japanese."""
import pytest
from tcgwatcher import boxwatch, retail, store
from tcgwatcher.config import load_alerts, load_games
from tcgwatcher.ebay import ua_stars

CFG = load_alerts()["box_watch"]["ue17bt"]
MARKS = {"first": {"market": 207, "good": 228, "fair": 276}, "second": {"market": 103, "good": 113, "fair": 150}}


def _it(title, price, loc="US", pct="99.5", n=500, cur="USD", i=None):
    return {"itemId": i or title, "title": title, "price": {"value": str(price), "currency": cur}, "itemLocation": {"country": loc},
            "seller": {"username": "s", "feedbackPercentage": pct, "feedbackScore": n}, "itemWebUrl": "https://e/x"}


class Ebay:
    configured = True

    def __init__(self, items): self.items = items

    def search(self, q, mp, limit=50, extra_filter=None):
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
    out = boxwatch.ebay_boxes(Ebay(items), dict(CFG, queries=["q"], marketplaces=["EBAY_US"]), 0.935, MARKS)
    assert [(o["price"], o["edition"]) for o in out] == [(231.27, None), (150.0, "second")]


def test_message_once_then_only_when_better(monkeypatch):
    box = {}
    latest = {"fx": {"usd_eur": 0.935}, "games": {}}
    monkeypatch.setattr(boxwatch.store, "read_json", lambda p, d=None: latest if str(p).endswith("latest.json") else box.get(str(p), d))
    monkeypatch.setattr(boxwatch.store, "write_json", lambda p, v, **k: box.__setitem__(str(p), v))
    monkeypatch.setattr(boxwatch, "benchmarks", lambda *a: MARKS)
    class CT: token = None
    sent = []
    go = lambda price, ok=True: boxwatch.run("2026-12-30", ebay=Ebay([_it("Union Arena Solo Leveling UE17BT English 1st Edition box", price, loc="DE", cur="EUR")]),
                                             ct=CT(), sender=lambda t, **k: (sent.append(t), ok)[1])["messages"]
    assert go(260, ok=False) == 0 and go(260) == 1 and go(255) == 0
    assert go(225) == 1 and "Goede prijs" in sent[-1] and "1e editie" in sent[-1]


CARDS = [{"key": "solo:UE17BT:UE17BT/SLG-1-048:S1", "number": "UE17BT/SLG-1-048", "class": "S1", "price": 16.0, "name": "Sung Jinwoo (048) (SR*)"},
         {"key": "solo:UE17BT:UE17BT/SLG-1-022:S2", "number": "UE17BT/SLG-1-022", "class": "S2", "price": 1481.0, "name": "Sung Jinwoo (022) (SR**)"},
         {"key": "solo:UE17BT:UE17BT/SLG-1-022:SR", "number": "UE17BT/SLG-1-022", "class": "SR", "price": 11.0, "name": "Sung Jinwoo (022)"}]


def test_slabs_from_real_titles():
    items = [_it("2026 UNION ARENA UE17BT/SLG SOLO LEVELING 048 SUNG JINWOO 1 STAR PSA 10 GEM MINT", 200),
             _it("Sung Jinwoo SLG-1-048 Union Arena Solo Leveling SR* Alternate Art PSA 10 GEM MT", 275),
             _it("2026 Union Arena Solo Leveling Sung Jinwoo Winner 016 Release Event PSA 10", 100), _it("PSA 10 Sung Jinwoo AP01 Solo Leveling Union Arena Japanese", 217, loc="JP"),
             _it("Solo Leveling Union Arena Sung Jinwoo SLG-1-022 PSA 10", 60), _it("Union Arena Solo Leveling Sung Jinwoo 022 SR** PSA 9", 1500)]
    out = boxwatch.slab_offers(Ebay(items), dict(CFG, slab_queries=["q"], marketplaces=["EBAY_US"]), CARDS, 0.935)
    assert [(s["number"], s["class"], s["grade"], s["price"], s["n"]) for s in out] == [("SLG-1-022", "S2", 9.0, 1702.02, 1), ("SLG-1-048", "S1", 10.0, 231.27, 2)]
    assert "⚠️" in boxwatch._slab_line(dict(out[0], price=1200.0))        # graded for less than a loose copy: too good to be true?
    assert "SR★★" in boxwatch._slab_line(out[0]) and "✅" not in boxwatch._slab_line(out[1])


def test_page_shows_the_offers():
    g = {"sets": [{"code": "UE17BT", "ev_eu_excl_saa": 28.0, "best_buy": None}], "cards": [dict(c) for c in CARDS]}
    boxwatch.attach(g, {"found": {"boxes": [{"price": 218.0, "source": "eBay", "country": "US", "edition": "second", "url": "u", "note": "n"}],
                                  "slabs": [{"key": CARDS[0]["key"], "grade": 10.0, "price": 231.0, "n": 2, "url": "s", "grader": "PSA"}]}})
    assert g["sets"][0]["best_buy"]["price"] == 218.0 and g["cards"][0]["slabs"]["10.0"]["low"] == 231.0 and "slabs" not in g["cards"][1]


@pytest.mark.parametrize("title,stars", [("Sung Jinwoo SR*** SLG-1-022 PSA 10", 3), ("Sung Jinwoo SR ★★ SLG-1-022", 2), ("Jinwoo 2 Star SLG-1-022", 2),
                                         ("Jinwoo Signed SR SLG-1-022", 3), ("Iron C* SLG-1-027", 1), ("Sung Jinwoo SR SLG-1-022 PSA 10", 0)])
def test_stars(title, stars):
    assert ua_stars(title) == stars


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
