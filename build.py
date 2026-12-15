"""data/deals.json → docs/index.html (정적 사이트 빌드)

  python build.py                  # docs/ 생성
  python build.py --demo-preview   # 빈 데이터로도 미리보기 생성

카드는 서버에서 HTML로 렌더링한다(SEO·광고 심사 대응). 필터/정렬만
클라이언트 JS가 처리하며, 데이터는 JSON으로도 함께 임베드한다.
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import shutil
import re
from urllib.parse import parse_qs, quote, urljoin, urlsplit
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

import categories as CATS

ROOT = Path(__file__).resolve().parent
KST = timezone(timedelta(hours=9))
ESC = lambda s: html.escape(str(s or ""), quote=True)  # noqa: E731
BUILD_AT: datetime = datetime.now(KST)   # 이번 빌드 시각 (상대시간 표기의 기준)


def deep_aff(url: str) -> str:
    """링크모아 딥링크를 링크프라이스 정식 형식으로 정규화한다.

    예전 코드가 만들던 `l=0000&u=<목적지>` 는 링크프라이스가 u 를 무시해 몰 홈으로 떨어진다.
    상세 페이지가 살아남는 형식은 `l=9999&l_cd1=3&l_cd2=0&tu=<목적지>` 이므로,
    데이터에 남아 있는 구형 링크도 렌더 단계에서 한 번만 인코딩해 바꿔 준다.
    (머천트 칩의 홈 링크 l=0000 처럼 u/tu 가 없는 링크는 그대로 둔다)
    """
    u = str(url or "").strip()
    if "linkmoa.kr/click.php" not in u.lower():
        return u
    parts = urlsplit(u)
    q = parse_qs(parts.query)
    if (q.get("l") or [""])[0] == "9999" and (q.get("tu") or [""])[0]:
        return u                      # 이미 정식 딥링크
    dest = (q.get("tu") or q.get("u") or [""])[0]
    mid = (q.get("m") or [""])[0]
    if not mid or not dest.startswith(("http://", "https://")):
        return u
    aff = (q.get("a") or [SITE_AFF])[0]
    return (f"https://linkmoa.kr/click.php?m={mid}&a={aff}"
            f"&l=9999&l_cd1=3&l_cd2=0&tu=" + quote(dest, safe=""))

_IMG_CACHE: dict[str, str] = {}


def img_src(p) -> str:
    """http(s) URL은 그대로, 로컬 파일은 data URI로 인라인 (데모 미리보기용)."""
    p = str(p or "")
    if p.startswith(("http://", "https://", "data:")):
        return html.escape(p, quote=True)
    fp = ROOT / p
    if fp.is_file():
        import base64
        import mimetypes
        if p not in _IMG_CACHE:
            mime = mimetypes.guess_type(p)[0] or "image/jpeg"
            _IMG_CACHE[p] = f"data:{mime};base64," + base64.b64encode(fp.read_bytes()).decode()
        return _IMG_CACHE[p]
    return html.escape(p, quote=True)



# ------------------------------------------------------- manual curation
# 토스쇼핑·카카오톡딜은 블로거용 상품 API가 없어 자동 수집하지 않는다.
# 대신 data/manual_items.json 에 사람이 링크를 넣고, 빌드가 합쳐서 렌더한다.
PLAT_NAMES = {"coupang": "쿠팡", "musinsa": "무신사", "ably": "에이블리", "zigzag": "지그재그", "toss": "토스쇼핑", "kakao": "톡딜", "other": "기타"}
PLAT_CLASS = {"coupang": "coupang", "musinsa": "coupang", "ably": "coupang", "zigzag": "coupang", "toss": "toss", "kakao": "kakao"}
PLAT_ORDER = ["coupang", "musinsa", "ably", "zigzag", "toss", "kakao", "other"]
MANUAL_DEFAULT = ROOT / "data" / "manual_items.json"


def _parse_dt(v):
    if not v:
        return None
    try:
        dt = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=KST)


def load_manual(path: Path = MANUAL_DEFAULT, at: datetime | None = None) -> tuple[list[dict], list[str]]:
    """수동 큐레이션 파일 → 사이트 스키마.

    반환: (items, warnings). 파일이 없으면 빈 목록 — 빌드는 계속된다.
    잘못된 항목은 버리고 경고만 남긴다(한 줄 오타로 사이트 전체가 죽지 않게).
    """
    at = at or datetime.now(KST)
    warn: list[str] = []
    if not path.is_file():
        return [], [f"{path.name} 없음 — 수동 큐레이션 건너뜀"]

    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        return [], [f"{path.name} JSON 오류: {e}"]

    rows = raw.get("items") if isinstance(raw, dict) else raw
    if not isinstance(rows, list):
        return [], [f"{path.name} 형식 오류 — items 배열이 필요합니다"]

    out: list[dict] = []
    for n, r in enumerate(rows, 1):
        if not isinstance(r, dict):
            warn.append(f"#{n} 객체 아님")
            continue
        plat = str(r.get("platform", "")).lower().strip()
        if plat not in PLAT_NAMES:
            warn.append(f"#{n} platform 값 오류({plat!r}) — coupang|toss|kakao|other")
            continue
        name = str(r.get("name") or "").strip()
        url = str(r.get("url") or "").strip()
        price = to_int(r.get("price"))
        if not name or not url.startswith(("http://", "https://")) or price < 0:
            warn.append(f"#{n} 필수값 누락(name/price/http url)")
            continue

        ends = _parse_dt(r.get("ends_at"))
        if ends and ends < at:
            warn.append(f"#{n} 마감 지남({r.get('ends_at')}) — 제외")
            continue

        base = to_int(r.get("base_price")) or price
        if base < price:
            base = price
        drop = round((1 - price / base) * 100) if base > price else 0
        label = ""
        if ends:
            label = "~" + ends.astimezone(KST).strftime("%m.%d %H:%M") + " 마감"

        out.append({
            "id": f"manual-{plat}-{n}",
            "price_unknown": price == 0,
            "original_price": to_int(r.get("original_price")) or None,
            "image_kind": str(r.get("image_kind") or ""),
            "name": name,
            "price": price,
            "base_price": base,
            "high": base,
            "low": price,
            "drop": base - price,
            "drop_pct": drop,
            "image": (str(r.get("image_embedded")) if isinstance(r.get("image_embedded"), str) and len(r["image_embedded"]) <= 1400000 and re.fullmatch(r"data:image/(?:jpeg|png|webp);base64,[A-Za-z0-9+/]+={0,2}", r["image_embedded"]) else str(r.get("image") or "").strip()),
            "url": url,
            "category": str(r.get("category") or "기타").strip(),
            "keyword": "",
            "source": "manual",
            "platform": plat,
            "platform_label": str(r.get("mall_name") or "").strip() or PLAT_NAMES.get(plat, plat.upper()),
            "mall_name": str(r.get("mall_name") or "").strip(),
            "manual": True,
            "pinned": bool(r.get("pinned")),
            "memo": str(r.get("memo") or "").strip(),
            "ends_at": ends.isoformat(timespec="seconds") if ends else "",
            "ends_label": label,
            "rocket": bool(r.get("rocket")),
            "free_shipping": bool(r.get("free_shipping")),
            "first_seen": "",
            "last_seen": at.isoformat(timespec="seconds"),
            "history": [],
        })
    return out, warn



# ------------------------------------------------------------------ helpers
def to_int(v, default: int = 0) -> int:
    try:
        return int(float(str(v).replace(",", "").replace("원", "").strip()))
    except (TypeError, ValueError):
        return default


def won(n: int) -> str:
    return f"{int(n or 0):,}"

def display_price(item: dict) -> str:
    return won(item.get("price")) + "원" if item.get("price") else "가격은 판매처에서 확인"


def recent_first(items: list[dict]) -> list[dict]:
    """최근 수집(등록)순 — '최근 수집순' 정렬과 방금 수집 티커의 순서.

    `last_seen` 이 늦은 것부터. 시각이 같으면 원래 순서를 그대로 둔다(안정 정렬).
    수동 등록 상품은 빌드 시각을 last_seen 으로 받으므로 '방금 등록한 특가'로
    맨 앞에 오고, 그 안에서는 고정(pinned) 항목이 먼저 온다.
    (기본 화면은 추천순 → rec_first 참고)
    """
    return sorted(items, key=lambda i: str(i.get("last_seen") or ""), reverse=True)


def label_for(item: dict) -> tuple[str, str]:
    """(상단 배지, 하단 표기)"""
    src = item.get("source", "")
    if src == "manual":
        return ("직접등록", item.get("category") or "수동")
    if src == "goldbox":
        return ("골드박스", "오늘의특가")
    if src == "best":
        return ("베스트", item.get("category") or "베스트")
    if src == "linkprice":
        return ("제휴특가", item.get("mall_name") or item.get("category") or "제휴몰")
    return ("특가", item.get("keyword") or item.get("category") or "검색")


def spark(history: list, w: int = 96, h: int = 18) -> str:
    pts = [p for _, p in (history or [])][-20:]
    if len(pts) < 2:
        return '<svg class="sp" viewBox="0 0 96 18" aria-hidden="true"></svg>'
    lo, hi = min(pts), max(pts)
    if hi == lo:
        hi = lo + 1
    step = w / (len(pts) - 1)
    xy = " ".join(
        f"{round(i*step,1)},{round(h-2-(p-lo)/(hi-lo)*(h-4),1)}" for i, p in enumerate(pts)
    )
    return (
        f'<svg class="sp" viewBox="0 0 {w} {h}" preserveAspectRatio="none" aria-hidden="true">'
        f'<polyline points="{xy}" fill="none" stroke="currentColor" stroke-width="1.5" '
        f'vector-effect="non-scaling-stroke" stroke-linejoin="round"/></svg>'
    )


def hero_pick(items: list[dict]) -> dict | None:
    """히어로('오늘 눈여겨볼 특가')에 올릴 상품 1건.

    가격 미상(0원) 상품은 히어로에서 뺀다 — 카드에 '가격은 판매처에서 확인'만
    뜨는 상품을 대표 얼굴로 세우면 첫 화면이 비어 보인다. 가격이 확인된 상품 중
    카드·히어로에 실제로 표시되는 할인율(정가 대비, 없으면 관측 하락폭)이 가장 큰
    것을 고르고, 같으면 최근 수집분을 고른다.
    """
    cands = [i for i in items if to_int(i.get("price")) > 0]
    if not cands:
        return None

    def score(i: dict) -> tuple[float, str]:
        rate = price_panel(i)[1]
        if rate <= 0:
            rate = to_int(i.get("drop_pct"))
        return (round(rate, 1), str(i.get("last_seen") or ""))

    return max(cands, key=score)


def price_panel(item: dict) -> tuple[str, float]:
    current = to_int(item.get("price"))
    original = to_int(item.get("original_price"))
    basis = "입력 정가" if item.get("manual") else "판매처 제공 정가"
    if not original and item.get("source") == "adpick_sdk":
        original = to_int(item.get("base_price"))
    if current <= 0:
        return '<div class="deal-pricing"><div class="deal-missing">가격은 판매처에서 확인</div></div>', 0
    if original > current:
        saved = original - current
        rate = (saved * 1000 // original) / 10
        return (f'<div class="reference-price"><div class="reference-line"><span class="reference-current num">{won(current)}원</span><del class="reference-original num" title="{basis}">{won(original)}원</del></div>'
                f'<div class="reference-saving num">{won(saved)}원 할인</div></div>'), rate

    high = to_int(item.get("high"))
    note = f'관측 최고가 {won(high)}원 대비 {won(high-current)}원 하락' if high > current else '정가 정보 미제공'
    return (f'<div class="reference-price"><div class="reference-line"><span class="reference-current num">{won(current)}원</span></div><div class="reference-note">{note}</div></div>'), 0



def change_badge(item: dict) -> str:
    """직전 관측가와 비교한 변동 폭. 이력이 2개 미만이면 표시하지 않는다."""
    pts = [to_int(p) for _, p in (item.get("history") or []) if to_int(p) > 0]
    if len(pts) < 2:
        return ""
    uniq = [pts[0]]
    for p in pts[1:]:
        if p != uniq[-1]:
            uniq.append(p)
    if len(uniq) < 2:
        return ""
    prev, cur = uniq[-2], uniq[-1]
    delta = prev - cur
    if delta > 0:
        return (f'<span class="chg down" title="직전 관측 {won(prev)}원 → {won(cur)}원">'
                f'▼ {won(delta)}원</span>')
    if delta < 0:
        return (f'<span class="chg up" title="직전 관측 {won(prev)}원 → {won(cur)}원">'
                f'▲ {won(-delta)}원</span>')
    return ""


def plat_key(item: dict) -> str:
    """필터 키. 애드픽처럼 여러 몰이 섞인 항목은 몰 이름으로 나눈다."""
    plat = (item.get("platform") or "coupang")
    if plat == "other":
        mall = (item.get("mall_name") or "").strip()
        if mall:
            return "mall:" + mall
    return plat


def plat_label(item: dict) -> str:
    key = plat_key(item)
    if key.startswith("mall:"):
        return key[5:]
    plat = (item.get("platform") or "coupang")
    return item.get("platform_label") or PLAT_NAMES.get(plat, plat.upper())


# ------------------------------------------------------- 표시 정리 헬퍼
# 운영자용 메모에 섞여 들어간 문구가 방문자 화면에 그대로 나가지 않게 한다.
INTERNAL_MEMO_MARKS = ("쇼츠", "유입용", "내부", "테스트", "임시", "메모", "커미션")


def public_memo(memo: str) -> str:
    """수동 등록 메모 → 방문자에게 보여도 되는 문구만.

    '·' 로 구분된 조각 중 운영 메모 표시가 있는 조각은 버린다.
    남는 게 없으면 빈 문자열(호출부에서 기본 문구로 대체).
    """
    keep: list[str] = []
    for part in str(memo or "").split("·"):
        p = part.strip()
        if not p:
            continue
        if any(mark in p for mark in INTERNAL_MEMO_MARKS):
            continue
        keep.append(p)
    return " · ".join(keep)


def rel_time(ts, at: datetime | None = None) -> str:
    """수집 시각 → '방금' / '12분 전' / '3시간 전' / '2일 전'."""
    dt = _parse_dt(ts)
    if not dt:
        return ""
    at = at or BUILD_AT
    mins = int((at - dt).total_seconds() // 60)
    if mins < 1:
        return "방금"
    if mins < 60:
        return f"{mins}분 전"
    hours = mins // 60
    if hours < 24:
        return f"{hours}시간 전"
    return f"{hours // 24}일 전"


def ends_soon(item: dict, at: datetime | None = None, hours: int = 24) -> bool:
    """마감이 hours 시간 안으로 다가왔는가 (마감 정보가 있을 때만)."""
    dt = _parse_dt(item.get("ends_at"))
    if not dt:
        return False
    at = at or BUILD_AT
    return timedelta(0) <= (dt - at) <= timedelta(hours=hours)


def observed_prices(item: dict) -> list[int]:
    """지금까지 관측한 가격의 흐름 (오래된 것 → 현재). 0원·미상은 뺀다."""
    out: list[int] = []
    for _d, p in (item.get("history") or []):
        v = to_int(p)
        if v > 0:
            out.append(v)
    price = to_int(item.get("price"))
    if price > 0 and (not out or out[-1] != price):
        out.append(price)
    return out


def observed_low(item: dict) -> int:
    """지금까지 관측한 최저가 (현재가 포함).

    카드의 '관측 최저' 표기가 쓰는 값이다. 기간을 48시간으로 자른 값이 아니라
    이 상품을 지켜보는 동안 실제로 본 가장 낮은 가격이므로, 가격이 올랐을 때도
    '지금이 최저'라는 오해를 만들지 않는다. 상세 페이지의 '관측 최저'와 같은 기준.
    """
    price = to_int(item.get("price"))
    vals = observed_prices(item)
    low_field = to_int(item.get("low"))
    if low_field > 0:
        vals.append(low_field)
    return min(vals) if vals else price


def observed_drop(item: dict) -> tuple[int, float]:
    """관측한 가격 흐름만으로 계산한 실제 하락분·하락률 (정가 대비 할인율과 별개).

    기준은 '우리가 직접 관측한 최고가'이며 판매처가 준 정가가 아니다. 직전 관측가
    보다 올랐거나(가격이 오른 상품) 관측이 한 점뿐이면 하락이 아니므로 (0, 0.0).
    '가격 하락순' 정렬·TOP 3·평균 하락은 모두 이 값을 쓴다.
    """
    price = to_int(item.get("price"))
    if price <= 0:
        return 0, 0.0
    seq = observed_prices(item)
    uniq: list[int] = []
    for p in seq:
        if not uniq or uniq[-1] != p:
            uniq.append(p)
    if len(uniq) < 2:
        return 0, 0.0
    prev, cur = uniq[-2], uniq[-1]
    if cur > prev:  # 직전 관측가보다 올랐다 → 하락 폭 0
        return 0, 0.0
    high = max([to_int(item.get("high")) or 0] + seq)
    drop = high - cur
    if drop <= 0:
        return 0, 0.0
    return drop, round(drop / high * 100, 1)


# ------------------------------------------------------------------ 추천순
# 기본 화면의 정렬은 '추천순'이다. 세 신호(최근 실제 하락·수집 신선도·가격대
# 가점)를 점수 하나로 합쳐 내림차순으로 세우고, 그 점수를 카드의 data-rec 로
# 같이 내보낸다. 그래야 서버가 그린 카드 순서와 화면의 기본 정렬(JS)이 같은
# 값으로 동작한다(둘이 다른 기준을 쓰면 스크립트를 못 읽는 크롤러만 다른 순서를 본다).
REC_WINDOW_HOURS = 48       # '최근 가격 하락'을 볼 관측 구간
REC_DROP_CAP = 50.0         # 하락률 만점 기준(%). 이보다 더 내려도 점수는 그대로
REC_DROP_POINTS = 100.0     # 하락 신호 최대 점수 (하락률 1%p = 2점)
REC_FRESH_POINTS = 30.0     # 수집 신선도 최대 점수 (방금 수집 30 → 48시간 뒤 0)
REC_CHEAP_MAX = 10000       # '실용 소액 특가' 상한(원)
REC_CHEAP_POINTS = 10.0     # 1만원 이하 가점
REC_UNKNOWN_PRICE = -1.0    # 가격 미상(price <= 0) — 어떤 추천 점수(≥ 0)보다 낮다


def recent_drop(item: dict, at: datetime | None = None,
                hours: int = REC_WINDOW_HOURS) -> tuple[int, float]:
    """최근 hours 시간 안에 실제로 내려간 폭 — 추천 점수의 첫 번째 신호.

    observed_drop 과 같은 규칙(관측 최고가 기준, 최근 관측이 오르면 0)이되,
    '내려간 일이 최근인가'를 본다 — 몇 주 전 가격까지 끌어와 오늘의 하락으로
    치지 않는다. 기준 고가는 최근 구간의 관측치와 그 직전 마지막 관측값(내려가기
    전 가격) 중 가장 높은 값이다.
    가격 미상·관측 한 점뿐·직전 관측보다 오른 상품·내려간 지 hours 시간이 지난
    상품은 (0, 0.0).
    """
    price = to_int(item.get("price"))
    if price <= 0:
        return 0, 0.0
    at = at or BUILD_AT
    cutoff = at - timedelta(hours=hours)
    # history 는 가격이 바뀔 때만 쌓인다 → 마지막 항목의 시각이 그 가격을 처음 본 때다.
    points: list[tuple[datetime, int]] = []
    for d, p in (item.get("history") or []):
        dt, v = _parse_dt(d), to_int(p)
        if v <= 0 or not dt:
            continue
        if not points or points[-1][1] != v:
            points.append((dt, v))
    points.sort(key=lambda t: t[0])
    if points and points[-1][1] == price:
        cur_dt = points[-1][0]
    else:
        # 현재가가 이력에 없으면 이번 수집에서 처음 본 가격이다.
        cur_dt = _parse_dt(item.get("last_seen")) or at
        points.append((cur_dt, price))
    if len(points) < 2:
        return 0, 0.0
    prev = points[-2][1]
    if price > prev:  # 최근 관측이 올랐다 → 하락 아님
        return 0, 0.0
    if cur_dt < cutoff:  # 내려간 것이 hours 시간보다 오래전
        return 0, 0.0
    high = max([v for dt, v in points if dt >= cutoff] + [prev])
    drop = high - price
    if drop <= 0:
        return 0, 0.0
    return drop, round(drop / high * 100, 1)


def rec_score(item: dict, at: datetime | None = None) -> float:
    """추천순 점수 — 클수록 위. 카드의 data-rec 로 그대로 나간다.

      1) 최근 48시간 실제 하락: 관측 최고가 대비 하락률 1%p당 2점, 최대 100점
         (정가 대비 할인율은 쓰지 않고, 가격이 최근에 오른 상품은 0점)
      2) 수집 신선도: 방금 확인한 상품 30점 → 48시간 지나면 0점
      3) 가격대 가점: 0 < price <= 1만원 실용 소액 특가에 10점
         (0원·가격 미상 상품이 이 가점에 걸리지 않도록 하한을 0 초과로 둔다)
    가격 미상(price <= 0) 상품은 -1 로 고정해 항상 맨 뒤에 둔다.
    """
    price = to_int(item.get("price"))
    if price <= 0:
        return REC_UNKNOWN_PRICE
    at = at or BUILD_AT
    _amt, pct = recent_drop(item, at)
    drop_pts = min(pct, REC_DROP_CAP) * (REC_DROP_POINTS / REC_DROP_CAP)
    fresh_pts = 0.0
    dt = _parse_dt(item.get("last_seen"))
    if dt:
        age_h = max(0.0, (at - dt).total_seconds() / 3600.0)
        if age_h < REC_WINDOW_HOURS:
            fresh_pts = (1.0 - age_h / REC_WINDOW_HOURS) * REC_FRESH_POINTS
    cheap_pts = REC_CHEAP_POINTS if price <= REC_CHEAP_MAX else 0.0
    return round(drop_pts + fresh_pts + cheap_pts, 2)


def rec_first(items: list[dict]) -> list[dict]:
    """추천순 — 기본 화면 목록의 순서.

    점수 내림차순. 동점이면 관측 하락분이 큰 상품, 그다음 싼 상품, 그다음 최근
    수집분(최근 수집순을 먼저 세워 두고 안정 정렬하므로 시각 순서가 유지된다).
    화면 JS(`data-rec` → `data-dropamt` → `data-price` → 원래 순서)와 같은 기준.
    """
    return sorted(recent_first(items),
                  key=lambda i: (-rec_score(i), -observed_drop(i)[0],
                                 to_int(i.get("price")) or 10 ** 12))


# ------------------------------------------------------- 카테고리 페이지 문구
# 카테고리 페이지가 홈과 같은 제목·소개를 쓰지 않도록 페이지마다 고유 문구를 둔다.
CAT_SEO: dict[str, dict] = {
    "식품": {
        "lead": "과일·간식·간편식·정육·수산까지, 마트에서 사기 전에 가격을 먼저 비교하세요. 식품은 신선도와 유통기한이 중요하므로 표시 가격과 함께 판매처의 배송 조건을 꼭 확인하세요.",
        "faq": (
            ("식품 특가는 얼마나 자주 바뀌나요?", "식품은 판매처 재고·행사에 따라 가격이 자주 바뀝니다. 득템은 매시간 제휴 API에서 다시 받아 오고, 이 페이지의 확인 시각을 기준으로 가격을 표시합니다."),
            ("식품 가격에 배송비가 포함되어 있나요?", "표시 가격은 상품 가격이며 배송비는 포함되지 않을 수 있습니다. 냉장·냉동 상품은 별도 배송비가 붙는 경우가 많으니 결제 전 판매처에서 총 결제액을 확인하세요."),
        ),
    },
    "뷰티": {
        "lead": "스킨케어·메이크업·헤어·바디 제품을 할인 폭이 큰 순서로 모았습니다. 같은 제품이라도 용량·구성에 따라 단위 가격이 달라지니 함께 비교해 보세요.",
        "faq": (
            ("화장품 정가 할인율을 그대로 믿어도 되나요?", "브랜드 정가는 행사 때 올려 표시되는 경우가 있습니다. 득템은 정가 대신 지금까지 직접 관측한 최고가와 비교한 하락 폭을 함께 보여줍니다."),
            ("뷰티 제품의 유통기한은 어디서 확인하나요?", "표시 가격·재고는 판매처 기준입니다. 제조일·유통기한·사용기한은 판매처 상품 페이지의 상세 정보에서 확인하세요."),
        ),
    },
    "패션": {
        "lead": "의류·신발·잡화 특가를 모았습니다. 사이즈와 소재는 판매처마다 표기가 다를 수 있고, 시즌오프 상품은 교환·반품이 제한되는 경우가 있으니 결제 전 약관을 확인하세요.",
        "faq": (
            ("패션 상품은 교환·반품이 되나요?", "판매처와 상품마다 다릅니다. 특가·시즌오프 상품은 단순 변심 반품이 제한되는 경우가 있으므로 구매 전 판매처의 교환·반품 안내를 확인하세요."),
            ("사이즈 정보는 어디서 보나요?", "득템은 상품명·가격·판매처만 정리합니다. 실제 사이즈표와 실측 정보는 각 판매처 상품 페이지에서 확인하세요."),
        ),
    },
    "디지털": {
        "lead": "노트북·모니터·주변기기부터 생활가전까지 한 이름으로 모았습니다(예전 '가전' 카테고리를 합쳤습니다). 같은 모델이라도 리퍼·병행·정품 여부에 따라 가격과 보증이 달라집니다.",
        "faq": (
            ("가전·디지털은 왜 한 카테고리인가요?", "예전에 '가전'과 '디지털'로 나뉘어 있던 카테고리를 '디지털' 하나로 통일했습니다. 같은 상품이 두 페이지에 중복 노출되지 않게 하기 위해서입니다."),
            ("리퍼·병행 상품도 포함되나요?", "포함될 수 있습니다. 보증 기간과 A/S 주체가 다를 수 있으니 상품명과 판매처의 보증 안내를 확인하세요."),
        ),
    },
    "생활": {
        "lead": "생필품·주방·욕실·세제처럼 자주 사는 물건의 특가를 모았습니다. 대용량·묶음 상품은 100g·100ml당 가격으로 환산해 비교하면 실제로 싼지 판단하기 쉽습니다.",
        "faq": (
            ("생필품은 묶음 구매가 유리한가요?", "항상 그렇지는 않습니다. 용량과 개수를 나눠 단위 가격을 계산하고, 보관 공간과 유통기한도 함께 고려하세요."),
            ("배송비가 따로 붙나요?", "표시 가격은 상품 가격입니다. 묶음·대용량 상품은 배송비가 붙는 경우가 있으니 결제 전 판매처에서 총액을 확인하세요."),
        ),
    },
    "여행": {
        "lead": "호텔·항공권·투어·입장권 특가를 모았습니다. 여행 상품은 날짜·인원·환불 규정에 따라 실제 결제액이 크게 달라지므로 반드시 조건을 확인하세요.",
        "faq": (
            ("여행 상품 가격은 1인 기준인가요?", "상품마다 다릅니다. 1인·1박 기준인지, 세금·수수료가 포함인지 판매처 페이지에서 확인해야 합니다."),
            ("취소·환불은 어떻게 되나요?", "상품별 취소 규정이 다릅니다. 특가 상품은 환불 불가 조건이 붙는 경우가 많으니 결제 전에 확인하세요."),
        ),
    },
    "기타": {
        "lead": "아직 카테고리를 확정하지 못한 특가를 모았습니다. 상품명에 카테고리 단서가 없는 경우가 많아, 사이트는 키워드 규칙으로 계속 분류를 개선하고 있습니다.",
        "faq": (
            ("'기타'에는 어떤 상품이 모이나요?", "상품명에서 카테고리를 판단하기 어려운 상품입니다. 수집원이 카테고리를 주지 않는 경우가 있어 이름의 키워드로 추정하며, 규칙은 계속 보강됩니다."),
            ("상품이 다른 카테고리로 옮겨지는 경우가 있나요?", "분류 규칙이 바뀌면 같은 상품이 다른 카테고리 페이지에 나타날 수 있습니다. 카테고리 페이지 주소는 그대로 유지됩니다."),
        ),
    },
}


def cat_seo(cname: str) -> dict:
    """카테고리 페이지 문구. 정의되지 않은 이름은 일반 문구로."""
    base = CAT_SEO.get(cname)
    if base:
        return base
    return {
        "lead": f"{cname} 카테고리의 특가를 가격이 내려간 순서로 모았습니다. 표시 가격은 수집 시점 기준이며 최종 가격·재고는 판매처에서 확인하세요.",
        "faq": (
            (f"{cname} 특가는 언제 갱신되나요?", "매시간 제휴 API에서 새로 수집하며, 이 페이지의 확인 시각을 기준으로 가격을 표시합니다."),
            ("표시 가격이 실제 결제액과 다른가요?", "수집 시점 기준이라 배송비·쿠폰에 따라 달라질 수 있습니다. 결제 전 판매처에서 최종 금액을 확인하세요."),
        ),
    }



DEAL_MAP: dict[str, str] = {}


def deal_slug(item: dict) -> str:
    key = str(item.get("id") or item.get("name") or "")
    return "deal-" + hashlib.md5(key.encode("utf-8")).hexdigest()[:12] + ".html"


PRICE_CSS = (".reference-price{margin:7px 0 13px;padding:0;border:0;background:none;overflow:hidden}"
 ".reference-line{display:flex;align-items:baseline;gap:7px;row-gap:3px;flex-wrap:wrap;line-height:1.45}"
 ".reference-current{font-size:28px;font-weight:800;letter-spacing:-.7px;color:#151515;white-space:nowrap}"
 ".reference-original{font-size:17px;font-weight:400;color:#99999e;text-decoration-thickness:1px;white-space:nowrap}"
 ".reference-saving{font-size:16px;font-weight:600;color:#e33f43;margin-top:4px;letter-spacing:-.3px}"
 ".reference-note{font-size:11px;line-height:1.5;color:#8a8a8f;margin-top:3px}"
 ".sp{width:96px;height:18px;color:#8C9A91}.sp polyline{fill:none;stroke:currentColor;stroke-width:1.5;vector-effect:non-scaling-stroke}"
 ".chg{display:inline-flex;align-items:center;font-size:11px;font-weight:800;border-radius:5px;padding:1px 5px}"
 ".chg.down{color:#0b6b45;background:#e6f4eb}.chg.up{color:#a8482f;background:#fbeee9}")

DEAL_CSS = (".dwrap{max-width:900px;margin:0 auto;padding:26px 18px 44px}"
 ".dcrumb{font-size:12px;color:#64736b;margin-bottom:16px}.dcrumb a{color:#0b4a3b;font-weight:700}"
 ".dgrid{display:grid;grid-template-columns:300px 1fr;gap:24px;align-items:start}"
 "@media(max-width:640px){.dgrid{grid-template-columns:1fr}}"
 ".dimg{border:1px solid #e1e8e3;border-radius:14px;background:#fff;overflow:hidden;min-height:220px;display:flex;align-items:center;justify-content:center}"
 ".dimg img{max-width:100%;max-height:340px;object-fit:contain}"
 ".dh1{font-size:20px;line-height:1.5;margin:2px 0 10px;letter-spacing:-.3px}"
 ".dcta{display:inline-block;background:#0B4A3B;color:#fff;font-weight:800;padding:13px 20px;border-radius:10px;margin-top:8px;font-size:15px}"
 ".dmeta{font-size:12px;color:#64736b;margin-top:10px}"
 ".dspark{display:flex;align-items:center;gap:8px;margin-top:4px;font-size:11px;color:#64736b}"
 ".dsec{margin-top:28px;border-top:1px solid #e1e8e3;padding-top:16px;font-size:13.5px;line-height:1.75;color:#3d4a43}"
 ".dsec h2{font-size:15px;margin:0 0 8px}"
 ".dsec a{color:#0b4a3b;font-weight:700}"
 ".dfoot{margin-top:32px;border-top:1px solid #e1e8e3;padding-top:12px;font-size:11px;color:#8a948e;line-height:1.8}"
 " .drel{margin:8px 0 0;padding-left:18px}.drel li{margin:5px 0}.drel a{color:#0b4a3b}"
 " .dnote{font-size:12px;line-height:1.7;color:#64736b;margin:0 0 11px}"
 " .lpchips{display:flex;flex-wrap:wrap;gap:8px}"
 " .lpchip{display:inline-flex;align-items:center;gap:6px;background:#fff;border:1px solid #dce5df;border-radius:10px;padding:8px 12px;font-size:12.5px;font-weight:700;color:#0b4a3b;text-decoration:none}"
 " .lpchip:hover{border-color:#0B4A3B;box-shadow:0 4px 10px #133c2c1a}"
 " .dimg{position:relative}"
 ".thumb-fallback{display:none;position:absolute;inset:0;flex-direction:column;gap:7px;align-items:center;justify-content:center;font-size:11px;font-weight:600;color:#8a9990;background:linear-gradient(145deg,#f8fbf9,#eef4f0)}"
 ".tf-icon{width:26px;height:26px;border:1.5px solid #c6d4cb;border-radius:7px;background:radial-gradient(circle at 8px 8px,#c6d4cb 2.2px,transparent 2.6px)}"
 ".img-broken .thumb-fallback{display:flex}.img-broken img{display:none}"
 ".dend{font-size:12px;font-weight:700;color:#a8482f;background:#fbeee9;border-radius:8px;padding:7px 10px;margin-top:9px}"
 ".dended{display:inline-flex;align-items:center;gap:6px;background:#f2f4f3;color:#5c6b63;border-radius:8px;padding:6px 10px;font-size:12px;font-weight:800;margin:2px 0 8px}")


# ------------------------------------------------------- 판매처 비교 (딜 페이지)
_LP_CACHE: list[dict] | None = None
SITE_AFF = "A100711437"

def lp_merchants() -> list[dict]:
    global _LP_CACHE
    if _LP_CACHE is None:
        try:
            d = json.loads((ROOT / "data" / "linkprice.json").read_text(encoding="utf-8"))
            rows = d if isinstance(d, list) else d.get("merchants") or d.get("items") or []
            _LP_CACHE = [m for m in rows if isinstance(m, dict) and m.get("id")]
        except Exception:
            _LP_CACHE = []
    return _LP_CACHE

def merchant_link(m: dict) -> str:
    """제휴몰 추적 링크. 데이터에 링크가 있으면 그대로, 없으면 링크모아 표준 형식."""
    link = str(m.get("link") or "").strip()
    if link.startswith(("http://", "https://")):
        return link
    mid = str(m.get("id") or "").strip()
    return f"https://linkmoa.kr/click.php?m={quote(mid)}&a={SITE_AFF}&l=0000"


def compare_section(item: dict) -> str:
    """딜 페이지 하단 '이 카테고리 제휴몰'.

    예전에는 '판매처 비교'라는 제목 아래 6개 칩이 모두 같은 링크로 연결되고
    커미션 수치까지 노출됐다(운영 계산 오류). 같은 상품을 파는 다른 판매처 목록은
    수집 데이터에 없으므로, 같은 상품 비교로 오해되지 않도록 카테고리 단위
    바로가기로만 안내하고 커미션 정보는 화면에 쓰지 않는다.
    """
    cname = str(item.get("category") or "기타")
    allm = [m for m in lp_merchants() if m.get("id")]
    rows = [m for m in allm if cname[:2] and cname[:2] in str(m.get("cat") or "")]
    # 같은 카테고리 몰이 적으면 여러 품목을 취급하는 종합쇼핑몰로 보충한다.
    if len(rows) < 6:
        seen0 = {str(m["id"]) for m in rows}
        rows += [m for m in allm if m not in rows
                 and "종합쇼핑몰" in str(m.get("cat") or "") and str(m["id"]) not in seen0]
    picked: list[dict] = []
    seen: set[str] = set()
    for m in rows:
        mid = str(m["id"])
        if mid in seen:
            continue
        seen.add(mid)
        picked.append(m)
        if len(picked) >= 6:
            break
    if not picked:
        return ""
    chips = "".join(
        f'<a class="lpchip" href="{ESC(merchant_link(m))}" target="_blank" '
        f'rel="nofollow sponsored noopener" title="{ESC(str(m.get("name") or m["id"]))}">'
        f'{ESC(str(m.get("name") or m["id"]))}</a>'
        for m in picked)
    return (
        '  <section class="dsec"><h2>제휴몰 바로가기</h2>'
        f'<p class="dnote">같은 상품을 파는 다른 판매처의 가격 목록은 제공하지 않습니다. '
        f'아래는 {ESC(cname)} 카테고리와 종합쇼핑몰 제휴처 바로가기이며, 이용·구매 시 운영자가 '
        f'수수료를 받습니다(방문자 결제 가격은 동일).</p>'
        f'<div class="lpchips">{chips}</div></section>\n')

def deal_page(item: dict, base: str, css: str, at: datetime, site_name: str,
              cat_name: str, cat_href: str,
              related: list[tuple[str, str]] | None = None) -> str:
    """상품 1건짜리 랜딩 페이지. 검색 롱테일(상품명 검색) 유입용 — hotdeal.dad /deal/ID 대응."""
    name = str(item.get("name") or "")
    pricing, rate = price_panel(item)
    price = to_int(item.get("price"))
    mall = plat_label(item)
    ls = str(item.get("last_seen") or "")
    seen = ((ls[5:10].replace("-", ".") + " ") if len(ls) >= 16 else "") + (ls[11:16] or at.strftime("%H:%M"))
    rel = rel_time(ls, at)
    short = name if len(name) <= 38 else name[:37] + "…"
    title = f"{short} 특가 — {site_name}"
    if price > 0:
        # '85.7% 할인'만 쓰면 무엇 대비인지 모호하다 — 판매처 정가 대비임을 밝힌다(타 판매처 비교 아님).
        desc = (f"{short} {won(price)}원" + (f"(정가 대비 {rate:g}% 할인)" if rate else "")
                + f" · {mall} — 가격 이력은 {site_name}")
    else:
        # 가격 미상 상품의 메타 설명에 '0원'이 나가지 않게 한다
        desc = f"{short} 특가 · {mall} — 판매처에서 가격 확인, 가격 이력은 {site_name}"
    if len(desc) > 80:
        desc = desc[:79] + "…"
    img = str(item.get("image") or "")
    has_img = img.startswith(("http://", "https://", "data:image/"))
    og_img = img if img.startswith("https://") else base + "assets/og-cover.png"
    url = str(item.get("url") or base)
    canon = base + deal_slug(item)
    low = to_int(item.get("low")) or price
    high = to_int(item.get("high")) or to_int(item.get("base_price")) or price
    chg = change_badge(item)
    # Search Console: offers/review/aggregateRating 이 없는 Product 는 오류다.
    # 가격 미상(0원) 상품은 Product 스키마를 넣지 않고 BreadcrumbList 만 내보낸다.
    ld_nodes: list[dict] = []
    if price > 0:
        product_ld: dict = {"@type": "Product", "name": name, "url": canon}
        if og_img.startswith("https://"):
            product_ld["image"] = [og_img]
        product_ld["offers"] = {"@type": "Offer", "price": str(price), "priceCurrency": "KRW",
                                "availability": "https://schema.org/InStock", "url": url}
        ld_nodes.append(product_ld)
    ld_nodes.append(_breadcrumb_ld(base, [(site_name + " 홈", base),
                                          (f"{cat_name} 핫딜", base + cat_href if cat_href else ""),
                                          (short, canon)]))
    ld = {"@context": "https://schema.org", "@graph": ld_nodes}
    ld_s = json.dumps(ld, ensure_ascii=False).replace("</", "<\\/")
    orig = to_int(item.get("original_price")) or (to_int(item.get("base_price")) if item.get("source") == "adpick_sdk" else 0)
    if price <= 0:
        why = "이 상품은 수집 시점에 판매처 가격이 확인되지 않았습니다. 판매처 상품 페이지에서 현재 가격을 확인해 주세요."
    elif orig > price:
        why = f"이 상품의 현재가는 <b>{won(price)}원</b>이며 정가 {won(orig)}원 대비 {rate:g}% 내려간 시점입니다."
    else:
        why = f"이 상품의 현재가는 <b>{won(price)}원</b>이며, 지금까지 관측한 가장 낮은 가격은 {won(low)}원입니다."
    # 가격 이력이 없는(0원) 상품은 '관측 최저 0원 · 최고 0원'을 쓰지 않는다
    price_note = (f"관측 최저 {won(low)}원 · 최고 {won(high)}원" if low > 0 and high > 0
                  else "가격 이력은 판매처에서 확인")
    rel_html = ""
    if related:
        rows = "".join(f'<li><a href="{ESC(u)}">{ESC(n)}</a></li>' for n, u in related)
        rel_html = ('  <section class="dsec"><h2>지금 많이 내려간 다른 특가</h2>'
                    f'<ul class="drel">{rows}</ul></section>\n')
    rel_html = compare_section(item) + rel_html
    end_html = ""
    if ends_soon(item, at, hours=72) and item.get("ends_label"):
        end_html = f'<div class="dend">마감 {ESC(item.get("ends_label"))} — 지나면 판매처에서 내려갈 수 있습니다</div>'
    return f"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{ESC(title)}</title>
<meta name="description" content="{ESC(desc)}">
<link rel="canonical" href="{ESC(canon)}">
<meta name="robots" content="index,follow,max-image-preview:large">
<meta name="theme-color" content="#0B4A3B">
<link rel="icon" type="image/svg+xml" href="favicon.svg">
<meta property="og:title" content="{ESC(title)}">
<meta property="og:description" content="{ESC(desc)}">
<meta property="og:type" content="product">
<meta property="og:url" content="{ESC(canon)}">
<meta property="og:site_name" content="{ESC(site_name)}">
<meta property="og:locale" content="ko_KR">
<meta property="og:image" content="{ESC(og_img)}">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="{ESC(title)}">
<meta name="twitter:description" content="{ESC(desc)}">
<meta name="twitter:image" content="{ESC(og_img)}">
<script type="application/ld+json">{ld_s}</script>
{GA_SNIPPET}
<meta name="google-site-verification" content="zXdcn_uuIMezFVBJylEO6_gY6u99-Y6v-V8RSkiqMLI">
<meta name="naver-site-verification" content="df82cb86277613c4417d81f0bc88b224831c542a">
<link href="https://cdn.jsdelivr.net/gh/orioncactus/pretendard@v1.3.9/dist/web/variable/pretendardvariable-dynamic-subset.min.css" rel="stylesheet">
<style>
{css}
{PRICE_CSS}
{DEAL_CSS}
</style>
</head>
<body>
<div class="topbar"><div class="wrap"><p><span>이 페이지는 <b>쿠팡파트너스·애드픽·링크프라이스 제휴 링크</b>를 포함하며, 구매 발생 시 운영자가 일정액의 수수료를 받습니다. 표시 가격은 수집 시점 기준입니다.</span></p></div></div>
<main class="dwrap">
  <nav class="dcrumb"><a href="/">{ESC(site_name)} 홈</a> › <a href="{ESC(cat_href)}">{ESC(cat_name)} 핫딜</a></nav>
  <div class="dgrid">
    <div class="dimg{' img-broken' if not has_img else ''}"><span class="thumb-fallback" aria-hidden="true"><span class="tf-icon"></span>이미지 준비 중</span>{f'<img src="{ESC(img)}" alt="{ESC(name)}" referrerpolicy="no-referrer" onerror="this.parentNode.classList.add(&quot;img-broken&quot;)">' if has_img else ''}</div>
    <div>
      <h1 class="dh1">{ESC(name)}</h1>
      {pricing}
      <div class="dspark">{spark(item.get("history"))} {chg} <span>{price_note}</span></div>
      <a class="dcta" href="{ESC(url)}" target="_blank" rel="nofollow sponsored noopener">판매처에서 가격 확인하기 →</a>
      {end_html}
      <div class="dmeta">{ESC(mall)} · {rel + ' · ' if rel else ''}{seen} KST 확인 · 카테고리 {ESC(cat_name)} · 가격·재고는 판매처에서 확인하세요</div>
    </div>
  </div>
  <section class="dsec">
    <h2>{ESC(short)} — 지금 얼마까지 내려왔나?</h2>
    <p>{ESC(site_name)}은 쿠팡 골드박스와 11번가·SSG·CJ ONSTYLE·알리익스프레스 등 제휴몰의 <b>핫딜·특가</b>를 매시간 자동 수집합니다. {why}</p>
    <p>가격은 수집 시점 기준이며 이후 변동될 수 있습니다. <a href="/">오늘의 핫딜 전체 보기</a> · <a href="{ESC(cat_href)}">{ESC(cat_name)} 핫딜 모아보기</a></p>
  </section>
{rel_html}  <div class="dfoot">상품 링크는 제휴 링크이며 구매 시 운영자가 수수료를 받습니다(판매처 부담 — 방문자 결제가는 동일).<br>
  사업자등록번호 441-06-03229 · 통신판매업신고 제2026-경기시흥-2097호 · 상호 프로다팜 · 대표 김두원 · 문의 k.doowon@gmail.com<br>
  <a href="privacy.html">개인정보처리방침</a> · <a href="terms.html">이용약관</a></div>
</main>
</body>
</html>
"""


def ended_page(rec: dict, base: str, css: str, at: datetime, site_name: str,
               cat_href: str, related: list[tuple[str, str]] | None = None) -> str:
    """수집에서 빠진(=판매가 끝난) 상품 페이지.

    예전 빌드는 이런 페이지를 바로 지워 404가 됐다. 그러면 검색으로 들어온 방문자도
    잃고 색인도 끊긴다. 대신 '종료' 상태를 남기고 지금 뜬 특가로 안내한다.
    (noindex,follow — 내용이 더 이상 특가가 아니므로 색인은 하지 않고 링크만 따라가게)
    """
    name = str(rec.get("name") or "")
    short = name if len(name) <= 38 else name[:37] + "…"
    cat_name = str(rec.get("category") or "기타")
    canon = base + str(rec.get("slug") or "")
    last = str(rec.get("last_seen") or "")
    seen = (last[5:10].replace("-", ".") + " " + last[11:16]) if len(last) >= 16 else ""
    price = to_int(rec.get("price"))
    img = str(rec.get("image") or "")
    has_img = img.startswith(("http://", "https://", "data:image/"))
    title = f"판매 종료 — {short} — {site_name}"
    desc = f"{short} 특가가 종료되었습니다. 지금 뜬 비슷한 특가를 {site_name}에서 확인하세요."
    ld = {"@context": "https://schema.org",
          "@graph": [_breadcrumb_ld(base, [(site_name + " 홈", base),
                                           (f"{cat_name} 핫딜", base + cat_href if cat_href else ""),
                                           (short, canon)])]}
    ld_s = json.dumps(ld, ensure_ascii=False).replace("</", "<\\/")
    rel_html = ""
    if related:
        rows = "".join(f'<li><a href="{ESC(u)}">{ESC(n)}</a></li>' for n, u in related)
        rel_html = ('  <section class="dsec"><h2>지금 뜬 비슷한 특가</h2>'
                    f'<ul class="drel">{rows}</ul></section>\n')
    return f"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{ESC(title)}</title>
<meta name="description" content="{ESC(desc)}">
<link rel="canonical" href="{ESC(canon)}">
<meta name="robots" content="noindex,follow">
<meta name="theme-color" content="#0B4A3B">
<link rel="icon" type="image/svg+xml" href="favicon.svg">
<meta property="og:title" content="{ESC(title)}">
<meta property="og:description" content="{ESC(desc)}">
<meta property="og:type" content="website">
<meta property="og:url" content="{ESC(canon)}">
<meta property="og:site_name" content="{ESC(site_name)}">
<meta property="og:locale" content="ko_KR">
<meta property="og:image" content="{ESC(base)}assets/og-cover.png">
{GA_SNIPPET}
<link href="https://cdn.jsdelivr.net/gh/orioncactus/pretendard@v1.3.9/dist/web/variable/pretendardvariable-dynamic-subset.min.css" rel="stylesheet">
<script type="application/ld+json">{ld_s}</script>
<style>
{css}
{PRICE_CSS}
{DEAL_CSS}
.dended{{display:inline-flex;align-items:center;gap:6px;background:#f2f4f3;color:#5c6b63;border-radius:8px;padding:6px 10px;font-size:12px;font-weight:800;margin-top:10px}}
</style>
</head>
<body>
<div class="topbar"><div class="wrap"><p><span>이 페이지는 종료된 특가를 보관한 페이지입니다. 표시 가격은 마지막으로 확인한 시점 기준입니다.</span></p></div></div>
<main class="dwrap">
  <nav class="dcrumb"><a href="/">{ESC(site_name)} 홈</a> › <a href="{ESC(cat_href)}">{ESC(cat_name)} 핫딜</a></nav>
  <div class="dgrid">
    <div class="dimg{' img-broken' if not has_img else ''}"><span class="thumb-fallback" aria-hidden="true"><span class="tf-icon"></span>이미지 없음</span>{f'<img src="{ESC(img)}" alt="{ESC(name)}" referrerpolicy="no-referrer" onerror="this.parentNode.classList.add(&quot;img-broken&quot;)">' if has_img else ''}</div>
    <div>
      <div class="dended">판매 종료</div>
      <h1 class="dh1">{ESC(name)}</h1>
      <div class="reference-price"><div class="reference-line"><span class="reference-current num">{won(price)+'원' if price else '가격 미확인'}</span></div>
      <div class="reference-note">마지막 확인 {ESC(seen or '기록 없음')} KST</div></div>
      <p class="dmeta">이 특가는 수집 목록에서 내려갔습니다. 판매처에서 다시 판매되거나 가격이 바뀌었을 수 있으니 아래에서 현재 상태를 확인하세요.</p>
      {f'<a class="dcta" href="{ESC(str(rec.get("url") or ""))}" target="_blank" rel="nofollow sponsored noopener">판매처에서 현재 가격 확인 →</a>' if str(rec.get('url') or '').startswith('http') else ''}
      <div class="dmeta"><a href="{ESC(cat_href)}">{ESC(cat_name)} 핫딜 모아보기</a> · <a href="/">오늘의 특가 전체 보기</a></div>
    </div>
  </div>
{rel_html}  <div class="dfoot">이 페이지는 종료된 특가의 기록입니다. 사업자등록번호 441-06-03229 · 통신판매업신고 제2026-경기시흥-2097호 · 상호 프로다팜 · 대표 김두원 · 문의 k.doowon@gmail.com<br>
  <a href="privacy.html">개인정보처리방침</a> · <a href="terms.html">이용약관</a></div>
</main>
</body>
</html>
"""


def guide_page(base: str, css: str, at: datetime, site_name: str, cat_href_map: dict) -> str:
    """정적 콘텐츠 페이지: 정보성 롱테일 검색(핫딜 잘 사는 법 등) 유입용."""
    title = "핫딜·특가 쇼핑 가이드 — 잘 사는 법"
    desc = "핫딜·특가 놓치지 않는 법 — 골드박스 활용, 할인율 구별법, 결제 전 체크리스트 정리."
    cat_links = " · ".join(
        f'<a href="{ESC(u)}">{ESC(c)} 핫딜</a>' for c, u in sorted(cat_href_map.items())
    )
    return f"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{ESC(title)} — {ESC(site_name)}</title>
<meta name="description" content="{ESC(desc)}">
<link rel="canonical" href="{ESC(base)}guide.html">
<meta name="robots" content="index,follow,max-image-preview:large">
<meta name="theme-color" content="#0B4A3B">
<link rel="icon" type="image/svg+xml" href="favicon.svg">
<meta property="og:title" content="{ESC(title)}">
<meta property="og:description" content="{ESC(desc)}">
<meta property="og:type" content="article">
<meta property="og:url" content="{ESC(base)}guide.html">
<meta property="og:site_name" content="{ESC(site_name)}">
<meta property="og:locale" content="ko_KR">
<meta property="og:image" content="{ESC(base)}assets/og-cover.png">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="{ESC(title)}">
<meta name="twitter:description" content="{ESC(desc)}">
{GA_SNIPPET}
<meta name="google-site-verification" content="zXdcn_uuIMezFVBJylEO6_gY6u99-Y6v-V8RSkiqMLI">
<meta name="naver-site-verification" content="df82cb86277613c4417d81f0bc88b224831c542a">
<link href="https://cdn.jsdelivr.net/gh/orioncactus/pretendard@v1.3.9/dist/web/variable/pretendardvariable-dynamic-subset.min.css" rel="stylesheet">
<style>
{css}
{DEAL_CSS}
.gd{{max-width:760px;margin:0 auto;padding:26px 18px 44px;font-size:14px;line-height:1.85;color:#26332c}}
.gd h1{{font-size:24px;letter-spacing:-.4px;margin:6px 0 4px}}
.gd .up{{font-size:12px;color:#8a948e;margin-bottom:20px}}
.gd h2{{font-size:17px;margin:26px 0 8px}}
.gd ul{{padding-left:20px;margin:8px 0}}
.gd li{{margin:5px 0}}
.gd a{{color:#0b4a3b;font-weight:700}}
.gd .cta{{display:inline-block;background:#0B4A3B;color:#fff;font-weight:800;padding:12px 18px;border-radius:10px;margin:10px 0;font-size:14px}}
.gfoot{{margin-top:34px;border-top:1px solid #e1e8e3;padding-top:12px;font-size:11px;color:#8a948e;line-height:1.8}}
</style>
</head>
<body>
<div class="topbar"><div class="wrap"><p><span>이 페이지의 판매처 링크 중 일부는 <b>제휴 링크</b>이며, 구매 발생 시 운영자가 일정액의 수수료를 받습니다.</span></p></div></div>
<main class="gd">
  <nav class="dcrumb"><a href="/">득템 홈</a> › 쇼핑 가이드</nav>
  <h1>핫딜·특가 쇼핑 가이드 — 잘 사는 법</h1>
  <div class="up">{at.strftime('%Y.%m.%d')} 기준 · {ESC(site_name)} 정리</div>

  <h2>핫딜은 어디서 터지나?</h2>
  <p>국내에서 규모가 큰 핫딜은 크게 세 곳에서 나옵니다. 첫째, <b>쿠팡 골드박스</b> — 매일 자정에 오늘의 특가로 갈아끼워지고 인기 품목은 오전~낮 사이에 소진되는 경우가 많습니다. 둘째, <b>11번가·SSG·CJ ONSTYLE 같은 제휴몰의 기획전</b> — 시즌 전환(환절기·명절·블랙프라이데이) 직전에 폭이 큰 딜이 몰립니다. 셋째, <b>브랜드 공식몰의 시즌아웃·리퍼 세일</b> — 수량이 적지만 정가 대비 하락폭이 가장 큽니다. 득템은 이 중 제휴 API로 연결된 곳을 매시간 자동 수집해, 가격이 크게 내려간 순서로 정리해 드립니다.</p>

  <h2>할인율, 왜 조심해야 하나</h2>
  <p>판매자가 표시하는 "정가"는 행사 기간에 맞춰 올려진 경우가 있습니다. 그래서 <b>같은 30% 할인이라도 실제 폭은 다를 수 있습니다</b>. 득템은 판매처가 준 정가 대신 <b>우리가 직접 관측한 최고가</b>를 기준으로 하락폭을 계산해, 마케팅용 할인율과 실제 하락을 구분해 보여줍니다. 상품마다 붙어 있는 스파크라인과 관측 최저·최고가가 그 근거입니다.</p>

  <h2>결제 전 체크리스트</h2>
  <ul>
    <li><b>배송비 포함 총액</b>으로 비교 — 무료배송 표기와 최종 결제액은 다를 수 있습니다.</li>
    <li><b>카드 할인·쿠폰 중복</b> — 판매처 결제 단계에서 추가로 내려가는지 확인하면 더 싸질 때가 많습니다.</li>
    <li><b>가격·재고 변동</b> — 핫딜은 시간 단위로 사라집니다. 득템의 표시 가격은 수집 시점 기준이며, 최종가는 판매처 페이지가 기준입니다.</li>
    <li><b>반품·A/S 조건</b> — 특가 상품은 단순 변심 반품이 제한되는 경우가 있습니다.</li>
  </ul>

  <h2>카테고리별 특가 보기</h2>
  <p>{cat_links}</p>
  <a class="cta" href="/">오늘의 핫딜 전체 보기 →</a>

  <div class="gfoot">이 페이지의 판매처 링크는 제휴 링크이며 구매 시 운영자가 수수료를 받습니다(판매처 부담 — 방문자 결제가는 동일).<br>
  사업자등록번호 441-06-03229 · 상호 프로다팜 · 대표 김두원 · 문의 k.doowon@gmail.com</div>
</main>
</body>
</html>
"""



def partners_section() -> str:
    """링크프라이스 승인 머천트(data/linkprice.json) → 로고 타일형 제휴몰 섹션."""
    try:
        rows = json.loads((ROOT / "data" / "linkprice.json").read_text(encoding="utf-8"))
    except Exception:
        rows = []
    order = ["여행/티켓", "종합쇼핑몰", "가전/디지털/IT", "패션", "식품", "뷰티", "도서/문화", "금융", "생활/인테리어", "유아/아동", "교육", "건강", "기타"]
    cats: dict[str, list[dict]] = {}
    for r in rows:
        cats.setdefault(r.get("cat") or "기타", []).append(r)

    def tile(m: dict) -> str:
        name = str(m.get("name") or "")
        site = str(m.get("site") or "")
        dom = ""
        mm = re.match(r"https?://([^/]+)", site)
        if mm:
            dom = mm.group(1).replace("www.", "")
        initial = name[:1] if name else "?"
        # 커미션 수치(운영자 수익 정보)는 방문자 화면에 쓰지 않는다. 데이터에는 남겨 둔다.
        logo = ""
        if dom:
            logo = "https://www.google.com/s2/favicons?domain=" + dom + "&sz=64"
        if not logo:
            return ('<a class="lpchip" href="' + ESC(m["link"]) + '" target="_blank" rel="nofollow sponsored noopener" title="' + ESC(name) + '">'
                    '<span class="lplogo"><span class="lplogo-f">' + ESC(initial) + '</span></span>'
                    '<span class="lpnm">' + ESC(name) + '</span></a>')
        onerr = "this.style.display='none';this.nextElementSibling.style.display='flex'"
        return ('<a class="lpchip" href="' + ESC(m["link"]) + '" target="_blank" rel="nofollow sponsored noopener" title="' + ESC(name) + '">'
                '<span class="lplogo"><img src="' + ESC(logo) + '" alt="' + ESC(name) + '" loading="lazy" decoding="async" '
                'referrerpolicy="no-referrer" onerror="' + onerr + '">'
                '<span class="lplogo-f" style="display:none">' + ESC(initial) + '</span></span>'
                '<span class="lpnm">' + ESC(name) + '</span></a>')

    blocks = []
    for c in order:
        items = cats.get(c)
        if not items:
            continue
        tiles = "".join(tile(m) for m in items)
        blocks.append(f'<div class="lprow"><h4>{ESC(c)} <span>{len(items)}개</span></h4><div class="lpchips">{tiles}</div></div>')
    if not blocks:
        return ""
    return ('<section class="lpsec" id="partners"><div class="eyebrow"><span class="pip"></span>Partners</div>'
            f'<h2>제휴몰 바로가기 <span class="lpcnt">{len(rows)}개</span></h2>'
            '<p class="lpdesc">링크프라이스를 통해 공식 제휴 중인 쇼핑몰·여행 플랫폼입니다. 로고를 누르면 각 판매처로 바로 이동하며, 이용·구매 발생 시 운영자가 수수료를 받습니다(방문자 결제 가격은 동일).</p>'
            + "".join(blocks)
            + '<button class="lpmore" id="lpMore" type="button">전체 제휴몰 펼치기 ▼</button></section>')


# ------------------------------------------------------- 데이터 품질 (가격 격리·중복 제거)
UNIT_PAT = re.compile(r"개당|입당|포당|kg당|g당|ml당|L당|골라\s*담기|리필|교체용|구성품|세트구성")

def price_ok(item: dict) -> tuple[bool, str]:
    """비현실적 가격·단위가격 상품 격리. (통과여부, 사유) 반환."""
    price = to_int(item.get("price"))
    name = str(item.get("name") or "")
    if item.get("manual") and not price:
        return True, ""  # 가격미확인 수동등록은 통과
    if 0 < price < 1000:
        return False, f"하한미달({price}원<1000원)"
    if UNIT_PAT.search(name):
        return False, "단위가격/골라담기 패턴"
    orig = to_int(item.get("original_price")) or to_int(item.get("base_price"))
    if price > 0 and orig > price * 20:
        return False, f"비정상할인율(정가{orig} vs {price})"
    return True, ""

def norm_key(name: str) -> str:
    s2 = re.sub(r"\([^)]*\)|\[[^\]]*\]|【[^】]*】", " ", str(name or ""))
    s2 = re.sub(r"[^\w가-힣]+", "", s2).lower()
    return s2[:40]

def dedup(items: list[dict]) -> tuple[list[dict], list[dict]]:
    """같은 상품(정규명 기준) 1건만 생존. 우선: 고정 > 낮은가격 > 이력 많음."""
    groups: dict[str, list[dict]] = {}
    for it in items:
        groups.setdefault(norm_key(it.get("name")), []).append(it)
    kept, removed = [], []
    for rows in groups.values():
        if len(rows) == 1:
            kept.append(rows[0])
            continue
        best = max(rows, key=lambda r: (bool(r.get("pinned")), -to_int(r.get("price")), len(r.get("history") or [])))
        kept.append(best)
        removed.extend(r for r in rows if r is not best)
    return kept, removed

def card(item: dict, eager: bool = False, hot: bool = False, top3: bool = False) -> str:
    badge, sub = label_for(item)
    plat = item.get("platform") or "coupang"
    pcls = plat if plat in PLAT_CLASS else "other"
    pname = plat_label(item)
    pkey = plat_key(item)
    ls = str(item.get("last_seen") or "")
    seen = (ls[5:10].replace("-", ".") + " " + ls[11:16]) if len(ls) >= 16 else ""
    rel = rel_time(item.get("last_seen"))
    flags = []
    today_str = BUILD_AT.strftime("%Y-%m-%d")
    if (item.get("last_seen") or "")[:10] == today_str:
        flags.append('<span class="fresh">오늘 업데이트</span>')
    if item.get("rocket"):
        flags.append('<span class="ship">로켓배송</span>')
    if item.get("free_shipping"):
        flags.append("<span>무료배송</span>")
    if ends_soon(item):
        flags.append('<span class="endsoon">마감 임박</span>')
    # 상대시간을 먼저 보여주고, 정확한 수집 시각은 title 로 남긴다.
    when = f"{rel} 확인" if rel else f"{seen} 확인"
    flags.append(f'<span class="mono" title="{ESC(seen)} KST 확인">{ESC(when)}</span>')
    meta = '<span class="sepdot"></span>'.join(flags)
    # 상세 링크는 카드 본문(<a class="card-link">) 밖, 카드 하단 줄에 둔다.
    # <a> 안에 <a> 를 넣으면 HTML 파서가 바깥 링크를 먼저 닫아 버려(중첩 앵커 금지)
    # 카드 DOM 이 뒤집히고, 모바일에서 '48시간 최저'와 배지가 겹쳐 보였다.
    dh = DEAL_MAP.get(str(item.get("id") or ""))
    foot = f'<div class="cardfoot"><a class="deallink" href="{ESC(dh)}">상세·가격이력</a></div>' if dh else ""

    pricing, sale_rate = price_panel(item)
    # 정가 대비 할인율(sale_rate)과 관측 하락률(drop_pct)은 다른 값이다.
    # 배지에는 '정가 대비'임을 밝힌 할인율만, data-drop 정렬 키와 data-rec 점수에는
    # 우리가 직접 관측한 하락만 넣는다.
    drop_amt, drop_pct = observed_drop(item)
    rec = rec_score(item)
    sale_badge = (f'<span class="reference-badge num" title="판매처가 제공한 정가 대비">{sale_rate:g}% 특가</span>'
                  if sale_rate else "")
    hot_badge = '<span class="hotbadge num">HOT</span>' if hot else ""
    low_obs = observed_low(item)
    obs_n = len(observed_prices(item))
    # 현재가가 지금까지 관측한 최저가일 때만 강조한다(관측이 하나뿐이면 강조하지 않음).
    at_low = to_int(item.get("price")) > 0 and to_int(item.get("price")) <= low_obs
    low_ok = at_low and obs_n >= 2
    if at_low:
        low_text = f'{won(low_obs)}원 관측 최저'
        low_title = "지금까지 우리가 관측한 가장 낮은 가격입니다."
    else:
        # 가격이 올랐을 때 현재가를 '최저'로 보여주지 않는다 — 관측된 더 낮은 가격을 밝힌다.
        low_text = f'관측 최저 {won(low_obs)}원'
        low_title = "지금까지 우리가 관측한 가장 낮은 가격 — 현재가는 이보다 높습니다."
    if item.get("manual"):
        tail = item.get("ends_label") or "직접 확인"
        notes = public_memo(item.get("memo")) or "직접 등록한 특가"
        sparkrow = (
            '<div class="sparkrow"><span class="manualnote">'
            f'{ESC(notes)}</span>'
            f'<span class="sparklab">{ESC(tail)}</span></div>'
        )
    elif to_int(item.get("price")) > 0:
        sparkrow = (
            '<div class="sparkrow">'
            f'{spark(item.get("history"))}'
            f'{change_badge(item)}'
            f'<span class="sparklab{"" if not low_ok else " lowlab"}" title="{ESC(low_title)}">{low_text}</span>'
            '</div>'
        )
    else:
        # 가격 미상 상품에 '0원 48시간 최저'가 뜨지 않게 한다
        sparkrow = '<div class="sparkrow"><span class="manualnote">가격은 판매처에서 확인</span></div>'
    image_url = img_src(item.get("image")).strip()
    has_image = bool(image_url) and image_url.startswith(("http://", "https://", "data:image/"))
    if has_image:
        image_attrs = f'src="{image_url}" loading="eager"' if eager else f'data-src="{image_url}" class="preload-image"'
        img_html = f'<img {image_attrs} alt="{ESC(item["name"])}" decoding="async" referrerpolicy="no-referrer">'
        fallback = '' if eager else f'<noscript><img src="{image_url}" alt="{ESC(item["name"])}" loading="lazy" decoding="async"></noscript>'
        thumb_class = "thumb banner-thumb" if item.get("image_kind") == "affiliate_banner" else "thumb"
    else:
        # 이미지 주소가 아예 없으면 빈 <img> 를 만들지 않고 대체 표시를 바로 보여준다
        img_html, fallback = "", ""
        thumb_class = ("thumb banner-thumb" if item.get("image_kind") == "affiliate_banner" else "thumb") + " img-broken"
    return f"""      <article class="card" data-cat="{ESC(item.get('category'))}" data-price="{item['price']}" data-rec="{rec:g}" data-drop="{drop_pct:g}" data-dropamt="{drop_amt}" data-sale="{sale_rate:g}" data-ts="{ESC(item.get('last_seen'))}" data-plat="{ESC(pkey)}"{' data-top3="1" style="display:none"' if top3 else ''}>
        <a class="card-link" href="{ESC(item.get('url'))}" target="_blank" rel="nofollow sponsored noopener" aria-label="{ESC(item['name'])}">
          <div class="{thumb_class}">
            <span class="thumb-fallback" aria-hidden="true"><span class="tf-icon"></span>이미지 준비 중</span>
            {img_html}{fallback}
            <span class="pbadge {pcls}"><i></i>{pname}</span>
            {sale_badge}{hot_badge}
          </div>
          <div class="cbody">
            <p class="ctitle">{ESC(item['name'])}</p>
            {pricing}
            <div class="meta">{meta}</div>
            {sparkrow}
          </div>
        </a>
        {foot}
        <button class="sharebtn" type="button" aria-label="이 상품 공유"
          data-share-name="{ESC(item['name'])}" data-share-url="{ESC(item.get('url'))}"
          data-share-price="{display_price(item)}">
          <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 16V4M12 4L7 9M12 4l5 5"/><path d="M5 14v5a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1v-5"/></svg>
        </button>
      </article>"""


def hero(item: dict) -> str:
    pricing, rate = price_panel(item)
    sale_badge = (f'<span class="reference-badge num" title="판매처가 제공한 정가 대비">{rate:g}% 특가</span>'
                  if rate else "")
    platform = item.get("platform_label") or PLAT_NAMES.get(item.get("platform"), "특가")
    return f"""<a class="feature" href="{ESC(item.get('url'))}" target="_blank" rel="nofollow sponsored noopener">
      <div class="ftop"><span class="feature-kicker">오늘 눈여겨볼 특가</span><span class="feature-platform">{ESC(platform)}</span></div>
      <div class="fimg"><span class="thumb-fallback" aria-hidden="true"><span class="tf-icon"></span>이미지 준비 중</span>{sale_badge}<img src="{img_src(item.get('image'))}" alt="{ESC(item['name'])}" loading="eager" fetchpriority="high" decoding="async" referrerpolicy="no-referrer"></div>
      <p class="ftitle">{ESC(item['name'])}</p>
      {pricing}
      <div class="feature-action">판매처에서 상품 확인 <span aria-hidden="true">→</span></div>
    </a>"""


def rank_groups(items: list[dict]) -> list[tuple[str, list[dict]]]:
    """TOP 3 섹션의 대상: 실제로 우리가 본 가격이 내려간 상품만, 카테고리별 최대 3건.

    정가 대비 할인율이 큰 상품이라도 그 가격이 오른 상품이면 여기에 올리지 않는다
    ('많이 내려간'이라 적어 놓고 안 내려간 상품을 보여주면 안 된다). 내려간 상품이
    있는 카테고리 중 수집량이 많은 순으로 3곳까지만.
    """
    groups: dict[str, list[dict]] = {}
    for it in items:
        if observed_drop(it)[0] <= 0:
            continue
        groups.setdefault(it.get("category") or "기타", []).append(it)
    top = sorted(groups.items(), key=lambda kv: (-len(kv[1]), kv[0]))[:3]
    return [(cat, sorted(rows, key=lambda x: (-observed_drop(x)[1], -observed_drop(x)[0],
                                             (x.get("price") or float("inf"))))[:3])
            for cat, rows in top]


def top_rank_ids(items: list[dict]) -> set[str]:
    """TOP 3 섹션에 오르는 상품 id — 기본 화면의 본 목록에서는 중복을 뺀다."""
    return {str(r.get("id")) for _cat, rows in rank_groups(items) for r in rows if r.get("id")}


def list_card_count(items: list[dict], rank_ids: set[str]) -> int:
    """기본 화면의 본 목록에 실제로 보이는 카드 수.

    TOP 3 섹션에 오른 상품은 기본 화면 목록에서 빠지므로, 섹션 제목에 전체 건수를
    그대로 쓰면 '67건' 아래에 카드가 58장만 보이는 것처럼 어긋난다. 서버 렌더 값도
    화면과 같은 규칙으로 센다. (전체 건수는 따로 표기한다)
    """
    return sum(1 for i in items if str(i.get("id")) not in rank_ids)


def ranks(items: list[dict]) -> str:
    cols = []
    def rank_drop(r):
        amt, pct = observed_drop(r)
        if amt <= 0:
            return ""
        title = f"관측 최고가 {won(to_int(r.get('high')))}원 → 현재 {won(to_int(r.get('price')))}원"
        return f'<span class="rp-drop" title="{ESC(title)}">▼{pct:g}%</span>'
    for cat, rows in rank_groups(items):
        body = "".join(
            f"""<a class="rrow" href="{ESC(r.get('url'))}" target="_blank" rel="nofollow sponsored noopener">
            <span class="rk">{n+1}</span><img src="{img_src(r.get('image'))}" alt="" loading="lazy" decoding="async">
            <div><div class="rt">{ESC(r['name'])}</div>
            <div class="rp num">{display_price(r)} {rank_drop(r)}</div></div></a>"""
            for n, r in enumerate(rows)
        )
        cols.append(f'<div class="rankcol"><h3>{ESC(cat)} <span>TOP 3</span></h3>{body}</div>')
    return "".join(cols)



FAQS: list[tuple[str, str]] = [
    ("득템은 핫딜·특가를 어떻게 모으나요?",
     "쿠팡 골드박스와 애드픽 제휴몰(11번가·이유몰·CJ ONSTYLE·SSG·보리보리·알리익스프레스 등)의 공식 제휴 API를 통해 매시간 자동으로 수집합니다. 기본은 최근 48시간 실제 하락·수집 신선도·1만원 이하 실용 특가를 함께 본 추천순이고, 최근 수집순·낮은 가격순·가격 하락순으로 다시 정렬해 볼 수 있습니다."),
    ("표시된 가격이 실제 결제 금액과 다를 수 있나요?",
     "가능합니다. 표시 가격은 수집 시점 기준이며 이후 변동될 수 있으므로, 결제 전에 각 판매처 상품 페이지에서 최종 가격을 확인하세요."),
    ("회원가입이나 개인정보 입력이 필요한가요?",
     "필요 없습니다. 득템은 로그인·회원가입이 없고 개인정보·이용기록을 수집하지 않습니다. 상품을 누르면 바로 해당 판매처로 이동합니다."),
    ("구매하면 운영자가 수수료를 받나요?",
     "구매 링크는 제휴 링크이며 구매 시 운영자가 일정액의 수수료를 받습니다. 수수료는 판매처가 부담하므로 방문자의 결제 가격은 판매처에서 직접 살 때와 동일합니다."),
]



def visitor_card(at, base: str) -> dict:
    """방문자 카드 플레이스홀더. data/visitors.json(일일 스냅샷)이 있으면 채운다."""
    import re as _re
    hist: list[dict] = []
    vf = ROOT / "data" / "visitors.json"
    if vf.is_file():
        try:
            hist = json.loads(vf.read_text(encoding="utf-8"))
        except Exception:
            hist = []
    today_s = at.strftime("%Y-%m-%d")
    month_prefix = today_s[:7]
    rows = sorted({r.get("date"): int(r.get("total") or 0) for r in hist if str(r.get("date", "")).isdigit() is False}.items())
    # 날짜 기준 정렬·중복 제거
    by_date: dict[str, int] = {}
    for r in hist:
        d = str(r.get("date") or "")
        if d and d != today_s:
            by_date[d] = int(r.get("total") or 0)
    dates = sorted(by_date)
    dailies: list[tuple[str, int | None]] = []
    prev: int | None = None
    for d in dates:
        cur = by_date[d]
        dailies.append((d, (cur - prev) if prev is not None else None))
        prev = cur
    month_sum = sum(v for d, v in dailies if d.startswith(month_prefix) and v is not None)
    if dates:
        y_total, total_disp = by_date[dates[-1]], f"{by_date[dates[-1]]:,}"
        today_disp = f"{max(0, by_date[dates[-1]] - (by_date[dates[-2]] if len(dates)>1 else 0)):,}" if len(dates) > 1 else "—"
        month_disp = f"{month_sum:,}"
        note = f"{dates[-1]}까지 기록"
    else:
        y_total, total_disp, today_disp, month_disp = 0, "—", "—", "—"
        note = "일별 기록 준비 중"
    # 30일 스파크라인 (구간 끊김 허용)
    last30 = dailies[-30:]
    W, H, PAD = 720.0, 80.0, 6.0
    vals = [v for _, v in last30 if v is not None]
    mx = max(vals) if vals else 0
    step = (W - 2 * PAD) / max(len(last30) - 1, 1)
    def xy(i: int, v: int) -> tuple[float, float]:
        x = PAD + i * step
        y = H - PAD - (0 if mx <= 0 else (v / mx) * (H - 2 * PAD))
        return round(x, 1), round(y, 1)
    segs, cur = [], []
    for i, (_, v) in enumerate(last30):
        if v is None:
            if len(cur) > 1: segs.append(cur)
            cur = []
        else:
            cur.append(xy(i, v))
    if len(cur) > 1: segs.append(cur)
    lines, fills = [], []
    for seg in segs:
        lines.append("<polyline class='vline' points='" + " ".join(f"{x},{y}" for x, y in seg) + "'/>")
        base_y = H - PAD
        pts = seg + [(seg[-1][0], base_y), (seg[0][0], base_y)]
        fills.append("<polygon class='vfill' points='" + " ".join(f"{x},{y}" for x, y in pts) + "'/>")
    chart = "<line class='vgrid' x1='4' y1='76' x2='716' y2='76'/>" + "".join(fills + lines)
    (ROOT / "docs").mkdir(exist_ok=True)
    (ROOT / "docs" / "visitors.json").write_text(json.dumps(hist, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"{{V_TODAY}}": today_disp, "{{V_MONTH}}": month_disp, "{{V_TOTAL}}": total_disp, "{{V_NOTE}}": ESC(note), "{{V_CHART}}": chart}


# --------------------------------------------------------------------- main
def _site_base(site: dict) -> str:
    """canonical·OG에 쓸 절대 주소. config 값이 예시면 GitHub 저장소에서 유추한다."""
    base = str(site.get("base_url") or "").strip()
    if (not base) or ("example." in base):
        repo = os.environ.get("GITHUB_REPOSITORY", "")
        if "/" in repo:
            owner, name = repo.split("/", 1)
            base = f"https://{owner}.github.io/{name}"
        else:
            base = "https://example.github.io/deuktem"
    return base.rstrip("/") + "/"


def _breadcrumb_ld(base: str, crumbs: list[tuple[str, str]]) -> dict:
    """BreadcrumbList 노드. 주소가 없는 단계는 목록에서 뺀다."""
    items = [{"@type": "ListItem", "position": n, "name": nm, "item": u}
             for n, (nm, u) in enumerate([(nm, u) for nm, u in crumbs if u], 1)]
    return {"@type": "BreadcrumbList", "itemListElement": items}


def jsonld(items: list[dict], base: str, title: str, faq: list | None = None,
           breadcrumbs: list[tuple[str, str]] | None = None) -> str:
    """검색엔진용 구조화 데이터(WebSite + ItemList). 상위 30건만 넣어 페이지 크기를 줄인다."""
    rows = []
    # Search Console 은 offers/review/aggregateRating 이 없는 Product 를 오류로 본다.
    # 가격 미상(0원) 상품이나 판매처 URL 이 없는 상품은 목록에서 빼고,
    # 남은 상품의 position 을 1부터 연속으로 다시 매긴다.
    for it in items[:30]:
        price = to_int(it.get("price"))
        url = str(it.get("url") or "")
        if price <= 0 or not url.startswith(("http://", "https://")):
            continue
        dslug = DEAL_MAP.get(str(it.get("id") or ""))
        # 카테고리 페이지에서는 base 가 '…/cat-식품.html' 이므로 그대로 이어 붙이면
        # 'cat-식품.htmldeal-…' 처럼 깨진다 → 사이트 루트 기준으로 합친다.
        page_url = urljoin(base, dslug) if dslug else url
        node = {"@type": "Product", "name": str(it.get("name") or ""), "url": page_url}
        image = str(it.get("image") or "")
        if image.startswith("https://"):
            node["image"] = image
        node["offers"] = {
            "@type": "Offer", "price": str(price), "priceCurrency": "KRW",
            "availability": "https://schema.org/InStock", "url": url,
        }
        rows.append({"@type": "ListItem", "position": len(rows) + 1, "item": node})
    ld_nodes: list[dict] = [
        {"@type": "WebSite", "name": title.split(" — ")[0], "url": base, "inLanguage": "ko-KR"},
    ]
    if rows:
        ld_nodes.append({"@type": "ItemList", "name": title, "numberOfItems": len(rows),
                         "itemListElement": rows})
    ld = {
        "@context": "https://schema.org",
        "@graph": ld_nodes + ([{"@type": "FAQPage", "mainEntity": [
                {"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}}
                for q, a in faq
            ]}] if faq else [])
          + ([_breadcrumb_ld(base, breadcrumbs)] if breadcrumbs else []),
    }
    return json.dumps(ld, ensure_ascii=False).replace("</", "<\\/")


GA_SNIPPET: str = ""


FAVICON = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" role="img" aria-label="득템">'
    '<rect width="64" height="64" rx="15" fill="#0B4A3B"/>'
    '<text x="32" y="45" font-size="34" font-weight="700" text-anchor="middle" fill="#D8F25E"'
    ' font-family="system-ui,-apple-system,sans-serif">득</text></svg>'
)



def notfound_page(base: str, css: str, at: datetime, site_name: str, cat_href_map: dict) -> str:
    title = "페이지를 찾을 수 없습니다 — " + site_name
    cat_links = " · ".join(
        '<a href="' + ESC(u) + '">' + ESC(c) + ' 핫딜</a>' for c, u in sorted(cat_href_map.items())
    )
    return """<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>""" + ESC(title) + """</title>
<meta name="robots" content="noindex">
<link rel="icon" type="image/svg+xml" href="favicon.svg">
""" + GA_SNIPPET + """
<link href="https://cdn.jsdelivr.net/gh/orioncactus/pretendard@v1.3.9/dist/web/variable/pretendardvariable-dynamic-subset.min.css" rel="stylesheet">
<style>
""" + css + """
.nf{max-width:560px;margin:0 auto;padding:70px 20px;text-align:center;color:#26332c}
.nf h1{font-size:26px;letter-spacing:-.4px;margin:10px 0}
.nf p{font-size:14px;color:#5c6b63;line-height:1.7}
.nf a{color:#0b4a3b;font-weight:700}
.nf .big{font-size:64px;font-weight:800;color:#0B4A3B;letter-spacing:-2px}
.nf .cta{display:inline-block;background:#0B4A3B;color:#fff;font-weight:800;padding:13px 22px;border-radius:10px;margin:14px 0;text-decoration:none}
</style>
</head>
<body>
<div class="nf">
  <div class="big">404</div>
  <h1>페이지를 찾을 수 없습니다</h1>
  <p>핫딜은 시간이 지나면 사라지는 특성이 있습니다. 방문하신 상품이 종료되었거나 주소가 바뀌었을 수 있어요.<br>지금 떠 있는 새 특가를 대신 확인해 보세요.</p>
  <a class="cta" href="/">오늘의 핫딜 보러가기 →</a>
  <p style="margin-top:14px">""" + cat_links + """</p>
</div>
</body>
</html>
"""


# --------------------------------------------------- 종료 상품 아카이브
ARCHIVE_PATH = ROOT / "data" / "deal_archive.json"
ARCHIVE_DAYS = 45     # 이 기간이 지난 종료 상품은 페이지도 지운다
ARCHIVE_MAX = 800     # 아카이브 최대 보관 건수


def load_archive() -> dict[str, dict]:
    try:
        d = json.loads(ARCHIVE_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}
    if not isinstance(d, dict):
        return {}
    out = {k: v for k, v in d.items() if isinstance(v, dict)}
    for v in out.values():           # 보관된 구형 딥링크도 같이 정규화
        if v.get("url"):
            v["url"] = deep_aff(v["url"])
    return out


def save_archive(arch: dict[str, dict]) -> None:
    ARCHIVE_PATH.parent.mkdir(parents=True, exist_ok=True)
    ARCHIVE_PATH.write_text(json.dumps(arch, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")


# ------------------------------------------------------------------ 법적 고지 페이지
LEGAL_CSS = (
    ".lp{max-width:760px;margin:0 auto;padding:26px 18px 48px;font-size:13.5px;line-height:1.85;color:#26332c}"
    ".lp h1{font-size:24px;letter-spacing:-.4px;margin:6px 0 4px}"
    ".lp .up{font-size:12px;color:#8a948e;margin-bottom:18px}"
    ".lp h2{font-size:16px;margin:26px 0 8px;padding-top:6px;border-top:1px solid #e1e8e3}"
    ".lp ul{padding-left:20px;margin:8px 0}.lp li{margin:5px 0}"
    ".lp a{color:#0b4a3b;font-weight:700}"
    ".lp table{border-collapse:collapse;width:100%;margin:8px 0;font-size:12.5px}"
    ".lp th,.lp td{border:1px solid #e1e8e3;padding:7px 9px;text-align:left;vertical-align:top}"
    ".lp th{background:#f6f9f7;font-weight:700;white-space:nowrap}"
    ".lp .box{background:#f6f9f7;border:1px solid #e1e8e3;border-radius:10px;padding:12px 14px;margin:12px 0}"
    ".lfoot{margin-top:34px;border-top:1px solid #e1e8e3;padding-top:12px;font-size:11px;color:#8a948e;line-height:1.8}"
)


def _legal_page(title: str, desc: str, path: str, body: str, base: str, css: str,
                at: datetime, site_name: str, cat_href_map: dict) -> str:
    links = " · ".join(f'<a href="{ESC(u)}">{ESC(c)} 핫딜</a>' for c, u in sorted(cat_href_map.items()))
    return f"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{ESC(title)} — {ESC(site_name)}</title>
<meta name="description" content="{ESC(desc)}">
<link rel="canonical" href="{ESC(base + path)}">
<meta name="robots" content="index,follow">
<meta name="theme-color" content="#0B4A3B">
<link rel="icon" type="image/svg+xml" href="favicon.svg">
<meta property="og:title" content="{ESC(title)} — {ESC(site_name)}">
<meta property="og:description" content="{ESC(desc)}">
<meta property="og:type" content="website">
<meta property="og:url" content="{ESC(base + path)}">
<meta property="og:site_name" content="{ESC(site_name)}">
<meta property="og:locale" content="ko_KR">
<meta property="og:image" content="{ESC(base)}assets/og-cover.png">
{GA_SNIPPET}
<link href="https://cdn.jsdelivr.net/gh/orioncactus/pretendard@v1.3.9/dist/web/variable/pretendardvariable-dynamic-subset.min.css" rel="stylesheet">
<style>
{css}
{LEGAL_CSS}
.dcrumbs{{font-size:12px;color:#64736b;margin-bottom:12px}}.dcrumbs a{{color:#0b4a3b;font-weight:700}}
</style>
</head>
<body>
<div class="topbar"><div class="wrap"><p><span>이 페이지는 <b>쿠팡파트너스 및 애드픽 제휴몰 링크</b>를 포함하며, 구매 발생 시 운영자가 일정액의 수수료를 받습니다.</span></p></div></div>
<main class="lp">
  <nav class="dcrumbs"><a href="/">{ESC(site_name)} 홈</a> › {ESC(title)}</nav>
  <h1>{ESC(title)}</h1>
  <div class="up">시행일 {at.strftime('%Y년 %m월 %d일')} · {ESC(site_name)}(deuk-tem.co.kr)</div>
{body}
  <div class="lfoot">
    사업자등록번호 441-06-03229 · 통신판매업신고 제2026-경기시흥-2097호 · 상호 프로다팜 · 대표 김두원 · 문의 k.doowon@gmail.com<br>
    <a href="/">홈</a> · <a href="privacy.html">개인정보처리방침</a> · <a href="terms.html">이용약관</a> · <a href="guide.html">쇼핑 가이드</a><br>
    카테고리: {links}
  </div>
</main>
</body>
</html>
"""


def privacy_page(base: str, css: str, at: datetime, site_name: str, cat_href_map: dict) -> str:
    body = f"""
  <div class="box">{ESC(site_name)}은 회원가입 없이 쓰는 핫딜 정보 페이지입니다. 이름·전화번호·주소 같은 개인정보를 직접 받지 않으며, 방문 통계를 위한 최소한의 정보만 처리합니다. 아래에서 무엇을 어떤 목적으로 처리하는지 확인하세요.</div>

  <h2>1. 처리하는 정보</h2>
  <table>
    <tr><th>구분</th><th>내용</th><th>목적·보유 기간</th></tr>
    <tr><td>이용자가 직접 입력하는 정보</td><td>없음 (회원가입·로그인·댓글·주문 기능 없음)</td><td>—</td></tr>
    <tr><td>자동으로 생성되는 정보</td><td>접속 기기·브라우저 정보, 방문한 페이지, 접속 시각, 대략적인 접속 지역, 쿠키 식별자</td><td>방문 통계·서비스 개선 / Google Analytics 보존 설정에 따름(기본 2개월·최대 14개월)</td></tr>
    <tr><td>방문자 수 집계</td><td>일별 방문 수 합계(개별 식별 정보 아님)</td><td>사이트 운영 통계 / 계속 보관</td></tr>
  </table>

  <h2 id="cookie">2. 쿠키 사용과 거부 방법</h2>
  <p>{ESC(site_name)}은 방문 통계를 위해 <b>Google Analytics 4(GA4)</b>를 사용합니다. GA4는 쿠키(<code>_ga</code>, <code>_ga_*</code> 등)를 이용해 방문을 구분하고, IP 주소는 통계 목적으로만 쓰입니다. 이 사이트가 별도로 광고·추적 쿠키를 심지는 않습니다.</p>
  <ul>
    <li>브라우저 설정에서 쿠키를 차단·삭제할 수 있습니다(Chrome: 설정 → 개인정보 및 보안 → 쿠키 및 기타 사이트 데이터).</li>
    <li>Google Analytics 수집을 거부하려면 <a href="https://tools.google.com/dlpage/gaoptout" rel="nofollow noopener" target="_blank">Google Analytics 차단 브라우저 부가기능</a>을 설치하면 됩니다.</li>
    <li>쿠키를 차단해도 특가 목록을 보는 데에는 지장이 없습니다.</li>
  </ul>

  <h2>3. 제3자 서비스</h2>
  <p>페이지를 열면 아래 외부 서비스로 요청이 갈 수 있으며, 그 과정에서 접속 IP·브라우저 정보가 해당 사업자에게 전달됩니다. 이는 각 서비스의 개인정보처리방침을 따릅니다.</p>
  <ul>
    <li>Google Analytics (방문 통계, 사업자: Google LLC)</li>
    <li>Google Fonts·jsDelivr (글꼴·아이콘 로딩)</li>
    <li>상품 이미지를 제공하는 판매처의 이미지 서버</li>
    <li>상품을 눌렀을 때 이동하는 판매처 및 제휴 서비스(쿠팡파트너스·애드픽·링크프라이스 등)</li>
  </ul>

  <h2>4. 제휴 링크 안내</h2>
  <p>구매 링크는 제휴 링크이며, 이용·구매가 발생하면 운영자가 판매처로부터 일정액의 수수료를 받습니다. 수수료는 판매처가 부담하므로 이용자가 결제하는 가격은 판매처에서 직접 구매할 때와 같습니다.</p>

  <h2>5. 이용자의 권리</h2>
  <p>통계 정보의 열람·삭제·처리정지를 원하시면 문의 이메일(k.doowon@gmail.com)로 요청해 주세요. 본인 확인 후 지체 없이 처리합니다.</p>

  <h2>6. 아동의 개인정보</h2>
  <p>이 사이트는 만 14세 미만 아동을 대상으로 하지 않으며, 아동의 개인정보를 의도적으로 수집하지 않습니다.</p>

  <h2>7. 고지 의무</h2>
  <p>이 방침이 바뀌면 이 페이지에 변경 내용과 시행일을 표시합니다. 문의: k.doowon@gmail.com</p>
"""
    return _legal_page("개인정보처리방침",
                       "득템이 처리하는 정보, 쿠키 사용과 거부 방법, 제3자 서비스, 제휴 링크 안내를 정리했습니다.",
                       "privacy.html", body, base, css, at, site_name, cat_href_map)


def terms_page(base: str, css: str, at: datetime, site_name: str, cat_href_map: dict) -> str:
    body = f"""
  <div class="box">{ESC(site_name)}(이하 "사이트")는 여러 쇼핑몰의 핫딜·특가 정보를 모아 보여주는 <b>정보 제공 서비스</b>입니다. 사이트는 판매자가 아니며, 실제 거래는 이용자와 판매처 사이에서 이루어집니다.</div>

  <h2>1. 서비스 내용</h2>
  <ul>
    <li>제휴 API로 수집한 상품명·가격·판매처·이미지를 정리해 보여줍니다.</li>
    <li>가격은 수집 시점 기준이며, 사이트는 실시간 가격이나 재고를 보증하지 않습니다.</li>
    <li>회원가입·로그인·댓글·직접 주문 기능은 제공하지 않습니다.</li>
  </ul>

  <h2>2. 가격과 정보의 정확성</h2>
  <p>표시 가격은 각 판매처가 제공한 정보를 수집한 시점의 값입니다. 판매처의 가격 변경·재고 소진·행사 종료로 실제 결제 가격과 다를 수 있습니다. 결제 전 반드시 판매처 상품 페이지에서 최종 가격과 조건을 확인하세요. 사이트는 표시 정보의 오류로 생긴 손해에 대해 고의·중과실이 없는 한 책임지지 않습니다.</p>

  <h2>3. 제휴 링크</h2>
  <p>구매 링크에는 제휴 추적 파라미터가 포함될 수 있고, 이를 통해 구매가 확인되면 운영자가 판매처로부터 수수료를 받습니다. 이 수수료는 판매처가 부담하며 이용자의 결제 금액에 더해지지 않습니다.</p>

  <h2>4. 외부 링크</h2>
  <p>상품을 누르면 판매처 사이트로 이동합니다. 이동한 사이트의 내용·약관·개인정보 처리·거래 조건은 해당 사업자의 책임이며, 사이트는 이에 대해 책임지지 않습니다.</p>

  <h2>5. 지식재산권</h2>
  <p>사이트가 만든 화면 구성·문구·정리 방식에 대한 권리는 운영자에게 있습니다. 상품명·이미지·상표는 각 권리자에게 있으며, 수집 결과는 정보 제공 목적으로만 사용됩니다. 무단 복제·재배포·자동 수집(과도한 크롤링)은 금합니다.</p>

  <h2>6. 금지 행위</h2>
  <ul>
    <li>사이트의 정보를 사실과 다르게 편집해 유포하는 행위</li>
    <li>서비스 운영을 방해하는 과도한 요청·자동화</li>
    <li>관련 법령을 위반하는 행위</li>
  </ul>

  <h2>7. 서비스 변경·중단</h2>
  <p>사이트는 사전 고지 없이 수집 범위·구성을 바꾸거나 서비스를 중단할 수 있습니다. 제휴 API 정책 변경으로 일부 판매처의 상품이 표시되지 않을 수 있습니다.</p>

  <h2>8. 준거법</h2>
  <p>이 약관은 대한민국 법령에 따르며, 분쟁은 운영자의 사업장 소재지를 관할하는 법원에 제기할 수 있습니다.</p>

  <h2>9. 문의</h2>
  <p>상호 프로다팜 · 대표 김두원 · 사업자등록번호 441-06-03229 · 통신판매업신고 제2026-경기시흥-2097호 · 이메일 k.doowon@gmail.com</p>
"""
    return _legal_page("이용약관",
                       "득템 이용약관 — 정보 제공 서비스의 범위, 가격 정확성, 제휴 링크, 책임 범위를 정리했습니다.",
                       "terms.html", body, base, css, at, site_name, cat_href_map)


# --------------------------------------------------------------------- main
def main() -> int:
    global BUILD_AT, GA_SNIPPET
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(ROOT / "config.yaml"))
    ap.add_argument("--out", default=str(ROOT / "docs"))
    ap.add_argument("--demo-preview", action="store_true")
    ap.add_argument("--manual", default=str(MANUAL_DEFAULT), help="수동 큐레이션 JSON 경로")
    args = ap.parse_args()

    cfg = yaml.safe_load(Path(args.config).read_text(encoding="utf-8")) or {}
    site = cfg.get("site", {})
    site_name = site.get("name", "득템")
    data = json.loads((ROOT / "data" / "deals.json").read_text(encoding="utf-8"))
    api_items = data.get("items") or []

    at = datetime.fromisoformat(data["generated_at"]) if data.get("generated_at") else datetime.now(KST)
    BUILD_AT = at
    manual_items, manual_warn = load_manual(Path(args.manual), at=at)
    for w in manual_warn:
        print(f"[manual] {w}")
    # 고정(pinned) 수동 항목을 맨 앞에, 나머지는 API 수집분 뒤에 붙인다.
    try:
        feed_items = json.loads((ROOT / "data" / "feed_items.json").read_text(encoding="utf-8")) if (ROOT / "data" / "feed_items.json").is_file() else []
    except Exception:
        feed_items = []
    items = [i for i in manual_items if i["pinned"]] + [i for i in manual_items if not i["pinned"]] + api_items + feed_items

    # 저장된 구형 링크모아 딥링크(l=0000&u=)를 l=9999&...&tu= 형식으로 정규화한다
    for it in items:
        before = str(it.get("url") or "")
        after = deep_aff(before)
        if after != before:
            it["url"] = after

    # 카테고리 이름 통일 — '가전'을 '디지털'로 합치고, '기타'는 상품명 키워드로 다시 분류.
    # (같은 카테고리가 두 이름으로 갈려 빈 페이지가 생기고 JSON-LD 명칭이 어긋나던 문제)
    recat = 0
    for it in items:
        old = it.get("category")
        new = CATS.canonical(old, it.get("name"), it.get("mall_name"))
        if new != old:
            it["category"] = new
            recat += 1
    if recat:
        print(f"[category] 카테고리 정리 {recat}건 (가전→디지털·기타 재분류)")

    # 데이터 품질 1단계: 비현실적 가격·단위가격 격리 (JSON-LD·sitemap 오염 원천 차단)
    ok_items, dq = [], []
    for it in items:
        good, why = price_ok(it)
        (ok_items if good else dq).append(it)
    if dq:
        print("[quality] 가격 격리 " + str(len(dq)) + "건 제외: "
              + "; ".join(str(i.get("name"))[:14] + "(" + price_ok(i)[1] + ")" for i in dq)[:200])
    # 데이터 품질 2단계: 중복 제거
    items, dups = dedup(ok_items)
    if dups:
        (ROOT / "data" / "duplicates.json").write_text(
            json.dumps([{"name": str(i.get("name")), "price": to_int(i.get("price")), "url": str(i.get("url"))} for i in dups], ensure_ascii=False, indent=1),
            encoding="utf-8")
        print("[quality] 중복 제거 " + str(len(dups)) + "건 → data/duplicates.json")
    elif (ROOT / "data" / "duplicates.json").exists():
        (ROOT / "data" / "duplicates.json").unlink()

    # 기본 정렬은 '추천순' — 서버가 그린 카드 순서도 같은 점수(data-rec) 순서로 맞춘다.
    # (JS 기본 정렬과 HTML 순서가 다르면, 스크립트를 못 읽는 크롤러에게는 다른 순서가 보인다)
    items = rec_first(items)

    # 카드 렌더 전에 딜 페이지 주소를 확정 (빌드마다 id 기반 해시로 안정적)
    DEAL_MAP.clear()
    for _i in items:
        DEAL_MAP[str(_i.get("id") or "")] = deal_slug(_i)

    if not items and not args.demo_preview:
        print("[fail] data/deals.json 에 상품이 없습니다. collect.py 를 먼저 실행하세요.")
        return 1

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    tpl = (ROOT / "template.html").read_text(encoding="utf-8")
    css = (ROOT / "assets" / "base.css").read_text(encoding="utf-8")
    css += "\n.banner-thumb img{object-fit:contain;height:100%;width:100%}.banner-thumb{background:#fff}.card:hover .banner-thumb img{transform:none}"

    # 필터: 알려진 플랫폼을 먼저, 그 다음 애드픽 몰을 건수순으로
    counts: dict[str, int] = {}
    labels: dict[str, str] = {}
    for i in items:
        k = plat_key(i)
        counts[k] = counts.get(k, 0) + 1
        labels.setdefault(k, plat_label(i))
    known = [p for p in PLAT_ORDER if p in counts]
    malls = sorted((k for k in counts if k not in known), key=lambda k: -counts[k])
    plats = known + malls

    # 카테고리는 건수 많은 순(같으면 이름순), '기타'는 맨 뒤로.
    cat_counts: dict[str, int] = {}
    for i in items:
        c = i.get("category") or "기타"
        cat_counts[c] = cat_counts.get(c, 0) + 1
    cats = sorted(cat_counts, key=lambda c: (c == "기타", -cat_counts[c], c))

    # 첫 화면 통계는 실제로 화면에 뜬 목록을 기준으로 계산한다(수집 전 원본 건수 아님).
    # '평균 가격 하락'은 정가 대비 할인율이 아니라 우리가 관측한 가격이 실제로 내려간 폭만 센다.
    drops = [observed_drop(i)[1] for i in items if observed_drop(i)[1] > 0]
    avg_drop = round(sum(drops) / len(drops)) if drops else 0
    rocket_n = sum(1 for i in items if i.get("rocket"))

    top = hero_pick(items)
    # 티커는 "방금 수집된 특가"이므로 목록 순서(추천순)와 별개로 최근 수집순을 쓴다.
    tick = "".join(
        f'<span><b>{ESC((i.get("last_seen") or "")[11:16])}</b>{ESC(label_for(i)[0])} · {ESC(i["name"][:26])} '
        f'{display_price(i)}</span>'
        for i in recent_first(items)[:9]
    )
    hot_ids = {str(i.get("id")) for i in sorted(items, key=lambda x: (-observed_drop(x)[1], -observed_drop(x)[0]))[:8]
               if observed_drop(i)[0] > 0}
    # TOP 3 섹션에 오르는 상품 — 기본 화면의 본 목록에서는 빼고, 검색·필터를 걸면 다시 보여준다(JS).
    rank_ids = top_rank_ids(items)
    lp_partners = partners_section()

    ga_id = str((site.get("ga_id") or "")).strip()
    GA_SNIPPET = ""
    if ga_id.startswith("G-"):
        GA_SNIPPET = ('<script async src="https://www.googletagmanager.com/gtag/js?id=' + ga_id + '"></script>\n'
                      '<script>window.dataLayer=window.dataLayer||[];function gtag(){dataLayer.push(arguments);}'
                      "gtag('js',new Date());gtag('config','" + ga_id + "');</script>")
    base = _site_base(site)
    schedule_label = str(cfg.get("schedule_label", "매시간"))
    page_title = f"{site_name} — 오늘의 핫딜 · 특가 모음"  # 검색용 타이틀은 키워드 고정 (브랜드 tagline은 별도)
    og_desc = (f"쿠팡 골드박스와 제휴몰 핫딜·특가를 {schedule_label} 자동 수집해 추천순으로 보여줍니다. "
               f"{len(items)}건 · {at.strftime('%m.%d %H:%M')} 갱신.")
    upd = at.strftime("%m.%d %H:%M")

    # ---- 카테고리 페이지 대상: config 순서 + 데이터에만 있는 카테고리, 0건 페이지는 만들지 않는다
    cfg_cats: list[str] = []
    for c in (cfg.get("categories") or []):
        cn = CATS.canonical(str(c), "", "")
        if cn and cn not in cfg_cats:
            cfg_cats.append(cn)
    # 건수 많은 순서를 따르되, config 에만 있고 데이터에 없는 카테고리는 뒤에 붙인다
    cat_order = cats + [c for c in cfg_cats if c not in cats]

    def cat_slug(cname: str) -> str:
        return re.sub(r"[^\w-]", "", cname) or f"cat{abs(hash(cname)) % 1000}"

    cat_sets: list[tuple[str, str, list[dict]]] = []
    for cname in cat_order:
        subset = [i for i in items if (i.get("category") or "기타") == cname]
        if not subset:
            if cname in cfg_cats:
                print(f"[category] {cname} 0건 — 빈 페이지를 만들지 않습니다")
            continue
        cat_sets.append((cname, cat_slug(cname), rec_first(subset)))

    cat_href_map = {cname: f"cat-{slug}.html" for cname, slug, _ in cat_sets}
    cat_urls = [u for u in cat_href_map.values()]
    cat_links = "".join(f'<a href="{ESC(cat_href_map[c])}">{ESC(c)}</a>' for c in cat_href_map)
    cat_nav = "".join(f'<a href="{ESC(cat_href_map[c])}">{ESC(c)} 핫딜</a>' for c in cat_href_map)

    def faq_html(pairs) -> str:
        return "\n".join(f'      <div class="step"><h4>{ESC(q)}</h4><p>{ESC(a)}</p></div>' for q, a in pairs)

    suggest_cats = [c for c in cats if c != "기타"][:6] or cats[:6]
    suggest_html = "".join(f'<button type="button" data-suggest="{ESC(c)}">{ESC(c)} 특가 보기</button>' for c in suggest_cats)
    placeholder = "특가 검색 — 예: " + ", ".join(suggest_cats[:2]) if suggest_cats else "특가 검색"

    home_h1 = f'{ESC(site_name)} — 오늘의 핫딜,<br><span class="hl">제일 싼 것</span>만.'
    home_sub = (f'쿠팡 골드박스와 제휴몰 핫딜을 <b style="color:#fff">{ESC(schedule_label)}</b> 모읍니다 — 크롤링이 아니라 제휴 API로. '
                '정가 대신 <b style="color:#fff">우리가 직접 관측한 최고가</b>와 비교해, 진짜 내려간 것만 위로 올립니다.')

    repl = {
        "{{CSS}}": css,
        "{{TITLE}}": ESC(page_title),
        "{{SITE}}": ESC(site_name),
        "{{TAGLINE}}": ESC(site.get("tagline", "")),
        "{{CANON}}": ESC(base),
        "{{OG_DESC}}": ESC(og_desc),
        "{{OG_IMAGE}}": ESC(base + "assets/og-cover.png"),
        "{{JSONLD}}": jsonld(items, base, page_title, faq=FAQS),
        "{{UPDATED}}": upd,
        "{{DATE_LABEL}}": at.strftime("%Y.%m.%d %H:%M"),
        "{{SCHEDULE}}": ESC(schedule_label),
        "{{YEAR}}": str(at.year),
        "{{COUNT}}": str(len(items)),
        "{{NOTE}}": ESC(data.get("note") or ""),
        "{{CARD_COUNT}}": f"{list_card_count(items, rank_ids)}건",  # 기본 화면 목록에 실제로 보이는 건수(TOP 3 중복 제외)
        "{{CARD_TOTAL}}": f"{len(items)}건",  # TOP 3 까지 합친 전체 수집 건수
        "{{HERO}}": hero(top) if top else "",
        "{{CARDS}}": "\n".join(card(i, eager=n < 8, hot=str(i.get("id")) in hot_ids, top3=str(i.get("id")) in rank_ids) for n, i in enumerate(items)) if items else '<p class="empty">표시할 특가가 없습니다. 다음 수집을 기다려 주세요.</p>',
        "{{RANKS}}": ranks(items) if items else "",
        "{{TICKER}}": tick + tick if tick else "",
        "{{PLAT_FILTERS}}": "".join(
            f'<button data-plat="{ESC(pl)}" aria-pressed="false">{ESC(labels[pl])}'
            f'<span class="pcount num">{counts[pl]}</span></button>'
            for pl in plats
        ),
        "{{CATS}}": "".join(f'<button data-filter="{ESC(c)}" aria-pressed="false">{ESC(c)}</button>' for c in cats),
        "{{STATS}}": (
            f'<div class="stat"><div class="v num">{len(items)}<small>건</small></div>'
            f'<div class="k">수집된 특가</div></div>'
            f'<div class="stat"><div class="v num">{rocket_n}<small>건</small></div>'
            f'<div class="k">로켓배송</div></div>'
            f'<div class="stat"><div class="v num">{avg_drop}<small>%</small></div>'
            f'<div class="k">평균 가격 하락</div></div>'
            + (f'<div class="stat"><div class="v num">{len(manual_items)}<small>건</small></div>'
               f'<div class="k">직접 등록</div></div>' if manual_items else "")
        ),
        "{{DATA_JSON}}": json.dumps({"count": len(items), "generated_at": data.get("generated_at", ""), "note": data.get("note", "")}, ensure_ascii=False).replace("</", "<\\/"),
        "{{PARTNERS}}": lp_partners,
        "{{GA_SNIPPET}}": GA_SNIPPET,
        "{{CAT_NAV}}": cat_nav,
        "{{CAT_LINKS}}": cat_links,
        "{{H1}}": home_h1,
        "{{HERO_SUB}}": home_sub,
        "{{HERO_EYEBROW}}": f"쿠팡 · 제휴몰 핫딜 · {upd} 수집",
        "{{CAT_INTRO}}": "",
        "{{FAQ_HTML}}": faq_html(FAQS),
        "{{SEARCH_PLACEHOLDER}}": ESC(placeholder),
        "{{SEARCH_SUGGEST}}": suggest_html,
    }
    v_tokens = visitor_card(at, base)
    repl.update(v_tokens)

    def finalize(page_html: str, tokens: dict) -> str:
        """남은 토큰 정리 + 방문 통계가 없으면 빈 섹션을 통째로 뺀다."""
        if tokens.get("{{V_TOTAL}}") == "—":
            page_html = re.sub(r"<!--VISITOR_SECTION-->.*?<!--/VISITOR_SECTION-->", "", page_html, flags=re.S)
        else:
            page_html = page_html.replace("<!--VISITOR_SECTION-->", "").replace("<!--/VISITOR_SECTION-->", "")
        # 카테고리 페이지처럼 순위 섹션이 비어 있으면 빈 블록을 남기지 않는다
        if not str(tokens.get("{{RANKS}}") or "").strip():
            page_html = re.sub(r"<!--RANKS_SECTION-->.*?<!--/RANKS_SECTION-->", "", page_html, flags=re.S)
        else:
            page_html = page_html.replace("<!--RANKS_SECTION-->", "").replace("<!--/RANKS_SECTION-->", "")
        return page_html

    def render(tokens: dict) -> str:
        page_html = tpl
        for k, v in tokens.items():
            page_html = page_html.replace(k, str(v))
        return finalize(page_html, tokens)

    # ---- 홈
    page = render(repl)
    (out / "index.html").write_text(page, encoding="utf-8")

    # ---- 카테고리 페이지 (고유 H1·소개·FAQ → 홈과 중복되지 않게)
    for cname, slug, subset in cat_sets:
        cbase = base + f"cat-{slug}.html"
        seo = cat_seo(cname)
        sub_counts: dict[str, int] = {}
        sub_labels: dict[str, str] = {}
        for i in subset:
            k = plat_key(i)
            sub_counts[k] = sub_counts.get(k, 0) + 1
            sub_labels.setdefault(k, plat_label(i))
        sub_known = [p for p in PLAT_ORDER if p in sub_counts]
        sub_malls = sorted((k for k in sub_counts if k not in sub_known), key=lambda k: -sub_counts[k])
        sub_plats = sub_known + sub_malls
        cat_title = f"{cname} 핫딜 · 특가 — {site_name}"
        lead = seo["lead"]
        cat_desc = (f"{cname} 핫딜 {len(subset)}건을 추천순으로 정리했습니다. {upd} 갱신. {lead}")[:155]
        cat_intro = (
            f'  <section class="catintro"><h2>{ESC(cname)} 특가 안내</h2>'
            f'<p>{ESC(lead)}</p>'
            f'<p style="margin-top:8px">지금 {ESC(cname)} 특가 <b>{len(subset)}건</b> · '
            f'{ESC(upd)} 수집 · 다른 카테고리: '
            + " · ".join(f'<a href="{ESC(cat_href_map[c])}">{ESC(c)}</a>' for c in cat_href_map if c != cname)
            + '</p></section>'
        )
        sub_drops = [observed_drop(i)[1] for i in subset if observed_drop(i)[1] > 0]
        sub_avg = round(sum(sub_drops) / len(sub_drops)) if sub_drops else 0
        sub_rocket = sum(1 for i in subset if i.get("rocket"))
        sub_manual = [i for i in subset if i.get("manual")]
        h_sub = hero_pick(subset)
        cat_repl = dict(repl)
        cat_repl.update({
            # 홈의 전체 통계를 그대로 쓰면 카테고리 페이지에서 숫자가 어긋난다 → 이 페이지 기준으로 다시 계산
            "{{STATS}}": (
                f'<div class="stat"><div class="v num">{len(subset)}<small>건</small></div>'
                f'<div class="k">{ESC(cname)} 특가</div></div>'
                f'<div class="stat"><div class="v num">{sub_rocket}<small>건</small></div>'
                f'<div class="k">로켓배송</div></div>'
                f'<div class="stat"><div class="v num">{sub_avg}<small>%</small></div>'
                f'<div class="k">평균 가격 하락</div></div>'
                + (f'<div class="stat"><div class="v num">{len(sub_manual)}<small>건</small></div>'
                   f'<div class="k">직접 등록</div></div>' if sub_manual else "")
            ),
            "{{TITLE}}": ESC(cat_title),
            "{{CANON}}": ESC(cbase),
            "{{OG_DESC}}": ESC(cat_desc),
            "{{JSONLD}}": jsonld(subset, cbase, cat_title, faq=list(seo["faq"]),
                                  breadcrumbs=[(f"{site_name} 홈", base), (f"{cname} 핫딜", cbase)]),
            "{{CARD_COUNT}}": f"{len(subset)}건",
            "{{CARD_TOTAL}}": f"{len(subset)}건",
            "{{COUNT}}": str(len(subset)),
            "{{HERO}}": hero(h_sub) if h_sub else "",
            "{{CARDS}}": "\n".join(card(i, eager=n < 8, hot=str(i.get("id")) in hot_ids) for n, i in enumerate(subset)) if subset else '<p class="empty">표시할 특가가 없습니다.</p>',
            "{{RANKS}}": "",
            "{{TICKER}}": tick,
            "{{PLAT_FILTERS}}": "".join(
                f'<button data-plat="{ESC(pl)}" aria-pressed="false">{ESC(sub_labels[pl])}'
                f'<span class="pcount num">{sub_counts[pl]}</span></button>'
                for pl in sub_plats
            ),
            "{{CATS}}": "".join(f'<button data-filter="{ESC(c)}" aria-pressed="false">{ESC(c)}</button>' for c in [cname]),
            "{{DATA_JSON}}": json.dumps({"count": len(subset), "generated_at": data.get("generated_at", "")}, ensure_ascii=False).replace("</", "<\\/"),
            "{{H1}}": f'{ESC(cname)} 핫딜 — <span class="hl">오늘 제일 싼 것</span>만.',
            "{{HERO_SUB}}": f'{ESC(cname)} 특가 <b style="color:#fff">{len(subset)}건</b>을 {ESC(schedule_label)} 다시 수집합니다. ' + ESC(lead),
            "{{HERO_EYEBROW}}": f"{ESC(cname)} · {len(subset)}건 · {upd} 수집",
            "{{CAT_INTRO}}": cat_intro,
            "{{FAQ_HTML}}": faq_html(seo["faq"]),
        })
        (out / f"cat-{slug}.html").write_text(render(cat_repl), encoding="utf-8")

    # ---- 개별 상품 페이지 + 종료 상품 아카이브
    pool = sorted(items, key=lambda x: (-observed_drop(x)[1], (x.get("price") or 10**12)))

    def related_for(item: dict, limit: int = 6) -> list[tuple[str, str]]:
        out_rel: list[tuple[str, str]] = []
        for o in pool:
            if o is item:
                continue
            out_rel.append((str(o.get("name") or ""), DEAL_MAP.get(str(o.get("id") or "")) or deal_slug(o)))
            if len(out_rel) >= limit:
                break
        return out_rel

    deal_urls: list[str] = []
    arch = load_archive()
    current: dict[str, dict] = {}
    for i in items:
        slug = DEAL_MAP.get(str(i.get("id") or "")) or deal_slug(i)
        cname = i.get("category") or "기타"
        (out / slug).write_text(
            deal_page(i, base, css, at, site_name, cname, cat_href_map.get(cname, ""), related_for(i)),
            encoding="utf-8")
        deal_urls.append(slug)
        img0 = str(i.get("image") or "")
        current[slug] = {
            "slug": slug,
            "name": str(i.get("name") or ""),
            "price": to_int(i.get("price")),
            # base64 인라인 이미지는 아카이브에 넣지 않는다(파일이 수백KB로 커진다)
            "image": img0 if img0.startswith(("http://", "https://")) else "",
            "url": str(i.get("url") or ""),
            "category": cname,
            "last_seen": str(i.get("last_seen") or ""),
        }
    for slug, rec in current.items():
        rec.pop("ended_at", None)
        arch[slug] = {**arch.get(slug, {}), **rec}

    # 이번 수집에 없는 상품은 바로 지우지 않고 '종료' 페이지로 남긴다(404·색인 손실 방지)
    ended: list[tuple[str, dict]] = []
    for slug in sorted(list(arch)):
        rec = arch[slug]
        rec.setdefault("slug", slug)
        if slug in current:
            continue
        last = _parse_dt(rec.get("last_seen"))
        if last and (at - last) > timedelta(days=ARCHIVE_DAYS):
            del arch[slug]      # 보관 기간이 지난 것만 실제로 삭제
            continue
        rec.setdefault("ended_at", at.isoformat(timespec="seconds"))
        ended.append((slug, rec))
    if len(arch) > ARCHIVE_MAX:
        keep = sorted(arch.items(), key=lambda kv: str(kv[1].get("last_seen") or ""), reverse=True)[:ARCHIVE_MAX]
        arch = dict(keep)
        ended = [(s, r) for s, r in keep if s not in current]
    save_archive(arch)

    for slug, rec in sorted(ended, key=lambda kv: str(kv[1].get("last_seen") or ""), reverse=True)[:ARCHIVE_MAX]:
        cname = str(rec.get("category") or "기타")
        (out / slug).write_text(
            ended_page(rec, base, css, at, site_name, cat_href_map.get(cname, "/"),
                       related_for(rec)), encoding="utf-8")
    if ended:
        print(f"[archive] 종료 상품 페이지 {len(ended)}건 유지")

    # ---- 쇼핑 가이드 · 고지 페이지
    (out / "guide.html").write_text(
        guide_page(base, css, at, site_name, cat_href_map), encoding="utf-8")
    (out / "privacy.html").write_text(
        privacy_page(base, css, at, site_name, cat_href_map), encoding="utf-8")
    (out / "terms.html").write_text(
        terms_page(base, css, at, site_name, cat_href_map), encoding="utf-8")
    (out / "404.html").write_text(
        notfound_page(base, css, at, site_name, cat_href_map), encoding="utf-8")

    (out / "data.json").write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    (out / ".nojekyll").write_text("", encoding="utf-8")

    # 검색 노출·공유용 부속 파일
    (out / "favicon.svg").write_text(FAVICON, encoding="utf-8")
    (out / "robots.txt").write_text(
        "User-agent: *\nAllow: /\nDisallow: /admin.html\n\n"
        f"Sitemap: {base}sitemap.xml\n", encoding="utf-8")

    # sitemap: lastmod 를 페이지마다 실제 값으로 (전부 같은 빌드 시각이면 신호가 되지 않는다)
    def _lm(dt: datetime | None) -> str:
        return (dt or at).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00")

    sm = ['<?xml version="1.0" encoding="UTF-8"?>',
          '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">',
          f"  <url><loc>{base}</loc><lastmod>{_lm(at)}</lastmod><changefreq>hourly</changefreq><priority>1.0</priority></url>"]
    for cname, slug, subset in cat_sets:
        sm.append(f"  <url><loc>{quote(base + f'cat-{slug}.html', safe=':/')}</loc>"
                  f"<lastmod>{_lm(at)}</lastmod><changefreq>daily</changefreq><priority>0.8</priority></url>")
    for i in items:
        slug = DEAL_MAP.get(str(i.get("id") or ""))
        if not slug:
            continue
        sm.append(f"  <url><loc>{quote(base + slug, safe=':/')}</loc>"
                  f"<lastmod>{_lm(_parse_dt(i.get('last_seen')))}</lastmod>"
                  "<changefreq>daily</changefreq><priority>0.6</priority></url>")
    for path, pri, freq in (("guide.html", "0.7", "weekly"), ("privacy.html", "0.3", "yearly"), ("terms.html", "0.3", "yearly")):
        sm.append(f"  <url><loc>{quote(base + path, safe=':/')}</loc><lastmod>{_lm(at)}</lastmod>"
                  f"<changefreq>{freq}</changefreq><priority>{pri}</priority></url>")
    sm.append("</urlset>")
    (out / "sitemap.xml").write_text("\n".join(sm) + "\n", encoding="utf-8")

    _burl = str((site.get("base_url") or "")).strip()
    if _burl and "github.io" not in _burl:
        (out / "CNAME").write_text(_burl.replace("https://", "").replace("http://", "").strip("/"), encoding="utf-8")
    for asset in ("og-cover.png", "apple-touch-icon.png"):
        src = ROOT / "assets" / asset
        if src.is_file():
            (out / "assets").mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, out / "assets" / asset)
    if (ROOT / "admin.html").is_file():
        shutil.copy2(ROOT / "admin.html", out / "admin.html")

    # 오래된 페이지 정리 — 현재 목록에도, 아카이브에도 없는 것만 지운다
    keep_deals = set(current) | {slug for slug, _ in ended}
    stale_n = 0
    for old_pg in sorted(out.glob("deal-*.html")):
        if old_pg.name not in keep_deals:
            old_pg.unlink()
            stale_n += 1
    if stale_n:
        print(f"[cleanup] 오래된 딜 페이지 {stale_n}건 삭제")
    stale_cat = 0
    for old_pg in sorted(out.glob("cat-*.html")):
        if old_pg.name not in cat_urls:
            old_pg.unlink()
            stale_cat += 1
    if stale_cat:
        print(f"[cleanup] 비어 있는 카테고리 페이지 {stale_cat}건 삭제")

    if Path(args.manual).is_file():
        shutil.copy2(Path(args.manual), out / "manual_items.json")
    # IndexNow 키 파일 (Bing·Yandex 즉시 색인용) — 매 빌드마다 docs에 유지
    key = Path(ROOT / "indexnow-key.txt").read_text(encoding="utf-8").strip()
    (out / (key + ".txt")).write_text(key + "\n", encoding="utf-8")

    demo_assets = ROOT / "assets" / "demo"
    if demo_assets.is_dir():
        shutil.copytree(demo_assets, out / "assets" / "demo", dirs_exist_ok=True)

    left = ["{{"] if "{{" in page else []
    print(f"[build] {out/'index.html'} · {len(items)}건 · {len(page)//1024}KB"
          f" · 카테고리 {len(cat_sets)} · 상품 {len(deal_urls)} · 종료 {len(ended)}"
          + (f" · 미치환 {left}" if left else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
