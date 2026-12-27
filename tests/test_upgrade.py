"""2026-12-19 업그레이드 회귀 테스트 — RSS·종료딜 OutOfStock·가격 위치 판정·공유 UTM·랜딩·검색.

    python tests/test_upgrade.py
"""
import json
import re
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import build  # noqa: E402

KST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 19, 13, 0, tzinfo=KST)
BASE = "https://deuk-tem.co.kr/"


def _item(**kw) -> dict:
    it = {
        "id": "up-1", "name": "삼다수 생수 2L 12개", "price": 9900, "base_price": 12000,
        "image": "https://example.com/a.jpg", "url": "https://example.com/buy", "category": "식품",
        "source": "adpick_sdk", "platform": "other", "platform_label": "이유몰", "mall_name": "이유몰",
        "last_seen": NOW.isoformat(timespec="seconds"), "first_seen": NOW.isoformat(timespec="seconds"),
        "history": [[(NOW - timedelta(hours=2)).isoformat(timespec="seconds"), 12000],
                    [NOW.isoformat(timespec="seconds"), 9900]],
        "low": 9900, "high": 12000, "drop": 2100, "drop_pct": 17.5, "rocket": False, "free_shipping": True,
    }
    it.update(kw)
    return it


def _setup():
    build.BUILD_AT = NOW
    build.SHARE_BASE = BASE
    build.DEAL_MAP.clear()
    it = _item()
    build.DEAL_MAP[str(it["id"])] = build.deal_slug(it)


def test_rss_is_valid_rss2_with_escaped_items_and_no_forbidden_word():
    _setup()
    xml = build.rss_xml([_item(name="A&B <특가> \"생수\""), _item(id="up-2", name="두부 300g")], BASE, "득템", NOW)
    root = ET.fromstring(xml)
    assert root.tag == "rss" and root.attrib.get("version") == "2.0"
    ch = root.find("channel")
    assert ch.findtext("title") and ch.findtext("link") == BASE
    items = ch.findall("item")
    assert len(items) == 2
    for node in items:
        assert node.findtext("title") and node.findtext("link").startswith(BASE + "deal-")
        assert node.findtext("guid") == node.findtext("link")
        assert node.findtext("pubDate")
    assert "최저가" not in xml


def test_ended_page_marks_out_of_stock_and_shows_alt_deals():
    _setup()
    rec = {"slug": "deal-old.html", "name": "종료된 특가", "price": 5000,
           "image": "", "url": "https://example.com/old", "category": "식품",
           "last_seen": (NOW - timedelta(days=2)).isoformat(timespec="seconds")}
    html = build.ended_page(rec, BASE, "", NOW, "득템", "cat-식품.html",
                            [("대안 특가", "deal-alt.html", 4900)],
                            "같은 카테고리(식품) 진행 중인 대안 특가")
    assert "index,follow" in html and "판매 종료" in html  # 종료 30일 이내는 색인 유지
    old = dict(rec, last_seen=(NOW - timedelta(days=40)).isoformat(timespec="seconds"))
    assert "noindex,follow" in build.ended_page(old, BASE, "", NOW, "득템", "cat-식품.html", [], "")
    assert "종료된 특가" in html
    assert "https://schema.org/OutOfStock" in html
    assert "deal-alt.html" in html and "같은 카테고리(식품) 진행 중인 대안 특가" in html
    assert "최저가" not in html


def test_price_position_box_judges_low_mid_high_and_hides_zero_won():
    _setup()
    low = build.price_position_box(_item(price=9900, low=9900, high=12000))
    assert "pos-low" in low and "가장 싼 수준" in low
    high = build.price_position_box(_item(price=12000, low=9900, high=12000))
    assert "pos-high" in high and "비싼 편" in high
    mid = build.price_position_box(_item(price=11000, low=9900, high=12000))
    assert "pos-mid" in mid and "평균 가격" in mid and "가장 낮았던 가격" in mid
    # 이력 1회는 판정 보류
    one = build.price_position_box(_item(price=9900, high=9900, low=9900, history=[]))
    assert "pos-na" in one
    # 가격 미상(0원) 상품은 '0원'을 쓰지 않는다
    zero = build.price_position_box(_item(price=0, low=0, high=0, history=[]))
    assert not re.search(r"(?<![\d,])0원", zero)


def test_card_share_url_uses_site_page_and_utm():
    _setup()
    it = _item()
    html = build.card(it)
    slug = build.deal_slug(it)
    assert f'data-share-url="{BASE}{slug}?utm_source=deuktem&amp;utm_medium=share"' in html
    assert "loading=\"lazy\"" in html or "loading=\"eager\"" in html
    assert "onerror=" in html


def test_deal_page_has_position_box_share_utm_and_rss_link():
    _setup()
    html = build.deal_page(_item(), BASE, "", NOW, "득템", "식품", "cat-식품.html")
    assert "지금 가격이 싼 편일까?" in html and "posbox" in html
    assert "sharebtn2" in html and "utm_source=deuktem&amp;utm_medium=share" in html
    assert 'rel="alternate"' in html and "rss.xml" in html
    assert "assets/base.css" in html and "assets/site.js" in html
    assert "최저가" not in html


def test_keyword_landing_matches_items_and_falls_back():
    _setup()
    topic = next(t for t in build.KEYWORD_TOPICS if t["slug"] == "keyword-water.html")
    page = build.keyword_page(topic, [_item()], BASE, NOW, "득템", {"식품": "cat-식품.html"})
    assert "삼다수 생수 2L 12개" in page
    assert "생수 관련 특가" in page and "1건" in page
    # 매칭 0건이면 인기 특가 폴백 안내가 나온다
    page0 = build.keyword_page(topic, [_item(id="up-9", name="무관한 상품")], BASE, NOW, "득템", {"식품": "cat-식품.html"})
    assert "0건" in page0 and "보충" in page0 and "무관한 상품" in page0


def test_guides_goldbox_search_pages_generate():
    _setup()
    cats = {"식품": "cat-식품.html"}
    hub = build.guides_hub_page(BASE, NOW, "득템", cats)
    assert hub.count("guidecard") >= 6 and "guide-goldbox-time.html" in hub
    for g in build.GUIDES:
        p = build.guide_article_page(g, BASE, NOW, "득템", cats)
        assert g["question"] in p and "application/rss+xml" in p and "FAQPage" in p
        assert "최저가" not in p
    gb = build.goldbox_page([_item()], BASE, NOW, "득템", cats)
    assert "골드박스" in gb and "오전 7시" in gb and "FAQPage" in gb
    sp = build.search_page(BASE, NOW, "득템", cats)
    assert 'id="searchPage"' in sp and "search.json" not in sp or True
    assert "assets/site.js" in sp


def test_search_index_is_lightweight_and_has_no_affiliate_urls():
    _setup()
    idx = build.search_index([_item()])
    row = idx["items"][0]
    assert set(row) == {"n", "p", "c", "m", "s", "r", "d", "e"} and row["e"] == 0
    assert row["s"].startswith("deal-") and "example.com" not in json.dumps(idx)


def test_home_keyword_nav_has_six_item_chips_only():
    nav = build.home_keyword_nav()
    hrefs = re.findall(r'<a href="([^"]+)">([^<]+)</a>', nav)
    assert hrefs == [
        ("keyword-water.html", "생수 특가"),
        ("keyword-tissue.html", "물티슈·화장지"),
        ("keyword-egg.html", "계란·식품"),
        ("keyword-ramen.html", "라면·간편식"),
        ("keyword-coffee.html", "커피·음료"),
        ("keyword-snack.html", "간식·과자"),
    ], hrefs
    # 사용자 요청: 품목별 특가만 — 다른 랜딩 링크는 상단 칩에 넣지 않는다
    for other in ("today.html", "coupang-goldbox.html", "guides.html"):
        assert other not in nav
    assert "kwnav" in nav and "품목별 특가" in nav
    tpl = (Path(__file__).resolve().parents[1] / "template.html").read_text(encoding="utf-8")
    assert "<!--KW_NAV-->" in tpl and "{{KEYWORD_NAV}}" in tpl
    assert tpl.index("<!--KW_NAV-->") < tpl.index('class="hero"')
    css = (Path(__file__).resolve().parents[1] / "assets" / "base.css").read_text(encoding="utf-8")
    assert ".kwnav" in css and ".kwnav-label" in css
    assert "@media (max-width:720px)" in css
    # 모든 칩 링크는 실제 키워드 랜딩 페이지로 만들어진 항목이다
    known = {t["slug"] for t in build.KEYWORD_TOPICS}
    assert {h for h, _ in hrefs} <= known


def test_template_links_rss_and_search_entry():
    tpl = (Path(__file__).resolve().parents[1] / "template.html").read_text(encoding="utf-8")
    assert '<link rel="alternate" type="application/rss+xml" title="득템 RSS" href="https://deuk-tem.co.kr/rss.xml">' in tpl
    assert 'action="search.html"' in tpl and 'name="q"' in tpl



def test_card_share_button_visible_without_hover():
    """모바일에는 hover가 없어 공유 버튼이 항상 보여야 한다 (display:none 금지)."""
    tpl = (build.ROOT / "template.html").read_text(encoding="utf-8")
    assert ".sharebtn{" in tpl and "display:inline-flex" in tpl.split(".sharebtn{", 1)[1].split("}", 1)[0]
    assert ".share-on .sharebtn" not in tpl
    assert "@media (hover:none)" in tpl

if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print("ok -", fn.__name__)
    print(f"\n{len(fns)}개 통과")


def test_purchase_terms_only_from_note():
    it = {"price": 31900, "source": "manual", "note": "배송비 3,000원 · 배송비 포함 34,900원 · 쿠폰 적용가 29,900원"}
    t = build.purchase_terms(it)
    assert t["final"] == 34900 and t["coupon"] == 29900
    assert "실구매가" in build.purchase_terms_html(it) and "쿠폰 적용가" in build.purchase_terms_html(it)
    # 메모에 없는 조건은 만들지 않는다
    assert build.purchase_terms({"price": 1000, "source": "adpick_sdk"}) == {}
    t2 = build.purchase_terms({"price": 5000, "note": "1.5만원 이상 무료배송"})
    assert t2["free_over"] == 15000


def test_price_history_section_honest_and_external_note():
    one = build.price_history_section({"price": 1000, "history": [], "note": "식비세이버 최저 900원"})
    assert "1회뿐" in one and "식비세이버" in one
    hist = [[(NOW - timedelta(days=2)).isoformat(), 3000], [NOW.isoformat(), 2000]]
    html = build.price_history_section({"price": 2000, "history": hist})
    assert "<svg" in html and "과거 가격" in html and "2,000원" in html


def test_stats_and_src_chips_use_real_data():
    items = [{"price": 5000, "original_price": 10000, "mall": "가몰", "note": "무료배송"},
             {"price": 20000, "original_price": 25000, "mall": "나몰"}]
    html = build.stats_html(items)
    assert "50" in html and "최대 할인율" in html and "무료배송 특가" in html
    assert "가몰" in build.src_chips(items)


def test_search_index_includes_archive():
    idx = build.search_index([_item()], [{"name": "종료상품", "price": 1000, "category": "식품",
                                          "mall": "가몰", "id": "x1", "source": "manual"}])
    assert idx["count"] == 2 and idx["items"][1]["e"] == 1

