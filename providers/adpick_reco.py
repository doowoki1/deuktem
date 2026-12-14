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
    """카테고리는 categories.py 한 곳에서만 정한다. 몰 이름은 보조 단서."""
    from categories import category_of as _category_of
    cat = _category_of(name, mall_name)
    if cat != "기타":
        return cat
    for key, dst in MALL_CATEGORY.items():
        if key.lower() in (mall_name or "").lower():
            return dst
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
