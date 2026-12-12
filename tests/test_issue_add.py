"""issue_add.py 폼 파서 테스트 — python tests/test_issue_add.py"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from issue_add import parse_form  # noqa: E402

body = """### 링크

https://www.agoda.com/ko-kr/candeo-hotels-osaka-the-tower/hotel/osaka-jp.html

### 상품명

칸데오 호텔 오사카 더 타워

### 가격

129000

### 카테고리

여행

### 한 줄 설명

_No response_

### 맨 앞 고정

예
"""
f = parse_form(body)
assert f["링크"] == "https://www.agoda.com/ko-kr/candeo-hotels-osaka-the-tower/hotel/osaka-jp.html", f
assert f["상품명"] == "칸데오 호텔 오사카 더 타워"
assert f["가격"] == "129000"
assert f["카테고리"] == "여행"
assert "한 줄 설명" not in f, "_No response_ 는 버려야 한다"
assert f["맨 앞 고정"] == "예"
assert parse_form("### 링크\n\nhttps://x.com/a") == {"링크": "https://x.com/a"}
assert parse_form("본문 없음") == {}
print("issue_add 폼 파서 테스트 OK (3개 통과)")
