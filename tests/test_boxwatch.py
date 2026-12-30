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


def test_new_catalogue_product_once(monkeypatch):
    prods = [{"productId": 1, "name": "Booster Box (First Edition)"}, {"productId": 9, "name": "Card", "extendedData": [{"name": "Number", "value": "SLG-1-001"}]}]
    monkeypatch.setattr(boxwatch.store, "read_json", lambda p, d=None: {"results": [{"groupId": 5, "name": "UE17BT: SOLO LEVELING", "publishedOn": "2026-03-20"}]}
                        if str(p).endswith("_groups.json") else {"results": prods})
    st = {}
    assert boxwatch.new_products(CFG, st, "d1") == [] and st["products"] == {"1": "d1"}
    prods.append({"productId": 2, "name": "SOLO LEVELING Vol.2 - Booster Box"})
    assert [p["name"] for p in boxwatch.new_products(CFG, st, "d2")] == ["SOLO LEVELING Vol.2 - Booster Box"]


def test_second_set_is_not_judged_as_ue17bt(monkeypatch):
    monkeypatch.setattr(boxwatch, "benchmarks", lambda *a: MARKS)
    assert boxwatch.ebay_boxes(Ebay([_it("Union Arena Solo Leveling Vol.2 English booster box", 120)]), dict(CFG, queries=["q"], marketplaces=["EBAY_US"]), 0.935, MARKS) == []
    t = {"kind": "new_listing", "status": "preorder", "retailer": "breakthecase", "title": "Union Arena Solo Leveling Vol.2 Display Englisch", "price": 99.0, "product_kind": "box",
         "url": "https://x/p", "trusted": True}
    assert "Nieuwe set" in retail.format_alerts([t], False, latest={"fx": {"usd_eur": 0.935}, "day": "d", "games": {}}, box_watch={"ue17bt": CFG})[0]["text"]


def test_product_page_link_and_ended_prefix():
    from tcgwatcher import news
    src, s = {"id": "w", "game": "solo", "name": "n", "url": "u", "with_links": True, "keywords": "(solo leveling|slg)"}, {}
    page = lambda x, e="": f'<div>{e}SOLO LEVELING Event</div><a href="/na/products/boosters/slg-1.php">x</a>{x}'
    assert news.watch_page(src, page(""), s, "d1") is None and news.watch_page(src, page("", "[Ended]"), s, "d2") is None
    assert "ex_slg.php" in news.watch_page(src, page('<a href="/na/products/boosters/ex_slg.php">SOLO LEVELING Event</a>'), s, "d3")["text"]


def test_rss_reports_only_new_recent_sales():
    from tcgwatcher import news
    src = {"id": "r", "keywords": "solo leveling.*(lottery|vol)"}
    it = lambda t, d: f"<item><title>{t}</title><link>https://n/x</link><pubDate>{d} 08:00:00 GMT</pubDate></item>"
    old = it("Solo Leveling lottery opens", "Tue, 29 Dec 2026")
    s = {}
    assert news.rss_watch(src, old, s, "2026-12-30") is None
    m = news.rss_watch(src, old + it("Solo Leveling Vol.2 lottery announced", "Wed, 30 Dec 2026") + it("Solo Leveling anime news", "Wed, 30 Dec 2026") + it("Solo Leveling lottery 2025", "Mon, 01 Dec 2025"), s, "2026-12-31")
    assert "Vol.2" in m["text"] and "🎟️" in m["text"] and "2025" not in m["text"] and news.rss_watch(src, old, s, "2027-01-01") is None


def test_asking_prices_inform_but_never_make_a_box_good():
    offers = [{"edition": "second", "price": p} for p in (209, 218, 225, 230, 234, 400)]
    marks = boxwatch.with_going(MARKS, boxwatch.going_rate(offers))
    assert marks["second"]["going"] == 225 and "going" not in marks["first"]
    assert boxwatch.verdict(180, "second", marks)[0] == "⛔" and "±€225" in boxwatch.verdict(180, "second", marks)


def _market(monkeypatch, now, old):
    cat = [{"productId": 709842, "name": "SOLO LEVELING - Booster Box (Second Edition)"}, {"productId": 1, "name": "Jinwoo (SR***)", "extendedData": [{"name": "Number", "value": "x"}]},
           {"productId": 2, "name": "Cheap", "extendedData": [{"name": "Number", "value": "y"}]}]
    rows = lambda d: {"results": [{"productId": k, "subTypeName": "Foil", "marketPrice": v} for k, v in d.items()]}
    monkeypatch.setattr(boxwatch.store, "list_price_days", lambda c: ["2026-12-20", "2026-12-23", "2026-12-30"])
    monkeypatch.setattr(boxwatch.store, "read_json", lambda p, d=None: rows(now) if "2026-12-30" in str(p) else rows(old) if "2026-12-23" in str(p) else
                        {"results": [{"groupId": 5}]} if str(p).endswith("_groups.json") else {"results": cat})


def test_market_overview_weekly_and_moves(monkeypatch):
    _market(monkeypatch, {709842: 88, 1: 4600, 2: 5}, {709842: 110, 1: 4500, 2: 1})
    txt, commit = boxwatch.market_message(CFG, {}, "2026-12-30", 1.0)
    assert "weekoverzicht" in txt and "-20% week" in txt and "Jinwoo" in txt and "Cheap" not in txt and commit["overview_day"] == "2026-12-30"
    st = {"overview_day": "2026-12-28"}
    txt, commit = boxwatch.market_message(CFG, st, "2026-12-30", 1.0)
    assert "prijs beweegt" in txt and "Jinwoo" not in txt
    assert boxwatch.market_message(CFG, dict(st, **commit), "2026-12-30", 1.0) == (None, None)


def test_only_ungraded_cards_are_sent_with_a_daily_quota(monkeypatch):
    box, latest = {}, {"fx": {"usd_eur": 0.935}, "games": {}}
    monkeypatch.setattr(boxwatch.store, "read_json", lambda p, d=None: latest if str(p).endswith("latest.json") else box.get(str(p), d))
    monkeypatch.setattr(boxwatch.store, "write_json", lambda p, v, **k: box.__setitem__(str(p), v))
    monkeypatch.setattr(boxwatch, "benchmarks", lambda *a: MARKS)
    monkeypatch.setattr(boxwatch, "market_message", lambda *a: (None, None))
    raws = [{"key": f"c{i}", "price": 40.0, "name": "N", "class": "S1", "number": "SLG-1-048", "country": "US", "market": 15, "psa10": 280, "n10": 4, "net": 70, "net9": 0, "net10": 170,
             "url": "u", "image": None} for i in range(8)]
    monkeypatch.setattr(boxwatch, "slab_offers", lambda *a: [{"id": "x", "key": "x", "grade": 10.0, "price": 50.0}])
    monkeypatch.setattr(boxwatch, "raw_offers", lambda *a: raws)
    class CT: token = None
    sent = []
    go = lambda t: boxwatch.run("2026-12-30", ebay=Ebay([]), ct=CT(), sender=lambda x, **k: (sent.append(x), True)[1], today=t)["messages"]
    assert [go("2026-12-30"), go("2026-12-30"), go("2026-12-31"), go("2027-01-01")] == [1, 0, 1, 0]
    assert "losse kaarten" in sent[0] and "slabs" not in sent[0]


def test_raw_offers_skip_slabs_other_prints_and_thin_markets():
    cards = CARDS
    slab = lambda n, price=280.0, grade=10.0: {"key": CARDS[0]["key"], "grader": "PSA", "grade": grade, "price": price, "n": n}
    items = [_it("Union Arena Solo Leveling Sung Jinwoo SLG-1-048 SR* PSA 10", 20), _it("Union Arena Solo Leveling Sung Jinwoo SLG-1-048 SR", 9),
             _it("Union Arena Solo Leveling Sung Jinwoo SLG-1-049 SR*", 20), dict(_it("Solo Leveling Sung Jinwoo SLG-1-048 SR* Gem", 21), conditionId="2750"),
             _it("Union Arena Solo Leveling Sung Jinwoo SLG-1-048 SR* NM", 30), _it("Union Arena Solo Leveling Sung Jinwoo SLG-1-048 SR* Japanese", 12)]
    c = dict(CFG, marketplaces=["EBAY_US"])
    out = boxwatch.raw_offers(Ebay(items), c, cards, [slab(4)], 0.935)
    assert [(r["number"], r["price"]) for r in out] == [("SLG-1-048", 38.94)] and out[0]["net10"] == 175 and out[0]["net9"] == 4 and out[0]["net"] == 72
    assert boxwatch.raw_offers(Ebay(items), c, cards, [slab(1)], 0.935) == [] and boxwatch.raw_offers(Ebay(items), c, cards, [slab(4, 90.0)], 0.935) == []


def test_backfill_days_and_rows(tmp_path):
    import datetime as dt, json
    from tcgwatcher import backfill
    d = backfill.days_wanted(dt.date(2026, 10, 1), dt.date(2026, 12, 30))
    assert d[0] == "2026-12-29" and d[1] == "2026-12-28" and len(d) == len(set(d)) < 50 and min(d) >= "2026-10-01"
    (tmp_path / "81" / "5").mkdir(parents=True)
    (tmp_path / "81" / "5" / "prices").write_text(json.dumps({"results": [{"productId": 1, "marketPrice": 2}]}))
    assert backfill.rows_from(tmp_path, 81, [5, 6]) == [{"productId": 1, "marketPrice": 2, "groupId": 5}]
