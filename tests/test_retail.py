"""Retailer monitor tests with a fake HTTP layer (no network)."""
import json
from tcgwatcher import retail, store


class FakeHttp:
    def __init__(self, pages): self.pages = pages
    def get(self, url, json_=False):
        for k, v in self.pages.items():
            if url.startswith(k):
                return (v if json_ else v), None
        return None, "http 404"


SHOPIFY = {"products": [
    {"title": "Dragon Ball Super Card Game - Fusion World - FB11 - Display [ENG] Vorbestellung", "handle": "fb11-display", "tags": [],
     "variants": [{"price": "124.99", "available": True}]},
    {"title": "Dragon Ball Super Card Game - Fusion World - FB10 - Display [ENG]", "handle": "fb10-display", "tags": [],
     "variants": [{"price": "129.99", "available": False}]},
    {"title": "Pokemon Scarlet Violet Display", "handle": "pkm", "tags": [], "variants": [{"price": "150", "available": True}]},
]}
WOO = [{"name": "Dragon Ball - Fusion World Booster FB11", "permalink": "https://dracoon.nl/product/fb11/",
        "prices": {"price": "13499", "currency_minor_unit": 2}, "is_in_stock": True, "is_purchasable": True, "short_description": "Pre-Order: dit product nu"},
       {"name": "Dragon Ball - Fusion World Booster FB10", "permalink": "https://dracoon.nl/product/fb10/",
        "prices": {"price": "11999", "currency_minor_unit": 2}, "is_in_stock": False, "is_purchasable": True, "short_description": ""}]
CAT_HTML = '<a href="/a-1/dragon-ball-tcg/pre-order-fb11-booster-box/">(Pre-order) Fusion World FB11 Booster Box</a><a href="/c-1/pokemon/">Pokemon</a>'
PROD_HTML = '<html><head><title>FB11 Booster Box - TBH</title><meta property="product:price:amount" content="129.95"></head><body>Pre-order September 2026 <button>In winkelwagen</button></body></html>'


def fake_http():
    return FakeHttp({
        "https://fantasiacards.de/en/collections/dragon-ball/products.json": SHOPIFY,
        "https://dracoon.nl/wp-json/wc/store/v1/products?search=fusion": WOO,
        "https://dracoon.nl/wp-json/wc/store/v1/products?search=": [],
        "https://www.tbhstore.nl/c-7780596/dragon-ball-tcg/": CAT_HTML,
        "https://www.tbhstore.nl/a-1/dragon-ball-tcg/pre-order-fb11-booster-box/": PROD_HTML,
    })


def test_extractors(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DATA", tmp_path)
    cfg = retail.load_retailers()
    by = {r["id"]: r for r in cfg["retailers"]}
    rows, err = retail.shopify_collection(fake_http(), by["fantasiacards"])
    assert err is None and len(rows) == 2
    assert {r["status"] for r in rows} == {"preorder", "sold_out"} and rows[0]["price"] == 124.99
    rows, err = retail.woo_store(fake_http(), by["dracoon"])
    assert [r["status"] for r in rows] == ["preorder", "sold_out"] and rows[0]["price"] == 134.99
    rows, err = retail.generic_category(fake_http(), by["tbhstore"])
    assert len(rows) == 1
    row = retail.generic_product(fake_http(), rows[0])
    assert row["price"] == 129.95 and row["status"] == "preorder"


def test_run_and_transitions(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DATA", tmp_path)
    r = retail.run(day="2026-10-17", http=fake_http(), retailer_ids=["fantasiacards", "dracoon", "tbhstore"])
    assert r["rows"] == 5 and all(t["kind"] == "new_listing" for t in r["transitions"])
    assert retail.format_alerts(r["transitions"], first_run=True)[0]["text"].startswith("🏪")
    retail.run(day="2026-10-17", http=fake_http(), retailer_ids=["fantasiacards", "dracoon", "tbhstore"])   # same prices again (a drop needs a settled old price)
    # third observation: FB10 at fantasia back in stock, dracoon FB11 price drop
    SHOPIFY["products"][1]["variants"][0]["available"] = True
    WOO[0]["prices"]["price"] = "11999"
    r2 = retail.run(day="2026-10-17", http=fake_http(), retailer_ids=["fantasiacards", "dracoon", "tbhstore"])
    kinds = sorted(t["kind"] for t in r2["transitions"])
    assert kinds == ["price_drop", "sold_out->in_stock"]
    # v3: without a valuation (set unknown) only "becomes buyable" is actionable; a price drop on an unscored set is not
    msgs = retail.format_alerts(r2["transitions"], first_run=False)
    assert [m["text"].split(" ·")[0] for m in msgs] == ["✅ OP VOORRAAD"]
    # with a valuation: FB10 hits €104 vs €X → gated on buy.near; FB11 price drop to €119.99 with hits €160 → ratio 1.33 → message
    latest = {"games": {"dbfw": {"sets": [{"code": "FB10", "ev_eu_excl_saa": 40.0, "flags": []},
                                           {"code": "FB11", "ev_eu_excl_saa": 160.0, "flags": []}]}}}
    msgs = retail.format_alerts(r2["transitions"], first_run=False, latest=latest, buy={"threshold": 0.8, "near": 0.7})
    assert [m["text"].split(" ·")[0] for m in msgs] == ["📉 GOEDKOPER"] and "koopwaardig" in msgs[0]["text"]
    day = json.load(open(tmp_path / "retail" / "2026-10-17.json"))
    assert len(day["results"]) == 15   # append-only within the day


def test_buy_button_overrides_structured_availability():
    """Ony TCG keeps schema.org PreOrder on a page whose buy button is disabled 'Out of stock'."""
    page = ('<html><head><title>Box FB-11</title><meta property="product:price:amount" content="119.99">'
            '<script type="application/ld+json">{"availability":"https://schema.org/PreOrder"}</script></head>'
            '<body><button class="btn product-detail__cart-btn" disabled>Out of stock</button></body></html>')
    class H:
        def get(self, url, json_=False):
            return page, None
    row = retail.generic_product(H(), {"url": "https://onytcg.com/en/product/box-fb-11", "title": "Box FB-11"})
    assert row["status"] == "sold_out" and row["price"] == 119.99
    ok = page.replace(' disabled>Out of stock', '>Add to cart')
    class H2:
        def get(self, url, json_=False):
            return ok, None
    assert retail.generic_product(H2(), {"url": "https://onytcg.com/en/product/box-fb-11", "title": "Box FB-11"})["status"] == "preorder"


def test_status_text_prefers_product_over_related_items():
    """Comic Planet SB02: 'Nicht mehr verfügbar' + notify form, while related products below say 'In den Warenkorb'."""
    page = ("Regulärer Preis: 129,99 € Nicht mehr verfügbar Benachrichtige mich, sobald der Artikel lieferbar ist. "
            "Kunden haben sich ebenfalls angesehen ... Vorbestellung ... In den Warenkorb")
    assert retail.status_from_text(page) == "sold_out"
    assert retail.status_from_text("129,99 € In den Warenkorb ... andere Artikel: ausverkauft") == "in_stock"
    assert retail.status_from_text("Vorbestellung möglich, Lieferung ab 12.03.2027. In den Warenkorb") == "preorder"


def test_only_api_trusted_shops_alert(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DATA", tmp_path)
    r = retail.run(day="2026-10-17", http=fake_http(), retailer_ids=["fantasiacards", "dracoon", "tbhstore"])
    by = {t["retailer"]: t for t in r["transitions"]}
    assert by["fantasiacards"]["trusted"] and by["dracoon"]["trusted"]
    assert by["tbhstore"]["trusted"] is False   # generic HTML shop: data only
    t = [dict(x, kind="sold_out->preorder", status="preorder", trusted=False, product_kind="box", price=99.0) for x in r["transitions"] if x["retailer"] == "fantasiacards"][:1]
    assert retail.format_alerts(t, first_run=False) == []
    t[0]["trusted"] = True
    assert len(retail.format_alerts(t, first_run=False)) == 1


def test_naruto_products_always_alert_any_kind():
    t = [{"kind": "new_listing", "status": "preorder", "retailer": "collgamers", "title": "NARUTO CARD GAME Starter Deck Naruto Uzumaki (ENG) [PRE-ORDER]",
          "url": "https://collgamers.nl/products/naruto-card-game-starter-deck-naruto", "price": 24.95, "product_kind": "deck", "trusted": True}]
    msgs = retail.format_alerts(t, first_run=False, latest={"games": {}})
    assert len(msgs) == 1 and msgs[0]["text"].startswith("🍥 NARUTO · 🟡 PRE-ORDER OPEN")
    t[0]["title"] = "Dragon Ball Fusion World FS13 Starter Deck"; t[0]["url"] = "https://collgamers.nl/products/fs13"
    assert retail.format_alerts(t, first_run=False, latest={"games": {}}) == []       # Fusion World decks: data only


def test_riftbound_set_codes_from_shop_titles():
    from tcgwatcher.retail import set_code_of, MATCH, KIND_BOX
    t = "Riftbound: League of Legends TCG: Radiance – Booster Display"
    assert set_code_of(t, "https://supercollectors.nl/product/x") == "RAD" and MATCH.search(t) and KIND_BOX.search(t)
    assert set_code_of("Riftbound Origins Booster Box", "") == "OGN"
    assert set_code_of("Dragon Ball Super Fusion World FB11 Booster Box", "") == "FB11"
    assert set_code_of("Riftbound Vault Bundle", "") is None


def test_riftbound_non_box_products_are_not_boxes():
    from tcgwatcher.retail import kind_of
    assert kind_of("Riftbound: League of Legends Card Game - Set 1 - Origins Proving Grounds Box Set [ENG]", "u") == "other"
    assert kind_of("Riftbound: League of Legends TCG: Spiritforged – Jumbo Booster Display (Chino)", "u") == "other"
    assert kind_of("Riftbound League of Legends TCG set 3 Unleashed Pre-Rift Kit", "u") == "other"
    assert kind_of("Riftbound: League of Legends TCG: Radiance – Booster Display", "u") == "box"
    assert kind_of("League of Legends Riftbound TCG - Origins - Display (24x Booster)", "u") == "box"


def test_naruto_merch_and_silent_games_are_not_messages():
    from tcgwatcher import retail
    latest = {"games": {"dbs": {"alerts": False, "sets": [{"code": "BT31", "ev_eu_excl_saa": 218.0, "flags": []}]},
                        "dbfw": {"alerts": True, "sets": [{"code": "FB11", "ev_eu_excl_saa": 156.0, "flags": []}]}}}
    ts = [{"kind": "new_listing", "retailer": "oppacards", "title": "Funko Pop Naruto – 71", "price": 11.95, "status": "in_stock", "url": "https://x/funko-pop-naruto-71/", "trusted": True, "product_kind": "other"},
          {"kind": "new_listing", "retailer": "collgamers", "title": "Naruto Card Game Booster Box NR01", "price": 99.0, "status": "preorder", "url": "https://x/naruto-card-game-booster-box/", "trusted": True, "product_kind": "box"},
          {"kind": "price_drop", "retailer": "oppacards", "title": "Dragon Ball Super – Impact Beyond Dimensions Booster Box BT31", "price": 139.95, "old_price": 250.0, "status": "in_stock", "url": "https://x/bt31/", "trusted": True, "product_kind": "box"},
          {"kind": "price_drop", "retailer": "oppacards", "title": "Dragon Ball Super Fusion World – Brightness of Hope Booster Box FB11", "price": 179.95, "old_price": 250.0, "status": "in_stock", "url": "https://x/fb11/", "trusted": True, "product_kind": "box"}]
    msgs = retail.format_alerts(ts, first_run=False, latest=latest, buy={"threshold": 0.8, "near": 0.7})
    heads = [m["text"].split("\n")[0] for m in msgs]
    assert any("NARUTO" in h and "NR01" in m["text"] for h, m in zip(heads, msgs)) and not any("Funko" in m["text"] for m in msgs)
    assert not any("BT31" in m["text"] for m in msgs) and any("FB11" in m["text"] for m in msgs)


def test_single_cards_are_never_boxes():
    from tcgwatcher.retail import kind_with_price
    assert kind_with_price("Ginyu SB02-049 C DBS CG FW Manga Booster 02 EN", "https://x/ginyu-sb02-049-c", 60.0) == "other"
    assert kind_with_price("Baron Nashor (Alternate Art) 147a/219 Riftbound Unleashed", "u", 80.0) == "other"
    assert kind_with_price("Dragon Ball Super Fusion World – Brightness of Hope Booster Box FB11", "u", 179.95) == "box"


def test_masters_short_codes_map_to_bt():
    from tcgwatcher.retail import set_code_of
    assert set_code_of("Dragon Ball Super Box Zenkai New Series ULTRA BOUT #5 [B32] ENG (20 packs)") == "BT32"
    assert set_code_of("Dragon Ball SCG B31: Battles Beyond Dimensions Boosterbox") == "BT31"
    assert set_code_of("Pokemon B12 Booster Display") is None


def test_preorder_on_unscored_set_shows_ev_indication():
    from tcgwatcher.retail import format_alerts
    latest = {"games": {"dbs": {"alerts": True, "sets": [{"code": "BT32", "flags": ["no_cards", "presale", "young"], "ev_eu_excl_saa": 0,
              "ev_proxy": {"ev": 139.5, "from": ["BT28", "BT29", "BT30", "BT31"], "low": 97.8, "high": 213.6}}]}}}
    t = {"trusted": True, "retailer": "fantasiacards", "title": "Dragon Ball Super Card Game - Masters - B32 - Chromatic Ascension - Display [ENG]",
         "url": "https://fantasiacards.de/products/b32", "price": 129.99, "status": "preorder", "kind": "new_listing", "product_kind": "box"}
    out = format_alerts([t], first_run=False, latest=latest)
    assert len(out) == 1 and "PRE-ORDER" in out[0]["text"] and "BT32" in out[0]["text"] and "~<b>1.07</b>" in out[0]["text"]


def test_collector_and_mystery_boxes_are_not_booster_boxes():
    from tcgwatcher.retail import kind_with_price
    assert kind_with_price("Dragon Ball Super CG Masters - Beyond Generation - B24-C - Zenkai Series EX Set 07 - COLLECTORS Booster - Englisch", "", 80.0) == "other"
    assert kind_with_price("Dragon Ball Super Card Game - MASTERS - Mystery Box - Englisch", "", 49.99) == "other"
    assert kind_with_price("Dragon Ball Super Card Game - Masters Zenkai Series - B24 - Beyond Generations - Booster Box (24 Packs)", "", 74.96) == "box"
    assert kind_with_price("Dragon Ball Super CG Masters - Beyond Generation - B24 - Zenkai Series EX Set 07 - Display - Englisch", "", 220.0) == "box"


def test_only_bandai_naruto_card_game_messages():
    from tcgwatcher.retail import format_alerts
    mk = lambda title, price: {"trusted": True, "retailer": "collgamers", "title": title, "url": "https://oppacards.com/p/" + title.replace(" ", "-"),
                               "price": price, "status": "in_stock", "kind": "new_listing", "product_kind": "box"}
    ts = [mk("Naruto Mythos TCG Shinobi Shiren Booster Box – 1st Edition", 49.95), mk("Naruto Mythos First Set 2nd Edition Special Pack – Itachi", 9.95),
          mk("Kayou Naruto Heaven Scroll Booster Box", 39.0), mk("NARUTO CARD GAME Booster Pack 01 Display (Bandai)", 99.0)]
    out = format_alerts(ts, first_run=False, latest={"games": {}})
    assert len(out) == 1 and "NARUTO CARD GAME Booster Pack 01" in out[0]["text"]


def test_retail_uses_game_threshold_case_size_and_skips_young_ratio():
    from tcgwatcher.retail import format_alerts
    latest = {"games": {"riftbound": {"alerts": True, "box": {"case_boxes": 4}, "sets": [{"code": "VEN", "flags": [], "ev_eu_excl_saa": 112.0}]},
                        "dbs": {"alerts": True, "box": {"case_boxes": 12}, "sets": [{"code": "BT32", "flags": ["young"], "ev_eu_excl_saa": 213.0}]}}}
    mk = lambda title, price, kind: {"trusted": True, "retailer": "fantasiacards", "title": title, "url": "https://f/" + title.replace(" ", "-"),
                                     "price": price, "status": "in_stock", "kind": "new_listing", "product_kind": kind}
    buy = {"threshold": 0.8, "near": 0.7, "threshold_by_game": {"riftbound": 0.9, "dbs": 0.85}}
    out = format_alerts([mk("Riftbound Vendetta Booster Display Case", 480.0, "case"), mk("Dragon Ball Masters B32 Chromatic Ascension Display", 150.0, "box")],
                        first_run=False, latest=latest, buy=buy)
    ven = next(o["text"] for o in out if "VEN" in o["text"])
    assert "Ratio <b>0.93</b>" in ven and "drempel 0.9" in ven                     # 480 / 4 boxes, Riftbound threshold
    bt = next(o["text"] for o in out if "BT32" in o["text"])
    assert "Indicatie" in bt and "Ratio <b>" not in bt                              # young: no 'koopwaardig' ratio


BANDS = {"box": {"good": 125, "max": 150}, "deck": {"good": 22, "max": 26}, "double_pack": {"good": 15, "max": 19}}


def _nar(title, price, kind, shop="collgamers"):
    return {"kind": "new_listing", "status": "preorder", "retailer": shop, "title": title, "price": price, "product_kind": kind,
            "url": "https://x/" + title.replace(" ", "-"), "trusted": True}


def test_naruto_guide_prices_filter_and_label():
    from tcgwatcher import retail
    f = lambda *t: retail.format_alerts(list(t), False, naruto_bands=BANDS)
    assert "Goede prijs" in f(_nar("Naruto Card Game NT-01 Booster Box", 119.0, "box"))[0]["text"]
    assert "niet goedkoop" in f(_nar("Naruto Card Game NT-01 Booster Display 24 packs (ENG)", 145.95, "box"))[0]["text"]
    assert "Te duur" in f(_nar("Naruto Card Game NT-01 Booster Box", 300.0, "box"))[0]["text"]      # stock at a checked shop: always a message
    assert "€117 per box" in f(_nar("Naruto Card Game NT-01 Case 12 Booster Boxes", 1399.9, "case"))[0]["text"]
    assert "Te duur" in f(_nar("Naruto Card Game Double Pack Set DP-01", 34.9, "pack"))[0]["text"]
    assert len(f(_nar("Naruto Card Game Limited Starter Set Naruto & Sasuke", 60.0, "deck"))) == 1
    assert f(_nar("Naruto Card Game NT-01 Booster Box Japanese", 100.0, "box")) == []


def test_naruto_wave_is_one_message_cheapest_first():
    from tcgwatcher import retail
    out = retail.format_alerts([_nar(f"Naruto Card Game NT-01 Booster Box {i}", 140.0 - i * 6, "box") for i in range(5)], False, naruto_bands=BANDS)
    assert len(out) == 1 and "5 pre-orders" in out[0]["text"] and "116" in out[0]["buttons"][0][0][0]


def test_shopify_naruto_search():
    from tcgwatcher import retail
    class H:
        def get(self, url, json_=False):
            if url.endswith("/cart.js"):
                return {"currency": "EUR"}, None
            assert "suggest.json" in url            # naruto_only shops: nothing else is polled
            return {"resources": {"results": {"products": [
                {"title": "Naruto Card Game: NT-01 Booster Display 24 packs (ENG)", "handle": "nt01", "available": True, "price": "145.95", "tags": []},
                {"title": "Naruto Card Game ST-01", "handle": "st01", "available": False, "price": "24.99"},
                {"title": "One Piece OP-01", "handle": "op", "available": True, "price": "99.00"}]}}}, None
    rows, err = retail.shopify_collection(H(), {"id": "tcghaven", "naruto_only": True, "category": "https://tcghaven.nl/collections/all"})
    assert err is None and (rows[0]["status"], rows[0]["price"], rows[0]["kind"]) == ("preorder", 145.95, "box") and rows[1]["status"] == "sold_out" and len(rows) == 2


def test_shop_trust_line_and_unverified_shops_stay_silent():
    from tcgwatcher import retail
    ids = {r["id"]: r for r in retail.load_retailers()["retailers"]}
    assert ids["collgamers"]["trust"] == "A" and ids["tcghaven"]["trust"] == "C"
    f = lambda shop: retail.format_alerts([_nar("Naruto Card Game NT-01 Booster Box", 119.0, "box", shop)], False, naruto_bands=BANDS)[0]["text"]
    assert "🟢 betrouwbare winkel" in f("collgamers") and "🟡 kleine winkel" in f("teamsamuringer")
    assert retail.format_alerts([_nar("Naruto Card Game NT-01 Booster Box", 119.0, "box", "supercollectors")], False, naruto_bands=BANDS) == []   # not reviewed

    class H:
        def get(self, url, json_=False):
            return {"resources": {"results": {"products": [{"title": "Naruto Card Game NT-01 Booster Box", "handle": "x", "available": True, "price": "119.00"}]}}}, None
    import unittest.mock as m
    with m.patch.object(retail.store, "write_json"), m.patch.object(retail, "update_state", lambda rows, *a, **k: rows):
        rows = retail.run(day="2099-01-01", http=H(), retailer_ids=["tcghaven", "teamsamuringer"])["transitions"]
    assert {r["retailer"]: r["trusted"] for r in rows} == {"tcghaven": False, "teamsamuringer": True}


def test_presale_box_is_compared_with_the_normal_box_price():
    from tcgwatcher import retail
    mk = lambda c, p, d, fl=(): {"code": c, "published": d, "flags": list(fl), "best_buy": {"price": p}, "ev_eu_excl_saa": 0.0}
    latest = {"games": {"dbfw": {"alerts": True, "sets": [mk("FB09", 250, "2026-03-13"), mk("FB10", 170, "2026-06-19"), mk("FB11", 136, "2026-10-16"),
                                                          mk("FB08", 170, "2025-12-12"), mk("FB13", 150, "2027-03-12", ["no_cards", "presale", "young"])]}}}
    t = {"kind": "new_listing", "status": "preorder", "retailer": "collgamers", "title": "Dragon Ball Fusion World FB13 Booster Box", "price": 149.95,
         "product_kind": "box", "url": "https://x/fb13", "trusted": True}
    assert "✅ Onder de normale boxprijs van dit spel (€170" in retail.format_alerts([t], False, latest=latest)[0]["text"]


def test_nt01_without_the_word_box_is_judged_as_a_box():
    from tcgwatcher import retail
    t = "Naruto Card Game ENTER：Naruto Uzumaki [NT-01] [ENG] [25.06.2027]"      # Team-Samuringer, 2026-12-27
    assert "niet goedkoop" in retail.naruto_band(t, None, 149.99, BANDS)[0] and retail.naruto_band(t, None, 300.0, BANDS)[1] is False


def test_naruto_starter_never_counts_as_a_dragon_ball_box(monkeypatch):
    from tcgwatcher import build
    st = {"products": {"https://x/st01": {"retailer": "collgamers", "title": "Naruto Card Game Beginners Deck Display ST-01 (6 decks)", "price": 120.0,
                                          "status": "preorder", "seen": "x", "trusted": True},
                       "https://x/fw": {"retailer": "collgamers", "title": "Dragon Ball Fusion World ST01 Story Booster Box", "price": 210.0,
                                        "status": "in_stock", "seen": "x", "trusted": True}}}
    monkeypatch.setattr(build.store, "read_json", lambda *a, **k: st)
    assert [r["price"] for r in build.retail_by_set("dbfw", {"eu_sources": True})["ST01"]] == [210.0]


def test_shop_that_quotes_dollars_is_skipped():
    from tcgwatcher import retail
    class H:
        def get(self, url, json_=False):
            return ({"currency": "USD"}, None) if url.endswith("/cart.js") else ({"resources": {"results": {"products": [
                {"title": "Naruto Card Game NT-01 Booster Box", "handle": "x", "available": True, "price": "164.00"}]}}}, None)
    r = {"id": "teamsamuringer", "naruto_only": True, "category": "https://t.com/collections/all"}
    assert retail.shopify_collection(H(), r) == (None, "prices in USD, not EUR")


def test_shop_that_charges_kronor_is_converted(monkeypatch):
    from tcgwatcher import retail, fx
    class Http:
        def get(self, url, json_=False):
            if url.endswith("/cart.js"):
                return {"currency": "SEK"}, None
            hit = [{"title": "Union Arena: Solo Leveling (UE17BT) Booster Display (16 Pack) (ENG)", "handle": "sl", "price": "1499.00", "available": True}] if "solo" in url else []
            return {"resources": {"results": {"products": hit}}}, None
    r = {"id": "aquitaz", "charges": "SEK", "naruto_only": True, "category": "https://aquitaz.se/collections/all"}
    monkeypatch.setattr(fx, "to_eur", lambda c: 0.09)
    rows, err = retail.shopify_collection(Http(), r)
    assert err is None and rows[0]["price"] == 134.91 and rows[0]["kind"] == "box" and rows[0]["status"] == "in_stock"
    monkeypatch.setattr(fx, "to_eur", lambda c: None)
    assert retail.shopify_collection(Http(), r)[0] is None
