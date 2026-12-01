from tcgwatcher import paper, store


def latest():
    sets = [{"code": "FB09", "name": "Dual Evolution", "flags": [], "ev_eu_excl_saa": 173.0, "best_buy": {"price": 187.0, "source": "CardTrader Zero", "ratio": 0.93},
             "box": {"eu": {"landed": 187.0}}},
            {"code": "FB10", "name": "Cross Force", "flags": [], "ev_eu_excl_saa": 104.0, "best_buy": {"price": 168.0, "source": "CardTrader Zero", "ratio": 0.62},
             "box": {"eu": {"landed": 168.0}}},
            {"code": "FB12", "name": "Reach the God", "flags": ["presale", "no_cards"], "ev_eu_excl_saa": 0, "best_buy": {"price": 130.0, "source": "x", "ratio": 0}}]
    cards = [{"key": "dbfw:FB10:FB10-097:AA", "price": 70.0}]
    return {"fx": {"usd_eur": 0.9}, "games": {"dbfw": {"sets": sets, "cards": cards,
            "grade_signals": [{"key": "dbfw:FB10:FB10-097:AA", "set": "FB10", "name": "Cell", "number": "FB10-097", "class": "SR_AA", "raw_eur": 63.0,
                               "top_median": 400.0, "net": 112.0}],
            "slab_signals": []}}}


def test_positions_open_once_and_control_cohort(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DATA", tmp_path)
    monkeypatch.setattr(paper, "PATH", tmp_path / "paper" / "positions.json")
    L = latest()
    added = paper.open_positions("2026-10-19", L, [], active_buy={"FB09"})      # KOOP episode already active → held, not control
    kinds = sorted((p["kind"], p["code"]) for p in added)
    assert kinds == [("box", "FB09"), ("control", "FB10"), ("raw", "FB10")]      # FB12 presale excluded, FB09 not in control
    assert paper.open_positions("2026-10-20", L, [{"kind": "buy", "key": "buy:dbfw:FB09"}]) == []   # idempotent
    # a month later: new control cohort, FB09 still open → not in control
    added = paper.open_positions("2026-11-01", L, [])
    assert [p["kind"] for p in added] == ["control"] and added[0]["code"] == "FB10"


def test_report_values_with_same_yardstick(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DATA", tmp_path)
    monkeypatch.setattr(paper, "PATH", tmp_path / "paper" / "positions.json")
    monkeypatch.setattr(paper, "ROOT", tmp_path)
    (tmp_path / "docs").mkdir()
    L = latest()
    paper.open_positions("2026-10-19", L, [{"kind": "buy", "key": "buy:dbfw:FB09"}])
    L2 = latest()
    L2["games"]["dbfw"]["sets"][0]["box"]["eu"]["landed"] = 210.0    # FB09 box up at the purchase source (CardTrader)
    L2["games"]["dbfw"]["sets"][1]["box"]["eu"]["landed"] = 150.0    # control down
    L2["games"]["dbfw"]["sets"][1]["best_buy"] = {"price": 120.0, "source": "Cardmarket", "ratio": 0.9}   # cheaper elsewhere: not a market move
    L2["games"]["dbfw"]["cards"][0]["price"] = 90.0                  # raw card up (€81)
    import tcgwatcher.ebay as ebay
    monkeypatch.setattr(ebay, "latest_day", lambda: None)
    md = paper.report("2026-11-01", L2, send=False)
    assert "| 🎯 boxen (koop) | 1/1 | €187 | €210 | +23 (+12.3%) | 1/1 |" in md
    assert "| ⚪ controlegroep | 1/1 | €168 | €150 | -18 (-10.7%) | 0/1 |" in md
    assert "📈 raw kaarten ≤ €500 | 1/1 | €63 | €81 | +18" in md and "de ratio voegt iets toe" in md
    assert (tmp_path / "docs" / "paper-2026-11.md").exists()


def test_control_excludes_uncalibrated_and_thin_sets(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DATA", tmp_path)
    monkeypatch.setattr(paper, "PATH", tmp_path / "paper" / "positions.json")
    L = latest()
    L["games"]["dbfw"]["sets"] += [
        {"code": "SB01", "name": "Manga", "flags": ["manga"], "ev_eu_excl_saa": 500.0, "best_buy": {"price": 1300.0, "source": "CardTrader Zero", "ratio": 0.38}},
        {"code": "FB06", "name": "Rivals", "flags": ["thin"], "ev_eu_excl_saa": 90.0, "best_buy": {"price": 400.0, "source": "x", "ratio": 0.2, "thin": True}}]
    added = paper.open_positions("2026-10-19", L, [], active_buy={"FB09"})
    assert [p["code"] for p in added if p["kind"] == "control"] == ["FB10"]
    v, _ = paper.value_now({"kind": "box", "game": "dbfw", "code": "FB09", "source": "Cardmarket", "price": 150.0}, L, None)
    assert v is None                        # purchase source has no price today → unknown, never another source's price


def test_voided_position_does_not_block_reopen(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DATA", tmp_path)
    monkeypatch.setattr(paper, "PATH", tmp_path / "paper" / "positions.json")
    L = latest()
    paper.open_positions("2026-10-19", L, [])
    doc = paper._load()
    for p in doc["positions"]:
        if p["kind"] == "box":
            p["status"] = "void"
    paper._save(doc)
    added = paper.open_positions("2026-10-19", L, [])
    assert [p["code"] for p in added if p["kind"] == "box"] == ["FB09"]


def test_monthly_report_trigger_rule(tmp_path, monkeypatch):
    """October: positions only from October → no report. November: positions from October, no file yet → report; second run → not again."""
    import datetime as dt
    monkeypatch.setattr(store, "DATA", tmp_path); monkeypatch.setattr(paper, "PATH", tmp_path / "paper" / "positions.json")
    paper.open_positions("2026-10-19", latest(), [])
    def should(today, docs):
        month = today[:7]
        older = any(p["status"] == "open" and p["opened"][:7] < month for p in paper._load()["positions"])
        return older and f"paper-{month}.md" not in docs
    assert not should("2026-10-25", [])
    assert should("2026-11-01", []) and should("2026-11-02", [])        # a failed 1st is caught on the 2nd
    assert not should("2026-11-02", ["paper-2026-11.md"])


def test_real_positions_valued_like_paper(tmp_path, monkeypatch):
    import yaml
    monkeypatch.setattr(store, "DATA", tmp_path); monkeypatch.setattr(paper, "PATH", tmp_path / "paper" / "positions.json")
    monkeypatch.setattr(paper, "ROOT", tmp_path); (tmp_path / "config").mkdir(); (tmp_path / "docs").mkdir()
    yaml.safe_dump({"positions": [{"game": "dbfw", "kind": "box", "code": "FB09", "price": 187.0, "source": "CardTrader Zero", "date": "2026-11-03", "note": "test"}]},
                   open(tmp_path / "config" / "real_positions.yaml", "w"))
    L = latest(); L["games"]["dbfw"]["sets"][0]["box"]["eu"]["landed"] = 210.0
    r = paper.real_positions(); assert r and r[0]["kind"] == "real"
    v, _ = paper.value_now(r[0], L, None); assert v == 210.0
    import tcgwatcher.ebay as ebay; monkeypatch.setattr(ebay, "latest_day", lambda: None)
    md = paper.report("2026-12-01", L, send=False)
    assert "💰 echt ingekocht | 1/1 | €187 | €210 | +23" in md
