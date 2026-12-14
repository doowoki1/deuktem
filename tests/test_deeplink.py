"""링크프라이스 딥링크 형식 테스트 (python tests/test_deeplink.py) — 네트워크 없이 동작.

검증 대상
  1) autolink.wrap / linkprice_feed.wrap 이 l=9999&l_cd1=3&l_cd2=0&tu= 형식을 만드는지
  2) 목적지 URL 인코딩이 정확히 1회인지 (이중 인코딩 %253A 금지)
  3) destination() 이 tu= 와 u= 를 모두 풀어 중복 판정에 쓰는지 (tu= 로 바뀌어도 중복 검사 정상)
  4) build.deep_aff() 가 데이터에 남은 구형 l=0000&u= 를 tu= 로 정규화하고,
     머천트 칩(l=0000, u/tu 없음)과 이미 정식인 링크는 건드리지 않는지
"""
import sys
import urllib.parse as up
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import autolink as al        # noqa: E402
import linkprice_feed as lf  # noqa: E402
import build                 # noqa: E402

PREFIX = "https://linkmoa.kr/click.php?"
G = "https://www.gmarket.co.kr/Item/1234567?goodsCode=4668979603&x=1"


def qs(url: str) -> dict:
    return up.parse_qs(up.urlparse(url).query)


# 1. autolink.wrap — 정확한 형식
w, note = al.wrap(G, "gmarket")
assert w == PREFIX + "m=gmarket&a=A100711437&l=9999&l_cd1=3&l_cd2=0&tu=" + up.quote(G, safe=""), w
q = qs(w)
assert q["l"] == ["9999"] and q["l_cd1"] == ["3"] and q["l_cd2"] == ["0"], q
assert "u" not in q, q

# 2. 인코딩 1회 — tu 값을 한 번 풀면 원래 URL과 같아야 하고, 이중 인코딩 흔적이 없어야 한다
assert q["tu"][0] == G, q["tu"][0]
assert "%253A" not in w and "%252F" not in w, w
assert w.count("tu=") == 1

# 3. 이미 제휴 링크는 이중 감싸기 없음 (기존 동작 유지)
assert al.wrap(w, "gmarket")[0] == w
assert al.wrap("https://link.coupang.com/a/AbCdEf", None)[0] == "https://link.coupang.com/a/AbCdEf"

# 4. destination() — tu= 와 u= 둘 다 해석
legacy = PREFIX + "m=gmarket&a=A100711437&l=0000&u=" + up.quote(G, safe="")
target = ("gmarket.co.kr", "/Item/1234567")
assert al.destination(w) == target, al.destination(w)
assert al.destination(legacy) == target, al.destination(legacy)
assert al.destination(G) == target, al.destination(G)

# 쿼리만 다른 같은 상품 → 같은 목적지
G2 = "https://www.gmarket.co.kr/Item/1234567?goodsCode=4668979603&utm_source=x"
w2 = al.wrap(G2, "gmarket")[0]
assert al.destination(w2) == target

# 다른 상품은 다른 목적지
w3 = al.wrap("https://www.gmarket.co.kr/Item/9999999", "gmarket")[0]
assert al.destination(w3) != target

# 5. find_dup — tu= 링크, 구형 u= 링크, 원본 URL 이 서로 같은 페이지로 판정
assert al.find_dup([{"url": w}], legacy) == 0
assert al.find_dup([{"url": legacy}], w) == 0
assert al.find_dup([{"url": G}], w) == 0
assert al.find_dup([{"url": w}], G2) == 0          # 쿼리만 다름 → 중복
assert al.find_dup([{"url": w}], "https://www.gmarket.co.kr/Item/9999999") == -1
assert al.find_dup([{"url": w3}], G) == -1

# 6. linkprice_feed.wrap — 같은 형식
f = lf.wrap("https://www.11st.co.kr/products/8178918061?x=1", "11st")
assert f == PREFIX + "m=11st&a=A100711437&l=9999&l_cd1=3&l_cd2=0&tu=" + up.quote(
    "https://www.11st.co.kr/products/8178918061?x=1", safe=""), f
fq = qs(f)
assert fq["tu"][0] == "https://www.11st.co.kr/products/8178918061?x=1"
assert "%253A" not in f
assert lf.wrap(f, "11st") == f                    # 이미 a= 포함 → 그대로
assert lf.wrap("not-a-url", "11st") == ""

# 7. build.deep_aff — 구형 링크 정규화 / 칩·정식 링크 보존
fixed = build.deep_aff(legacy)
assert fixed == PREFIX + "m=gmarket&a=A100711437&l=9999&l_cd1=3&l_cd2=0&tu=" + up.quote(G, safe=""), fixed
assert qs(fixed)["tu"][0] == G
assert build.deep_aff(fixed) == fixed             # 멱등
chip = "https://linkmoa.kr/click.php?m=soomgo&a=A100711437&l=0000"
assert build.deep_aff(chip) == chip               # 머천트 홈 칩은 그대로
af = "https://linkmoa.kr/click.php?m=agoda&a=A100711437&l=0000&u=" + up.quote(
    "https://www.agoda.com/ko-kr/candeo.html?adults=2", safe="")
assert build.deep_aff(af) == PREFIX + "m=agoda&a=A100711437&l=9999&l_cd1=3&l_cd2=0&tu=" + up.quote(
    "https://www.agoda.com/ko-kr/candeo.html?adults=2", safe=""), build.deep_aff(af)
for untouched in ("https://link.coupang.com/a/x", "https://adpick.co.kr/apis/goshopping.php?affid=1&url=x", ""):
    assert build.deep_aff(untouched) == untouched, untouched

# 8. 실제 데이터(manual_items.json)의 링크모아 링크가 모두 정규화 가능한지 — 회귀 확인
import json  # noqa: E402
mp = Path(__file__).resolve().parent.parent / "data" / "manual_items.json"
if mp.is_file():
    for it in json.loads(mp.read_text(encoding="utf-8")).get("items", []):
        u = str(it.get("url") or "")
        n = build.deep_aff(u)
        if "linkmoa.kr/click.php" in u and "&l=0000" in u and "&u=" in u:
            assert "l=9999&l_cd1=3&l_cd2=0&tu=" in n, (u, n)
            assert al.destination(n) == al.destination(u), (u, n)
        else:
            assert n == u, (u, n)

print("deeplink 테스트 OK (8개 통과)")
