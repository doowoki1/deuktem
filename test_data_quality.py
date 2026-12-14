"""데이터 품질 필터·중복 제거·48시간 최저 라벨 테스트 (python tests/test_data_quality.py)."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import build as B  # noqa: E402

def mk(name, price, orig=None, cat="생활", manual=False, hist=None):
    return {"name": name, "price": price, "original_price": orig, "base_price": orig,
            "category": cat, "manual": manual, "history": hist or [], "pinned": False,
            "url": "https://x.com/" + name[:6], "source": "test",
            "last_seen": "2026-12-14T10:30:00+09:00"}

# 1) 단위가격·골라담기·하한
assert not B.price_ok(mk("신라면 111원 개당", 111))[0]
assert not B.price_ok(mk("민어홍삼 1개 134원", 134))[0]
assert not B.price_ok(mk("커피 100g당 300원", 300))[0]
assert not B.price_ok(mk("물티슈 골라 담기", 500))[0]
assert not B.price_ok(mk("리필용 세럼", 800))[0]
# 2) 비정상 할인율 (정가의 5% 미만)
assert not B.price_ok(mk("정가 4만원짜리", 1500, orig=40000))[0]
# 3) 정상 통과
assert B.price_ok(mk("라운드랩 독도 토너", 15900, orig=19800))[0]
assert B.price_ok(mk("블루나 물티슈", 9900))[0]
# 4) 가격미확인 수동등록(호텔) 통과
assert B.price_ok(mk("칸데오 호텔", 0, manual=True))[0]
# 5) 중복 제거 — 같은 상품 2건, 낮은 가격 생존
a = mk("달바 화이트 트러플 세럼 100ml", 34800); a["history"] = [["2026-12-13T00:00:00+09:00", 35000]]
c = mk("달바 화이트 트러플 세럼 [기획] 100ml", 29800)
kept, removed = B.dedup([a, c])
assert len(kept) == 1 and kept[0]["price"] == 29800 and len(removed) == 1
# 6) 서로 다른 상품은 유지
kept2, _ = B.dedup([mk("토리든 세럼", 20000), mk("라네즈 크림", 24000)])
assert len(kept2) == 2
# 7) 48시간 최저 라벨 — 최근 2회 관측 + 최저
now_hist = [["2026-12-14T10:00:00+09:00", 12000], ["2026-12-14T08:00:00+09:00", 13000]]
it = mk("테스트 상품", 11800, hist=now_hist)
card = B.card(it)
assert "최근 48시간 최저" in card, card[:400]
# 8) 48시간 지나면 라벨 없음
old_hist = [["2026-12-10T10:00:00+09:00", 15000], ["2026-12-11T08:00:00+09:00", 14000]]
card2 = B.card(mk("테스트 상품2", 12000, hist=old_hist))
assert "최근 48시간 최저" not in card2 and "역대 최저" not in card2
# 9) 확인 시각에 날짜 포함
assert "12.14" in card
print("데이터 품질 테스트 OK (9개 케이스)")
