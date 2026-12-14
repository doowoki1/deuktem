"""수동 등록 쿠팡 링크 자동 변환 검증 (API 키·네트워크 불필요, mock 기반).

    python tests/test_manual_links.py
"""
import json
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from collect import (  # noqa: E402
    Budget,
    convert_manual_coupang_links,
    is_affiliate_link,
    is_plain_coupang_url,
    pending_manual_coupang_urls,
)
from coupang import CoupangError  # noqa: E402

KST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 14, 15, 0, tzinfo=KST)

PLAIN = "https://www.coupang.com/vp/products/1234567890?itemId=1&vendorItemId=2"
PLAIN2 = "https://m.coupang.com/vp/products/99887766?itemId=5"
AFF = "https://link.coupang.com/a/jpzHMZw6cC"


# ------------------------------------------------------------------ helpers
class FakeClient:
    """deeplink 만 흉내내는 클라이언트. 실제 API 를 부르지 않는다."""

    def __init__(self, fail=None, drop=None):
        self.calls = []
        self.fail = fail
        self.drop = set(drop or ())

    def deeplink(self, urls):
        urls = list(urls)
        self.calls.append(urls)
        if self.fail:
            raise self.fail
        out = {}
        for n, u in enumerate(urls, 1):
            if u not in self.drop:
                out[u] = f"https://link.coupang.com/a/t{n}"
        return out


class FakeBudget:
    def __init__(self, limit=5):
        self.limit = limit
        self.taken = 0

    def remaining(self):
        return max(0, self.limit - self.taken)

    def take(self):
        if self.remaining() <= 0:
            return False
        self.taken += 1
        return True


def _write(items, extra=None):
    f = Path(tempfile.mkdtemp()) / "manual_items.json"
    doc = {"items": list(items), "version": 1, "updated_at": "2026-12-01T00:00:00+09:00"}
    doc.update(extra or {})
    f.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    return f


def _coupang(name="쿠팡 상품", url=PLAIN, **kw):
    row = {"platform": "coupang", "mall_name": "쿠팡", "name": name, "url": url,
           "price": 12900, "category": "생활", "pinned": False, "memo": "메모", "rocket": True}
    row.update(kw)
    return row


# -------------------------------------------------------- URL 판별 (순수 함수)
def test_plain_coupang_url_detected():
    assert is_plain_coupang_url(PLAIN)
    assert is_plain_coupang_url(PLAIN2)
    assert is_plain_coupang_url("http://www.coupang.com/vp/products/1")


def test_affiliate_links_are_not_targets():
    for u in (AFF, "https://link.coupang.com/a/abc/?style=kakao_existing_ui",
              "https://partners.coupang.com/links/123", "https://coupa.ng/abcDEF"):
        assert is_affiliate_link(u), u
        assert not is_plain_coupang_url(u), u


def test_non_product_and_foreign_hosts_are_not_targets():
    for u in (
        "https://www.coupang.com/np/search?q=크림",       # 상품 페이지 아님
        "https://www.coupang.com/",                        # 홈
        "https://smartstore.naver.com/x/vp/products/1",     # 다른 몰
        "https://www.coupang.com.evil.kr/vp/products/1",    # 위장 호스트
        "ftp://www.coupang.com/vp/products/1",
        "",
    ):
        assert not is_plain_coupang_url(u), u


def test_pending_urls_only_plain_coupang_and_deduped():
    f = _write([
        {"platform": "toss", "name": "토스", "url": "https://toss.shopping/_m/x", "price": 1000},
        _coupang("이미 제휴", AFF),
        _coupang("일반 URL", PLAIN),
        _coupang("중복 URL", PLAIN),
        _coupang("모바일 URL", PLAIN2),
        {"platform": "other", "name": "아고다", "url": "https://linkmoa.kr/click.php?m=agoda", "price": 0},
    ])
    assert pending_manual_coupang_urls(f) == [PLAIN, PLAIN2]


# ------------------------------------------------------------------- 변환 본체
def test_convert_updates_url_and_keeps_other_fields():
    f = _write([
        _coupang("일반 URL", PLAIN, price=12900, category="생활", memo="메모", pinned=True),
        _coupang("이미 제휴", AFF),
        {"platform": "toss", "mall_name": "토스쇼핑", "name": "토스", "url": "https://toss.shopping/_m/x", "price": 1000},
    ])
    client, budget = FakeClient(), FakeBudget()
    res = convert_manual_coupang_links(client, budget, path=f, at=NOW)

    assert res["candidates"] == 1 and res["converted"] == 1 and res["changed"], res
    assert client.calls == [[PLAIN]], "이미 제휴인 URL 은 호출하지 않는다"
    assert budget.taken == 1

    doc = json.loads(f.read_text(encoding="utf-8"))
    rows = doc["items"]
    assert rows[0]["url"] == "https://link.coupang.com/a/t1", rows[0]["url"]
    assert rows[0]["name"] == "일반 URL" and rows[0]["price"] == 12900
    assert rows[0]["category"] == "생활" and rows[0]["memo"] == "메모" and rows[0]["pinned"] is True
    assert rows[0]["platform"] == "coupang" and rows[0]["rocket"] is True
    assert rows[1]["url"] == AFF, "이미 제휴 링크는 그대로"
    assert rows[2]["url"] == "https://toss.shopping/_m/x"
    assert doc["version"] == 1
    assert doc["updated_at"] == NOW.isoformat(timespec="seconds")


def test_nothing_to_convert_makes_no_call_and_no_write():
    f = _write([_coupang("이미 제휴", AFF)])
    before = f.read_text(encoding="utf-8")
    client, budget = FakeClient(), FakeBudget()
    res = convert_manual_coupang_links(client, budget, path=f, at=NOW)

    assert res["candidates"] == 0 and not res["changed"], res
    assert client.calls == [] and budget.taken == 0
    assert f.read_text(encoding="utf-8") == before, "변환 대상이 없으면 파일을 건드리지 않는다"


def test_second_run_is_idempotent():
    f = _write([_coupang("일반 URL", PLAIN)])
    client, budget = FakeClient(), FakeBudget()
    first = convert_manual_coupang_links(client, budget, path=f, at=NOW)
    after_first = f.read_text(encoding="utf-8")
    second = convert_manual_coupang_links(client, budget, path=f, at=NOW)

    assert first["converted"] == 1 and second["candidates"] == 0, second
    assert len(client.calls) == 1, "변환된 링크는 다시 호출하지 않는다"
    assert f.read_text(encoding="utf-8") == after_first
    assert pending_manual_coupang_urls(f) == []


def test_batches_of_100_urls():
    rows = [_coupang(f"상품{i}", f"https://www.coupang.com/vp/products/{1000000 + i}") for i in range(150)]
    f = _write(rows)
    client, budget = FakeClient(), FakeBudget(limit=8)
    res = convert_manual_coupang_links(client, budget, path=f, at=NOW)

    assert [len(c) for c in client.calls] == [100, 50], [len(c) for c in client.calls]
    assert res["candidates"] == 150 and res["converted"] == 150 and res["calls"] == 2, res
    assert budget.taken == 2
    urls = [r["url"] for r in json.loads(f.read_text(encoding="utf-8"))["items"]]
    assert all(u.startswith("https://link.coupang.com/a/") for u in urls)


def test_partial_mapping_keeps_original_url():
    f = _write([_coupang("A", PLAIN), _coupang("B", PLAIN2)])
    client, budget = FakeClient(drop=[PLAIN2]), FakeBudget()
    res = convert_manual_coupang_links(client, budget, path=f, at=NOW)

    rows = json.loads(f.read_text(encoding="utf-8"))["items"]
    assert rows[0]["url"].startswith("https://link.coupang.com/a/")
    assert rows[1]["url"] == PLAIN2, "단축링크를 못 받은 항목은 원본 유지"
    assert res["converted"] == 1
    assert any("원본 URL 유지" in w for w in res["warnings"]), res["warnings"]


# ----------------------------------------------------------------- 안전 장치
def test_budget_exhausted_defers_without_calling():
    f = _write([_coupang("일반 URL", PLAIN)])
    before = f.read_text(encoding="utf-8")
    client, budget = FakeClient(), FakeBudget(limit=0)
    res = convert_manual_coupang_links(client, budget, path=f, at=NOW)

    assert client.calls == [] and budget.taken == 0
    assert res["candidates"] == 1 and res["converted"] == 0
    assert any("예산" in w for w in res["warnings"]), res["warnings"]
    assert f.read_text(encoding="utf-8") == before


def test_budget_shared_with_state_file():
    """Budget 은 data/state.json 을 공유한다 — 다른 콜이 예산을 쓰면 남은 만큼만 쓴다."""
    state = Path(tempfile.mkdtemp()) / "state.json"
    budget = Budget(2, state)
    budget.take()  # 수집 단계에서 이미 1콜 사용
    f = _write([_coupang("일반 URL", PLAIN)])
    client = FakeClient()
    res = convert_manual_coupang_links(client, budget, path=f, at=NOW)

    assert res["converted"] == 1 and len(budget.calls) == 2 and budget.remaining() == 0
    assert len(json.loads(state.read_text(encoding="utf-8"))["calls"]) == 2


def test_403_and_429_are_soft_and_stop():
    for status in (403, 429):
        f = _write([_coupang("일반 URL", PLAIN)])
        before = f.read_text(encoding="utf-8")
        client, budget = FakeClient(fail=CoupangError(status, "rate limited")), FakeBudget()
        res = convert_manual_coupang_links(client, budget, path=f, at=NOW)

        assert res["converted"] == 0 and not res["changed"], res
        assert any(str(status) in w for w in res["warnings"]), res["warnings"]
        assert any("중단" in w for w in res["warnings"]), res["warnings"]
        assert f.read_text(encoding="utf-8") == before, "실패 시 파일을 건드리지 않는다"
        assert len(client.calls) == 1, "한도/차단 뒤에는 더 호출하지 않는다"


def test_unexpected_error_is_soft():
    f = _write([_coupang("일반 URL", PLAIN)])
    before = f.read_text(encoding="utf-8")
    client, budget = FakeClient(fail=RuntimeError("boom")), FakeBudget()
    res = convert_manual_coupang_links(client, budget, path=f, at=NOW)

    assert res["converted"] == 0
    assert any("RuntimeError" in w for w in res["warnings"]), res["warnings"]
    assert f.read_text(encoding="utf-8") == before


def test_missing_keys_defer_conversion():
    f = _write([_coupang("일반 URL", PLAIN)])
    before = f.read_text(encoding="utf-8")
    res = convert_manual_coupang_links(None, None, path=f, at=NOW)

    assert res["candidates"] == 1 and res["converted"] == 0
    assert any("보류" in w for w in res["warnings"]), res["warnings"]
    assert f.read_text(encoding="utf-8") == before


def test_missing_or_broken_file_is_soft():
    missing = Path(tempfile.mkdtemp()) / "manual_items.json"
    res = convert_manual_coupang_links(FakeClient(), FakeBudget(), path=missing, at=NOW)
    assert res["candidates"] == 0 and res["warnings"], res
    assert pending_manual_coupang_urls(missing) == []

    broken = Path(tempfile.mkdtemp()) / "manual_items.json"
    broken.write_text("{not json", encoding="utf-8")
    res = convert_manual_coupang_links(FakeClient(), FakeBudget(), path=broken, at=NOW)
    assert res["candidates"] == 0 and res["warnings"], res
    assert broken.read_text(encoding="utf-8") == "{not json", "깨진 파일을 덮어쓰지 않는다"


def test_non_product_coupang_url_is_skipped_with_warning():
    f = _write([_coupang("검색 페이지", "https://www.coupang.com/np/search?q=크림")])
    before = f.read_text(encoding="utf-8")
    client, budget = FakeClient(), FakeBudget()
    res = convert_manual_coupang_links(client, budget, path=f, at=NOW)

    assert client.calls == [] and res["candidates"] == 0 and res["skipped"] == 1, res
    assert any("생략" in w for w in res["warnings"]), res["warnings"]
    assert f.read_text(encoding="utf-8") == before


def test_duplicate_rows_share_one_conversion_count():
    f = _write([_coupang("A", PLAIN), _coupang("B", PLAIN)])
    client, budget = FakeClient(), FakeBudget()
    res = convert_manual_coupang_links(client, budget, path=f, at=NOW)

    rows = json.loads(f.read_text(encoding="utf-8"))["items"]
    assert [r["url"] for r in rows] == ["https://link.coupang.com/a/t1"] * 2, rows
    assert res["candidates"] == 1 and res["converted"] == 1, res
    assert client.calls == [[PLAIN]], "같은 URL 은 한 번만 요청"


def test_platform_case_and_spacing_is_tolerated():
    f = _write([_coupang("대문자", PLAIN, platform=" COUPANG ")])
    client, budget = FakeClient(), FakeBudget()
    res = convert_manual_coupang_links(client, budget, path=f, at=NOW)
    assert res["converted"] == 1, res


def test_bad_rows_do_not_crash():
    f = _write([
        {"platform": "coupang", "name": "URL 없음", "price": 1000},
        {"platform": "coupang", "name": "이상한 URL", "url": "javascript:alert(1)", "price": 1000},
        "문자열 행",
        _coupang("정상", PLAIN),
    ])
    client, budget = FakeClient(), FakeBudget()
    res = convert_manual_coupang_links(client, budget, path=f, at=NOW)
    assert res["converted"] == 1 and res["candidates"] == 1, res


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print("ok -", fn.__name__)
    print(f"\n{len(fns)}개 통과")
