"""빌드 결과물 규칙 테스트 — 네트워크·실데이터 없이 동작.

    python tests/test_build_pages.py

2026-12 감사(review.md)에서 나온 버그가 다시 생기지 않게 고정하는 테스트.
"""
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import build  # noqa: E402
import categories  # noqa: E402

KST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 14, 13, 27, tzinfo=KST)

MERCHANTS = [
    {"id": "soomgo", "name": "숨고", "cat": "생활/인테리어", "link": "https://linkmoa.kr/click.php?m=soomgo&a=A100711437&l=0000", "comm": "44.1% 커미션"},
    {"id": "pulmuone", "name": "#풀무원", "cat": "식품", "link": "https://linkmoa.kr/click.php?m=pulmuone&a=A100711437&l=0000", "comm": ""},
    {"id": "cjbrand", "name": "CJ더마켓", "cat": "식품", "link": "https://linkmoa.kr/click.php?m=cjbrand&a=A100711437&l=0000", "comm": "0원 커미션"},
    {"id": "wingeat", "name": "윙잇", "cat": "식품", "link": "https://linkmoa.kr/click.php?m=wingeat&a=A100711437&l=0000", "comm": "28% 커미션"},
    {"id": "dswellife", "name": "대상웰라이프", "cat": "식품", "link": "https://linkmoa.kr/click.php?m=dswellife&a=A100711437&l=0000", "comm": "18% 커미션"},
    {"id": "surfshark", "name": "Surfshark", "cat": "가전/디지털/IT", "link": "https://linkmoa.kr/click.php?m=surfshark&a=A100711437&l=0000", "comm": ""},
    {"id": "woot", "name": "우트", "cat": "종합쇼핑몰", "link": "https://linkmoa.kr/click.php?m=woot&a=A100711437&l=0000", "comm": ""},
]


def _fruit() -> dict:
    return {
        "id": "sdk-fruit", "name": "제주효돈 타이백 감귤 10kg", "price": 10300, "base_price": 10300,
        "image": "https://example.com/a.jpg", "url": "https://adpick.co.kr/x", "category": "식품",
        "source": "adpick_sdk", "platform": "other", "platform_label": "이유몰", "mall_name": "이유몰",
        "last_seen": NOW.isoformat(timespec="seconds"), "first_seen": NOW.isoformat(timespec="seconds"),
        "history": [[(NOW - timedelta(hours=1)).isoformat(timespec="seconds"), 10300]],
        "low": 10300, "high": 10300, "drop": 0, "drop_pct": 0, "rocket": False, "free_shipping": False,
    }


def _setup():
    build.BUILD_AT = NOW
    build._LP_CACHE = MERCHANTS
    build.DEAL_MAP.clear()
    for it in (_fruit(),):
        build.DEAL_MAP[str(it["id"])] = build.deal_slug(it)


def test_compare_chips_are_distinct_and_link_their_own_merchant():
    """판매처 칩 6개가 모두 같은 링크로 가던 버그 (m= 값 하나로 통일)."""
    _setup()
    html = build.compare_section(_fruit())
    hrefs = re.findall(r'class="lpchip" href="([^"]+)"', html)
    assert hrefs, "칩이 하나도 없음"
    assert len(hrefs) == len(set(hrefs)), f"칩 링크가 중복됨: {hrefs}"
    for m in MERCHANTS:
        if f"m={m['id']}" in html:
            assert m["link"].replace("&", "&amp;") in hrefs, f"{m['name']} 링크 불일치"


def test_compare_has_no_commission_text():
    """'44.1% 커미션' 같은 운영자 수익률이 방문자 화면에 나가지 않아야 한다."""
    _setup()
    html = build.compare_section(_fruit())
    assert "커미션" not in html and "% 커미션" not in html


def test_compare_only_category_related_merchants():
    """감귤 페이지에 VPN·숨고가 섞이던 문제 — 같은 카테고리(식품)+종합쇼핑몰만."""
    _setup()
    html = build.compare_section(_fruit())
    assert "m=surfshark" not in html and "m=soomgo" not in html
    assert "m=pulmuone" in html


def test_partners_section_hides_commission():
    _setup()
    html = build.partners_section()
    assert "커미션" not in html


def test_price_unknown_card_marked_zero():
    """가격 미상 상품은 data-price=0 → '1만원 이하' 필터에서 빠져야 한다."""
    _setup()
    it = dict(_fruit(), price=0, low=0, high=0)
    html = build.card(it)
    assert 'data-price="0"' in html


def test_card_without_image_uses_fallback_not_empty_img():
    _setup()
    it = dict(_fruit(), image="")
    html = build.card(it)
    assert "<img" not in html, "이미지 주소가 없는데 빈 <img> 를 만듦"
    assert "img-broken" in html and "thumb-fallback" in html


def test_internal_memo_not_rendered():
    """'쇼츠 유입용 특가 호텔' 같은 운영 메모는 화면에 나가지 않는다."""
    _setup()
    memo = "루프탑 인피니티 풀 · 쇼츠 유입용 특가 호텔"
    it = dict(_fruit(), source="manual", manual=True, memo=memo, price=0)
    html = build.card(it)
    # 카드는 할인된 가격까지만 — 메모(공개 부분 포함)도 카드에 나가지 않는다
    assert "쇼츠" not in html and "유입용" not in html
    assert "루프탑 인피니티 풀" not in html


def test_public_memo_keeps_public_part():
    assert build.public_memo("저자극 물티슈 · 내부 확인용") == "저자극 물티슈"
    assert build.public_memo("쇼츠 유입용") == ""


def test_rocket_badge_follows_item_flag():
    # 카드는 할인된 가격까지만 — 배송 관련 배지는 카드에 나오지 않는다
    _setup()
    html = build.card(dict(_fruit(), rocket=True, free_shipping=True))
    assert "로켓배송" not in html and "무료배송" not in html


def test_rel_time_labels():
    assert build.rel_time((NOW - timedelta(minutes=12)).isoformat(), NOW) == "12분 전"
    assert build.rel_time((NOW - timedelta(hours=3)).isoformat(), NOW) == "3시간 전"
    assert build.rel_time((NOW - timedelta(days=2)).isoformat(), NOW) == "2일 전"


def test_jsonld_deal_urls_are_absolute_and_not_broken():
    """카테고리 페이지 ItemList URL 이 'cat-식품.htmldeal-…' 로 깨지던 버그."""
    _setup()
    base = "https://deuk-tem.co.kr/"
    cat_base = base + "cat-식품.html"
    ld = build.jsonld([_fruit()], cat_base, "식품 핫딜", faq=[("q", "a")],
                      breadcrumbs=[("득템 홈", base), ("식품 핫딜", cat_base)])
    assert "htmldeal-" not in ld
    assert "cat-식품.htmlde" not in ld
    assert f'"{base}{build.deal_slug(_fruit())}"' in ld
    assert '"BreadcrumbList"' in ld and '"FAQPage"' in ld


def test_category_pages_have_unique_h1_and_faq():
    leads = {c: build.cat_seo(c)["lead"] for c in categories.CANON}
    assert len(set(leads.values())) == len(leads), "카테고리 소개 문구가 중복됨"
    faqs = {c: tuple(build.cat_seo(c)["faq"]) for c in categories.CANON}
    assert len(set(faqs.values())) == len(faqs), "카테고리 FAQ 가 중복됨"


def _zero() -> dict:
    """수집 시점에 판매처 가격이 확인되지 않은(0원) 상품."""
    it = _fruit()
    it.update({"id": "sdk-zero", "name": "블루나 본 퓨어 저자극 물티슈 캡형",
               "price": 0, "base_price": 0, "low": 0, "high": 0, "history": [],
               "url": "https://link.coupang.com/a/zero"})
    return it


def _ld_nodes(text: str) -> list[dict]:
    """HTML 또는 JSON-LD 문자열 안의 모든 객체 노드를 평탄하게 모은다."""
    blocks = re.findall(r'<script type="application/ld\+json">(.*?)</script>', text, re.S)
    if not blocks and text.lstrip().startswith("{"):
        blocks = [text]      # JSON-LD 문자열을 그대로 넘긴 경우
    out: list[dict] = []

    def walk(n):
        if isinstance(n, dict):
            out.append(n)
            for v in n.values():
                walk(v)
        elif isinstance(n, list):
            for v in n:
                walk(v)

    for b in blocks:
        walk(json.loads(b))
    return out


def _product_nodes(text: str) -> list[dict]:
    return [n for n in _ld_nodes(text) if n.get("@type") == "Product"]


def test_jsonld_list_skips_price_unknown_items_and_positions_stay_continuous():
    """Search Console: offers·review·aggregateRating 이 없는 Product 는 오류.

    0원 상품이 ItemList 에 offers 없이 들어가 오류가 나던 문제를 고정한다.
    """
    _setup()
    build.DEAL_MAP[str(_zero()["id"])] = build.deal_slug(_zero())
    base = "https://deuk-tem.co.kr/"
    for items in ([_zero()], [_fruit(), _zero()], [_zero(), _fruit()]):
        ld = build.jsonld(items, base + "cat-식품.html", "식품 핫딜", faq=[("q", "a")],
                          breadcrumbs=[("득템 홈", base), ("식품 핫딜", base + "cat-식품.html")])
        for node in _product_nodes(ld):
            assert "offers" in node or "review" in node or "aggregateRating" in node, node
            assert str(node.get("name")) != _zero()["name"], "0원 상품이 Product 로 남음"
        lists = [n for n in _ld_nodes(ld) if n.get("@type") == "ItemList"]
        # 0원뿐인 목록은 빈 ItemList 를 만들지 않는다
        if all(build.to_int(i.get("price")) <= 0 for i in items):
            assert not lists, lists
            continue
        assert lists, "가격이 있는 상품이 있는데 ItemList 가 없음"
        rows = lists[0]["itemListElement"]
        assert [r["position"] for r in rows] == list(range(1, len(rows) + 1)), rows
        assert lists[0]["numberOfItems"] == len(rows)
        for r in rows:
            assert "offers" in r["item"], r
            assert str(r["item"].get("url") or "").startswith(("http://", "https://"))


def test_deal_page_price_unknown_has_no_product_schema():
    """0원 상세 페이지에는 Product 를 빼고 BreadcrumbList 만 남긴다."""
    _setup()
    build.DEAL_MAP[str(_zero()["id"])] = build.deal_slug(_zero())
    base = "https://deuk-tem.co.kr/"
    html = build.deal_page(_zero(), base, "", NOW, "득템", "식품", "cat-식품.html")
    assert not _product_nodes(html), "0원 상세 페이지에 Product 스키마가 남음"
    assert any(n.get("@type") == "BreadcrumbList" for n in _ld_nodes(html))
    # 가격이 있는 상품은 그대로 Product + offers
    priced = build.deal_page(_fruit(), base, "", NOW, "득템", "식품", "cat-식품.html")
    nodes = _product_nodes(priced)
    assert len(nodes) == 1 and "offers" in nodes[0]


def test_built_pages_have_no_product_without_offers():
    """빌드된 docs/*.html 전체에서 offers 없는 Product 가 0건인지 확인."""
    docs = Path(__file__).resolve().parents[1] / "docs"
    bad = []
    for p in sorted(docs.glob("*.html")):
        for node in _product_nodes(p.read_text(encoding="utf-8")):
            if not ({"offers", "review", "aggregateRating"} & set(node)):
                bad.append((p.name, str(node.get("name"))[:40]))
    assert not bad, bad[:10]


def test_deal_page_has_breadcrumb_and_no_commission():
    _setup()
    html = build.deal_page(_fruit(), "https://deuk-tem.co.kr/", "", NOW, "득템", "식품", "cat-식품.html")
    assert '"BreadcrumbList"' in html and '"@type": "Product"' in html
    assert "커미션" not in html
    assert "lpchip" in html and ".lpchip{" in html, "딜 페이지에 칩 스타일이 없음"


def test_ended_page_is_archived_not_404():
    _setup()
    rec = {"slug": build.deal_slug(_fruit()), "name": _fruit()["name"], "price": 10300,
           "image": "", "url": "https://adpick.co.kr/x", "category": "식품",
           "last_seen": NOW.isoformat(timespec="seconds")}
    html = build.ended_page(rec, "https://deuk-tem.co.kr/", "", NOW, "득템", "cat-식품.html")
    assert "index,follow" in html and "판매 종료" in html  # 종료 30일 이내 색인 유지
    assert "BreadcrumbList" in html


def test_template_price_filter_excludes_unknown_price():
    tpl = (Path(__file__).resolve().parents[1] / "template.html").read_text(encoding="utf-8")
    assert "if (!(v > 0)) return false;" in tpl
    assert "v >= mn && (mx === 0 || v < mx)" in tpl
    assert "v >= 0 &&" not in tpl


def test_template_has_no_fake_clock_and_links_categories():
    tpl = (Path(__file__).resolve().parents[1] / "template.html").read_text(encoding="utf-8")
    assert "liveClock" not in tpl, "가짜 실시간 시계가 남아 있음"
    assert "setInterval(tick" not in tpl
    assert "{{CAT_LINKS}}" in tpl, "상단 카테고리 링크가 서버 렌더링이 아님"
    assert "navCats" not in tpl


def test_template_has_visitor_section_markers():
    tpl = (Path(__file__).resolve().parents[1] / "template.html").read_text(encoding="utf-8")
    assert "<!--VISITOR_SECTION-->" in tpl and "<!--/VISITOR_SECTION-->" in tpl


def test_legal_pages_have_business_info():
    _setup()
    base = "https://deuk-tem.co.kr/"
    cat = {"식품": "cat-식품.html"}
    for fn, must in ((build.privacy_page, "개인정보처리방침"), (build.terms_page, "이용약관")):
        html = fn(base, "", NOW, "득템", cat)
        assert must in html
        assert "441-06-03229" in html and "제2026-경기시흥-2097호" in html
        assert "k.doowon@gmail.com" in html
    assert "Google Analytics" in build.privacy_page(base, "", NOW, "득템", cat)


def test_categories_unify_jeongal_to_digital():
    """'가전'과 '디지털'이 두 이름으로 갈리던 문제."""
    assert categories.canonical("가전", "무선 가습기") == "디지털"
    assert categories.canonical("디지털", "기계식 키보드") == "디지털"
    assert categories.canonical("기타", "행복한콩 부드러운 찌개용 두부 300g") == "식품"
    assert categories.canonical("기타", "전기종 갤럭시 아이폰 케이스") == "디지털"


def test_search_suggestions_render_for_empty_result():
    _setup()
    # 빈 결과 안내 문구·추천 키워드 버튼은 템플릿 토큰으로 들어간다
    tpl = (Path(__file__).resolve().parents[1] / "template.html").read_text(encoding="utf-8")
    assert "{{SEARCH_SUGGEST}}" in tpl and "data-suggest" in tpl
    assert "{{SEARCH_PLACEHOLDER}}" in tpl


def test_card_low_label_names_its_basis():
    """카드는 할인된 가격까지만 — 최저·가격 흐름 표기는 상세페이지에만 남긴다."""
    _setup()
    html = build.card(_fruit())
    assert "가장 낮았던 가격" not in html and "sparkrow" not in html
    assert "배송비 포함" not in html and "실구매가" not in html
    assert "상세·가격 흐름" not in html and "deallink" not in html
    assert "최저가" not in html and "48시간 최저" not in html
    assert "favbtn" in html and "♡ 찜" in html, "찜 버튼이 사라짐"


def test_risen_price_card_shows_observed_low_not_current_price():
    """4,999원 → 7,999원으로 오른 상품에 '7,999원 최저'가 뜨던 문제 (비타민D 구미 사례)."""
    _setup()
    it = dict(
        _fruit(), price=7999, low=4999, high=7999,
        history=[
            [(NOW - timedelta(days=3)).isoformat(timespec="seconds"), 7999],
            [(NOW - timedelta(days=2)).isoformat(timespec="seconds"), 4999],
            [(NOW - timedelta(hours=5)).isoformat(timespec="seconds"), 7999],
        ],
    )
    html = build.card(it)
    # 카드는 할인된 가격까지만 — 관측 최저·변동 표기는 상세페이지에만
    assert "7,999원" in html
    assert "가장 낮았던 가격" not in html and "우리가 본 가장 낮은 가격" not in html
    assert "48시간 최저" not in html and "lowlab" not in html and "▲" not in html


def test_card_low_is_highlighted_only_when_current_is_lowest():
    _setup()
    it = dict(
        _fruit(), price=1999, low=1999, high=2999,
        history=[
            [(NOW - timedelta(hours=6)).isoformat(timespec="seconds"), 2999],
            [NOW.isoformat(timespec="seconds"), 1999],
        ],
    )
    html = build.card(it)
    assert "1,999원" in html
    assert "우리가 본 가장 낮은 가격" not in html and "lowlab" not in html


def test_observed_drop_ignores_sale_rate_and_risen_price():
    """'가격 하락순'은 정가 대비 할인율이 아니라 관측 가격이 실제로 내려간 폭이다."""
    _setup()
    risen = dict(_fruit(), price=7999, original_price=56000, base_price=56000, high=7999, low=4999,
                 history=[[(NOW - timedelta(days=2)).isoformat(timespec="seconds"), 4999],
                          [(NOW - timedelta(hours=5)).isoformat(timespec="seconds"), 7999]])
    dropped = dict(_fruit(), price=5999, high=7999, low=5999,
                   history=[[(NOW - timedelta(hours=8)).isoformat(timespec="seconds"), 7999],
                            [(NOW - timedelta(hours=4)).isoformat(timespec="seconds"), 6999],
                            [NOW.isoformat(timespec="seconds"), 5999]])
    assert build.observed_drop(risen) == (0, 0.0), "가격이 오른 상품에 하락 폭이 잡힘"
    assert build.observed_drop(dropped)[0] == 2000
    # 카드의 정렬 키(data-drop)는 관측 하락률, 정가 대비 할인율은 data-sale 로 따로 나간다
    risen_html, dropped_html = build.card(risen), build.card(dropped)
    assert 'data-drop="0"' in risen_html and 'data-sale="85.7"' in risen_html, risen_html[:400]
    drop_risen = float(re.search(r'data-drop="([0-9.]+)"', risen_html).group(1))
    drop_dropped = float(re.search(r'data-drop="([0-9.]+)"', dropped_html).group(1))
    assert drop_risen < drop_dropped, "가격이 오른 상품이 가격 하락순에서 위로 올라감"


def test_price_panel_arrow_basis_and_no_fake_discount():
    """캡처형 가격: 화살표 할인율 + 회색 취소선(위) + 빨간 현재가(아래).

    정가와 관측 최고가는 라벨로 구분하고, 근거가 없으면 할인율을 만들지 않는다.
    """
    html, rate = build.price_panel({"price": 31900, "original_price": 59000, "source": "adpick_sdk"})
    assert rate == 45.9 and 'class="discount-arrow num"' in html and "45.9%" in html
    assert "<del" in html and "59,000원" in html and "판매처 정가" in html
    assert html.index("discount-arrow") < html.index("31,900원"), "현재가가 취소선보다 위에 있음"

    html, rate = build.price_panel({"price": 8000, "high": 10000, "source": "coupang"})
    assert rate == 0, "관측 하락률이 정가 대비 할인율로 새어 나감"
    assert "20%" in html and "우리가 본 최고가" in html and "2,000원 할인" in html and "원 하락" not in html

    html, rate = build.price_panel({"price": 5000, "source": "coupang"})
    assert rate == 0 and "discount-arrow" not in html and "<del" not in html
    assert "5,000원" in html and "정가 정보 미제공" in html


def test_manual_price_panel_uses_plain_price_label():
    """수동 등록 상품의 정가 라벨은 '정가' — '입력 정가'라는 표현은 쓰지 않는다."""
    html, rate = build.price_panel({"price": 3860, "original_price": 6500, "manual": True, "source": "manual"})
    assert rate == 40.6 and "40.6%" in html
    assert '>정가</span>' in html and 'title="정가 대비 할인율"' in html and 'title="정가"' in html
    assert "입력 정가" not in html
    # 자동 수집 상품의 '판매처 정가' 라벨은 그대로 둔다
    html2, _ = build.price_panel({"price": 5999, "original_price": 12000, "source": "adpick_sdk"})
    assert "판매처 정가" in html2 and "판매처 제공 정가 대비 할인율" in html2


def test_top3_rank_lists_only_real_price_drops():
    """'많이 내려간' 섹션에 안 내려간 상품(정가 할인만 큰 상품)을 올리지 않는다."""
    _setup()
    risen = dict(_fruit(), id="risen", name="오른 상품", category="식품", price=7999,
                 original_price=56000, base_price=56000, drop_pct=90,
                 history=[[(NOW - timedelta(days=2)).isoformat(timespec="seconds"), 4999],
                          [NOW.isoformat(timespec="seconds"), 7999]])
    flat = dict(_fruit(), id="flat", name="그대로 상품", category="식품", drop_pct=80)
    dropped = dict(_fruit(), id="dropped", name="내린 상품", category="식품", price=5999, high=7999,
                   history=[[(NOW - timedelta(hours=3)).isoformat(timespec="seconds"), 7999],
                            [NOW.isoformat(timespec="seconds"), 5999]])
    groups = build.rank_groups([risen, flat, dropped])
    names = [r["name"] for _c, rows in groups for r in rows]
    assert names == ["내린 상품"], names
    assert build.top_rank_ids([risen, flat]) == set(), "안 내려간 상품이 TOP 3 에 올라감"


def test_list_count_matches_cards_shown_after_top3_removal():
    """섹션 제목 '실시간 특가 67건'과 본 목록 카드 58장이 어긋나던 문제."""
    _setup()
    items = []
    for n in range(6):
        plant = n < 4  # 식품 4건은 실제로 내린 가격, 생활 2건은 그대로
        items.append(dict(_fruit(), id=f"id{n}", name=f"상품{n}", category="식품" if plant else "생활",
                          price=5999 if plant else 10000, high=7999 if plant else 10000,
                          history=[[(NOW - timedelta(hours=3)).isoformat(timespec="seconds"), 7999 if plant else 10000],
                                   [NOW.isoformat(timespec="seconds"), 5999 if plant else 10000]]))
    ids = build.top_rank_ids(items)
    assert len(ids) == 3, ids
    assert build.list_card_count(items, ids) == len(items) - len(ids) == 3
    # TOP 3 가 비어 있으면(내려간 상품 없음) 목록 전체가 그대로 보인다
    assert build.list_card_count(items, set()) == len(items)
    # 템플릿 JS 도 같은 규칙으로 센다: 전체 합계를 목록 건수 자리에 넣지 않는다
    tpl = (Path(__file__).resolve().parents[1] / "template.html").read_text(encoding="utf-8")
    assert 'id="dealTotal"' in tpl and "{{CARD_TOTAL}}" in tpl, "전체 건수 표기가 따로 없음"
    assert 'countEl.textContent = shown + "건"' in tpl
    assert "plain ? top3Cards.length : 0" not in tpl, "목록 건수에 TOP 3 건수를 더하고 있음"


def test_pages_do_not_claim_cross_seller_lowest_price():
    """다른 판매처와 비교하지 않으면서 '최저가'를 쓰지 않는다 — '특가' 중심 표기."""
    _setup()
    base = "https://deuk-tem.co.kr/"
    cats = {"식품": "cat-식품.html"}
    pages = {
        "상세": build.deal_page(_fruit(), base, "", NOW, "득템", "식품", "cat-식품.html"),
        "가이드": build.guide_page(base, "", NOW, "득템", cats),
        "개인정보": build.privacy_page(base, "", NOW, "득템", cats),
        "이용약관": build.terms_page(base, "", NOW, "득템", cats),
        "카드": build.card(_fruit()),
    }
    for name, html in pages.items():
        assert "최저가" not in html, f"{name}에 '최저가' 표기가 남음"
    tpl = (Path(__file__).resolve().parents[1] / "template.html").read_text(encoding="utf-8")
    assert "최저가" not in tpl, "템플릿에 '최저가' 표기가 남음"
    # 정가 대비 할인율 화살표는 근거를 라벨·title 로 밝힌다
    priced = build.card(dict(_fruit(), price=5999, original_price=12000))
    assert "discount-arrow" in priced and "판매처 정가" in priced and "판매처 제공 정가 대비" in priced


def test_top3_items_are_the_ones_ranked_and_marked():
    """TOP 3 섹션에 오른 상품은 카드에 data-top3 로 표시되어 기본 목록에서 빠진다."""
    items = []
    for n, (cat, high, price) in enumerate([("식품", 10000, 1000), ("식품", 10000, 8000),
                                            ("식품", 10000, 9000), ("생활", 10000, 2000),
                                            ("생활", 10000, 3000), ("뷰티", 10000, 4000)]):
        items.append(dict(_fruit(), id=f"id{n}", name=f"상품{n}", category=cat, price=price, high=high,
                          history=[[(NOW - timedelta(hours=2)).isoformat(timespec="seconds"), high],
                                   [NOW.isoformat(timespec="seconds"), price]]))
    ids = build.top_rank_ids(items)
    assert ids == {"id0", "id1", "id2", "id3", "id4", "id5"}
    html = build.ranks(items)
    for n in range(6):
        assert f"상품{n}" in html
    assert 'data-top3="1"' in build.card(items[0], top3=True)
    assert "data-top3" not in build.card(items[0])


def test_template_restores_url_state_before_first_apply():
    """?q=·?price= 로 들어오면 첫 apply()의 syncUrl()이 주소를 지우던 버그."""
    tpl = (Path(__file__).resolve().parents[1] / "template.html").read_text(encoding="utf-8")
    assert "readUrl();\n  apply();" in tpl, "주소를 읽기 전에 apply()가 도는 초기화 순서"
    assert "apply();\n  readUrl()" not in tpl
    # readUrl 은 버튼 click() 대신 상태를 직접 채운다(클릭->apply->syncUrl 이 주소를 지움)
    readurl = tpl.split("function readUrl(){", 1)[1].split("document.addEventListener(\"click\"", 1)[0]
    assert ".click()" not in readurl
    # 우리가 다루지 않는 파라미터(utm_* 등)는 남긴다
    assert "URL_KEYS.forEach" in tpl and 'p.delete(k)' in tpl


def test_template_hides_top3_only_in_default_view():
    """기본 화면에서 TOP 3 중복을 빼고, 검색·필터·'가격 하락순' 정렬에서는 다시 보여준다."""
    tpl = (Path(__file__).resolve().parents[1] / "template.html").read_text(encoding="utf-8")
    assert 'id="ranks"' in tpl
    assert 'c.dataset.top3 === "1"' in tpl
    assert "plain && c.dataset.top3" in tpl, "검색·필터 시 TOP 3 상품이 목록에서 계속 빠짐"
    assert "isDefaultView()" in tpl
    assert "ranksSec.style.display" in tpl
    # '가격 하락순' 정렬에서는 내려간 상품을 보여줘야 한다(전부 TOP 3 에 가리면 목록이 0건 하락만 남음)
    default = tpl.split("function isDefaultView(){", 1)[1].split("}", 1)[0]
    assert 'state.sort !== "drop"' in default, "가격 하락순 정렬에서도 TOP 3 상품이 빠짐"


def test_default_sort_is_recommendation():
    """기본 정렬은 '추천순' — 버튼 4개·순서·기본 활성, JS·주소 동기화 기본값도 rec."""
    tpl = (Path(__file__).resolve().parents[1] / "template.html").read_text(encoding="utf-8")
    box = tpl.split('class="sortbox"', 1)[1].split("</div>", 1)[0]
    assert re.findall(r'data-sort="([a-z]+)"', box) == ["rec", "ts", "price", "drop"], "정렬 버튼 순서"
    labels = [re.sub(r"<[^>]+>", "", b).strip()
              for b in re.findall(r'data-sort="[a-z]+"[^>]*>(.*?)</button>', box)]
    assert labels == ["추천순", "최근 수집순", "낮은 가격순", "가격 하락순"], labels
    assert "하락 폭" not in box, "'가격 하락순'으로 이름을 바꿔야 함"
    assert 'data-sort="rec" aria-pressed="true"' in box, "기본 버튼이 추천순이 아님"
    assert box.count('aria-pressed="true"') == 1, "눌린 버튼이 둘 이상"
    for other in ("ts", "price", "drop"):
        assert f'data-sort="{other}" aria-pressed="false"' in box, f"{other} 버튼이 눌린 채로 나감"
    assert 'sort:"rec"' in tpl, "JS 기본 정렬이 추천순이 아님"
    assert 'state.sort !== "rec"' in tpl, "주소 기본값이 추천순이 아님(?sort=rec 가 붙거나 빠짐)"
    sync = tpl.split("function syncUrl(){", 1)[1].split("function readUrl", 1)[0]
    # ?sort=ts / ?sort=price / ?sort=drop 딥링크는 기본값이 아니므로 주소에 남는다
    assert 'p.set("sort", state.sort)' in sync
    assert 'state.sort !== "drop"' not in sync, "주소에 ?sort=drop 이 빠짐"
    assert 'pick(".sortbox button", "data-sort", "sort")' in tpl, "딥링크 ?sort= 복원이 없음"


def test_recommendation_score_combines_three_signals():
    """추천 점수 = 최근 48시간 실제 하락 + 수집 신선도 + (0 < price <= 1만) 가점."""
    _setup()

    def item(iid, price, seen_h=0, hist=None, high=None):
        it = dict(_fruit(), id=iid, name=iid, price=price)
        it["last_seen"] = (NOW - timedelta(hours=seen_h)).isoformat(timespec="seconds")
        it["high"] = price if high is None else high
        if hist is not None:
            it["history"] = [[(NOW - timedelta(hours=h)).isoformat(timespec="seconds"), p] for h, p in hist]
        return it

    # 1) 최근 48시간 안에 관측 최고가 대비 내려간 상품이 위로
    dropped = item("dropped", 5000, hist=[(6, 10000)], high=10000)
    flat = item("flat", 5000, hist=[(6, 5000)], high=5000)
    assert build.recent_drop(dropped)[1] == 50
    assert build.rec_score(dropped) - build.rec_score(flat) >= 90, "48시간 하락이 점수에 반영되지 않음"
    # 가격이 최근에 올랐으면 하락 0점 (정가 할인율이 커도 소용없다)
    risen = item("risen", 7999, hist=[(2, 4999), (1, 7999)])
    assert build.recent_drop(risen) == (0, 0.0)
    assert build.observed_drop(risen) == (0, 0.0)
    # 내려간 지 48시간이 지난 상품은 '최근 하락'이 아니다
    old = item("old", 5000, seen_h=50, hist=[(72, 10000)], high=10000)
    assert build.recent_drop(old) == (0, 0.0), "48시간보다 오래전에 내린 가격을 최근 하락으로 셈"
    assert build.observed_drop(old)[0] == 5000, "가격 하락순(전체 이력)까지 바뀌면 안 됨"
    # 내린 지 얼마 안 됐으면 그 전 고가(창 밖)를 기준으로 본다 — 오늘 내린 25%는 최근 하락이다
    fell_early = item("fell_early", 6000, hist=[(72, 8000), (12, 6000)], high=8000)
    assert build.recent_drop(fell_early)[1] == 25.0, build.recent_drop(fell_early)


    # 2) 수집 신선도 — 방금 확인한 상품이 47시간 전 상품보다 높다
    fresh = item("fresh", 20000, seen_h=0)
    stale = item("stale", 20000, seen_h=47)
    assert build.rec_score(fresh) - build.rec_score(stale) >= 25, "신선도가 점수에 반영되지 않음"

    # 3) 가격대 가점 — 1만원 이하만(0원은 가점 대상이 아니다)
    assert build.rec_score(item("tenk", 10000)) - build.rec_score(item("over", 10001)) == 10
    zero = dict(_fruit(), id="zero", name="가격 미상", price=0, low=0, high=0, base_price=0)
    assert build.rec_score(zero) < 0 <= build.rec_score(item("tenk", 10000))
    assert build.REC_CHEAP_MAX == 10000, "가점 기준이 1만원이 아님"


def test_recommendation_puts_price_unknown_last():
    """price <= 0 상품은 어떤 추천 점수보다 낮아 항상 맨 뒤 — 1만원 이하 가점에 걸리지 않는다."""
    _setup()
    zero = dict(_fruit(), id="zero", name="가격 미상 호텔", price=0, low=0, high=0, base_price=0)
    pricey = dict(_fruit(), id="pricey", name="비싼 상품", price=50000, high=50000, low=50000,
                  history=[[(NOW - timedelta(hours=1)).isoformat(timespec="seconds"), 50000]])
    cheap = dict(_fruit(), id="cheap", name="만원 이하 특가", price=9900, high=9900, low=9900,
                 history=[[(NOW - timedelta(hours=1)).isoformat(timespec="seconds"), 9900]])
    ordered = build.rec_first([zero, pricey, cheap])
    assert ordered[-1] is zero, "가격 미상 상품이 맨 뒤가 아님"
    assert ordered[0] is cheap, "1만원 이하 실용 특가가 위로 오지 않음"
    # 카드의 data-rec 로도 같은 값이 나간다 (JS 가 이 값으로 정렬)
    assert 'data-rec="-1"' in build.card(zero), build.card(zero)[:300]
    rec_cheap = float(re.search(r'data-rec="([-0-9.]+)"', build.card(cheap)).group(1))
    assert rec_cheap > 0


def test_server_list_order_is_recommendation_and_matches_js():
    """스크립트 없이도 목록이 추천순 — HTML 카드 순서가 data-rec 내림차순과 같다."""
    _setup()
    zero = dict(_fruit(), id="zero", name="가격 미상", price=0, low=0, high=0, base_price=0)
    dropped = dict(_fruit(), id="dropped", name="내린 상품", price=4000, high=10000, low=4000,
                   history=[[(NOW - timedelta(hours=5)).isoformat(timespec="seconds"), 10000],
                            [NOW.isoformat(timespec="seconds"), 4000]])
    old_cheap = dict(_fruit(), id="old", name="오래된 만원 특가", price=9000, high=9000, low=9000,
                     last_seen=(NOW - timedelta(hours=46)).isoformat(timespec="seconds"),
                     history=[[(NOW - timedelta(hours=46)).isoformat(timespec="seconds"), 9000]])
    ordered = build.rec_first([zero, old_cheap, dropped])
    assert [i["name"] for i in ordered] == ["내린 상품", "오래된 만원 특가", "가격 미상"], ordered
    recs = [float(re.search(r'data-rec="([-0-9.]+)"', build.card(i)).group(1)) for i in ordered]
    assert recs == sorted(recs, reverse=True), "서버 카드 순서가 추천 점수 순이 아님"
    tpl = (Path(__file__).resolve().parents[1] / "template.html").read_text(encoding="utf-8")
    apply_js = tpl.split('var sorted = cards.slice().sort', 1)[1]
    assert 'dataset.rec' in apply_js, "JS 기본 정렬이 data-rec 을 쓰지 않음"
    # 동점 문턱도 서버와 같다: 관측 하락분 → 낮은 가격 → (원래 순서 = 최근 수집)
    rec_js = apply_js.split('key === "drop"', 1)[0]
    assert "dataset.dropamt" in rec_js and "dataset.price" in rec_js


def test_recent_sort_orders_by_collection_time():
    """'최근 수집순' 정렬과 방금 수집 티커는 수집 시각 내림차순 그대로."""
    old = (NOW - timedelta(hours=5)).isoformat(timespec="seconds")
    new = NOW.isoformat(timespec="seconds")
    a = dict(_fruit(), id="old", name="오래된 상품", last_seen=old)
    b = dict(_fruit(), id="new", name="방금 상품", last_seen=new)
    ordered = build.recent_first([a, b])
    assert [i["name"] for i in ordered] == ["방금 상품", "오래된 상품"]
    # 같은 시각이면 원래 순서(고정 수동 항목 우선)를 지킨다
    pinned = dict(_fruit(), id="pin", name="고정 상품", last_seen=new)
    same = build.recent_first([pinned, b])
    assert [i["name"] for i in same] == ["고정 상품", "방금 상품"]
    tpl = (Path(__file__).resolve().parents[1] / "template.html").read_text(encoding="utf-8")
    assert 'if(key === "ts") return (b.dataset.ts||"").localeCompare(a.dataset.ts||"")' in tpl


def test_card_has_no_nested_anchor():
    """카드는 할인된 가격까지만, 하단에는 찜 버튼만 남긴다(상세 링크 없음)."""
    _setup()
    html = build.card(_fruit())
    start = html.index('<a class="card-link"')
    end = html.index("</a>", start)
    assert "deallink" not in html and "상세·가격 흐름" not in html
    assert html.count("<a ") == 1, html.count("<a ")
    assert 'class="cardfoot"' in html and html.index("cardfoot") > end
    assert "favbtn" in html[html.index("cardfoot"):]


def test_price_unknown_card_shows_no_zero_won():
    """가격 미상 상품 카드에 '0원'·'0원 48시간 최저'가 뜨지 않는다."""
    _setup()
    it = dict(_fruit(), price=0, low=0, high=0, base_price=0, source="adpick_sdk", manual=False)
    html = build.card(it)
    assert not re.search(r"(?<![\d,])0원", html), html
    assert "48시간 최저" not in html
    assert "가격은 판매처에서 확인" in html


def test_deal_page_hides_zero_won_everywhere():
    """상세 페이지 본문·가격 패널·메타(OG/트위터)에 '0원'이 남지 않는다."""
    _setup()
    it = dict(_fruit(), price=0, low=0, high=0, base_price=0, name="칸데오 호텔 오사카 더 타워")
    html = build.deal_page(it, "https://deuk-tem.co.kr/", "", NOW, "득템", "여행", "cat-여행.html")
    assert not re.search(r"(?<![\d,])0원", html), re.findall(r".{0,20}(?<![\d,])0원.{0,10}", html)[:3]
    assert "가장 낮았던 가격 0원" not in html
    desc = re.search(r'<meta name="description" content="([^"]*)"', html).group(1)
    assert "판매처에서 가격 확인" in desc
    assert 'name="twitter:description" content="' in html


def test_hero_skips_price_unknown_items():
    """히어로는 0원 상품 대신 가격이 있고 할인 폭이 큰 상품을 고른다."""
    zero = dict(_fruit(), id="zero", name="가격 미상 호텔", price=0, low=0, high=0,
                drop_pct=99, base_price=0)
    cheap = dict(_fruit(), id="cheap", name="할인 상품", price=6999, base_price=60000,
                 original_price=60000, drop_pct=10)
    weak = dict(_fruit(), id="weak", name="작은 할인", price=9500, base_price=10000,
                original_price=10000, drop_pct=5)
    pick = build.hero_pick([zero, weak, cheap])
    assert pick is cheap, pick and pick.get("name")
    # 가격이 하나도 없으면 히어로를 만들지 않는다
    assert build.hero_pick([zero]) is None
    assert build.hero_pick([]) is None
    html = build.hero(cheap)
    assert "가격은 판매처에서 확인" not in html and "6,999원" in html


def test_mobile_category_nav_wraps_instead_of_clipping():
    """384~390px 폰에서 상단 카테고리(디지털·기타)가 화면 밖으로 밀리던 문제.

    좁은 화면에서는 두 줄로 접어 모든 카테고리가 보이게 하고,
    카테고리 알약 높이(30px)와 좌우 여백으로 sticky 헤더가 지나치게 높아지지 않게 한다.
    """
    tpl = (Path(__file__).resolve().parents[1] / "template.html").read_text(encoding="utf-8")
    m = re.search(r"@media\(max-width:720px\)\{(.*?)\n\}", tpl, re.S)
    assert m, "모바일 카테고리 내비 규칙이 없음"
    block = m.group(1)
    assert "nav.cats .wrap" in block and "flex-wrap:wrap" in block, block
    assert "height:auto" in block and "overflow:visible" in block, "49px 고정 높이·가로 스크롤이 남음"
    assert "nav.cats a" in block and "height:30px" in block, "카테고리 알약 높이 규칙이 없음"
    # 가로 스크롤로 숨기던 방식을 쓰지 않는다
    assert "nav.cats .wrap::-webkit-scrollbar" not in block


ROOT = Path(__file__).resolve().parent.parent


def test_sponsor_ad_slot_sits_above_footer_with_mailto():
    """광고·제휴 문의 카드는 본문 끝(푸터 바로 위)에 있어야 한다.

    build.py 는 template.html 과 assets/base.css 를 그대로 읽어 자동 갱신 빌드를 돌리므로,
    둘 중 하나에서 빠지면 매시간 배포되는 사이트에서 조용히 사라진다.
    """
    tpl = (ROOT / "template.html").read_text(encoding="utf-8")
    assert 'class="adslot"' in tpl, "광고·제휴 문의 카드가 템플릿에서 빠짐"
    assert tpl.index('class="adslot"') < tpl.index("<footer>"), "카드가 푸터 아래에 있음"
    assert 'href="mailto:k.doowon@gmail.com' in tpl, "메일 문의 링크가 없음"
    assert "AD · SPONSOR" in tpl and "광고 · 제휴 문의" in tpl
    assert "최저가" not in tpl, "금지 문구('최저가')가 템플릿에 들어감"
    css = (ROOT / "assets" / "base.css").read_text(encoding="utf-8")
    for sel in (".adslot-card", ".adslot-cta", ".adslot-mail"):
        assert sel in css, f"{sel} 스타일이 없음"
    assert "@media (max-width:640px)" in css, "모바일(390px) 대응 규칙이 없음"


def test_toss_deal_pages_show_sharelink_disclosure_only():
    """토스쇼핑 쉐어링크 상품 상세에는 전용 대가성 고지가 보이고, 다른 상품에는 나오지 않는다."""
    _setup()
    base = "https://deuk-tem.co.kr/"
    note = "이 포스팅은 토스쇼핑 쉐어링크 활동의 일환으로, 이에 따른 일정액의 수수료를 제공받습니다."
    assert "최저가" not in note
    toss = dict(_fruit(), id="manual-toss-1", source="manual", manual=True, platform="toss",
                platform_label="토스쇼핑", mall_name="토스쇼핑", url="https://toss.shopping/_m/abc")
    html = build.deal_page(toss, base, "", NOW, "득템", "식품", "cat-식품.html")
    assert note in html and 'class="ddisclosure"' in html
    # 11번가 등 비토스 상품에는 토스 전용 문구가 나오지 않는다
    other = dict(_fruit(), id="manual-other-1", source="manual", manual=True, platform="other",
                 platform_label="11번가", mall_name="11번가", url="https://11st.co.kr/x")
    assert note not in build.deal_page(other, base, "", NOW, "득템", "식품", "cat-식품.html")
    # 종료된 토스 상품 페이지(아카이브)도 링크로 판별해 고지를 유지한다
    rec = {"slug": "deal-old.html", "name": "종료된 토스 특가", "price": 5000, "image": "",
           "url": "https://toss.shopping/_m/old", "category": "식품",
           "last_seen": NOW.isoformat(timespec="seconds")}
    assert note in build.ended_page(rec, base, "", NOW, "득템", "cat-식품.html")
    # 상단·하단 공통 제휴 고지에도 토스쇼핑 쉐어링크가 들어간다
    tpl = (Path(__file__).resolve().parents[1] / "template.html").read_text(encoding="utf-8")
    assert "토스쇼핑 쉐어링크" in tpl


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print("ok -", fn.__name__)
    print(f"\n{len(fns)}개 통과")
