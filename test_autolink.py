"""autolink.py 단위 테스트 — 네트워크 없이 동작 (python tests/test_autolink.py)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import autolink as al  # noqa: E402

AGODA = "https://www.agoda.com/ko-kr/candeo-hotels-osaka-the-tower/hotel/osaka-jp.html?adults=2&checkIn=2026-12-23"
WRAPPED = ("https://linkmoa.kr/click.php?m=agoda&a=A100711437&l=9999&l_cd1=3&l_cd2=0&tu="
           + AGODA.replace(":", "%3A").replace("/", "%2F").replace("?", "%3F").replace("&", "%26").replace("=", "%3D"))

# 1. 쿠팡 판별 — 머천트 없음 → 링크 그대로 (파트너스 승인 후 수동 제휴 링크 사용)
plat, mall, mid, _ = al.detect("https://www.coupang.com/vp/products/8231771?itemId=99&childItemId=1")
assert (plat, mall) == ("coupang", "쿠팡"), (plat, mall)
u, note = al.wrap("https://www.coupang.com/vp/products/8231771", mid)
assert u == "https://www.coupang.com/vp/products/8231771"

# 2. 아고다 → 링크프라이스 추적 링크로 감싸기
plat, mall, mid, _ = al.detect(AGODA)
assert mid == "agoda" and mall == "아고다"
u2, note = al.wrap(AGODA, mid)
assert u2.startswith("https://linkmoa.kr/click.php?m=agoda&a=A100711437&l=9999&l_cd1=3&l_cd2=0&tu=https%3A%2F%2Fwww.agoda.com"), u2

# 3. 이미 제휴 링크(링크모아) → 이중 감싸기 없음
u3, _ = al.wrap(WRAPPED, "agoda")
assert u3 == WRAPPED

# 4. 쿠팡파트너스 링크도 그대로
pu = "https://link.coupang.com/a/AbCdEf"
u4, _ = al.wrap(pu, None)
assert u4 == pu

# 5. 토스 쉐어링크 — 플랫폼 toss, 이미 제휴 링크라 그대로
plat, mall, mid, _ = al.detect("https://sharelink.toss.im/jZxQ91")
assert (plat, mall) == ("toss", "토스쇼핑")
u5, note5 = al.wrap("https://sharelink.toss.im/jZxQ91", mid)
assert u5 == "https://sharelink.toss.im/jZxQ91" and "그대로" in note5

# 6. 중복 판별 — 쿼리만 다른 같은 페이지는 중복으로 잡는다 (감싼 링크도 풀어서 비교)
items = [{"url": WRAPPED}]
assert al.find_dup(items, AGODA) == 0
assert al.find_dup([], AGODA) == -1
assert al.find_dup([{"url": "https://www.coupang.com/vp/products/1"}], "https://www.coupang.com/vp/products/9") == -1

# 7. 가격 파서
assert al.to_int("1,29,000원" if False else "129,000원") == 129000
assert al.to_int("15900") == 15900
assert al.to_int(None) == 0

print("autolink 테스트 OK (7개 통과)")

# 8. 링크프라이스 site 필드가 전체 URL이어도 호스트 매칭 (G마켓·교보·롯데온 등)
plat, mall, mid, _ = al.detect("https://www.gmarket.co.kr/Item/1234567")
assert mid == "gmarket", mid
u8, _ = al.wrap("https://www.gmarket.co.kr/Item/1234567", mid)
assert u8.startswith("https://linkmoa.kr/click.php?m=gmarket&a=A100711437"), u8
print("autolink 테스트 OK (8개 통과)")

