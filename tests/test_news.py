import json
from tcgwatcher import news, store

DBFW_NEWS = '''<ul class="newsList">
<li class="newsItem"><div class="cardBGCol"></div><a href="https://www.dbs-cardgame.com/fw/en/news/02_340.html" class="newsLink"></a>
<div class="newsDetail"><div class="newsDetailHead"><div class="newsCategory newsCatNews"><p>NEWS</p></div>
<time class="newsDate" datetime="2026-10-17">October 17, 2026</time></div><div class="newsDetailBottom">
<h3 class="newsText">[DIGITAL ver.] [Advance Notice] &quot;BOOSTER PACK BRIGHTNESS OF HOPE [FB11]&quot; Coming Soon!</h3></div></div></li>
<li class="newsItem"><a href="https://www.dbs-cardgame.com/fw/en/news/02_350.html" class="newsLink"></a>
<time class="newsDate" datetime="2026-10-20">October 20, 2026</time><h3 class="newsText">BOOSTER PACK -REACH THE GOD- [FB12] Release Date Announced</h3></li>
<li class="newsItem"><a href="https://www.dbs-cardgame.com/fw/en/news/01_524.html" class="newsLink"></a>
<time class="newsDate" datetime="2026-10-07">October 07, 2026</time><h3 class="newsText">Digital Ver. Serial Code Expiry Date Notice</h3></li>
</ul>'''
DBFW_PRODUCTS = '''<a href="https://www.dbs-cardgame.com/fw/en/products/01_422.html"><img src="x.webp"><p>BOOSTER PACK -BRIGHTNESS OF HOPE- [FB11]</p></a>
<a href="https://www.dbs-cardgame.com/fw/en/products/01_401.html"><p>STORY BOOSTER 01 [ST01]</p></a>'''
NARUTO = '''<li class="newsListItem card"> <a class="cardBox" href="/en/news/nycc-report.php"> <div class="cardThumb"></div>
<dl class="cardData"> <dt class="cardTitle">NARUTO CARD GAME New Info Revealed! Oct. 2026 Event Information</dt>
<dd class="cardInfo"> <div class="category">EVENTS</div> <time class="date" datetime="2026-10-13">Oct. 13, 2026</time> </dd> </dl> </a> </li>
<li class="newsListItem card"> <a class="cardBox" href="/en/news/starter-decks.php"><dt class="cardTitle">Starter Deck lineup &amp; pre-order information</dt>
<time class="date" datetime="2026-11-02">Nov. 02, 2026</time></a></li>'''


class FakeHttp:
    def __init__(self, pages):
        self.pages = pages

    def get(self, url, json_=False):
        return (self.pages.get(url), None) if url in self.pages else (None, "http 404")


def pages(dbfw_news=DBFW_NEWS):
    return {"https://www.dbs-cardgame.com/fw/en/news.html": dbfw_news,
            "https://www.dbs-cardgame.com/fw/en/products/": DBFW_PRODUCTS,
            "https://www.naruto-cardgame.com/en/news/article-list.php": NARUTO}


def test_parse_all_three_layouts():
    cfg = news.load_config()
    by = {s["id"]: s for s in cfg["sources"]}
    n = news.parse(by["dbfw_news"], DBFW_NEWS)
    assert [i["date"] for i in n] == ["2026-10-17", "2026-10-20", "2026-10-07"] and n[1]["title"].startswith("BOOSTER PACK -REACH THE GOD-")
    p = news.parse(by["dbfw_products"], DBFW_PRODUCTS)
    assert [i["title"] for i in p] == ["BOOSTER PACK -BRIGHTNESS OF HOPE- [FB11]", "STORY BOOSTER 01 [ST01]"]
    r = news.parse(by["naruto_news"], NARUTO)
    assert r[0]["url"] == "https://www.naruto-cardgame.com/en/news/nycc-report.php" and r[0]["date"] == "2026-10-13"
    assert r[1]["title"] == "Starter Deck lineup & pre-order information"


def test_first_run_silent_then_only_product_news(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DATA", tmp_path)
    first = news.run(http=FakeHttp(pages(DBFW_NEWS.split('<li class="newsItem"><a href="https://www.dbs-cardgame.com/fw/en/news/02_350')[0] + "</ul>")),
                     day="2026-10-19", send=False)
    news_only = lambda r: [m for m in r["messages"] if m["kind"] != "status"]   # the fake http 404s the other sources → ⚠️ watchdog
    assert first["items"] == 5 and news_only(first) == []          # first run: learn, don't spam
    second = news.run(http=FakeHttp(pages()), day="2026-10-20", send=False)
    texts = [m["text"] for m in news_only(second)]
    assert len(texts) == 1 and "REACH THE GOD" in texts[0] and "Fusion World" in texts[0]
    # digital-app notice and events are stored, not sent; nothing repeats
    assert news_only(news.run(http=FakeHttp(pages()), day="2026-10-21", send=False)) == []
    day = json.load(open(tmp_path / "news" / "2026-10-20.json"))
    assert len(day["results"]) == 7


def test_nextjs_parser_finds_articles_in_inline_json():
    import json
    from tcgwatcher.news import parse
    page = '<html><script id="__NEXT_DATA__" type="application/json">' + json.dumps(
        {"props": {"pageProps": {"articles": [{"title": "Radiance is here", "slug": "radiance-is-here", "publishedAt": "2026-10-23T10:00:00Z"},
                                              {"title": "Patch notes", "url": "/en-us/news/game-updates/patch-1", "date": "2026-10-20"},
                                              {"title": "nav", "url": "/en-us/cards"}]}}}) + '</script></html>'
    src = {"id": "riftbound_news", "game": "riftbound", "base": "https://riftbound.leagueoflegends.com", "parser": "nextjs", "path_prefix": "/en-us/news/"}
    items = parse(src, page)
    assert [i["url"] for i in items] == ["https://riftbound.leagueoflegends.com/en-us/news/radiance-is-here", "https://riftbound.leagueoflegends.com/en-us/news/game-updates/patch-1"]
    assert items[0]["date"] == "2026-10-23"


def test_anchors_parser_reads_riot_cards():
    from tcgwatcher.news import parse
    src = {"id": "riftbound_news", "game": "riftbound", "base": "https://playriftbound.com", "parser": "anchors", "path_prefix": "/en-us/news/"}
    html = '''<nav><a href="/en-us/news/">News</a></nav>
    <a class="card" href="/en-us/news/announcements/riftbounds-2026-drawings"><span>Announcements</span>
      <time datetime="2026-10-22T16:00:00.000Z">2026-10-22T16:00:00.000Z</time><h3>Riftbound&#x27;s 2026 Drawings</h3><p>K/DA Couture …</p></a>
    <a href="https://youtu.be/egXq3n8UHfE"><span>Announcements</span><time>2026-10-27T16:15:00Z</time><h3>Riftbound x K/DA: Behind the Scenes</h3></a>
    <a href="/en-us/game/"><h3>How to play</h3></a>'''
    items = parse(src, html)
    assert [i["title"] for i in items] == ["Riftbound's 2026 Drawings", "Riftbound x K/DA: Behind the Scenes"]
    assert items[0]["url"] == "https://playriftbound.com/en-us/news/announcements/riftbounds-2026-drawings" and items[0]["date"] == "2026-10-22"


def test_old_items_are_marked_seen_but_not_alerted(tmp_path, monkeypatch):
    import tcgwatcher.news as news, tcgwatcher.store as store
    monkeypatch.setattr(store, "DATA", tmp_path)
    src = {"id": "x", "game": "riftbound", "name": "X", "base": "https://a.b", "parser": "anchors", "path_prefix": "/news/", "kind": "all", "url": "https://a.b/news"}
    monkeypatch.setattr(news, "load_config", lambda: {"sources": [src], "product": "x", "ignore": "zzz", "max_age_days": 14})
    page = ('<a href="/news/old"><time>2026-09-01T00:00:00Z</time><h3>Old thing</h3></a>'
            '<a href="/news/new"><time>2026-11-01T00:00:00Z</time><h3>New thing</h3></a>')
    class H:
        def get(self, u): return page, None
    store.write_json(store.state_path("news"), {"seen": {"x|https://a.b/news/seed": {}}})   # not the first run
    r = news.run(day="2026-11-03", http=H(), send=False)
    assert [m["key"] for m in r["messages"]] == ["x|https://a.b/news/new"]


def test_anchors_accepts_bandai_date_before_link():
    from tcgwatcher.news import parse
    src = {"id": "dbs_updates", "game": "dbs", "base": "https://www.dbs-cardgame.com", "parser": "anchors", "path_prefix": "/us-en/"}
    page = '<li><span class="date">2026/10/16</span><a href="/us-en/product/dbs-b32.php">PRODUCTS (-CHROMATIC ASCENSION- [DBS-B32]) info has been updated.</a></li>'
    it = parse(src, page)
    assert it and it[0]["date"] == "2026-10-16" and it[0]["url"].endswith("/us-en/product/dbs-b32.php") and "CHROMATIC" in it[0]["title"]


def test_youtube_feed_parser():
    from tcgwatcher.news import parse
    src = {"id": "yt", "game": "riftbound", "base": "https://www.youtube.com", "parser": "youtube"}
    page = '<html>… "channelId":"UCabcdefghijklmnopqrstuv" …</html>'
    feed = ('<feed><entry><title>Gift of the Rift reveal</title><link rel="alternate" href="https://www.youtube.com/watch?v=x1"/>'
            '<published>2026-10-22T16:00:00+00:00</published></entry></feed>')
    class H:
        def get(self, u):
            assert u.endswith("channel_id=UCabcdefghijklmnopqrstuv"); return feed, None
    it = parse(src, page, H())
    assert it == [{"source": "yt", "game": "riftbound", "url": "https://www.youtube.com/watch?v=x1", "title": "Gift of the Rift reveal", "date": "2026-10-22"}]


def test_watchdog_warns_weekly_on_broken_or_stale_source(tmp_path, monkeypatch):
    import tcgwatcher.news as news, tcgwatcher.store as store
    monkeypatch.setattr(store, "DATA", tmp_path)
    srcs = [{"id": "dead", "game": "dbs", "name": "Dead", "base": "https://a.b", "parser": "anchors", "url": "https://a.b/dead", "kind": "all"},
            {"id": "stale", "game": "dbs", "name": "Stale", "base": "https://a.b", "parser": "anchors", "url": "https://a.b/stale", "kind": "all"}]
    monkeypatch.setattr(news, "load_config", lambda: {"sources": srcs, "product": "x", "ignore": "zzz", "max_age_days": 14, "stale_days": 45})
    class H:
        def get(self, u):
            if u.endswith("dead"): return '<a href="/dead">News</a>', None            # only the index itself → nothing parsed
            return '<a href="/stale/old"><time>2026-06-01T00:00:00Z</time><h3>Months ago</h3></a>', None
    assert news.run(day="2026-11-03", http=H(), send=False)["messages"] == []            # one failed run: no alarm
    assert news.run(day="2026-11-03", http=H(), send=False)["messages"] == []
    r = news.run(day="2026-11-03", http=H(), send=False)                                 # third run in a row
    assert sorted(m["key"] for m in r["messages"]) == ["health|dead|2026-11-03", "health|stale|2026-11-03"]
    r = news.run(day="2026-11-05", http=H(), send=False)
    assert r["messages"] == []                                                        # warned this week already
    r = news.run(day="2026-11-11", http=H(), send=False)
    assert len(r["messages"]) == 2


def test_masters_product_list_relative_links():
    from tcgwatcher.news import parse
    cfg = news.load_config(); src = next(s for s in cfg["sources"] if s["id"] == "dbs_products")
    page = '<a href="index.php">top</a><li><a href="dbs-b32.php"><img alt=""><p>-CHROMATIC ASCENSION- [DBS-B32]</p></a></li><a href="./dbs-b31.php">x</a>'
    it = parse(src, page)
    assert [i["url"] for i in it] == ["https://www.dbs-cardgame.com/us-en/product/dbs-b32.php", "https://www.dbs-cardgame.com/us-en/product/dbs-b31.php"]
    assert it[0]["title"] == "dbs b32"


def test_anchors_prefers_headline_over_teaser():
    from tcgwatcher.news import parse
    src = {"id": "r", "game": "riftbound", "base": "https://playriftbound.com", "parser": "anchors", "path_prefix": "/en-us/news/"}
    page = '<a href="/en-us/news/announcements/x"><time>2026-10-22T16:00:00Z</time><h3>Riftbound\'s 2026 Drawings</h3><p>Everything about the K/DA Collection, T1 Player Bundle and much more text here</p></a>'
    assert parse(src, page)[0]["title"] == "Riftbound's 2026 Drawings"


def test_rewritten_article_on_same_url_is_news_again(tmp_path, monkeypatch):
    import tcgwatcher.news as news, tcgwatcher.store as store
    monkeypatch.setattr(store, "DATA", tmp_path)
    src = {"id": "rb", "game": "riftbound", "name": "Riftbound official news", "base": "https://playriftbound.com", "parser": "anchors",
           "path_prefix": "/en-us/news/", "kind": "all", "url": "https://playriftbound.com/en-us/news/announcements"}
    monkeypatch.setattr(news, "load_config", lambda: {"sources": [src], "product": "x", "ignore": "zzz", "max_age_days": 14, "stale_days": 45})
    page = {"v": '<a href="/en-us/news/announcements/product-drawing-faq/"><time>2026-10-21T16:00:00Z</time><h3>K/DA Couture Collection drawings FAQ</h3></a>'}
    class H:
        def get(self, u): return page["v"], None
    store.write_json(store.state_path("news"), {"seen": {"rb|https://playriftbound.com/en-us/news/seed": {}}})
    assert len(news.run(day="2026-10-22", http=H(), send=False)["messages"]) == 1
    assert news.run(day="2026-10-23", http=H(), send=False)["messages"] == []            # unchanged → silent
    page["v"] = '<a href="/en-us/news/announcements/product-drawing-faq/"><time>2026-11-06T16:00:00Z</time><h3>T1 2025 Worlds Champion Player Bundle drawing</h3></a>'
    m = news.run(day="2026-11-07", http=H(), send=False)["messages"]
    assert len(m) == 1 and "🔄 bijgewerkt" in m[0]["text"] and "🎟️" in m[0]["text"] and "T1 2025" in m[0]["text"]
    assert news.run(day="2026-11-08", http=H(), send=False)["messages"] == []


def test_release_event_and_card_list_headers(tmp_path, monkeypatch):
    import tcgwatcher.news as news, tcgwatcher.store as store
    monkeypatch.setattr(store, "DATA", tmp_path)
    src = {"id": "s", "game": "dbs", "name": "Masters official site updates", "base": "https://www.dbs-cardgame.com", "parser": "anchors", "path_prefix": "/", "url": "https://www.dbs-cardgame.com/x"}
    cfg = news.load_config(); cfg = dict(cfg, sources=[src])
    monkeypatch.setattr(news, "load_config", lambda: cfg)
    page = ('<li>2026/11/13<a href="/fw/en/events/02_344.html">FB12 Release Event</a></li>'
            '<li>2026/11/13<a href="/us-en/cardlist/?category=428032">CARD LIST (-CHROMATIC ASCENSION- [DBS-B32]) has been updated.</a></li>'
            '<li>2026/11/13<a href="/us-en/rule/game_faq.php">RULE (GAME Q&amp;A) info has been updated.</a></li>')
    class H:
        def get(self, u): return page, None
    store.write_json(store.state_path("news"), {"seen": {"s|https://www.dbs-cardgame.com/seed": {}}})
    texts = [m["text"] for m in news.run(day="2026-11-13", http=H(), send=False)["messages"]]
    assert len(texts) == 2 and "🏁" in texts[0] and "RELEASE-EVENT" in texts[0] and "🃏" in texts[1]


def test_page_watch_learns_then_reports_new_lines(tmp_path, monkeypatch):
    import tcgwatcher.news as news, tcgwatcher.store as store
    monkeypatch.setattr(store, "DATA", tmp_path)
    src = {"id": "w", "game": "riftbound", "name": "Riftbound drawing registration", "base": "https://playriftbound.com", "parser": "watch",
           "url": "https://playriftbound.com/en-us/preorder/registration/"}
    monkeypatch.setattr(news, "load_config", lambda: {"sources": [src], "product": "x", "ignore": "zzz", "max_age_days": 14, "stale_days": 45})
    page = {"v": "<html><script>var x=1</script><h1>T1 Player Bundle</h1><p>Registration opens soon.</p></html>"}
    class H:
        def get(self, u): return page["v"], None
    assert news.run(day="2026-11-12", http=H(), send=False)["messages"] == []           # learn
    assert news.run(day="2026-11-12", http=H(), send=False)["messages"] == []           # unchanged
    page["v"] = "<html><h1>T1 Player Bundle</h1><p>Registration is now open until November 16.</p><button>Register now</button></html>"
    m = news.run(day="2026-11-13", http=H(), send=False)["messages"]
    assert len(m) == 1 and "🎟️" in m[0]["text"] and "Registration is now open" in m[0]["text"] and "Register now" in m[0]["text"]


def test_same_article_in_two_sources_is_sent_once(tmp_path, monkeypatch):
    import tcgwatcher.news as news, tcgwatcher.store as store
    monkeypatch.setattr(store, "DATA", tmp_path)
    mk = lambda i, u: {"id": i, "game": "riftbound", "name": i, "base": "https://playriftbound.com", "parser": "anchors", "path_prefix": "/en-us/news/", "kind": "all", "url": u}
    srcs = [mk("a", "https://playriftbound.com/en-us/news/announcements"), mk("b", "https://playriftbound.com/en-us/news/")]
    monkeypatch.setattr(news, "load_config", lambda: {"sources": srcs, "product": "x", "ignore": "zzz", "max_age_days": 14, "stale_days": 45})
    page = {"v": '<a href="/en-us/news/announcements/old"><time>2026-11-01T00:00:00Z</time><h3>Older article</h3></a>'}
    class H:
        def get(self, u): return page["v"], None
    news.run(day="2026-11-02", http=H(), send=False)
    page["v"] += '<a href="/en-us/news/announcements/new"><time>2026-11-17T00:00:00Z</time><h3>Gift of the Rift pre-orders</h3></a>'
    assert len(news.run(day="2026-11-17", http=H(), send=False)["messages"]) == 1


def test_tournament_news_reads_page_and_flags_netherlands(tmp_path, monkeypatch):
    import tcgwatcher.news as news, tcgwatcher.store as store
    monkeypatch.setattr(store, "DATA", tmp_path)
    src = {"id": "fw", "game": "dbfw", "name": "Fusion World official news", "base": "https://www.dbs-cardgame.com", "parser": "anchors",
           "path_prefix": "/fw/en/", "url": "https://www.dbs-cardgame.com/fw/en/news.html"}
    cfg = dict(news.load_config(), sources=[src]); monkeypatch.setattr(news, "load_config", lambda: cfg)
    index = '<li>2026/11/19<a href="/fw/en/events/02_400.html">Regionals Wave 3 (Championship 27-28)</a></li>'
    event = ('<table><tr><td>Madrid</td><td>Spain</td><td>Mar 6, 2027</td><td><a href="https://my.weezevent.com/db-madrid">tickets</a></td></tr>'
             '<tr><td>Utrecht</td><td>Netherlands</td><td>Mar 20-21, 2027</td><td>Jaarbeurs Utrecht</td>'
             '<td><a href="https://cardcon.eu/tournaments/dbfw/">tickets</a></td></tr></table>'
             '<p>Participation: 4x Limited Pack</p><p>Champion: FB12 SCR Vegito (Alt-Art), Serial Number Card</p>')
    class H:
        def get(self, u): return (event if u.endswith("02_400.html") else index), None
    store.write_json(store.state_path("news"), {"seen": {"fw|https://www.dbs-cardgame.com/seed": {}}})
    m = news.run(day="2026-11-19", http=H(), send=False)["messages"]
    assert len(m) == 1 and "Madrid" not in m[0]["text"]
    assert "• Utrecht · Netherlands · Mar 20-21, 2027 · Jaarbeurs Utrecht · tickets" in m[0]["text"]
    assert m[0]["text"].startswith("🏆 🇳🇱") and "Prijzen (waardevol)" in m[0]["text"] and "Serial Number Card" in m[0]["text"]
    assert m[0]["buttons"][0] == [("📝 Inschrijven Utrecht", "https://cardcon.eu/tournaments/dbfw/")] and len(m[0]["buttons"]) == 2


def test_rewrite_seen_in_two_sources_is_one_message(tmp_path, monkeypatch):
    import tcgwatcher.news as news, tcgwatcher.store as store
    monkeypatch.setattr(store, "DATA", tmp_path)
    mk = lambda i, u: {"id": i, "game": "riftbound", "name": i, "base": "https://playriftbound.com", "parser": "anchors", "path_prefix": "/en-us/news/", "kind": "all", "url": u}
    srcs = [mk("a", "https://playriftbound.com/en-us/news/announcements"), mk("b", "https://playriftbound.com/en-us/news/")]
    monkeypatch.setattr(news, "load_config", lambda: {"sources": srcs, "product": "x", "ignore": "zzz", "max_age_days": 14, "stale_days": 45})
    page = {"v": '<a href="/en-us/news/announcements/faq/"><time>2026-11-06T00:00:00Z</time><h3>T1 bundle drawing FAQ</h3></a>'}
    class H:
        def get(self, u): return page["v"], None
    news.run(day="2026-11-07", http=H(), send=False)
    page["v"] = '<a href="/en-us/news/announcements/faq/"><time>2026-12-02T00:00:00Z</time><h3>Gift of the Rift restock drawing FAQ</h3></a>'
    m = news.run(day="2026-12-02", http=H(), send=False)["messages"]
    assert len(m) == 1 and "🔄 bijgewerkt" in m[0]["text"]


def test_regex_source_falls_back_to_anchors_after_redesign():
    from tcgwatcher.news import parse
    cfg = news.load_config(); src = next(s for s in cfg["sources"] if s["id"] == "naruto_news")
    redesigned = ('<div class="news-grid"><a class="item" href="/en/news/article/1234/"><span>2026.12.04</span><p>NARUTO CARD GAME Booster Pack Vol.1 pre-order info</p></a>'
                  '<a href="/en/products/">Products</a></div>')
    it = parse(src, redesigned)
    assert it and it[0]["url"].endswith("/en/news/article/1234/") and it[0]["date"] == "2026-12-04" and "Booster Pack Vol.1" in it[0]["title"]


def test_month_name_dates_naruto_redesign():
    from tcgwatcher.news import parse, _iso
    assert _iso("Nov. 06, 2026") == "2026-11-06" and _iso("Sept. 4, 2026") == "2026-09-04" and _iso("2026.12.04") == "2026-12-04"
    src = next(s for s in news.load_config()["sources"] if s["id"] == "naruto_news")
    page = ('<li class="item"><a href="/en/news/manga-barcelona-2026.php"><span class="tag">EVENTS</span><p class="date">Nov. 06, 2026</p>'
            '<p class="title">Manga Barcelona 2026 Event Information</p></a></li>'
            '<li class="item"><a href="/en/news/ccxp-2026.php"><p class="date">Nov. 06, 2026</p><p class="title">CCXP 2026 Event Information</p></a></li>')
    it = parse(src, page)
    assert [(i["date"], i["title"]) for i in it] == [("2026-11-06", "Manga Barcelona 2026 Event Information"), ("2026-11-06", "CCXP 2026 Event Information")]


def test_naruto_demo_and_fest_are_events():
    from tcgwatcher.news import EVENT
    assert EVENT.search("NARUTO CARD GAME Premier Demo Event Wave 1") and EVENT.search("BANDAI CARD GAMES Fest 26-27 in LONDON")
    assert EVENT.search("Trial Session") and not EVENT.search("Official rules updated")
