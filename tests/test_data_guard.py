"""데이터·분류 규칙 회귀 테스트 — 네트워크 없이 동작.

    python tests/test_data_guard.py

2026-12-15 지적분:
  · 오리온 종합간식이 '패션'으로 분류돼 패션 TOP3에 노출
  · 위드네이처 물티슈 설명에 '최저가' 표현 잔존
  · 끝난 1일 특가 2건(로로보아·이디야)이 ends_at 없이 계속 노출
"""
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import categories  # noqa: E402
from build import load_manual  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
KST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 15, 14, 0, tzinfo=KST)


def _items(path: Path) -> list[dict]:
    d = json.loads(path.read_text(encoding="utf-8"))
    return d.get("items") if isinstance(d, dict) else d


def test_packaging_words_in_brackets_do_not_decide_category():
    """괄호 안 포장·증정 문구가 상품 종류를 가로채지 않는다 (오리온 사례)."""
    name = "오리온 종합간식 (포장가방 색상 랜덤)"
    assert categories.category_of(name) == "식품", categories.category_of(name)
    assert categories.canonical("기타", name) == "식품"
    assert categories.canonical("", name) == "식품"


def test_bracketed_option_text_does_not_break_existing_categories():
    """괄호를 빼도 기존 분류는 그대로여야 한다."""
    cases = {
        "(SIZE~6Y) 트렌드 워머 양말 3색세트": "패션",
        "[체험딜] 덴트릭스 잇몸플러스치약 (휴대용) 60g 3개": "생활",
        "(무선이어폰) 케이스형 파우치": "디지털",   # 괄호 밖에 단서가 없으면 괄호 안까지 본다
        "냉장 한우 국거리 100g (한우사골/반골/잡뼈 2kg 랜덤증정)": "식품",
    }
    for name, want in cases.items():
        assert categories.category_of(name) == want, (name, categories.category_of(name))


def test_manual_items_never_claim_cross_seller_lowest_price():
    """수동 등록 상품의 이름·설명에 '최저가'를 쓰지 않는다 — '특가'·'낮은 편'으로."""
    items = _items(DATA / "manual_items.json")
    bad = [i.get("name") for i in items
           if "최저가" in str(i.get("memo") or "") or "최저가" in str(i.get("name") or "")]
    assert not bad, f"data/manual_items.json 에 '최저가' 표기: {bad}"


def test_manual_items_with_past_end_date_are_not_shown():
    """끝난 1일 특가는 ends_at 으로 마감 처리되어 목록에서 빠진다."""
    items, warn = load_manual(DATA / "manual_items.json", at=NOW)
    names = " ".join(i["name"] for i in items)
    for gone in ("로로보아 내열 유리용기", "이디야 더 진한 스페셜 골드블렌드 커피믹스"):
        assert gone not in names, f"끝난 특가가 아직 노출됨: {gone}"
    assert any("마감" in w for w in warn), "마감 지난 항목을 조용히 넘어감"


def test_feed_provider_classifies_packaging_parenthetical_as_food():
    """수집 단계(adpick SDK 공급자)에서 같은 이름이 다시 와도 식품으로 분류된다 — 재발 방지."""
    from providers import adpick_sdk
    assert adpick_sdk.category_of("오리온 종합간식 (포장가방 색상 랜덤)") == "식품"


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print("ok -", fn.__name__)
    print(f"\n{len(fns)}개 통과")
