"""애드픽 개인회원 '쇼핑메이트 추천상품 리스트 API'.

    GET https://adpick.co.kr/apis/sdk_shopping.php?affid={affid}

  · 핫딜 API(sdk_shopping_hotdeal.php)와 같은 affid 하나로 동작 — 키·승인 불필요.
  · 핫딜 피드에 없는 몰(트립닷컴·KKday·크몽·딜팡·알리익스프레스 등)이 나와
    몰 다변화에 효과적. 가이드상 최대 1분에 1회 호출.
  · 상품 필드는 핫딜 API와 동일(product_name, photo, mall, mall_name, price_sale,
    price_org, commission, buyurl) → normalize 로직도 거의 같다.
  · 가격 정보가 없는 항목(price_sale=0, 여행 상품 일부)은 건너뛴다.
"""
from __future__ import annotations

import os
import re

import requests

ENDPOINT = "https://adpick.co.kr/apis/sdk_shopping.php"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15",
    "Referer": "https://adpick.co.kr/",
    "Accept": "application/json, text/plain, */*",
}

# 상품명 키워드 → 사이트 카테고리 (adpick_sdk 보다 먼저 매치: 여행 상품명 특유의 단어)
CAT_RULES = [
    ("여행", ("입장권", "티켓", "투어", "여행", "호텔", "숙박", "리조트", "패스", "항공", "에어",
             "크루즈", "렌터카", "렌트", "액티비티", "아쿠아리움", "스튜디오", "디즈니", "유니버설",
             "패스권", "투랜드", "링클", "KKday", "kkday", "트립")),
    ("식품", ("과자", "커피", "차 ", "음료", "김치", "고기", "삼겹", "닭", "수산", "생선", "쌀", "라면",
             "간식", "빵", "디저트", "과일", "채소", "반찬", "밀키트", "햇반", "통조림", "견과", "홍삼")),
    ("뷰티", ("화장품", "크림", "세럼", "앰플", "로션", "토너", "마스크팩", "샴푸", "린스", "바디", "향수",
             "립", "쿠션", "파운데이션", "선크림", "클렌징", "네일", "헤어")),
    ("패션", ("티셔츠", "셔츠", "니트", "가디건", "자켓", "재킷", "코트", "패딩", "바지", "팬츠", "청바지",
             "원피스", "스카트", "신발", "운동화", "슬리퍼", "가방", "지갑", "양말", "속옷", "모자")),
    ("가전", ("가전", "냉장고", "세탁기", "청소기", "공기청정", "가습기", "선풍기", "히터", "에어컨",
             "전자레인지", "밥솥", "커피머신", "믹서", "토스터", "프라이팬", "냄비", "정수기", "드라이어")),
    ("디지털", ("이어폰", "헤드폰", "키보드", "마우스", "모니터", "노트북", "태블릿", "충전", "케이블",
              "보조배터리", "스피커", "웹캠", "ssd", "usb", "카메라")),
]

# 몰 이름 → 기본 카테고리 (상품명에서 못 찾을 때)
MALL_CATEGORY = {"트립닷컴": "여행", "trip.com": "여행", "kkday": "여행", "크몽": "서비스", "딜팡": "서비스"}

MALL_PLATFORM = (
    (("aliexpress", "alipick", "ali"), ("ali", "알리익스프레스")),
    (("trip.com",), ("trip", "트립닷컴")),
    (("kkday",), ("kkday", "KKday")),
    (("kmong",), ("kmong", "크몽")),
    (("dealpang",), ("dealpang", "딜팡")),
    (("toss.im",), ("toss", "토스쇼핑")),
    (("kakao.com", "kakaotalk", "kakaostore"), ("kakao", "톡딜")),
    (("coupang.com",), ("coupang", "쿠팡")),
)


def price(v) -> int:
    """'8,910' / '12' / 8910 → int. 숫자 없으면 0."""
    s = re.sub(r"[^0-9.]", "", str(v or ""))
    try:
        return int(float(s)) if s else 0
    except ValueError:
        return 0


def category_of(name: str, mall_name: str = "") -> str:
    low = name.lower()
    for cat, keys in CAT_RULES:
        if any(k.strip() in low for k in keys):
            return cat
    for key, cat in MALL_CATEGORY.items():
        if key.lower() in (mall_name or "").lower():
            return cat
    return "기타"


def platform_of(mall: str, mall_name: str) -> tuple[str, str]:
    low = (mall + " " + mall_name).lower()
    for keys, val in MALL_PLATFORM:
        if any(k in low for k in keys):
            return val
    return ("other", mall_name or "기타")


def fetch(affid: str, timeout: float = 25.0) -> list[dict]:
    r = requests.get(ENDPOINT, params={"affid": affid}, headers=HEADERS, timeout=timeout)
    if r.status_code == 403:
        raise RuntimeError("403 — Referer/UA 차단 또는 affid 오류")
    if r.status_code >= 300:
        raise RuntimeError(f"HTTP {r.status_code}")
    data = r.json()
    if isinstance(data, dict):
        data = [data]
    out: list[dict] = []
    for grp in data or []:
        if isinstance(grp, dict) and isinstance(grp.get("list"), list):
            out.extend(grp["list"])
    return out


def normalize(r: dict, at) -> dict | None:
    url = str(r.get("buyurl") or "").strip()
    name = str(r.get("product_name") or "").strip()
    p = price(r.get("price_sale"))
    org = price(r.get("price_org")) or p
    if not url or not name or p <= 0:
        return None          # 가격 없는 항목(여행 상품 일부)은 건너뜀
    if p < 100:
        return None
    if org > 0 and p < org * 0.15 and p < 3000:
        return None
    mall_name = str(r.get("mall_name") or "")
    plat, plabel = platform_of(str(r.get("mall", "")), mall_name)
    import hashlib as _hl
    pid = _hl.sha1(url.encode("utf-8")).hexdigest()[:12]
    return {
        "id": f"reco-{pid}",
        "name": name,
        "price": p,
        "base_price": max(org, p),
        "image": str(r.get("photo") or ""),
        "url": url,
        "category": category_of(name, mall_name),
        "keyword": "",
        "source": "adpick_reco",
        "platform": plat,
        "platform_label": plabel,
        "mall_name": mall_name,
        "commission": str(r.get("commission") or ""),
        "rocket": False,
        "free_shipping": False,
        "first_seen": "",
        "last_seen": at.isoformat(timespec="seconds"),
        "history": [],
    }


def collect(cfg: dict, at) -> tuple[list[dict], list[str]]:
    p = cfg.get("providers", {}).get("adpick_reco", {}) or {}
    if not p.get("enabled"):
        return [], []
    affid = os.environ.get("ADPICK_AFFID", "") or str(p.get("affid") or "")
    if not affid:
        return [], ["adpick_reco: ADPICK_AFFID 미설정 — 건너뜀"]
    try:
        rows = fetch(affid)
    except Exception as e:
        return [], [f"adpick_reco: {e}"]
    items = [n for n in (normalize(r, at) for r in rows) if n]
    warn = [] if items else ["adpick_reco: 상품 0건 — 응답 형식 변경 여부 확인"]
    if p.get("max_items"):
        items = items[: int(p["max_items"])]
    return items, warn
