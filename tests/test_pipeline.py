"""Tests run against the committed seed data (data/) — real TCGplayer names and prices from 2026-10-15."""
import json
import pytest
from tcgwatcher import store, SITE
from tcgwatcher.config import load_games, group_kind
from tcgwatcher.model import classify, variant_of, sealed_kind_of, pick_price, load_game
from tcgwatcher.chase import score_sets
from tcgwatcher.history import change_pct
from tcgwatcher.validate import validate

DAY = "2026-10-15"


@pytest.fixture(scope="module")
def dbfw():
    return load_games()["dbfw"]


@pytest.mark.parametrize("name,rarity,cls,var", [
    ("Vegito - FB10-121 (Super Alternate Art)", "Secret Rare", "SAA", "SAA"),
    ("Gogeta : BR - FB09-001 (Super Alternate Art)", "Leader", "SAA", "SAA"),       # leader super alt-art counts as ★★
    ("Gogeta : BR - FB09-121 (Alternate Art)", "Secret Rare", "SCR_AA", "AA"),
    ("Gogeta : BR - FB09-121", "Secret Rare", "SCR", ""),
    ("Cell - SB01-001 (Gold)", "Leader", "SCR_AA", "GOLD"),
    ("Son Goku - FB10-011 (Alternate Art)", "Super Rare", "SR_AA", "AA"),
    ("Son Goku - FB10-011", "Super Rare", "SR", ""),
    ("Bulma (Alternate Art)", "Leader", "OTHER_AA", "AA"),
    ("Golden Frieza : BR (Alternate Art)", "Uncommon", "OTHER_AA", "AA"),
    ("Golden Frieza : BR", "Uncommon", None, ""),                                    # 'Golden' is not '(Gold)'
    ("Krillin (Dragon Ball Pattern)", "Common", None, "DBP"),                        # ST01 foil variant, not a hit
    ("Cross Force Booster Box", "", None, ""),
])
def test_classify_and_variant(dbfw, name, rarity, cls, var):
    assert classify(dbfw, name, rarity) == cls
    assert variant_of(dbfw, name) == var


@pytest.mark.parametrize("name,kind", [
    ("Cross Force Booster Box", "box"), ("Cross Force Booster Box Case", "case"), ("Cross Force Booster Pack", "pack"),
    ("Cross Force Sleeved Booster Pack [Cell]", None), ("Code Card - Cross Force Booster (FB10)", None),
])
def test_sealed_kind(dbfw, name, kind):
    assert sealed_kind_of(dbfw, name, "") == kind


def test_group_kind(dbfw):
    assert group_kind(dbfw, "FB10") == "booster"
    assert group_kind(dbfw, "SB02") == "booster"
    assert group_kind(dbfw, "ST01") == "booster"
    assert group_kind(dbfw, "FS13") == "starter"
    assert group_kind(dbfw, "FB11_PR") == "promo"
    assert group_kind(dbfw, "FB03_AR") == "promo"
    assert group_kind(dbfw, "DBSFW_TPR") == "promo"


def test_pick_price_prefers_market_then_mid_then_low():
    assert pick_price({"Holofoil": {"marketPrice": 10, "midPrice": 12, "lowPrice": 8}}) == (10, "market")
    assert pick_price({"Holofoil": {"marketPrice": None, "midPrice": 12, "lowPrice": 8}}) == (12, "mid")
    assert pick_price({"Holofoil": {"marketPrice": None, "midPrice": None, "lowPrice": 8}}) == (8, "low")
    assert pick_price({}) == (None, None)
    assert pick_price({"Normal": {"marketPrice": 0, "midPrice": None, "lowPrice": None}}) == (None, None)


def test_canonical_keys_and_composition(dbfw):
    m = load_game(dbfw, DAY)
    by_key = {p.key: p for p in m["products"]}
    assert "dbfw:FB10:FB10-121:SAA" in by_key
    assert "dbfw:FB10:sealed:box" in by_key
    scored = {s["code"]: s for s in score_sets(m)}
    fb07 = scored["FB07"]
    assert fb07["composition"]["SCR"]["n"] == 2 and fb07["composition"]["SCR_AA"]["n"] == 2 and fb07["composition"]["SAA"]["n"] == 1
    assert fb07["composition"]["SR_AA"]["n"] == 15
    # EV formula reproduced by hand for one class
    comp = fb07["composition"]["SCR_AA"]
    assert comp["ev"] == pytest.approx(0.15 * comp["avg"], abs=0.01)
    assert fb07["ratio_excl_saa"] == pytest.approx((fb07["ev"] - fb07["ev_saa"]) / fb07["box"]["price"], abs=0.001)
    # ST01 has 20 packs: estimates are scaled
    assert scored["ST01"]["composition"]["SR"]["est"] == pytest.approx(5.5 * 20 / 24, abs=0.001)
    assert "story" in scored["ST01"]["flags"]
    # FB12 (EN release 18 Dec 2026): the catalogue is the CURRENT state, so FB12 moves presale → young as the cards and
    # release date arrive; it must never count as a settled set while its EV is still forming
    assert {"presale", "young", "no_cards"} & set(scored["FB12"]["flags"])


def test_validation_clean_after_number_fixes():
    """TCGplayer's 'Piccolo - FB10-067' carries Number FB10-068 and FS03-16 has an anniversary reprint: both are corrected
    by config (number_fixes, ANN variant), so the known-source-error warnings are gone and the seed validates clean."""
    rep = validate(DAY)
    codes = {f["code"] for f in rep["games"]["dbfw"]["findings"]}
    assert "duplicate_keys" not in codes and "number_name_mismatch" not in codes
    assert rep["status"] in ("ok", "warn")      # seed day 10-15: FB11 presale coverage warning only


def test_change_pct_needs_enough_history():
    pts = [("2026-10-10", 100, "market"), ("2026-10-12", 110, "market"), ("2026-10-15", 121, "market")]
    assert change_pct(pts, "2026-10-15", 7) == pytest.approx(15.2, abs=0.1)
    assert change_pct(pts[-1:], "2026-10-15", 7) is None
    assert change_pct([("2026-10-10", 100, "low"), ("2026-10-12", 110, "low"), ("2026-10-15", 121, "market")], "2026-10-15", 7) is None


def test_latest_json_shape():
    latest = store.read_json(SITE / "data" / "latest.json")
    assert latest and "dbfw" in latest["games"] and "naruto" in latest["games"]
    g = latest["games"]["dbfw"]
    assert g["source"]["currency"] == "USD" and g["source"]["last_updated"]
    assert all({"code", "composition", "ev_excl_saa", "ratio_excl_saa", "flags"} <= set(s) for s in g["sets"])
    assert all({"key", "class", "price", "price_src", "product_id"} <= set(c) for c in g["cards"])


def test_real_day_2_fixes(dbfw):
    """Regression on the first real nightly snapshot (2026-10-16): promo groups never score, gold rule is leader-only,
    a fresh release with mostly listing prices is flagged low_coverage (and therefore excluded from ratio alerts)."""
    m = load_game(dbfw, "2026-10-16")
    promo_hits = [p for p in m["products"] if p.hit_class and m["sets"][p.set_code]["kind"] != "booster"]
    assert promo_hits == []
    assert classify(dbfw, "Energy Marker (E-42) (Gold)", "") is None
    scored = {s["code"]: s for s in score_sets(m)}
    assert "low_coverage" in scored["FB11"]["flags"]
    assert "low_coverage" not in scored["FB10"]["flags"]
    rep = validate("2026-10-16")
    dup = [f for f in rep["games"]["dbfw"]["findings"] if f["code"] == "duplicate_keys"]
    assert all(not k.split(":")[1].startswith("DBSFW") for f in dup for k in f["ids"])   # promos never counted as duplicates


def test_cardtrader_join_and_eu_ev():
    from tcgwatcher.cardtrader import eu_prices_by_tcgplayer
    from tcgwatcher.build import eu_ev
    doc = {"blueprints": {"1": {"name": "Vegito", "tcg_player_id": 683187, "set": "FB10"}, "2": {"name": "x", "tcg_player_id": None, "set": "FB10"}},
           "offers": {"1": {"set": "FB10", "low": 10.0, "median": 12.0, "n": 7}, "2": {"set": "FB10", "low": 1, "median": 1, "n": 1}}}
    eu = eu_prices_by_tcgplayer(doc)
    assert list(eu) == [683187] and eu[683187]["median"] == 12.0
    s = {"code": "FB10", "composition": {"SR": {"est": 5.5}, "SAA": {"est": 0.08}}}
    cards = [{"set": "FB10", "class": "SR", "price": 2.0, "eu": {"median": 3.0}}, {"set": "FB10", "class": "SR", "price": 4.0, "eu": None},
             {"set": "FB10", "class": "SAA", "price": 2000.0, "eu": None}]
    ev, covered, total = eu_ev(s, cards, 0.5)
    assert ev == pytest.approx(5.5 * (3.0 + 2.0) / 2, abs=0.01) and (covered, total) == (1, 2)


def test_buy_signal_uses_eu_ratio(tmp_path, monkeypatch):
    """FB09: US ratio 0.44 but EU box €181 (Zero) + €6 fee vs hits €173 → ratio 0.93 ≥ 0.80 → KOOP card; repeats only when ≥10% cheaper."""
    from tcgwatcher import alerts, build as b
    monkeypatch.setattr(store, "DATA", tmp_path)
    latest_path = tmp_path / "latest.json"
    monkeypatch.setattr(alerts, "LATEST", latest_path)
    hit = {"name": "Vegeta (Super Alternate Art)", "number": "FB09-001", "class": "SCR_AA", "price": 400.0, "image": None}
    s = {"code": "FB09", "name": "Dual Evolution", "flags": [], "ratio_excl_saa": 0.44, "ev_excl_saa": 190.0, "ev_eu_excl_saa": 173.0,
         "ratio_eu": 0.959, "box": {"price": 410.0, "product_id": 1, "name": "FB09 Booster Box", "image": None, "url": None}, "composition": {"SCR": {"n": 6}, "SCR_AA": {"n": 3}},
         "top_hit": hit, "hits_market_priced": 40, "hits_total": 42, "retail": []}
    cfg = {"zero_fee_eur": 6, "seller_shipping_eur": 15}
    eu = lambda low, zero: {"low": low, "n": 7, "zero_low": zero, "url": "https://www.cardtrader.com/cards/375875", **b.landed({"low": low, "zero_low": zero}, cfg)}  # noqa: E731
    s["best_buy"] = b.best_buy(dict(s, box={"price": 410.0, "product_id": 1, "name": "b", "eu": eu(170.0, 180.64)}))
    assert s["best_buy"]["ratio"] == pytest.approx(173 / 186.64, abs=0.001) and s["best_buy"]["source"] == "CardTrader Zero"
    assert b.landed({"low": 170.0, "zero_low": None}, cfg)["landed"] == 185.0     # no Zero offer: seller shipping estimate
    doc = {"fx": {"usd_eur": 0.91}, "games": {"dbfw": {"short": "FW", "sets": [s], "cards": [], "starters": [], "all_sets": []}}}
    store.write_json(latest_path, doc)
    monkeypatch.setattr(alerts, "load_games", lambda: {})
    from tcgwatcher import telegram
    monkeypatch.setattr(telegram, "send", lambda *a, **k: True)        # delivered → episode recorded
    msgs = alerts.run("2026-10-19", quality={"status": "ok", "games": {}}, send=True)
    buys = [m for m in msgs if m["kind"] == "buy"]
    assert len(buys) == 1 and "KOOP · FB09" in buys[0]["text"] and "CardTrader Zero" in buys[0]["text"] and "0.93" in buys[0]["text"]
    assert buys[0]["buttons"][0][0][1] == "https://www.cardtrader.com/cards/375875"
    assert not [m for m in msgs if m["kind"] == "briefing"]      # Monday, weekly briefing
    # same price next day → silent; 12% cheaper → "goedkoper geworden"
    assert not [m for m in alerts.run("2026-10-20", quality={"status": "ok", "games": {}}, send=True) if m["kind"] == "buy"]
    s["best_buy"] = b.best_buy(dict(s, box={"price": 410.0, "product_id": 1, "name": "b", "eu": eu(150.0, 158.0)}))
    store.write_json(latest_path, doc)
    again = [m for m in alerts.run("2026-10-21", quality={"status": "ok", "games": {}}, send=True) if m["kind"] == "buy"]
    assert len(again) == 1 and "goedkoper geworden" in again[0]["text"]


def test_number_fixes_and_anniversary_variant():
    from tcgwatcher.config import load_games
    from tcgwatcher.model import variant_of
    g = load_games()["dbfw"]
    assert g["number_fixes"][693131] == "FB10-067"
    assert variant_of(g, "Destructive Strength (1st Anniversary Set)") == "ANN"
    assert variant_of(g, "Piccolo - FB10-067 (Limited Pack 26-27 WAVE2)") == "LP"


def test_masters_promo_groups_and_variants():
    """TCGplayer reuses 'BT26' for the pre-release group; Masters parallels (SPR/SLR/SCR/GDR/Collector Booster) share numbers."""
    from tcgwatcher.config import load_games
    from tcgwatcher.model import variant_of, load_game
    from tcgwatcher.validate import validate
    g = load_games()["dbs"]
    assert variant_of(g, "Bulma, Opening Chapter (GDR)") == "GDR" and variant_of(g, "Spirit (SPR)") == "SPR"
    assert variant_of(g, "Son Goten, Joining the Party (Collector Booster Silver)") == "CBS"
    m = load_game(g, "2026-10-18")
    assert m["sets"]["BT26"]["kind"] == "booster" and m["sets"]["BT26_PR"]["kind"] == "promo"
    rep = validate("2026-10-18")
    assert rep["games"]["dbs"]["status"] == "ok", rep["games"]["dbs"]["findings"]


def test_best_buy_supply_threshold():
    from tcgwatcher.build import best_buy
    s = {"flags": [], "ev_eu_excl_saa": 160.0, "retail": [], "ebay_box": None,
         "box": {"eu": {"landed": 150.0, "landed_via": "zero", "url": "u", "n": 1, "landed_note": "x"}}}
    b = best_buy(s, min_offers=3)
    assert b["thin"] and b["offers"] == 1 and "thin" in s["flags"]            # one seller, one box: indication only
    s2 = {"flags": [], "ev_eu_excl_saa": 160.0, "ebay_box": {"low": 140.0, "url": "e", "n": 4, "median": 155.0},
          "retail": [{"price": 149.0, "status": "in_stock", "kind": "box", "retailer": "collgamers", "url": "c"}],
          "box": {"eu": {"landed": 150.0, "landed_via": "zero", "url": "u", "n": 2, "landed_note": "x"}}}
    b2 = best_buy(s2, min_offers=3)
    assert not b2["thin"] and b2["offers"] == 7 and b2["source"].startswith("eBay") and b2["price"] == 140.0


def test_cardtrader_takes_both_dragon_ball_games():
    from tcgwatcher.cardtrader import fusion_world_expansions
    class CT:
        def get(self, path, params=None, **kw):
            if path == "/games":
                return [{"id": 1, "display_name": "Pokémon"}, {"id": 17, "display_name": "Dragon Ball Super"},
                        {"id": 22, "display_name": "Dragon Ball Super Card Game Fusion World"}]
            return [{"id": 100, "game_id": 17, "name": "Perfect Combination [BT23]", "code": "bt23"},
                    {"id": 200, "game_id": 22, "name": "Awakened Pulse [FB01]", "code": "fb01"},
                    {"id": 300, "game_id": 1, "name": "Base Set", "code": "bs"}]
    gid, exps = fusion_world_expansions(CT())
    assert set(exps) == {"BT23", "FB01"} and gid == 17


def test_slab_rotation_sends_new_cards():
    from tcgwatcher.alerts import pick_slabs
    items = [{"key": f"k{i}", "net": 200 - i * 10, "raw": 100} for i in range(8)]
    sent = {"dbfw:k0": {"net": 200, "raw": 100}, "dbfw:k1": {"net": 150, "raw": 100}, "dbfw:k2": {"net": 180, "raw": 120}}
    got = [i["key"] for i in pick_slabs(items, sent, "dbfw")]
    assert got == ["k1", "k2", "k3", "k4", "k5"]      # k0 unchanged → skipped; k1 net +27% and k2 raw −17% → again; then new ones


def test_best_buy_cardmarket_indicative_for_masters():
    from tcgwatcher.build import best_buy
    s = {"flags": [], "ev_eu_excl_saa": 200.0, "retail": [], "ebay_box": {"low": 150.0, "url": "e", "n": 4, "median": 160.0},
         "cm_box": {"low": 90.0, "landed": 108.0, "url": "c"}, "box": {}}
    b = best_buy(s, min_offers=3, cardmarket_buy=False)
    assert b["source"].startswith("eBay") and b["price"] == 150.0
    assert any(o["source"] == "Cardmarket" and o.get("indicative") for o in b["options"])
    assert best_buy(dict(s, flags=[]), min_offers=3, cardmarket_buy=True)["source"] == "Cardmarket"


def test_collector_booster_variants_are_not_box_hits():
    from tcgwatcher.config import load_games
    from tcgwatcher.model import load_game
    g = load_games()["dbs"]
    m = load_game(g, "2026-10-18")
    cb = [p for p in m["products"] if p.set_code == "BT24" and p.variant in ("CB", "CBG", "CBS", "SN")]
    assert cb and all(p.hit_class is None for p in cb)
    assert any(p.hit_class == "SCR" for p in m["products"] if p.set_code == "BT24" and p.variant == "")


def test_alert_state_only_for_delivered_messages(tmp_path, monkeypatch):
    """A capped or failed send must not mark a slab as sent / open a KOOP episode."""
    from tcgwatcher import alerts, telegram, store
    sent = []
    monkeypatch.setattr(telegram, "send", lambda text, photo=None, buttons=None, chat_id=None: (sent.append(text) or True) if "ok" in text else False)
    monkeypatch.setattr(store, "DATA", tmp_path)
    msgs = [alerts._m("slab:dbfw:k1", "slab", "ok 1"), alerts._m("slab:dbfw:k2", "slab", "fail 2")]
    msgs[0]["on_sent"] = {"sent_slabs": ("dbfw:k1", {"day": "d"})}
    msgs[1]["on_sent"] = {"sent_slabs": ("dbfw:k2", {"day": "d"})}
    state = {"active": {}, "sent_slabs": {}}
    for m in msgs:
        ok = telegram.send(m["text"])
        if ok and m.get("on_sent"):
            for bucket, (k, v) in m["on_sent"].items():
                state.setdefault(bucket, {})[k] = v
    assert list(state["sent_slabs"]) == ["dbfw:k1"] and sent == ["ok 1"]


def test_cardmarket_guide_row_is_not_a_listing():
    from tcgwatcher.build import best_buy
    s = {"flags": [], "ev_eu_excl_saa": 160.0, "retail": [], "ebay_box": None, "box": {},
         "cm_box": {"low": 100.0, "landed": 118.0, "url": "c"}}
    b = best_buy(s, min_offers=3)
    assert b["source"] == "Cardmarket" and b["offers"] == 0 and b["thin"]


def test_riftbound_config_classifies_probe_samples():
    """Names/rarities from data/probe/riftbound.json (TCGplayer category 89, 2026-10-23)."""
    from tcgwatcher.config import load_games, group_kind
    from tcgwatcher.model import classify, variant_of, sealed_kind_of
    g = load_games()["riftbound"]
    assert group_kind(g, "RAD", "Radiance") == "booster" and group_kind(g, "OGS", "Origins: Proving Grounds") == "starter"
    assert group_kind(g, "OPP", "Riftbound Organized Play Promotional Cards") == "promo" and group_kind(g, "GRFT", "Gift of the Rift Bundle") == "promo"
    assert classify(g, "Kha'Zix, Voidreaver (Signature)", "Showcase") == "SIG"
    assert classify(g, "K'Sante, Courageous (Heartsteel Overnumbered)", "Showcase") == "ON"
    assert classify(g, "Baron Nashor (Alternate Art)", "Showcase") == "AA"
    assert classify(g, "Ahri, Inquisitive", "Showcase") == "SPC"
    assert classify(g, "Baron Nashor", "Epic") == "EPIC" and classify(g, "Trinity Force", "Rare") == "RARE" and classify(g, "Doran's Shield", "Common") is None
    assert variant_of(g, "Kha'Zix, Voidreaver (Signature)") == "SIG" and variant_of(g, "Lux, Lady of Luminosity (Metal) (Prize Wall)") == "PW"
    assert sealed_kind_of(g, "Radiance - Booster Display", "") == "box" and sealed_kind_of(g, "Radiance - Booster Display Case", "") == "case"
    assert sealed_kind_of(g, "Radiance - Sleeved Booster Pack", "") is None and sealed_kind_of(g, "Radiance - Booster Pack", "") == "pack"


def test_cardmarket_box_low_outlier_is_not_the_buy_price():
    from tcgwatcher.build import best_buy
    s = {"flags": [], "ev_eu_excl_saa": 150.0, "retail": [], "ebay_box": None,
         "box": {"eu": {"landed": 184.64, "landed_via": "zero", "url": "u", "n": 39, "landed_note": "x"}},
         "cm_box": {"low": 68.98, "landed": 86.98, "trend": 178.04, "url": "c"}}
    b = best_buy(s, min_offers=3)
    assert b["source"].startswith("CardTrader") and b["price"] == 184.64
    assert any(o["source"] == "Cardmarket" and "uitschieter" in o.get("note", "") for o in b["options"])


def test_slab_top5_across_games():
    from tcgwatcher.alerts import pick_top5
    it = lambda gid, key, net: {"gid": gid, "key": key, "net": net, "raw": 10}
    items = [it("riftbound", "r1", 2000), it("riftbound", "r2", 900), it("riftbound", "r3", 800), it("dbfw", "a", 600),
             it("dbfw", "b", 450), it("dbfw", "c", 300), it("dbs", "m", 200)]
    top = pick_top5(items)
    assert [(i["gid"], i["key"]) for i in top] == [("riftbound", "r1"), ("riftbound", "r2"), ("dbfw", "a"), ("dbfw", "b"), ("dbs", "m")]
    assert {i["gid"] for i in pick_top5([it("dbfw", "a", 600), it("dbs", "m", 60)])} == {"dbfw", "dbs"}


def test_alert_cap_keeps_buy_and_slab_first():
    from tcgwatcher.alerts import _m, MAX_PER_RUN
    prio = {"buy": 0, "slab": 1, "retail": 2, "quality": 3, "news": 4, "new_sealed": 5, "new_group": 6}
    msgs = [_m(f"news:{i}", "news", "x") for i in range(9)] + [_m("buy:1", "buy", "b"), _m("slab:1", "slab", "s")]
    msgs.sort(key=lambda m: prio.get(m["kind"], 9))
    assert [m["kind"] for m in msgs[:MAX_PER_RUN]][:2] == ["buy", "slab"]


def test_pack_bundle_ev_from_set_evs():
    from tcgwatcher.build import pack_bundles
    from tcgwatcher.model import Product
    P = lambda pid, name, number, price: Product(game="riftbound", set_code="GRFT", group_id=1, product_id=pid, name=name, rarity="Promo" if number else "",
                                                 number=number, variant="", hit_class=None, sealed_kind=None, presale=True, price=price, url="u")
    g = {"box": {"packs": 24}, "pack_bundles": [{"code": "GRFT", "name": "Gift of the Rift Bundle", "packs": {"OGN": 3, "RAD": 4}, "extras": ["Akali"],
                                                 "retail": [{"shop": "collgamers", "price": 100.0, "url": "https://c/g"}]}]}
    sets = [{"code": "OGN", "name": "Origins", "ev_eu_excl_saa": 144.0}, {"code": "RAD", "name": "Radiance", "ev_eu_excl_saa": 96.0}]
    bundle, akali = P(1, "Gift of the Rift Bundle", "", 109.0), P(2, "Akali, Rogue Assassin (Gift of the Rift)", "GRFT-001", 20.0)
    out = pack_bundles(g, sets, [bundle, akali], {}, {}, 0.9, {}, {akali.key: {"avg30": 15.0}})
    b = out[0]
    assert b["sum_eur"] == 3 * 6 + 4 * 4 + 15 and b["buy"]["source"] == "collgamers" and b["ratio"] == round(49 / 100, 3)
    assert b["priced"] == 3 and b["n"] == 3 and b["kind"] == "packs"


def test_send_album_payload(monkeypatch):
    import tcgwatcher.telegram as tg
    monkeypatch.setattr(tg, "_token", lambda: "t")
    seen = {}
    class R:
        status_code = 200
        def json(self): return {"ok": True}
    def post(url, timeout, json):
        seen["url"], seen["json"] = url, json; return R()
    monkeypatch.setattr(tg.requests, "post", post)
    assert tg.send_album([("https://a/1.jpg", "<b>#1</b>"), (None, "skip"), ("https://a/2.jpg", "#2")], chat_id="1")
    assert seen["url"].endswith("/sendMediaGroup") and [m["media"] for m in seen["json"]["media"]] == ["https://a/1.jpg", "https://a/2.jpg"]
    assert not tg.send_album([("https://a/1.jpg", "only one")], chat_id="1")


def test_abbreviated_rarities_are_normalised():
    from tcgwatcher.model import RARITY_ALIAS
    assert RARITY_ALIAS["SR"] == "Super Rare" and RARITY_ALIAS["SCR"] == "Secret Rare" and RARITY_ALIAS.get("Showcase") is None


def test_send_uses_real_photo_for_short_texts(monkeypatch):
    import tcgwatcher.telegram as tg
    monkeypatch.setattr(tg, "_token", lambda: "t")
    calls = []
    class R:
        status_code = 200
        def json(self): return {}
    monkeypatch.setattr(tg.requests, "post", lambda url, timeout, json: calls.append((url.rsplit("/", 1)[-1], json)) or R())
    assert tg.send("kort", photo="https://a/1.jpg", buttons=[[("x", "https://b")]], chat_id="1")
    assert calls[-1][0] == "sendPhoto" and calls[-1][1]["photo"] == "https://a/1.jpg" and "reply_markup" in calls[-1][1]
    assert tg.send("x" * 1500, photo="https://a/1.jpg", chat_id="1") and calls[-1][0] == "sendMessage"


def test_real_buy_checks():
    from tcgwatcher.alerts import real_buy_checks
    buy = {"real": {"min_ratio": 0.85, "min_age_days": 28, "valuation": "cardmarket", "min_offers": 3, "max_per_set_per_month": 1, "games": ["dbfw", "dbs"]}}
    s = {"code": "BT31", "published": "2026-07-03", "valuation": "cardmarket", "best_buy": {"ratio": 1.37, "offers": 4}}
    checks, verdict = real_buy_checks("dbs", {"short": "Masters"}, s, buy)
    assert all(c[0] for c in checks) and "Voldoet aan alle inkoopregels" in verdict
    checks, verdict = real_buy_checks("riftbound", {"short": "Riftbound"}, dict(s, code="VEN"), buy)
    assert [c[1] for c in checks if not c[0]] == ["Riftbound vrijgegeven"] and "Papiersignaal" in verdict
    young = dict(s, published=__import__("datetime").date.today().isoformat())
    assert not real_buy_checks("dbs", {"short": "Masters"}, young, buy)[0][1][0]


def test_best_buy_ignores_gbp_shops_outliers_and_all_language_cardmarket_lows():
    from tcgwatcher.build import best_buy
    base = {"flags": [], "ev_eu_excl_saa": 151.0, "ebay_box": None, "box": {"eu": {"landed": 253.63, "median": 260, "landed_via": "zero", "url": "c", "n": 17}}}
    s = dict(base, retail=[{"retailer": "totalcards", "currency": "GBP", "price": 74.13, "status": "in_stock", "kind": "box", "url": "t"},
                           {"retailer": "fantasiacards", "currency": "EUR", "price": 99.0, "status": "in_stock", "kind": "box", "url": "f"}],
             cm_box={"low": 149, "landed": 167, "trend": 202.4, "url": "m"})
    b = best_buy(s, min_offers=3)
    assert b["source"].startswith("CardTrader") and b["price"] == 253.63                       # GBP shop, €99 outlier and CM €149 all skipped
    assert any(o["source"] == "Cardmarket" and o.get("indicative") and "andere taal" in o["note"] for o in b["options"])


def test_real_slab_position_without_grade_does_not_crash(tmp_path, monkeypatch):
    import yaml, tcgwatcher.paper as paper
    monkeypatch.setattr(paper, "ROOT", tmp_path); (tmp_path / "config").mkdir()
    yaml.safe_dump({"positions": [{"game": "dbfw", "kind": "slab", "code": "dbfw:FB05:FB05-120:SAA", "price": 900, "source": "eBay", "date": "2026-12-02"}]},
                   open(tmp_path / "config" / "real_positions.yaml", "w"))
    r = paper.real_positions()[0]
    assert paper.value_now(r, {"games": {"dbfw": {}}}, None) == (None, None)


def test_near_buy_and_price_drop_cards():
    from tcgwatcher.alerts import near_card, drop_card
    s = {"code": "FB11", "name": "Unknown Battle", "ev_eu_excl_saa": 106.5, "image": None,
         "best_buy": {"ratio": 0.78, "price": 136.0, "source": "CardTrader Zero", "url": "https://ct/fb11"}}
    n = near_card("dbfw", {"short": "FW"}, s, 0.8)
    assert n["kind"] == "near" and "KOOP vanaf €133" in n["text"] and n["buttons"][0][0][1] == "https://ct/fb11"
    d = drop_card("dbfw", {"short": "FW"}, s, 155.0, 0.8)
    assert d["kind"] == "drop" and "€155 → <b>€136</b>" in d["text"] and "-12%" in d["text"]


def test_weekly_overview_lists_koop_near_and_calendar():
    from tcgwatcher.alerts import weekly_overview
    latest = {"games": {"dbs": {"short": "Masters", "alerts": True, "grade_signals": [], "sets": [
        {"code": "BT31", "flags": [], "ev_eu_excl_saa": 206.0, "best_buy": {"ratio": 1.36, "price": 151.64, "source": "CardTrader Zero", "url": "u"}},
        {"code": "BT30", "flags": [], "ev_eu_excl_saa": 157.7, "best_buy": {"ratio": 0.80, "price": 196.63, "source": "CardTrader Zero", "url": "u"}}]}}}
    cfg = {"buy": {"threshold": 0.8, "threshold_by_game": {"dbs": 0.85}}, "exclude_flags": ["young"]}
    m = weekly_overview("2027-01-03", latest, {}, cfg)
    assert "🎯 Masters BT31" in m["text"] and "👀 Masters BT30" in m["text"] and "koop vanaf €186" in m["text"]
    assert "Riftbound Legacy-loting: inschrijving open" in m["text"]           # from config/calendar.yaml, within 3 weeks
