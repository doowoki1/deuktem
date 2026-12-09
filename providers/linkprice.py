"""링크프라이스(LinkPrice) provider — 광고주 조회 API + 핫딜 API.

  문서: github.com/linkprice/AffiliateSetup/docs/광고주_조회_오픈_API_1.0.md

  1) 광고주 조회 API (문서화된 공식 스펙)
       GET http://api.linkprice.com/ci/service/all_merchant/{site_id}/apr/cps
     · 승인(APR)된 CPS 광고주 목록 — 커미션율·딥링크 허용여부·click_url 포함
     · 어드민 "툴박스 > 광고주 조회 API"에서 승인 후 사용

  2) 핫딜 API (플러스 서비스)
     · 각 머천트의 인기상품·최저가 데이터를 실시간 제공
     · 어드민 "툴박스 > 핫딜 API"에서 승인 신청 → 승인 시 사이트별 전용 URL 발급
     · URL은 사이트마다 다르므로 config 의 hotdeal_url 또는
       시크릿 LINKPRICE_HOTDEAL_URL 로 주입한다. 응답 스키마는 발급 후 실측해
       KEY_CANDIDATES 매핑을 보강하면 된다(아래 normalize 는 관대하게 설계됨).
"""
from __future__ import annotations

import os
import re

import requests

BASE = "http://api.linkprice.com/ci/service"
HEADERS = {"User-Agent": "deuktem/1.0 (+github pages hotdeal site)", "Accept": "application/json, text/plain, */*"}

# 핫딜 응답의 필드명은 발급 전 확인 불가 → 흔한 후보 키를 폭넓게 매핑한다.
KEY_CANDIDATES = {
    "name": ("goods_name", "product_name", "goodsnm", "goodsName", "name", "title"),
    "price": ("goods_price", "sale_price", "price", "price_sale", "sell_price", "goodsPrice"),
    "orig": ("list_price", "price_org", "org_price", "origin_price", "market_price"),
    "image": ("goods_image", "image", "img", "photo", "image_url", "thumb"),
    "url": ("buyurl", "goods_url", "url", "link", "click_url", "product_url"),
    "merchant": ("merchant_id", "m_id", "mcode", "m_code"),
    "merchant_name": ("merchant_name", "m_name", "mall_name", "site_name"),
}


def _pick(row: dict, field: str) -> str:
    for key in KEY_CANDIDATES[field]:
        v = row.get(key)
        if v not in (None, ""):
            return str(v).strip()
    return ""


def price(v) -> int:
    s = re.sub(r"[^0-9.]", "", str(v or ""))
    try:
        return int(float(s)) if s else 0
    except ValueError:
        return 0


def category_of(name: str) -> str:
    low = (name or "").lower()
    rules = [
        ("식품", ("과자", "커피", "음료", "김치", "고기", "닭", "생선", "쌀", "라면", "간식", "빵", "디저트", "과일", "반찬", "견과", "홍삼")),
        ("뷰티", ("크림", "세럼", "앰플", "로션", "토너", "마스크팩", "샴푸", "향수", "쿠션", "선크림", "클렌징", "헤어")),
        ("패션", ("티셔츠", "셔츠", "니트", "자켓", "코트", "패딩", "바지", "청바지", "원피스", "신발", "운동화", "가방", "지갑", "속옷", "모자")),
        ("가전", ("냉장고", "세탁기", "청소기", "공기청정", "가습기", "에어컨", "밥솥", "커피머신", "정수기", "드라이어")),
        ("디지털", ("이어폰", "헤드폰", "키보드", "마우스", "모니터", "노트북", "태블릿", "보조배터리", "스피커", "ssd", "카메라")),
        ("생활", ("휴지", "물티슈", "세제", "수납", "욕실", "주방", "행거", "이불", "매트", "마스크")),
    ]
    for cat, keys in rules:
        if any(k in low for k in keys):
            return cat
    return "기타"


def merchants(site_id: str, timeout: float = 25.0) -> list[dict]:
    """승인된 CPS 광고주 목록 (문서화된 공식 스펙)."""
    r = requests.get(f"{BASE}/all_merchant/{site_id}/apr/cps", headers=HEADERS, timeout=timeout)
    if r.status_code >= 300:
        raise RuntimeError(f"HTTP {r.status_code} — site_id/툴박스 승인 상태 확인")
    data = r.json()
    return data if isinstance(data, list) else []


def normalize_merchant(m: dict) -> dict:
    """광고주 행 → config 참고용 요약 (products가 아니라 머천트 자체 정보)."""
    return {
        "merchant_id": str(m.get("merchant_id") or ""),
        "name": str(m.get("merchant_name") or ""),
        "category": str(m.get("category_name") or ""),
        "commission_pc": str(m.get("max_commission_pc") or ""),
        "deeplink": str(m.get("deeplink_yn") or "") == "Y",
        "click_url": str(m.get("click_url") or ""),
    }


def normalize(r: dict, at) -> dict | None:
    url = _pick(r, "url")
    name = _pick(r, "name")
    p = price(_pick(r, "price"))
    org = price(_pick(r, "orig")) or p
    if not url or not name or p <= 0:
        return None
    if p < 100:
        return None
    if org > 0 and p < org * 0.15 and p < 3000:
        return None
    import hashlib as _hl
    pid = _hl.sha1(url.encode("utf-8")).hexdigest()[:12]
    mall_name = _pick(r, "merchant_name") or _pick(r, "merchant") or "링크프라이스"
    return {
        "id": f"lp-{pid}",
        "name": name,
        "price": p,
        "base_price": max(org, p),
        "image": _pick(r, "image"),
        "url": url,
        "category": category_of(name),
        "keyword": "",
        "source": "linkprice",
        "platform": "linkprice",
        "platform_label": mall_name,
        "mall_name": mall_name,
        "commission": "",
        "rocket": False,
        "free_shipping": False,
        "first_seen": "",
        "last_seen": at.isoformat(timespec="seconds"),
        "history": [],
    }


def collect(cfg: dict, at) -> tuple[list[dict], list[str]]:
    p = cfg.get("providers", {}).get("linkprice", {}) or {}
    if not p.get("enabled"):
        return [], []
    site_id = os.environ.get("LINKPRICE_SITE_ID", "") or str(p.get("site_id") or "")
    if not site_id:
        return [], ["linkprice: LINKPRICE_SITE_ID 미설정 — 건너뜀 (어드민에서 사이트 등록 후 발급)"]
    warn: list[str] = []
    # 1) 광고주 목록은 항상 시도 — 승인 상태·커미션 확인용 (호출 1회/실행)
    try:
        ms = merchants(site_id)
        warn.append(f"linkprice: 승인 CPS 광고주 {len(ms)}곳")
    except Exception as e:
        warn.append(f"linkprice: 광고주 조회 실패 — {e}")
        ms = []
    # 2) 핫딜 피드 — 툴박스 승인 후 발급되는 전용 URL 필요
    hotdeal_url = os.environ.get("LINKPRICE_HOTDEAL_URL", "") or str(p.get("hotdeal_url") or "")
    items: list[dict] = []
    if hotdeal_url:
        try:
            r = requests.get(hotdeal_url, headers=HEADERS, timeout=25.0)
            r.raise_for_status()
            rows = r.json()
            if isinstance(rows, dict):
                rows = rows.get("list") or rows.get("items") or rows.get("data") or []
            items = [n for n in (normalize(x, at) for x in (rows or [])) if n]
            if not items:
                warn.append("linkprice: 핫딜 응답에서 상품 0건 — KEY_CANDIDATES 매핑 점검 필요")
        except Exception as e:
            warn.append(f"linkprice: 핫딜 호출 실패 — {e}")
    else:
        warn.append("linkprice: 핫딜 URL 미설정 — 툴박스>핫딜 API 승인 후 hotdeal_url 입력")
    if p.get("max_items"):
        items = items[: int(p["max_items"])]
    return items, warn
