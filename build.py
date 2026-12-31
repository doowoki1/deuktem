"""data/deals.json → docs/index.html (정적 사이트 빌드)

  python build.py                  # docs/ 생성
  python build.py --demo-preview   # 빈 데이터로도 미리보기 생성

카드는 서버에서 HTML로 렌더링한다(SEO·광고 심사 대응). 필터/정렬만
클라이언트 JS가 처리하며, 데이터는 JSON으로도 함께 임베드한다.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import html
import json
import os
import shutil
import re
from email.utils import format_datetime as _fmt_rfc822
from urllib.parse import parse_qs, quote, urljoin, urlsplit
from datetime import datetime, timedelta, timezone
from pathlib import Path
from xml.sax.saxutils import escape as _xml_esc

import yaml

import categories as CATS

ROOT = Path(__file__).resolve().parent
KST = timezone(timedelta(hours=9))
ESC = lambda s: html.escape(str(s or ""), quote=True)  # noqa: E731
BUILD_AT: datetime = datetime.now(KST)   # 이번 빌드 시각 (상대시간 표기의 기준)

# ---- 정적 자산·공유·RSS (업그레이드 2026-12-19) ----
ASSET_VER: str = ""                       # assets/*.css·js 캐시 버스팅용 콘텐츠 해시 (main 에서 채움)
SHARE_BASE: str = "https://deuk-tem.co.kr/"
RSS_URL: str = "https://deuk-tem.co.kr/rss.xml"
RSS_LINK: str = '<link rel="alternate" type="application/rss+xml" title="득템 RSS" href="https://deuk-tem.co.kr/rss.xml">'
SHARE_UTM: str = "utm_source=deuktem&utm_medium=share"
# GitHub Pages는 응답 헤더를 직접 못 넣으므로 메타로 가능한 범위만 적용한다.
# (X-Frame-Options·Permissions-Policy·HSTS는 메타 대체가 표준이 아니라 서버/도메인 설정 필요)
HEAD_META = (
    '<meta http-equiv="Content-Security-Policy" content="default-src \'self\'; '
    'script-src \'self\' \'unsafe-inline\' https://www.googletagmanager.com; '
    'style-src \'self\' \'unsafe-inline\' https://fonts.googleapis.com https://cdn.jsdelivr.net; '
    'font-src \'self\' data: https://fonts.gstatic.com https://cdn.jsdelivr.net; '
    'img-src \'self\' data: https:; '
    'connect-src \'self\' https://www.google-analytics.com https://*.google-analytics.com https://count.getloli.com; '
    'object-src \'none\'; base-uri \'self\'; form-action \'self\'">\n'
    '<meta name="referrer" content="strict-origin-when-cross-origin">\n'
    '<link rel="manifest" href="manifest.webmanifest">'
)


# 정적 가이드류 최종 수정일 — 매시간 빌드 시각으로 lastmod·dateModified가 흔들리지 않게 고정한다.
STATIC_UPDATED = datetime(2026, 12, 30, tzinfo=KST)


def _clip80(text: str) -> str:
    """메타 설명 80자 상한. 넘으면 말줄임으로 자른다."""
    return text if len(text) <= 80 else text[:79] + "…"


def _short_title(title: str) -> str:
    """제목에서 ' | 득템' 꼬리를 뗀 H1·브레드크럼용 짧은 제목."""
    return title.rsplit(" | ", 1)[0] if " | " in title else title.split(" — ")[0]


def asset_href(name: str) -> str:
    return f"assets/{name}?v={ASSET_VER}" if ASSET_VER else f"assets/{name}"


def share_url(slug: str = "", base: str | None = None) -> str:
    """공유용 주소 — 제휴 원링크 대신 사이트 안 상세 페이지 + UTM."""
    b = base or SHARE_BASE or "https://deuk-tem.co.kr/"
    if not b.endswith("/"):
        b += "/"
    return f"{b}{slug or ''}?{SHARE_UTM}"


def externalize_images(items: list[dict], out: Path) -> int:
    """수동 등록 상품의 base64(data URI) 이미지를 docs/assets/thumbs/*.jpg 파일로 분리.

    홈 HTML 에 120KB 짜리 base64 이미지가 카드마다 두 번(img + noscript) 인라인되면서
    페이지가 240KB 넘게 불어나던 문제를 고친다. 같은 해시의 파일은 한 번만 쓴다.
    """
    n = 0
    for it in items:
        img = str(it.get("image") or "")
        if not img.startswith("data:image/"):
            continue
        m = re.match(r"data:image/(jpeg|jpg|png|webp|gif);base64,([A-Za-z0-9+/=]+)$", img)
        if not m:
            continue
        ext = "jpg" if m.group(1) in ("jpeg", "jpg") else m.group(1)
        try:
            raw = base64.b64decode(m.group(2))
        except Exception:
            continue
        h = hashlib.md5(raw).hexdigest()[:12]
        rel = f"assets/thumbs/{h}.{ext}"
        dest = out / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        if not dest.exists():
            dest.write_bytes(raw)
        it["image"] = rel
        n += 1
    return n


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
    """http(s) URL은 그대로, 로컬 파일은 data URI로 인라인 (데모 미리보기용).

    docs/assets/thumbs/… 처럼 빌드가 밖으로 뺀 사이트 자산 경로는 상대 주소 그대로 쓴다.
    """
    p = str(p or "")
    if p.startswith(("http://", "https://", "data:")):
        return html.escape(p, quote=True)
    if p.startswith("assets/") and not (ROOT / p).is_file():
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
            "last_seen": "",  # 수동 등록 가격은 자동 재확인되지 않음 — 빌드 시각을 확인 시각으로 위장하지 않는다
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
        return ("직접 확인", item.get("category") or "수동")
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
    basis = "정가" if item.get("manual") else "판매처 제공 정가"
    if not original and item.get("source") == "adpick_sdk":
        original = to_int(item.get("base_price"))
    if current <= 0:
        return '<div class="deal-pricing"><div class="deal-missing">가격은 판매처에서 확인</div></div>', 0
    if original > current:
        saved = original - current
        rate = (saved * 1000 // original) / 10
        label = "정가" if item.get("manual") else "판매처 정가"
        return (f'<div class="reference-price has-discount"><div class="reference-top">'
                f'<span class="discount-arrow num" title="{basis} 대비 할인율">{rate:g}%</span>'
                f'<del class="reference-original num" title="{basis}">{won(original)}원</del>'
                f'<span class="reference-basis">{label}</span></div>'
                f'<div class="reference-line"><span class="reference-current num">{won(current)}원</span>'
                f'<span class="reference-saving num">{won(saved)}원 할인</span></div></div>'), rate

    high = to_int(item.get("high"))
    if high > current:
        # 정가가 없어도 우리가 직접 관측한 최고가가 있으면 그 기준으로만 표시한다.
        # 반환 rate는 0으로 둬 '정가 대비 특가' 배지·정렬·설명과 섞이지 않게 한다.
        saved = high - current
        rate = (saved * 1000 // high) / 10
        return (f'<div class="reference-price has-discount observed"><div class="reference-top">'
                f'<span class="discount-arrow num" title="득템이 지켜본 기간 중 가장 높았던 가격 대비 할인율">{rate:g}%</span>'
                f'<del class="reference-original num" title="득템이 지켜본 기간 중 가장 높았던 가격">{won(high)}원</del>'
                f'<span class="reference-basis" title="판매처 정가가 아니라 득템이 직접 본 가장 높은 가격입니다">우리가 본 최고가</span></div>'
                f'<div class="reference-line"><span class="reference-current num">{won(current)}원</span>'
                f'<span class="reference-saving num">{won(saved)}원 할인</span></div></div>'), 0
    return (f'<div class="reference-price"><div class="reference-line"><span class="reference-current num">{won(current)}원</span></div><div class="reference-note">정가 정보 미제공</div></div>'), 0




def purchase_terms(item: dict) -> dict:
    """메모에 적힌 배송비·쿠폰·카드 조건만 파싱한다(없는 조건은 만들지 않음)."""
    memo = str(item.get("memo") or "")
    price = to_int(item.get("price"))
    def _amt(pat):
        m = re.search(pat, memo)
        return to_int(m.group(1)) if m else 0
    ship = _amt(r"배송비\s*([\d,]+)\s*원\s*(?:별도|\()")
    included = _amt(r"배송비 포함\s*([\d,]+)\s*원")
    _tm = re.search(r"([0-9][0-9,.]*)\s*(만)?\s*원 이상 무료", memo) or re.search(r"무료배송[^·)]*?([0-9][0-9,.]*)\s*(만)?\s*원 이상", memo)
    threshold = int(float(_tm.group(1).replace(",", "")) * (10000 if _tm.group(2) else 1)) if _tm else 0
    coupon = bool(re.search(r"쿠폰\s*(?:적용가|가|받기|적용|필요)|중복쿠폰|쿠폰\s*\d+종", memo))
    card_price = _amt(r"(?:카드혜택가|결제할인 시|카드 결제 시|결제 시)\s*([\d,]+)\s*원")
    final = included or (price + ship if price and ship else (price if price and item.get("free_shipping") else 0))
    return {"ship": ship, "included": included, "threshold": threshold,
            "coupon": coupon, "card_price": card_price, "final": final}


def purchase_terms_html(item: dict) -> str:
    """실구매가(배송비 포함)를 카드에서 바로 보이게. 조건이 없으면 빈 문자열."""
    t = purchase_terms(item)
    price = to_int(item.get("price"))
    if price <= 0:
        return ""
    bits = []
    if t["final"] and t["final"] != price:
        detail = f"상품가 {won(price)}원 + 배송비 {won(t['ship'])}원" if t["ship"] else "메모에 적힌 배송비 포함 금액"
        bits.append(f'<span class="finalprice">배송비 포함 <strong class="num">{won(t["final"])}원</strong>'
                    f'<small>{detail}</small></span>')
    elif item.get("free_shipping"):
        bits.append(f'<span class="finalprice">무료배송 · 실구매가 <strong class="num">{won(price)}원</strong></span>')
    if t["threshold"]:
        bits.append(f'<span class="termchip" title="이 금액 이상 사면 배송비가 무료입니다">{won(t["threshold"])}원 이상 무료배송</span>')
    if t["coupon"]:
        bits.append('<span class="termchip coupon" title="표시 가격은 쿠폰을 받아 적용한 가격입니다. 판매처에서 쿠폰 받기를 먼저 누르세요">🎟 쿠폰 적용가</span>')
    if t["card_price"] and t["card_price"] < price:
        bits.append(f'<span class="termchip" title="특정 카드·결제 조건을 만족할 때의 가격입니다">카드 조건가 {won(t["card_price"])}원</span>')
    return f'<div class="terms">{"".join(bits)}</div>' if bits else ""


def external_notes(item: dict) -> list[str]:
    """메모 속 외부 서비스 가격 기록(식비세이버 등)만 골라 출처와 함께 보여준다."""
    out = []
    for part in str(item.get("memo") or "").split("·"):
        p = part.strip()
        if any(k in p for k in ("식비세이버", "딜바고")) and "가격" in p:
            out.append(p)
    return out


def price_history_section(item: dict) -> str:
    """상세 페이지 가격 추이 그래프 + 과거 가격 표 + 외부 출처 각주."""
    rows = []
    for d, p in (item.get("history") or []):
        v = to_int(p)
        if v > 0:
            rows.append((str(d), v))
    price = to_int(item.get("price"))
    if price > 0 and (not rows or rows[-1][1] != price):
        rows.append((str(item.get("last_seen") or ""), price))
    ext = external_notes(item)
    ext_html = ""
    if ext:
        lis = "".join(f"<li>{ESC(x)}</li>" for x in ext)
        ext_html = (f'<div class="extnote"><h3>외부 서비스 기록</h3><ul>{lis}</ul>'
                    '<p>위 기록은 외부 가격 추적 서비스에서 옮긴 것으로, 득템이 직접 본 아래 이력과 '
                    '기간·기준이 다를 수 있습니다.</p></div>')
    if len(rows) < 2:
        cur = f"현재 {won(price)}원" if price > 0 else "현재 가격 미확인"
        return ('<section class="dsec phist"><h2>가격 흐름</h2>'
                f'<p class="dnote">득템이 이 상품 가격을 본 기록은 아직 {len(rows)}회뿐이라 '
                f'추이를 그릴 수 없습니다. {cur}을(를) 기준으로 기록을 쌓고 있습니다.</p>'
                f'{ext_html}</section>\n')
    vals = [v for _, v in rows]
    lo, hi = min(vals), max(vals)
    W, H, PAD = 640.0, 150.0, 28.0
    span = max(hi - lo, 1)
    pts = []
    for i, v in enumerate(vals):
        x = PAD + i * (W - 2 * PAD) / max(len(vals) - 1, 1)
        y = H - PAD - (v - lo) / span * (H - 2 * PAD)
        pts.append((round(x, 1), round(y, 1)))
    poly = " ".join(f"{x},{y}" for x, y in pts)
    dots = "".join(f'<circle cx="{x}" cy="{y}" r="3"><title>{ESC(d[:16].replace("T", " "))} · {won(v)}원</title></circle>'
                   for (x, y), (d, v) in zip(pts, rows))
    chart = (f'<svg class="phchart" viewBox="0 0 {W:g} {H:g}" role="img" '
             f'aria-label="가격 추이 그래프, 가장 낮았던 가격 {won(lo)}원, 가장 높았던 가격 {won(hi)}원">'
             f'<polyline points="{poly}" fill="none" stroke="#0b4a3b" stroke-width="2.5" '
             'stroke-linejoin="round" stroke-linecap="round"/>' + dots +
             f'<text x="{PAD:g}" y="16" class="phlab">최고 {won(hi)}원</text>'
             f'<text x="{PAD:g}" y="{H - 6:g}" class="phlab">최저 {won(lo)}원</text></svg>')
    trs = []
    prev = None
    for d, v in rows[-12:]:
        delta = "" if prev is None else (f"▼{won(prev - v)}원" if v < prev else (f"▲{won(v - prev)}원" if v > prev else "—"))
        when = d[:16].replace("T", " ") if len(d) >= 16 else (d or "기록 시각 없음")
        trs.append(f'<tr><td>{ESC(when)}</td><td class="num">{won(v)}원</td><td>{delta}</td></tr>')
        prev = v
    table = ('<table class="phtable"><thead><tr><th>확인 시각</th><th>가격</th><th>직전 대비</th></tr></thead>'
             f'<tbody>{"".join(reversed(trs))}</tbody></table>')
    return ('<section class="dsec phist"><h2>가격 흐름</h2>'
            f'<p class="dnote">득템이 직접 본 가격 {len(rows)}회 기록입니다. '
            f'가장 낮았던 가격 {won(lo)}원 · 가장 높았던 가격 {won(hi)}원.</p>'
            f'{chart}{table}{ext_html}</section>\n')


def stats_html(items: list[dict], total_label: str = "수집된 특가") -> str:
    """히어로 통계 — 실제 데이터로 계산한 긍정 지표만."""
    rates = [price_panel(i)[1] for i in items if price_panel(i)[1] > 0]
    max_rate = max(rates) if rates else 0
    free_n = sum(1 for i in items if i.get("free_shipping"))
    under_n = sum(1 for i in items if 0 < to_int(i.get("price")) <= 10000)
    return (
        f'<div class="stat"><div class="v num">{len(items)}<small>건</small></div>'
        f'<div class="k">{ESC(total_label)}</div></div>'
        f'<div class="stat"><div class="v num">{max_rate:g}<small>%</small></div>'
        '<div class="k">최대 할인율(정가 대비)</div></div>'
        f'<div class="stat"><div class="v num">{free_n}<small>건</small></div>'
        '<div class="k">무료배송 특가</div></div>'
        f'<div class="stat"><div class="v num">{under_n}<small>건</small></div>'
        '<div class="k">1만 원 이하 실속 특가</div></div>')


def src_chips(items: list[dict]) -> str:
    """헤더 수집 칩 — 실제로 물량이 있는 쇼핑몰 상위 3곳만."""
    from collections import Counter
    c = Counter(plat_label(i) for i in items)
    chips = "".join(f'<span class="chip-plat"><i></i>{ESC(name)} {n}</span>'
                    for name, n in c.most_common(3))
    return f'<span class="lbl">수집</span>{chips}'


def srcset_for(url: str) -> str:
    """크기 파라미터가 있는 CDN 주소만 반응형 후보를 만든다(없는 주소는 만들지 않음)."""
    m = re.search(r"w_(\d{3,4})", url or "")
    if not m:
        return ""
    base_w = int(m.group(1))
    cands = sorted({300, 600, base_w})
    return ", ".join(f'{url[:m.start(1)]}{w}{url[m.end(1):]} {w}w' for w in cands)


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


def price_seen_label(item: dict) -> str:
    """카드용 가격 기준 표기 — 언제 본 가격인지 숨기지 않는다."""
    if item.get("manual"):
        return "등록 시점 가격 · 판매처에서 최종 확인"
    rel = rel_time(item.get("last_seen"))
    return f"{rel} 확인 가격 · 판매처에서 최종 확인" if rel else "판매처에서 최종 가격 확인"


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


def price_position_stats(item: dict) -> dict | None:
    """관측 가격 위치 판정에 쓰는 수치. 가격 미상이면 None."""
    price = to_int(item.get("price"))
    if price <= 0:
        return None
    hist = [to_int(p) for _, p in (item.get("history") or []) if to_int(p) > 0]
    low = observed_low(item)
    high = max(hist + [to_int(item.get("high")) or 0, price])
    pool = hist if hist else [price]
    avg = round(sum(pool) / len(pool))
    n = max(len(hist), len(observed_prices(item)))
    span = high - low
    pos = 0.0 if span <= 0 else max(0.0, min(100.0, (price - low) / span * 100))
    avg_pos = 0.0 if span <= 0 else max(0.0, min(100.0, (avg - low) / span * 100))
    if span <= 0 or n < 2:
        level, verdict = "na", "가격 기록이 아직 1회뿐이라 싼 편인지 판단하기 어렵습니다. 지금 가격을 기준으로 기록을 쌓고 있습니다."
    elif price <= low:
        level, verdict = "low", "지금이 가장 싼 수준입니다 — 득템이 본 가장 낮은 가격과 같거나 가깝습니다."
    elif price >= high:
        level, verdict = "high", "지금은 비싼 편입니다 — 지켜보다가 더 내려갈 때 비교해 보세요."
    elif price <= avg:
        level, verdict = "mid", f"평균 가격 {won(avg)}원보다 낮습니다 — 기록 범위에서 하위 {round(pos)}% 수준입니다."
    else:
        level, verdict = "mid", f"평균 가격 {won(avg)}원보다 높습니다 — 가장 낮았던 가격보다 {won(price - low)}원 높습니다."
    return {"price": price, "low": low, "high": high, "avg": avg, "n": n,
            "pos": round(pos, 1), "avg_pos": round(avg_pos, 1), "level": level, "verdict": verdict}


def price_position_box(item: dict) -> str:
    """딜 상세 상단의 '관측 가격 위치 판정' 박스 (얇은 상세 페이지 보강).

    우리가 쌓은 관측 이력만으로 현재가가 관측 범위(최저~최고) 안 어디인지,
    평균보다 높은지 낮은지를 막대로 보여준다. 가격 미상 상품에서 '0원'은 쓰지 않는다.
    """
    st = price_position_stats(item)
    if not st:
        return ('<section class="posbox posbox-na" aria-label="지금 가격이 싼 편인지">'
                '<div class="poshead"><span class="posk">지금 가격이 싼 편일까?</span><span class="posbadge pos-na">기록 부족</span></div>'
                '<p class="posverdict">가격 정보가 없어 싼 편인지 판단할 수 없습니다. 판매처에서 현재 가격을 확인해 주세요.</p></section>')
    fill = max(0.0, min(100.0, st["pos"]))
    lbl = {"low": "가장 싼 수준", "mid": "중간 수준", "high": "비싼 편", "na": "기록 부족"}[st["level"]]
    return (
        '<section class="posbox" aria-label="지금 가격이 싼 편인지">'
        f'<div class="poshead"><span class="posk" title="득템이 직접 본 가격 기록과 비교한 결과입니다">지금 가격이 싼 편일까?</span><span class="posbadge pos-{st["level"]}">{lbl}</span></div>'
        f'<p class="posverdict">{ESC(st["verdict"])}</p>'
        '<div class="posbar" role="img" aria-label="가장 낮았던 가격과 가장 높았던 가격 사이 현재 가격 위치">'
        f'<span class="posfill" style="width:{fill:g}%"></span>'
        f'<span class="posavg" style="left:{st["avg_pos"]:g}%" title="평균 가격 {won(st["avg"])}원"></span>'
        f'<span class="poscur" style="left:{fill:g}%"><b>현재 {won(st["price"])}원</b></span>'
        '</div>'
        '<div class="posscale">'
        f'<span><b>가장 낮았던 가격</b> {won(st["low"])}원</span>'
        f'<span><b>평균 가격</b> {won(st["avg"])}원</span>'
        f'<span><b>가장 높았던 가격</b> {won(st["high"])}원</span>'
        '</div>'
        f'<div class="posmeta">가격 기록 {st["n"]}회 기준 · 현재가 {won(st["price"])}원은 기록 범위의 {st["pos"]:g}% 지점</div>'
        '</section>'
    )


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
        "title": "식품 핫딜·특가 — 오늘 갱신 | {site}",
        "desc": "식품 핫딜 {n}건을 추천순으로 정리했습니다. 과일·간식·간편식·정육·수산 특가를 마트 가격과 비교하세요. {time} 갱신.",
        "lead": "과일·간식·간편식·정육·수산까지, 마트에서 사기 전에 가격을 먼저 비교하세요. 식품은 신선도와 유통기한이 중요하므로 표시 가격과 함께 판매처의 배송 조건을 꼭 확인하세요.",
        "faq": (
            ("식품 특가는 얼마나 자주 바뀌나요?", "식품은 판매처 재고·행사에 따라 가격이 자주 바뀝니다. 득템은 매시간 제휴 API에서 다시 받아 오고, 이 페이지의 확인 시각을 기준으로 가격을 표시합니다."),
            ("식품 가격에 배송비가 포함되어 있나요?", "표시 가격은 상품 가격이며 배송비는 포함되지 않을 수 있습니다. 냉장·냉동 상품은 별도 배송비가 붙는 경우가 많으니 결제 전 판매처에서 총 결제액을 확인하세요."),
        ),
    },
    "뷰티": {
        "title": "뷰티 핫딜·특가 — 오늘 갱신 | {site}",
        "desc": "뷰티 핫딜 {n}건을 추천순으로 정리했습니다. 스킨케어·메이크업·헤어·바디 특가를 용량당 가격과 함께 비교하세요. {time} 갱신.",
        "lead": "스킨케어·메이크업·헤어·바디 제품을 할인 폭이 큰 순서로 모았습니다. 같은 제품이라도 용량·구성에 따라 단위 가격이 달라지니 함께 비교해 보세요.",
        "faq": (
            ("화장품 정가 할인율을 그대로 믿어도 되나요?", "브랜드 정가는 행사 때 올려 표시되는 경우가 있습니다. 득템은 정가 대신 지금까지 직접 관측한 최고가와 비교한 하락 폭을 함께 보여줍니다."),
            ("뷰티 제품의 유통기한은 어디서 확인하나요?", "표시 가격·재고는 판매처 기준입니다. 제조일·유통기한·사용기한은 판매처 상품 페이지의 상세 정보에서 확인하세요."),
        ),
    },
    "패션": {
        "title": "패션 핫딜·특가 — 오늘 갱신 | {site}",
        "desc": "패션 핫딜 {n}건을 추천순으로 정리했습니다. 의류·신발·잡화 특가를 모았습니다. 사이즈·교환 조건을 확인하세요. {time} 갱신.",
        "lead": "의류·신발·잡화 특가를 모았습니다. 사이즈와 소재는 판매처마다 표기가 다를 수 있고, 시즌오프 상품은 교환·반품이 제한되는 경우가 있으니 결제 전 약관을 확인하세요.",
        "faq": (
            ("패션 상품은 교환·반품이 되나요?", "판매처와 상품마다 다릅니다. 특가·시즌오프 상품은 단순 변심 반품이 제한되는 경우가 있으므로 구매 전 판매처의 교환·반품 안내를 확인하세요."),
            ("사이즈 정보는 어디서 보나요?", "득템은 상품명·가격·판매처만 정리합니다. 실제 사이즈표와 실측 정보는 각 판매처 상품 페이지에서 확인하세요."),
        ),
    },
    "디지털": {
        "title": "디지털 핫딜·특가 — 오늘 갱신 | {site}",
        "desc": "디지털 핫딜 {n}건을 추천순으로 정리했습니다. 노트북·모니터·주변기기·생활가전 특가를 보증 조건과 함께 비교하세요. {time} 갱신.",
        "lead": "노트북·모니터·주변기기부터 생활가전까지 한 이름으로 모았습니다(예전 '가전' 카테고리를 합쳤습니다). 같은 모델이라도 리퍼·병행·정품 여부에 따라 가격과 보증이 달라집니다.",
        "faq": (
            ("가전·디지털은 왜 한 카테고리인가요?", "예전에 '가전'과 '디지털'로 나뉘어 있던 카테고리를 '디지털' 하나로 통일했습니다. 같은 상품이 두 페이지에 중복 노출되지 않게 하기 위해서입니다."),
            ("리퍼·병행 상품도 포함되나요?", "포함될 수 있습니다. 보증 기간과 A/S 주체가 다를 수 있으니 상품명과 판매처의 보증 안내를 확인하세요."),
        ),
    },
    "생활": {
        "title": "생활용품 핫딜·특가 — 오늘 갱신 | {site}",
        "desc": "생활용품 핫딜 {n}건을 추천순으로 정리했습니다. 생필품·주방·욕실·세제 특가를 단위 가격과 함께 비교하세요. {time} 갱신.",
        "name": "생활용품",
        "lead": "생필품·주방·욕실·세제처럼 자주 사는 물건의 특가를 모았습니다. 대용량·묶음 상품은 100g·100ml당 가격으로 환산해 비교하면 실제로 싼지 판단하기 쉽습니다.",
        "faq": (
            ("생필품은 묶음 구매가 유리한가요?", "항상 그렇지는 않습니다. 용량과 개수를 나눠 단위 가격을 계산하고, 보관 공간과 유통기한도 함께 고려하세요."),
            ("배송비가 따로 붙나요?", "표시 가격은 상품 가격입니다. 묶음·대용량 상품은 배송비가 붙는 경우가 있으니 결제 전 판매처에서 총액을 확인하세요."),
        ),
    },
    "여행": {
        "title": "여행 핫딜·특가 — 호텔·투어 | {site}",
        "desc": "여행 핫딜 {n}건을 추천순으로 정리했습니다. 호텔·항공권·투어·입장권 특가를 날짜·환불 조건과 함께 확인하세요. {time} 갱신.",
        "lead": "호텔·항공권·투어·입장권 특가를 모았습니다. 여행 상품은 날짜·인원·환불 규정에 따라 실제 결제액이 크게 달라지므로 반드시 조건을 확인하세요.",
        "faq": (
            ("여행 상품 가격은 1인 기준인가요?", "상품마다 다릅니다. 1인·1박 기준인지, 세금·수수료가 포함인지 판매처 페이지에서 확인해야 합니다."),
            ("취소·환불은 어떻게 되나요?", "상품별 취소 규정이 다릅니다. 특가 상품은 환불 불가 조건이 붙는 경우가 많으니 결제 전에 확인하세요."),
        ),
    },
    "기타": {
        "title": "기타 핫딜·특가 — 오늘 갱신 | {site}",
        "desc": "기타 핫딜 {n}건을 추천순으로 정리했습니다. 카테고리를 확정하지 못한 특가를 모았습니다. {time} 갱신.",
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
        "title": f"{cname} 핫딜·특가 — 오늘 갱신 | {{site}}",
        "desc": f"{cname} 핫딜 {{n}}건을 추천순으로 정리했습니다. 표시 가격은 수집 시점 기준입니다. {{time}} 갱신.",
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
 ".reference-top{display:flex;align-items:center;gap:6px;row-gap:3px;flex-wrap:wrap;line-height:1.35}"
 ".discount-arrow{display:inline-flex;align-items:center;justify-content:center;background:#e60023;color:#fff;font-size:15px;font-weight:800;line-height:1.25;padding:3px 7px 7px;clip-path:polygon(0 0,100% 0,100% 76%,50% 100%,0 76%);white-space:nowrap}"
 ".reference-basis{font-size:11px;color:#8a8a8f;white-space:nowrap}"
 ".reference-line{display:flex;align-items:baseline;gap:7px;row-gap:2px;flex-wrap:wrap;line-height:1.35;margin-top:2px}"
 ".reference-current{font-size:28px;font-weight:800;letter-spacing:-.7px;color:#e60023;white-space:nowrap}"
 ".reference-original{font-size:16px;font-weight:400;color:#99999e;text-decoration:line-through;text-decoration-thickness:1px;white-space:nowrap}"
 ".reference-saving{font-size:13px;font-weight:700;color:#e33f43;letter-spacing:-.3px;white-space:nowrap}"
 ".reference-note{font-size:11px;line-height:1.5;color:#8a8a8f;margin-top:3px}"
 "@media(max-width:600px){.reference-current{font-size:23px}.reference-original{font-size:14px}.discount-arrow{font-size:13px;padding:2px 6px 6px}.reference-saving{font-size:12px}}"
 ".sp{width:96px;height:18px;color:#8C9A91}.sp polyline{fill:none;stroke:currentColor;stroke-width:1.5;vector-effect:non-scaling-stroke}"
 ".chg{display:inline-flex;align-items:center;font-size:11px;font-weight:800;border-radius:5px;padding:1px 5px}"
 ".chg.down{color:#0b6b45;background:#e6f4eb}.chg.up{color:#a8482f;background:#fbeee9}"
 ".cseen{font-size:11px;color:#8a8a8f;margin:2px 0 0;line-height:1.4}")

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
 ".dended{display:inline-flex;align-items:center;gap:6px;background:#f2f4f3;color:#5c6b63;border-radius:8px;padding:6px 10px;font-size:12px;font-weight:800;margin:2px 0 8px}"
 ".ddisclosure{margin:10px 0 0;padding:9px 12px;background:#f4f8f6;border:1px solid #dce5df;border-left:3px solid #0B4A3B;border-radius:8px;font-size:12.5px;line-height:1.6;color:#3d4a43;font-weight:600}")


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

# 토스쇼핑 쉐어링크(제휴) 필수 대가성 고지 — 토스쇼핑 안내 문구 그대로.
TOSS_DISCLOSURE = "이 포스팅은 토스쇼핑 쉐어링크 활동의 일환으로, 이에 따른 일정액의 수수료를 제공받습니다."


def is_toss_affiliate(item: dict) -> bool:
    """토스쇼핑 쉐어링크 제휴 상품인지 — 전용 고지 문구를 붙일 대상."""
    url = str(item.get("url") or "").lower()
    return (str(item.get("platform") or "").lower() == "toss"
            or str(item.get("mall_name") or "").strip() == "토스쇼핑"
            or "toss.shopping" in url or "sharelink.toss.im" in url)


def toss_disclosure_html(item: dict) -> str:
    """토스쇼핑 쉐어링크 상품 상세에만 붙는 전용 고지 박스. 해당 없으면 빈 문자열."""
    if not is_toss_affiliate(item):
        return ""
    return f'<p class="ddisclosure">{TOSS_DISCLOSURE}</p>'


def deal_page(item: dict, base: str, css: str, at: datetime, site_name: str,
              cat_name: str, cat_href: str,
              related: list[tuple[str, str]] | None = None) -> str:
    """상품 1건짜리 랜딩 페이지. 검색 롱테일(상품명 검색) 유입용 — hotdeal.dad /deal/ID 대응."""
    name = str(item.get("name") or "")
    pricing, rate = price_panel(item)
    price = to_int(item.get("price"))
    mall = plat_label(item)
    ls = str(item.get("last_seen") or "")
    seen = (ls[5:10].replace("-", ".") + " " + ls[11:16]) if len(ls) >= 16 else ""
    rel = rel_time(ls, at)
    short = name if len(name) <= 38 else name[:37] + "…"
    # 제목은 상품명+가격+판매처로 검색 의도에 맞춘다. 맨 '최저가'는 단정 근거가
    # 없어 쓰지 않고, 관측 이력 2회 이상이고 현재가가 우리가 본 관측 최저가
    # 이하일 때만 '관측 최저가'로 한정해 쓴다.
    if price > 0 and len(observed_prices(item)) >= 2 and price <= observed_low(item):
        title = f"{short} {won(price)}원 관측 최저가·특가 — {mall} | {site_name}"
    elif price > 0:
        title = f"{short} {won(price)}원 특가 — {mall} | {site_name}"
    else:
        title = f"{short} 특가 — {mall} | {site_name}"
    if price > 0 and 0 < rate < 80:
        # 할인율은 정가 대비임을 명시한다. 80% 이상은 부풀린 정가로 보고 제외.
        desc = f"{short} {won(price)}원 · {mall} 정가 대비 {rate:g}% 할인 — {site_name}에서 가격 확인"
    elif price > 0:
        desc = f"{short} {won(price)}원 · {mall} 특가 — {site_name}에서 가격 확인"
    else:
        # 가격 미상 상품의 메타 설명에 '0원'이 나가지 않게 한다
        desc = f"{short} 특가 · {mall} — 판매처에서 가격 확인"
    desc = _clip80(desc)
    img = str(item.get("image") or "")
    has_img = img.startswith(("http://", "https://", "data:image/", "assets/"))
    if img.startswith("https://"):
        og_img = img
    elif img.startswith("assets/"):
        og_img = base + img
    else:
        og_img = base + "assets/og-cover.png"
    url = str(item.get("url") or base)
    canon = base + deal_slug(item)
    share_canon = canon + "?" + SHARE_UTM
    pos_html = price_position_box(item)
    low = to_int(item.get("low")) or price
    high = to_int(item.get("high")) or to_int(item.get("base_price")) or price
    chg = change_badge(item)
    # Search Console: offers/review/aggregateRating 이 없는 Product 는 오류다.
    # 가격 미상(0원) 상품은 Product 스키마를 넣지 않고 BreadcrumbList 만 내보낸다.
    ld_nodes: list[dict] = []
    if price > 0:
        product_ld: dict = {"@type": "Product", "name": name, "description": desc, "url": canon}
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
    price_note = (f"가장 낮았던 가격 {won(low)}원 · 가장 높았던 가격 {won(high)}원" if low > 0 and high > 0
                  else "가격 기록은 판매처에서 확인")
    rel_html = ""
    if related:
        rows = "".join(f'<li><a href="{ESC(u)}">{ESC(n)}</a></li>' for n, u in related)
        rel_html = ('  <section class="dsec"><h2>지금 많이 내려간 다른 특가</h2>'
                    f'<ul class="drel">{rows}</ul></section>\n')
    rel_html = compare_section(item) + rel_html
    end_html = ""
    if ends_soon(item, at, hours=72) and item.get("ends_label"):
        end_html = f'<div class="dend">마감 {ESC(item.get("ends_label"))} — 지나면 판매처에서 내려갈 수 있습니다</div>'
    share_html = (
        '<button class="sharebtn2" type="button" aria-label="이 특가 공유하기" '
        f'data-share-name="{ESC(name)}" data-share-url="{ESC(share_canon)}" data-share-price="{ESC(display_price(item))}">'
        '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
        '<path d="M12 16V4M12 4L7 9M12 4l5 5"/><path d="M5 14v5a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1v-5"/></svg> 공유하기</button>'
    )
    return f"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="utf-8">
{HEAD_META}
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{ESC(title)}</title>
<meta name="description" content="{ESC(desc)}">
<link rel="canonical" href="{ESC(canon)}">
{RSS_LINK}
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
<link rel="stylesheet" href="{asset_href('base.css')}">
<style>
{PRICE_CSS}
{DEAL_CSS}
</style>
</head>
<body>
<div class="topbar"><div class="wrap"><p><span>이 페이지는 <b>쿠팡파트너스·애드픽·링크프라이스·토스쇼핑 쉐어링크 제휴 링크</b>를 포함하며, 구매 발생 시 운영자가 일정액의 수수료를 받습니다. 표시 가격은 수집 시점 기준입니다.</span></p></div></div>
<main class="dwrap">
  <nav class="dcrumb"><a href="/">{ESC(site_name)} 홈</a> › <a href="{ESC(cat_href)}">{ESC(cat_name)} 핫딜</a></nav>
  {pos_html}
  <div class="dgrid">
    <div class="dimg{' img-broken' if not has_img else ''}"><span class="thumb-fallback" aria-hidden="true"><span class="tf-icon"></span>이미지 준비 중</span>{f'<img src="{ESC(img)}" alt="{ESC(name)}" loading="lazy" decoding="async" referrerpolicy="no-referrer" onerror="var b=this.closest(&quot;.dimg&quot;);if(b)b.classList.add(&quot;img-broken&quot;)">' if has_img else ''}</div>
    <div>
      <h1 class="dh1">{ESC(name)}</h1>
      {pricing}{purchase_terms_html(item)}
      <div class="dspark">{spark(item.get("history"))} {chg} <span>{price_note}</span></div>
      <a class="dcta" href="{ESC(url)}" target="_blank" rel="nofollow sponsored noopener">판매처에서 가격 확인하기 →</a>
      {end_html}
      {toss_disclosure_html(item)}
      <div class="dshare">{share_html} <button class="favbtn favbtn-lg" type="button" aria-pressed="false" data-fav-id="{ESC(item.get('id') or deal_slug(item))}" data-fav-name="{ESC(name)}" data-fav-url="{ESC(deal_slug(item))}" data-fav-price="{price}">♡ 찜하기</button> <a class="dshare-link" href="today.html">오늘의 핫딜 더 보기</a></div>
      <div class="dmeta">{ESC(mall)} · {(rel + ' · ' + seen + ' KST 확인') if seen else '등록 시점 가격'} · 카테고리 {ESC(cat_name)} · 가격·재고는 판매처에서 확인하세요</div>
    </div>
  </div>
  <section class="dsec">
    <h2>{ESC(short)} — 지금 얼마까지 내려왔나?</h2>
    <p>{ESC(site_name)}은 여러 쇼핑몰의 <b>핫딜·특가</b>를 매시간 모아 가격 흐름과 함께 보여줍니다. {why}</p>
    <p>가격은 수집 시점 기준이며 이후 변동될 수 있습니다. <a href="/">오늘의 핫딜 전체 보기</a> · <a href="today.html">날짜별 핫딜</a> · <a href="{ESC(cat_href)}">{ESC(cat_name)} 핫딜 모아보기</a></p>
  </section>
{price_history_section(item)}{rel_html}  <div class="dfoot">상품 링크는 제휴 링크이며 구매 시 운영자가 수수료를 받습니다(판매처 부담 — 방문자 결제가는 동일).<br>
  사업자등록번호 441-06-03229 · 통신판매업신고 제2026-경기시흥-2097호 · 상호 프로다팜 · 대표 김두원 · 문의 k.doowon@gmail.com<br>
  <a href="privacy.html">개인정보처리방침</a> · <a href="terms.html">이용약관</a> · <a href="guides.html">쇼핑 가이드</a> · <a href="rss.xml">RSS</a></div>
</main>
<script src="{asset_href('site.js')}" defer></script>
</body>
</html>
"""


def ended_page(rec: dict, base: str, css: str, at: datetime, site_name: str,
               cat_href: str, related: list[tuple] | None = None,
               related_title: str | None = None) -> str:
    """수집에서 빠진(=판매가 끝난) 상품 페이지.

    예전 빌드는 이런 페이지를 바로 지워 404가 됐다. 그러면 검색으로 들어온 방문자도
    잃고 색인도 끊긴다. 대신 '종료' 상태를 남기고 지금 뜬 특가로 안내한다.
    (noindex,follow — 내용이 더 이상 특가가 아니므로 색인은 하지 않고 링크만 따라가게)
    2026-12-19: 상단 '종료된 특가' 배지 + JSON-LD availability=OutOfStock
    + 같은 카테고리 진행 중인 대안 딜 추천 링크를 상단에 배치.
    """
    name = str(rec.get("name") or "")
    short = name if len(name) <= 38 else name[:37] + "…"
    cat_name = str(rec.get("category") or "기타")
    canon = base + str(rec.get("slug") or "")
    last = str(rec.get("last_seen") or "")
    seen = (last[5:10].replace("-", ".") + " " + last[11:16]) if len(last) >= 16 else ""
    price = to_int(rec.get("price"))
    img = str(rec.get("image") or "")
    has_img = img.startswith(("http://", "https://", "data:image/", "assets/"))
    title = f"{short} 판매 종료 — 대안 특가 | {site_name}"
    desc = _clip80(f"{short} 특가가 종료되었습니다."
                   + (f" 마지막 확인 가격 {won(price)}원 ·" if price > 0 else "")
                   + f" 같은 카테고리({cat_name}) 진행 중인 대안 특가를 {site_name}에서 확인하세요.")
    og_img = img if img.startswith("https://") else base + "assets/og-cover.png"
    ld_nodes: list[dict] = []
    rec_url = str(rec.get("url") or "")
    if price > 0:
        # 종료된 딜도 구조화 데이터상 '품절(OutOfStock)'로 명시한다.
        offer = {"@type": "Offer", "price": str(price), "priceCurrency": "KRW",
                 "availability": "https://schema.org/OutOfStock",
                 "url": rec_url if rec_url.startswith(("http://", "https://")) else canon}
        prod = {"@type": "Product", "name": name, "url": canon, "offers": offer}
        if img.startswith("https://"):
            prod["image"] = [img]
        ld_nodes.append(prod)
    ld_nodes.append(_breadcrumb_ld(base, [(site_name + " 홈", base),
                                          (f"{cat_name} 핫딜", base + cat_href if cat_href else ""),
                                          (short, canon)]))
    ld = {"@context": "https://schema.org", "@graph": ld_nodes}
    ld_s = json.dumps(ld, ensure_ascii=False).replace("</", "<\\/")
    _last_dt = _parse_dt(last)
    robots = "index,follow" if _last_dt and (at - _last_dt) <= timedelta(days=30) else "noindex,follow"
    rel_html = ""
    if related:
        rows = ""
        for row in related:
            n_, u_ = row[0], row[1]
            p_ = to_int(row[2]) if len(row) > 2 else 0
            p_html = f' <span class="altprice num">{won(p_)}원</span>' if p_ > 0 else ""
            rows += f'<li><a href="{ESC(u_)}">{ESC(n_)}</a>{p_html}</li>'
        rtitle = related_title or f"같은 카테고리({cat_name}) 진행 중인 대안 특가"
        rel_html = ('  <section class="dsec altdeals"><h2>' + ESC(rtitle) + '</h2>'
                    f'<ul class="drel">{rows}</ul>'
                    f'<p class="dnote">종료된 특가 대신 지금 진행 중인 특가입니다. <a href="today.html">오늘의 핫딜</a> · '
                    f'<a href="{ESC(cat_href or "/")}">{ESC(cat_name)} 핫딜 모아보기</a></p></section>\n')
    return f"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="utf-8">
{HEAD_META}
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{ESC(title)}</title>
<meta name="description" content="{ESC(desc)}">
<link rel="canonical" href="{ESC(canon)}">
{RSS_LINK}
<meta name="robots" content="{robots}">
<meta name="theme-color" content="#0B4A3B">
<link rel="icon" type="image/svg+xml" href="favicon.svg">
<meta property="og:title" content="{ESC(title)}">
<meta property="og:description" content="{ESC(desc)}">
<meta property="og:type" content="website">
<meta property="og:url" content="{ESC(canon)}">
<meta property="og:site_name" content="{ESC(site_name)}">
<meta property="og:locale" content="ko_KR">
<meta property="og:image" content="{ESC(og_img)}">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="{ESC(title)}">
<meta name="twitter:description" content="{ESC(desc)}">
<meta name="twitter:image" content="{ESC(og_img)}">
{GA_SNIPPET}
<link href="https://cdn.jsdelivr.net/gh/orioncactus/pretendard@v1.3.9/dist/web/variable/pretendardvariable-dynamic-subset.min.css" rel="stylesheet">
<link rel="stylesheet" href="{asset_href('base.css')}">
<script type="application/ld+json">{ld_s}</script>
<style>
{PRICE_CSS}
{DEAL_CSS}
.dended{{display:inline-flex;align-items:center;gap:6px;background:#fbeee9;color:#a8482f;border-radius:8px;padding:7px 11px;font-size:13px;font-weight:800;margin-top:10px;border:1px solid #f1d3c6}}
.altdeals{{border-top:2px solid #0B4A3B;background:#f8fbf9;border-radius:12px;padding:14px 16px;margin-top:18px}}
.altdeals h2{{margin-bottom:8px}}
.altprice{{color:#0b4a3b;font-weight:800;font-size:12px;margin-left:4px}}
</style>
</head>
<body>
<div class="topbar"><div class="wrap"><p><span>이 페이지는 종료된 특가를 보관한 페이지입니다. 표시 가격은 마지막으로 확인한 시점 기준입니다.</span></p></div></div>
<main class="dwrap">
  <nav class="dcrumb"><a href="/">{ESC(site_name)} 홈</a> › <a href="{ESC(cat_href)}">{ESC(cat_name)} 핫딜</a> › 종료된 특가</nav>
  <div class="dgrid">
    <div class="dimg{' img-broken' if not has_img else ''}"><span class="thumb-fallback" aria-hidden="true"><span class="tf-icon"></span>이미지 없음</span>{f'<img src="{ESC(img)}" alt="{ESC(name)}" loading="lazy" decoding="async" referrerpolicy="no-referrer" onerror="var b=this.closest(&quot;.dimg&quot;);if(b)b.classList.add(&quot;img-broken&quot;)">' if has_img else ''}</div>
    <div>
      <div class="dended">종료된 특가</div>
      <h1 class="dh1">{ESC(name)}</h1>
      <div class="reference-price"><div class="reference-line"><span class="reference-current num">{won(price)+'원' if price else '가격 미확인'}</span></div>
      <div class="reference-note">마지막 확인 {ESC(seen or '기록 없음')} KST · 판매 종료</div></div>
      <p class="dmeta">이 특가는 수집 목록에서 내려갔습니다. 판매처에서 다시 판매되거나 가격이 바뀌었을 수 있으니 아래에서 현재 상태를 확인하세요.</p>
      {f'<a class="dcta" href="{ESC(rec_url)}" target="_blank" rel="nofollow sponsored noopener">판매처에서 현재 상태 확인 →</a>' if rec_url.startswith('http') else ''}
      {toss_disclosure_html(rec)}
      <div class="dshare"><button class="sharebtn2" type="button" data-share-name="{ESC(name)}" data-share-url="{ESC(canon)}?{SHARE_UTM}" data-share-price="{ESC(won(price) + '원' if price else '')}">공유하기</button></div>
      <div class="dmeta"><a href="{ESC(cat_href)}">{ESC(cat_name)} 핫딜 모아보기</a> · <a href="/">오늘의 특가 전체 보기</a> · <a href="today.html">오늘의 핫딜</a></div>
    </div>
  </div>
{rel_html}  <div class="dfoot">이 페이지는 종료된 특가의 기록입니다. 사업자등록번호 441-06-03229 · 통신판매업신고 제2026-경기시흥-2097호 · 상호 프로다팜 · 대표 김두원 · 문의 k.doowon@gmail.com<br>
  <a href="privacy.html">개인정보처리방침</a> · <a href="terms.html">이용약관</a> · <a href="guides.html">쇼핑 가이드</a></div>
</main>
<script src="{asset_href('site.js')}" defer></script>
</body>
</html>
"""


def guide_page(base: str, css: str, at: datetime, site_name: str, cat_href_map: dict) -> str:
    """정적 콘텐츠 페이지: 정보성 롱테일 검색(핫딜 잘 사는 법 등) 유입용."""
    title = f"핫딜·특가 잘 사는 법 — 쇼핑 가이드 | {site_name}"
    desc = "핫딜·특가를 놓치지 않는 법 — 쿠팡 골드박스 활용, 할인율 구분법, 결제 전 체크리스트를 정리했습니다."
    ld = {"@context": "https://schema.org", "@type": "Article",
          "headline": _short_title(title), "description": desc,
          "dateModified": STATIC_UPDATED.isoformat(timespec="seconds"), "inLanguage": "ko-KR",
          "mainEntityOfPage": base + "guide.html",
          "author": {"@type": "Organization", "name": site_name},
          "publisher": {"@type": "Organization", "name": site_name}}
    ld_s = json.dumps(ld, ensure_ascii=False).replace("</", "<\\/")
    cat_links = " · ".join(
        f'<a href="{ESC(u)}">{ESC(c)} 핫딜</a>' for c, u in sorted(cat_href_map.items())
    )
    return f"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="utf-8">
{HEAD_META}
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{ESC(title)}</title>
<meta name="description" content="{ESC(desc)}">
<link rel="canonical" href="{ESC(base)}guide.html">
{RSS_LINK}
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
<script type="application/ld+json">{ld_s}</script>
{GA_SNIPPET}
<meta name="google-site-verification" content="zXdcn_uuIMezFVBJylEO6_gY6u99-Y6v-V8RSkiqMLI">
<meta name="naver-site-verification" content="df82cb86277613c4417d81f0bc88b224831c542a">
<link href="https://cdn.jsdelivr.net/gh/orioncactus/pretendard@v1.3.9/dist/web/variable/pretendardvariable-dynamic-subset.min.css" rel="stylesheet">
<link rel="stylesheet" href="{asset_href('base.css')}">
<style>
{DEAL_CSS}
.gd{{max-width:760px;margin:0 auto;padding:26px 18px 44px;font-size:14px;line-height:1.85;color:#26332c}}</style>
</head>
<body>
<div class="topbar"><div class="wrap"><p><span>이 페이지의 판매처 링크 중 일부는 <b>제휴 링크</b>이며, 구매 발생 시 운영자가 일정액의 수수료를 받습니다.</span></p></div></div>
<main class="gd">
  <nav class="dcrumb"><a href="/">득템 홈</a> › 쇼핑 가이드</nav>
  <h1>{ESC(_short_title(title))}</h1>
  <div class="up">{STATIC_UPDATED.strftime('%Y.%m.%d')} 기준 · {ESC(site_name)} 정리</div>
  <p>핫딜·특가를 놓치지 않는 법을 정리했습니다. 쿠팡 골드박스 활용, 할인율 구분법, 결제 전 체크리스트 순서로 확인하세요.</p>

  <h2>핫딜은 어디서 터지나?</h2>
  <p>국내에서 규모가 큰 핫딜은 크게 세 곳에서 나옵니다. 첫째, <b>쿠팡 골드박스</b> — 매일 오전 7시에 새 상품으로 바뀌고 인기 품목은 오전~낮 사이에 소진되는 경우가 많습니다. 둘째, <b>11번가·SSG·CJ ONSTYLE 같은 제휴몰의 기획전</b> — 시즌 전환(환절기·명절·블랙프라이데이) 직전에 폭이 큰 딜이 몰립니다. 셋째, <b>브랜드 공식몰의 시즌아웃·리퍼 세일</b> — 수량이 적지만 정가 대비 하락폭이 가장 큽니다. 득템은 이 중 제휴 API로 연결된 곳을 매시간 자동 수집해, 가격이 크게 내려간 순서로 정리해 드립니다.</p>

  <h2>할인율, 왜 조심해야 하나</h2>
  <p>판매자가 표시하는 "정가"는 행사 기간에 맞춰 올려진 경우가 있습니다. 그래서 <b>같은 30% 할인이라도 실제 폭은 다를 수 있습니다</b>. 득템은 판매처가 준 정가 대신 <b>우리가 직접 관측한 최고가</b>를 기준으로 하락폭을 계산해, 마케팅용 할인율과 실제 하락을 구분해 보여줍니다. 상품마다 붙어 있는 스파크라인과 관측 최저·최고가가 그 근거입니다.</p>

  <h2>결제 전 체크리스트</h2>
  <ul>
    <li><b>배송비 포함 총액</b>으로 비교 — 무료배송 표기와 최종 결제액은 다를 수 있습니다.</li>
    <li><b>카드 할인·쿠폰 중복</b> — 판매처 결제 단계에서 추가로 내려가는지 확인하면 더 싸질 때가 많습니다.</li>
    <li><b>가격·재고 변동</b> — 핫딜은 시간 단위로 사라집니다. 득템의 표시 가격은 수집 시점 기준이며, 최종가는 판매처 페이지가 기준입니다.</li>
    <li><b>반품·A/S 조건</b> — 특가 상품은 단순 변심 반품이 제한되는 경우가 있습니다.</li>
  </ul>

  <h2>더 자세한 질문별 가이드</h2>
  <p><a href="guides.html">쿠팡 골드박스 오픈 시간, 관측 가격으로 진짜 할인 구분하는 법, 쿠폰·카드 중복 할인, 만료된 딜 대안 찾기, 1만 원 이하 생필품 고르기</a>를 질문별로 정리했습니다. 품목별로는 <a href="keyword-water.html">생수</a> · <a href="keyword-tissue.html">물티슈·화장지</a> · <a href="keyword-egg.html">계란·식품</a> · <a href="keyword-ramen.html">라면·간편식</a> · <a href="keyword-coffee.html">커피·음료</a> 특가를 모아 보세요.</p>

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
        best = max(rows, key=lambda r: (bool(r.get("pinned")), str(r.get("last_seen") or ""), len(r.get("history") or [])))  # 낡은 낮은 가격보다 신선한 가격 우선
        kept.append(best)
        removed.extend(r for r in rows if r is not best)
    return kept, removed

def card(item: dict, eager: bool = False, hot: bool = False, top3: bool = False) -> str:
    plat = item.get("platform") or "coupang"
    pcls = plat if plat in PLAT_CLASS else "other"
    pname = plat_label(item)
    pkey = plat_key(item)
    # 찜 버튼은 카드 본문(<a class="card-link">) 밖, 카드 하단 줄에 둔다(중첩 앵커 금지).
    dh = DEAL_MAP.get(str(item.get("id") or ""))
    fav_btn = (f'<button class="favbtn" type="button" aria-pressed="false" aria-label="찜하기" '
               f'data-fav-id="{ESC(item.get("id") or dh)}" data-fav-name="{ESC(item["name"])}" '
               f'data-fav-url="{ESC(dh or "")}" data-fav-price="{to_int(item.get("price"))}">♡ 찜</button>')
    # 카드는 할인된 가격까지만 보여준다. 배송비 포함 실구매가·가격 흐름·상세 링크는
    # 카드에서 빼고 상세페이지에만 남긴다. 찜 버튼만 카드 하단에 유지한다.
    foot = f'<div class="cardfoot">{fav_btn}</div>'

    pricing, sale_rate = price_panel(item)
    # 정가 대비 할인율(sale_rate)과 관측 하락률(drop_pct)은 다른 값이다.
    # 배지에는 '정가 대비'임을 밝힌 할인율만, data-drop 정렬 키와 data-rec 점수에는
    # 우리가 직접 관측한 하락만 넣는다.
    drop_amt, drop_pct = observed_drop(item)
    rec = rec_score(item)
    hot_badge = '<span class="hotbadge num">HOT</span>' if hot else ""
    image_url = img_src(item.get("image")).strip()
    has_image = bool(image_url) and image_url.startswith(("http://", "https://", "data:image/", "assets/"))
    onerr = "var b=this.closest('.thumb,.fimg,.rrow');if(b)b.classList.add('img-broken')"
    if has_image:
        image_attrs = (f'src="{image_url}" loading="eager"' if eager else f'data-src="{image_url}" class="preload-image" loading="lazy"')
        ss = srcset_for(image_url)
        ss_attr = f' srcset="{ESC(ss)}" sizes="(max-width:600px) 50vw, 320px"' if ss and eager else (f' data-srcset="{ESC(ss)}" sizes="(max-width:600px) 50vw, 320px"' if ss else ' sizes="(max-width:600px) 50vw, 320px"')
        img_html = f'<img {image_attrs}{ss_attr} alt="{ESC(item["name"])}" decoding="async" referrerpolicy="no-referrer" onerror="{onerr}">'
        fallback = '' if eager else f'<noscript><img src="{image_url}" alt="{ESC(item["name"])}" loading="lazy" decoding="async"></noscript>'
        thumb_class = "thumb banner-thumb" if item.get("image_kind") == "affiliate_banner" else "thumb"
    else:
        # 이미지 주소가 아예 없으면 빈 <img> 를 만들지 않고 대체 표시를 바로 보여준다
        img_html, fallback = "", ""
        thumb_class = ("thumb banner-thumb" if item.get("image_kind") == "affiliate_banner" else "thumb") + " img-broken"
    # 공유는 제휴 원링크가 아니라 사이트 안 상세 페이지 + UTM 주소를 쓴다(원링크 중복 제거로 카드도 짧아짐)
    s_url = share_url(dh or "")
    return f'''<article class="card" data-favid="{ESC(item.get('id') or dh)}" data-cat="{ESC(item.get('category'))}" data-price="{item['price']}" data-rec="{rec:g}" data-drop="{drop_pct:g}" data-dropamt="{drop_amt}" data-sale="{sale_rate:g}" data-ts="{ESC(item.get('last_seen'))}" data-plat="{ESC(pkey)}"{' data-top3="1" style="display:none"' if top3 else ''}>
<a class="card-link" href="{ESC(item.get('url'))}" target="_blank" rel="nofollow sponsored noopener" aria-label="{ESC(item['name'])}">
<div class="{thumb_class}"><span class="thumb-fallback" aria-hidden="true"><span class="tf-initial">{ESC(str(item["name"])[:1])}</span>{ESC(item.get("category") or "특가")} · 이미지 준비 중</span>{img_html}{fallback}<span class="pbadge {pcls}"><i></i>{pname}</span>{hot_badge}</div>
<div class="cbody"><p class="ctitle">{ESC(item['name'])}</p>{pricing}<p class="cseen">{ESC(price_seen_label(item))}</p></div>
</a>
{foot}
<button class="sharebtn" type="button" aria-label="이 상품 공유" data-share-name="{ESC(item['name'])}" data-share-url="{ESC(s_url)}" data-share-price="{display_price(item)}"><svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 16V4M12 4L7 9M12 4l5 5"/><path d="M5 14v5a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1v-5"/></svg></button>
</article>'''


def hero(item: dict) -> str:
    pricing, rate = price_panel(item)
    sale_badge = (f'<span class="reference-badge num" title="판매처가 제공한 정가 대비">{rate:g}% 특가</span>'
                  if rate else "")
    platform = item.get("platform_label") or PLAT_NAMES.get(item.get("platform"), "특가")
    return f"""<a class="feature" href="{ESC(item.get('url'))}" target="_blank" rel="nofollow sponsored noopener">
      <div class="ftop"><span class="feature-kicker">오늘 눈여겨볼 특가</span><span class="feature-platform">{ESC(platform)}</span></div>
      <div class="fimg"><span class="thumb-fallback" aria-hidden="true"><span class="tf-initial">{ESC(str(item['name'])[:1])}</span>{ESC(item.get('category') or '특가')} · 이미지 준비 중</span><img src="{img_src(item.get('image'))}" alt="{ESC(item['name'])}" loading="eager" fetchpriority="high" decoding="async" referrerpolicy="no-referrer"></div>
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
     "여러 쇼핑몰의 제휴 API와 직접 확인한 특가를 매시간 모아 보여줍니다. 기본은 최근 48시간 실제 가격 하락·수집 신선도·1만원 이하 실용 특가를 함께 본 추천순이고, 최근 수집순·낮은 가격순·가격 하락순으로 다시 정렬해 볼 수 있습니다."),
    ("표시된 가격이 실제 결제 금액과 다를 수 있나요?",
     "가능합니다. 표시 가격은 수집 시점 기준이며 이후 변동될 수 있으므로, 결제 전에 각 판매처 상품 페이지에서 최종 가격을 확인하세요."),
    ("회원가입이나 개인정보 입력이 필요한가요?",
     "필요 없습니다. 로그인·회원가입 없이 볼 수 있고, 찜 목록은 이 브라우저에만 저장됩니다. 방문 통계(GA4)는 개인정보처리방침에서 끌 수 있습니다."),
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
           breadcrumbs: list[tuple[str, str]] | None = None,
           site_name: str = "득템", site_desc: str = "") -> str:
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
    website: dict = {"@type": "WebSite", "name": site_name,
                     "url": urljoin(base, "/"), "inLanguage": "ko-KR"}
    if site_desc:
        website["description"] = site_desc
    ld_nodes: list[dict] = [website]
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
""" + HEAD_META + """
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>""" + ESC(title) + """</title>
<meta name="robots" content="noindex">
""" + RSS_LINK + """
<link rel="icon" type="image/svg+xml" href="favicon.svg">
""" + GA_SNIPPET + """
<link href="https://cdn.jsdelivr.net/gh/orioncactus/pretendard@v1.3.9/dist/web/variable/pretendardvariable-dynamic-subset.min.css" rel="stylesheet">
<link rel="stylesheet" href=""" + asset_href("base.css") + """>
<style>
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
  <p style="margin-top:6px"><a href="search.html">통합 검색</a> · <a href="today.html">오늘의 핫딜</a> · <a href="guides.html">쇼핑 가이드</a></p>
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
{HEAD_META}
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{ESC(title)} — {ESC(site_name)}</title>
<meta name="description" content="{ESC(desc)}">
<link rel="canonical" href="{ESC(base + path)}">
{RSS_LINK}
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
<link rel="stylesheet" href="{asset_href('base.css')}">
<style>
{LEGAL_CSS}
.dcrumbs{{font-size:12px;color:#64736b;margin-bottom:12px}}.dcrumbs a{{color:#0b4a3b;font-weight:700}}
</style>
</head>
<body>
<div class="topbar"><div class="wrap"><p><span>이 페이지는 <b>쿠팡파트너스·애드픽·링크프라이스·토스쇼핑 쉐어링크 제휴몰 링크</b>를 포함하며, 구매 발생 시 운영자가 일정액의 수수료를 받습니다.</span></p></div></div>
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
<script src="{asset_href('site.js')}" defer></script>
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
  <p><button type="button" class="gatoggle" data-ga-toggle>방문 통계(GA4) 끄기</button>
  이 버튼을 누르면 이 브라우저에서는 GA4 수집이 중단되고, 설정은 이 기기에만 저장됩니다.</p>
  <p>찜하기 목록도 이 브라우저에만 저장되며 서버로 전송되지 않습니다.</p>

  <h2>3. 제3자 서비스</h2>
  <p>페이지를 열면 아래 외부 서비스로 요청이 갈 수 있으며, 그 과정에서 접속 IP·브라우저 정보가 해당 사업자에게 전달됩니다. 이는 각 서비스의 개인정보처리방침을 따릅니다.</p>
  <ul>
    <li>Google Analytics (방문 통계, 사업자: Google LLC)</li>
    <li>Google Fonts·jsDelivr (글꼴·아이콘 로딩)</li>
    <li>상품 이미지를 제공하는 판매처의 이미지 서버</li>
    <li>상품을 눌렀을 때 이동하는 판매처 및 제휴 서비스(쿠팡파트너스·애드픽·링크프라이스·토스쇼핑 쉐어링크 등)</li>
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


# ============================================================ 업그레이드 2026-12-19
# RSS 피드 · 질문형 가이드 · 품목별 랜딩 · 골드박스 랜딩 · 통합 검색
# ============================================================ 

def rss_xml(items: list[dict], base: str, site_name: str, at: datetime, limit: int = 60) -> str:
    """RSS 2.0 (UTF-8) — 네이버 서치어드바이저·RSS 리더 호환. 최신 유효 딜만."""
    def x(s) -> str:
        return _xml_esc(str(s or ""))

    rows: list[str] = []
    for it in recent_first(items)[:limit]:
        slug = DEAL_MAP.get(str(it.get("id") or "")) or deal_slug(it)
        link = base + slug
        name = str(it.get("name") or "")
        price = to_int(it.get("price"))
        mall = plat_label(it)
        cat = str(it.get("category") or "기타")
        low = observed_low(it) if price > 0 else 0
        if price > 0:
            desc = f"{name} — {won(price)}원 · {mall} · {cat}"
            if low > 0 and low < price:
                desc += f" · 관측 최저 {won(low)}원"
            elif low > 0:
                desc += f" · 관측 최저 수준"
        else:
            desc = f"{name} — {mall} · {cat} · 가격은 판매처에서 확인"
        d = _parse_dt(it.get("last_seen")) or at
        rows.append(
            "    <item>\n"
            f"      <title>{x(name)}</title>\n"
            f"      <link>{x(link)}</link>\n"
            f"      <guid isPermaLink=\"true\">{x(link)}</guid>\n"
            f"      <description>{x(desc)}</description>\n"
            f"      <category>{x(cat)}</category>\n"
            f"      <pubDate>{_fmt_rfc822(d)}</pubDate>\n"
            "    </item>"
        )
    return ("<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n"
            "<rss version=\"2.0\">\n"
            "  <channel>\n"
            f"    <title>{x(site_name)} — 오늘의 핫딜 · 특가</title>\n"
            f"    <link>{x(base)}</link>\n"
            f"    <description>{x(site_name + '이 매시간 모으는 핫딜·특가 — 관측 가격 이력으로 실제로 내려간 가격을 정리합니다.')}</description>\n"
            "    <language>ko</language>\n"
            f"    <lastBuildDate>{_fmt_rfc822(at)}</lastBuildDate>\n"
            "    <generator>deuktem-build</generator>\n"
            "    <image>\n"
            f"      <url>{x(base)}assets/og-cover.png</url>\n"
            f"      <title>{x(site_name)}</title>\n"
            f"      <link>{x(base)}</link>\n"
            "    </image>\n"
            + ("\n".join(rows) + "\n" if rows else "")
            + "  </channel>\n</rss>\n")


def _simple_shell(*, base: str, path: str, title: str, desc: str, body: str, site_name: str,
                  at: datetime, cat_href_map: dict, ld_nodes: list[dict] | None = None,
                  robots: str = "index,follow", og_type: str = "article") -> str:
    """가이드·품목 랜딩·골드박스·검색 등 공통 레이아웃 (base.css·site.js 외부 캐시)."""
    desc = _clip80(desc)
    canon = base + path
    nodes = list(ld_nodes or [])
    nodes.append(_breadcrumb_ld(base, [(site_name + " 홈", base), (_short_title(title), canon)]))
    ld_s = json.dumps({"@context": "https://schema.org", "@graph": nodes}, ensure_ascii=False).replace("</", "<\\/")
    cat_links = " · ".join(f'<a href="{ESC(u)}">{ESC(c)} 핫딜</a>' for c, u in sorted(cat_href_map.items()))
    return f"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="utf-8">
{HEAD_META}
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{ESC(title)}</title>
<meta name="description" content="{ESC(desc)}">
<link rel="canonical" href="{ESC(canon)}">
{RSS_LINK}
<meta name="robots" content="{ESC(robots)}">
<meta name="theme-color" content="#0B4A3B">
<link rel="icon" type="image/svg+xml" href="favicon.svg">
<meta property="og:title" content="{ESC(title)}">
<meta property="og:description" content="{ESC(desc)}">
<meta property="og:type" content="{ESC(og_type)}">
<meta property="og:url" content="{ESC(canon)}">
<meta property="og:site_name" content="{ESC(site_name)}">
<meta property="og:locale" content="ko_KR">
<meta property="og:image" content="{ESC(base)}assets/og-cover.png">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="{ESC(title)}">
<meta name="twitter:description" content="{ESC(desc)}">
<script type="application/ld+json">{ld_s}</script>
{GA_SNIPPET}
<meta name="google-site-verification" content="zXdcn_uuIMezFVBJylEO6_gY6u99-Y6v-V8RSkiqMLI">
<meta name="naver-site-verification" content="df82cb86277613c4417d81f0bc88b224831c542a">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://cdn.jsdelivr.net/gh/orioncactus/pretendard@v1.3.9/dist/web/variable/pretendardvariable-dynamic-subset.min.css" rel="stylesheet">
<link rel="stylesheet" href="{asset_href('base.css')}">
</head>
<body>
<div class="topbar"><div class="wrap"><p><i class="dot"></i><span>이 페이지는 <b>쿠팡파트너스·애드픽·링크프라이스·토스쇼핑 쉐어링크 제휴몰 링크</b>를 포함하며, 구매 발생 시 운영자가 일정액의 수수료를 받습니다. 표시 가격은 수집 시점 기준이며 최종 가격·재고는 판매처에서 확인하세요.</span></p></div></div>
<header class="simplehead"><div class="wrap">
  <a class="logo" href="/"><span class="mark"></span><span><b>{ESC(site_name)}</b><em>DEUKTEM</em></span></a>
  <nav class="simplenav" aria-label="사이트 안내"><a href="/">전체 특가</a><a href="today.html">오늘의 핫딜</a><a href="coupang-goldbox.html">쿠팡 골드박스</a><a href="guides.html">질문별 가이드</a><a href="guide.html">쇼핑 가이드</a><a href="search.html">통합 검색</a></nav>
  <button class="sharebtn2 pageshare" type="button" data-share-name="{ESC(title)}" data-share-url="{ESC(canon)}?{SHARE_UTM}">이 페이지 공유</button>
  <form class="search" action="search.html" method="get" role="search"><input id="q" name="q" type="search" aria-label="특가 검색" placeholder="특가 검색"><button type="submit" aria-label="통합 검색"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke-width="2.4" stroke-linecap="round"><circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/></svg></button></form>
</div></header>
<main class="spwrap">
{body}
</main>
<footer class="simplefoot"><div class="wrap">
  <p class="flinks"><a href="/">전체 특가</a> · <a href="today.html">오늘의 핫딜</a> · <a href="coupang-goldbox.html">쿠팡 골드박스</a> · <a href="guides.html">질문별 가이드</a> · <a href="guide.html">쇼핑 가이드</a> · <a href="search.html">통합 검색</a> · <a href="rss.xml">RSS</a></p>
  <p class="fcat">카테고리: {cat_links}</p>
  <p>이 페이지의 판매처 링크는 제휴 링크이며 구매 시 운영자가 수수료를 받습니다(판매처 부담 — 방문자 결제가는 동일). 표시 가격은 수집 시점({at.strftime('%Y.%m.%d %H:%M')} KST) 기준이며 이후 변동될 수 있습니다.</p>
  <p>사업자등록번호 441-06-03229 · 통신판매업신고 제2026-경기시흥-2097호 · 상호 프로다팜 · 대표 김두원 · 문의 k.doowon@gmail.com<br><a href="privacy.html">개인정보처리방침</a> · <a href="terms.html">이용약관</a></p>
</div></footer>
<script src="{asset_href('site.js')}" defer></script>
</body>
</html>
"""


def _faq_ld(pairs: list[tuple[str, str]]) -> dict:
    return {"@type": "FAQPage", "mainEntity": [
        {"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in pairs]}


def _faq_block(pairs: list[tuple[str, str]], cls: str = "gfaq") -> str:
    rows = "".join(f'<div class="step"><h3>{ESC(q)}</h3><p>{ESC(a)}</p></div>' for q, a in pairs)
    return f'<section class="{cls}"><h2>자주 묻는 질문</h2>{rows}</section>'


# ---- 질문형 가이드 6편 + 허브
GUIDES: list[dict] = [
    {
        "slug": "guide-goldbox-time.html", "title": "쿠팡 골드박스 오픈 시간 — 몇 시에 열릴까? | 득템", "key": "goldbox",
        "question": "쿠팡 골드박스는 몇 시에 열릴까? 오픈 시간과 이용 팁",
        "desc": "쿠팡 골드박스는 매일 오전 7시에 새 상품으로 바뀌는 와우 회원 전용 특가 코너입니다. 오픈 시간과 소진·배송비 체크 포인트를 정리했습니다.",
        "body": """<p>쿠팡 골드박스는 쿠팡이 <b>매일 다른 상품을 하루 특가로 판매</b>하는 코너로, 쿠팡 공식 안내 기준 <b>매일 오전 7시</b>에 새 상품 구성으로 바뀌어 약 24시간 동안 열립니다. 쿠팡 와우 멤버십 회원을 대상으로 하며, 상품마다 정해진 시간과 수량이 있어 오전 7시에 열렸다고 해서 하루 종일 같은 가격으로 살 수 있는 것은 아닙니다.</p><h2>오픈 시간에 맞춰 살 때의 팁</h2><ul><li><b>오전 7시 직후:</b> 인기 품목은 수량이 적어 빠르게 품절됩니다. 목록을 먼저 훑고 원하는 품목이 있으면 장바구니 단계까지 미리 확인해 두세요.</li><li><b>와우 가격 확인:</b> 상품마다 일반회원가와 와우회원가가 다르게 표시될 수 있어 결제 직전 내가 받는 가격을 확인하세요.</li><li><b>한정 시간·한정 수량:</b> 골드박스 화면에 붙은 판매 시간과 남은 수량을 확인하고, 결제 직전 최종 가격·배송비를 다시 확인하세요.</li><li><b>배송비 포함 총액:</b> 표시 가격이 낮아도 배송비가 붙으면 총액이 달라집니다. 무료배송 여부와 도착 예정일을 함께 보세요.</li></ul><h2>득템에서는 어떻게 보나요?</h2><p>득템은 쿠팡 골드박스 포함 제휴 API로 수집한 특가를 매시간 정리하고, 판매처가 준 정가 대신 <b>우리가 직접 관측한 최고가·최저 가격</b>와 비교해 보여드립니다. 골드박스 특가 모음은 <a href="coupang-goldbox.html">쿠팡 골드박스 안내 페이지</a>에서, 전체 특가는 <a href="/">오늘의 핫딜</a>에서 볼 수 있습니다.</p><p class="gnote">※ 위 시간·대상은 쿠팡 공식 안내를 기준으로 정리했으며, 프로모션 사정에 따라 바뀔 수 있습니다. 결제 전 쿠팡 앱의 골드박스 화면에서 최종 조건을 확인하세요.</p>""",
        "faq": [("쿠팡 골드박스는 몇 시에 열리나요?", "쿠팡 공식 안내 기준 매일 오전 7시에 새 상품으로 바뀌어 약 24시간 동안 판매됩니다. 프로모션 사정에 따라 달라질 수 있습니다."),
                ("골드박스는 누구나 살 수 있나요?", "쿠팡 와우 멤버십 회원 대상 코너로 안내되고 있습니다. 상품별로 일반회원가와 와우회원가가 다르게 표시될 수 있습니다."),
                ("골드박스 인기 상품은 언제 품절되나요?", "수량이 한정되어 있어 오전 7시 직후 인기 품목이 빠르게 소진되는 경우가 많습니다. 남은 수량은 골드박스 화면에서 확인하세요.")],
    },
    {
        "slug": "guide-observed-price.html", "title": "진짜 할인 구분법 — 관측 가격·최저가 | 득템", "key": "observed",
        "question": "정말 싸진 걸까? 관측 가격으로 진짜 할인 구분하는 법",
        "desc": "판매처 정가 대신 득템이 직접 쌓은 관측 최고·최저·평균 가격으로 지금 가격이 진짜 내려간 것인지 구분하는 방법을 설명합니다.",
        "body": """<p>쇼핑몰의 \"정가 대비 50%\"는 행사 직전에 정가를 올려 두고 만든 숫자인 경우가 있어, 할인율만으로는 정말 싸진 것인지 알기 어렵습니다. 득템은 판매처가 알려준 정가와 별개로, <b>매시간 수집하면서 직접 본 가격 이력</b>을 쌓습니다.</p><h2>가격 기록 4가지</h2><ul><li><b>가장 낮았던 가격:</b> 지금까지 우리가 본 가장 낮은 가격. 현재가가 이 값과 같으면 카드에 강조 표시됩니다.</li><li><b>가장 높았던 가격:</b> 지금까지 본 가장 높은 가격. '가격 하락순' 정렬과 하락폭 계산의 기준입니다.</li><li><b>평균 가격:</b> 가격 기록의 평균. 현재가가 평균보다 낮으면 싼 편, 높으면 비싼 편입니다.</li><li><b>현재가:</b> 이번 수집에서 확인한 판매처 가격.</li></ul><h2>상세 페이지 '지금 가격이 싼 편일까?' 읽는 법</h2><p>상품 상세 페이지의 막대는 현재가가 가장 낮았던 가격과 가장 높았던 가격 사이에서 어디쯤에 있는지 보여줍니다. 막대가 왼쪽에 가까울수록 가장 싼 수준, 오른쪽에 가까울수록 비싼 편입니다. 기록이 한 번뿐이면 판단하지 않고 기록을 쌓습니다. 아래 '가격 흐름'에서 과거 가격 표도 볼 수 있습니다.</p><h2>그래도 결제 전에 확인할 것</h2><ul><li>표시 가격은 수집 시점 기준입니다. 결제 창의 최종 금액·배송비·쿠폰 적용 후 가격을 확인하세요.</li><li>정가 대비 할인율과 관측 하락률은 서로 다른 숫자입니다. 카드의 '특가' 배지는 판매처 정가 대비, 파란 변동 배지는 직전 관측가 대비 변동입니다.</li></ul><p>관측 가격으로 정리한 상품은 <a href="/">오늘의 핫딜</a>과 <a href="today.html">날짜별 핫딜</a>에서 볼 수 있습니다.</p>""",
        "faq": [("가장 낮았던 가격이란 무엇인가요?", "득템이 매시간 수집하면서 직접 본 가장 낮은 가격입니다. 판매처가 제공한 정가와는 별개로 계산합니다."),
                ("할인율이 큰데도 비싼 경우가 있나요?", "있습니다. 정가를 올린 뒤 할인율을 크게 표시하는 경우가 있어, 득템은 관측 최고가 대비 실제로 내려간 폭을 함께 보여줍니다."),
                ("관측 이력이 적으면 어떻게 보나요?", "이력이 1회뿐이면 위치 판정을 보류하고, 수집이 쌓이면 평균·최저·최고와 함께 표시합니다.")],
    },
    {
        "slug": "guide-coupon-card.html", "title": "쿠폰·카드 할인 중복 사용 체크리스트 | 득템", "key": "coupon",
        "question": "쿠폰과 카드 할인은 같이 쓸 수 있을까? 중복 할인 체크리스트",
        "desc": "쿠폰·카드 할인·적립금을 겹쳐 쓸 때 결제 전에 확인해야 할 항목을 체크리스트로 정리했습니다.",
        "body": """<p>표시 가격이 이미 낮아도, 결제 단계에서 쿠폰이나 카드 할인을 겹치면 실구매가가 더 내려가는 경우가 많습니다. 다만 중복 적용 여부는 판매처·상품·결제수단마다 달라서, 결제 직전에 직접 확인하는 것이 가장 정확합니다.</p><h2>결제 전 체크리스트</h2><ul><li><b>상품 쿠폰:</b> 상품 페이지의 '쿠폰 받기' 버튼을 눌렀는지, 쿠폰 적용 후 가격이 장바구니에 반영됐는지 확인합니다.</li><li><b>몰 장바구니 쿠폰:</b> 11번가·G마켓·SSG 같은 제휴몰은 장바구니·기획전 쿠폰을 따로 나눠 주는 경우가 있습니다.</li><li><b>카드 즉시 할인:</b> 특정 카드사·간편결제 수단에만 붙는 청구 할인·즉시 할인이 있는지 결제 창에서 확인합니다.</li><li><b>적립금·포인트:</b> 사용 가능한 적립금과 최소 사용 금액을 확인합니다.</li><li><b>배송비 조건:</b> 쿠폰 적용 후 무료배송 기준이 깨지는지, 묶음배송이 되는지 확인합니다.</li><li><b>최종 결제 금액:</b> 할인 전 가격이 아니라 카드·계좌 승인 직전 화면의 최종 금액을 캡처해 두면 나중에 비교하기 좋습니다.</li></ul><h2>주의할 점</h2><ul><li>쿠폰은 보통 유효기간과 사용 조건(최소 구매 금액·특정 상품·1인 1회)이 있습니다.</li><li>카드 할인은 전월 실적·결제일·할인 한도 같은 조건이 붙을 수 있습니다.</li><li>쿠폰가·카드가가 적용된 가격은 득템의 관측 가격과 다를 수 있으니, 상품 상세 페이지의 가격 이력과 함께 비교해 보세요.</li></ul><p><a href="today.html">오늘의 핫딜</a>에서 쿠폰 정보가 있는 특가를 확인해 보세요.</p>""",
        "faq": [("쿠폰과 카드 할인을 같이 받을 수 있나요?", "판매처와 상품 조건에 따라 다릅니다. 보통 상품 쿠폰과 카드 즉시 할인은 결제 창에서 함께 적용될 수 있지만, 일부 쿠폰은 중복 적용이 제한됩니다."),
                ("결제 전에 꼭 확인할 것은?", "쿠폰 적용 후 최종 금액, 배송비, 무료배송 기준 유지 여부, 카드 할인 한도·전월 실적 조건입니다.")],
    },
    {
        "slug": "guide-expired-deal.html", "title": "만료된 딜 대신 대안 특가 찾기 | 득템", "key": "expired",
        "question": "만료된 딜을 봤을 때 대안 특가 찾는 법",
        "desc": "종료된 특가 페이지에 들어왔다면 같은 카테고리의 진행 중인 대안 특가를 찾는 방법을 안내합니다.",
        "body": """<p>핫딜은 시간이 지나면 판매처에서 내려가거나 가격이 바뀝니다. 검색으로 들어온 상품 페이지가 종료된 특가라면, 득템은 그 페이지를 지우지 않고 <b>'종료된 특가'</b> 배지와 함께 지금 진행 중인 대안 특가를 보여드립니다.</p><h2>종료된 딜 페이지에서 확인할 것</h2><ul><li><b>종료된 특가 배지:</b> 페이지 상단의 배지가 보이면 그 상품은 현재 수집 목록에서 내려간 상태입니다. 구조화 데이터도 품절(OutOfStock)로 표시합니다.</li><li><b>같은 카테고리 대안 특가:</b> 종료된 상품 페이지 상단에 같은 카테고리에서 지금 진행 중인 특가를 바로 연결해 드립니다.</li><li><b>판매처 현재 상태:</b> 판매처에서 다시 판매되거나 가격이 바뀌었을 수 있으니 '판매처에서 현재 상태 확인' 링크로 확인해 보세요.</li></ul><h2>다른 대안 찾는 순서</h2><ul><li><a href="today.html">오늘의 핫딜</a>에서 오늘 날짜 기준 유효한 특가를 봅니다.</li><li>원하는 품목이 있으면 <a href="keyword-water.html">생수</a> · <a href="keyword-tissue.html">물티슈</a> · <a href="keyword-egg.html">계란·식품</a> · <a href="keyword-ramen.html">라면·간편식</a> · <a href="keyword-coffee.html">커피·음료</a> 같은 품목별 페이지를 확인합니다.</li><li>카테고리 페이지에서 '가격 하락순'이나 '최근 수집순'으로 정렬해 새로 들어온 특가를 찾습니다.</li></ul><p>종료된 특가는 <a href="/">전체 특가</a> 목록과 <a href="rss.xml">RSS</a>에도 나오지 않습니다.</p>""",
        "faq": [("종료된 특가는 왜 남아 있나요?", "검색으로 들어온 방문자가 빈 화면(404)을 보지 않도록 종료 상태를 남기고, 같은 카테고리의 진행 중인 대안 특가로 안내합니다."),
                ("종료된 상품이 다시 판매될 수 있나요?", "판매처 사정에 따라 다시 판매되거나 가격이 바뀔 수 있습니다. 판매처 페이지에서 현재 상태를 확인하세요.")],
    },
    {
        "slug": "guide-under-10000.html", "title": "1만 원 이하 생필품 추천 기준 | 득템", "key": "under10000",
        "question": "1만 원 이하 생필품, 어떤 기준으로 고를까?",
        "desc": "1만 원 이하 생필품·식품 특가를 고를 때 확인할 기준과 득템 추천순이 1만 원 이하 상품을 우대하는 방식을 설명합니다.",
        "body": """<p>1만 원 이하 생필품은 부담이 적어 자주 사게 되지만, 단위 가격과 배송비를 보지 않으면 오히려 비싸게 사기 쉽습니다. 득템은 <b>1만 원 이하 실용 특가</b>에 추천 점수를 더해 눈에 잘 띄게 정리합니다.</p><h2>1만 원 이하 생필품 고르는 기준</h2><ul><li><b>단위 가격:</b> 개당·100g당·1L당 가격을 따로 계산해 비교합니다. 묶음 구성이 커 보여도 단위 가격이 높을 수 있습니다.</li><li><b>배송비 포함 총액:</b> 1만 원 이하라도 배송비가 붙으면 총액이 올라갑니다. 무료배송 여부를 먼저 봅니다.</li><li><b>소비기한·유통기한:</b> 식품은 남은 기한과 보관 방법을 확인합니다.</li><li><b>구성품·옵션:</b> 색상·사이즈 랜덤 발송, 리필·교체용 구성인지 확인합니다.</li><li><b>최근 가격 흐름:</b> 상세 페이지의 관측 가격 위치 판정에서 지금이 관측 최저 수준인지 확인합니다.</li></ul><h2>득템 추천순에서 1만 원 이하가 유리한 이유</h2><p>추천순은 최근 48시간 실제 가격 하락, 수집 신선도, 그리고 <b>판매가 1만 원 이하 실용 특가 가점(10점)</b>을 합산합니다. 그래서 1만 원 이하 생필품 특가가 위로 올라오기 쉽고, 가격 미상(0원) 상품은 맨 뒤로 보냅니다.</p><p><a href="/?price=0-10000">1만 원 이하 특가만 모아 보기</a> · <a href="keyword-tissue.html">물티슈·화장지 특가</a> · <a href="keyword-egg.html">계란·식품 특가</a></p>""",
        "faq": [("1만 원 이하 특가만 따로 볼 수 있나요?", "홈의 가격대 필터에서 '1만 원 이하'를 누르면 볼 수 있고, 주소 /?price=0-10000 으로도 바로 열립니다."),
                ("추천순에서 1만 원 이하가 유리한가요?", "네. 0원 초과 1만 원 이하 상품에는 10점 가점이 붙습니다. 가격 미상 상품에는 붙지 않습니다.")],
    },
    {
        "slug": "guide-shipping-total.html", "title": "배송비 포함 실구매가 계산법 | 득템", "key": "shipping",
        "question": "배송비까지 합친 실구매가는 얼마일까? 계산 체크",
        "desc": "표시 가격·쿠폰·배송비·수량을 합친 실구매가를 계산하는 법과 특가 구매 전 체크 포인트를 정리했습니다.",
        "body": """<p>특가를 비교할 때는 화면에 보이는 판매가보다 <b>실제 결제 금액</b>이 기준이어야 합니다. 배송비·쿠폰·수량 조건에 따라 순위가 뒤집히는 경우가 많습니다.</p><h2>실구매가 계산 순서</h2><ul><li>판매가 × 필요한 수량을 더합니다. 단위 가격이 더 낮은 묶음이 있는지도 비교합니다.</li><li>상품 쿠폰·장바구니 쿠폰을 적용한 뒤의 금액을 확인합니다.</li><li>배송비·묶음배송 조건을 더합니다. 무료배송 기준 금액에 못 미치면 다른 상품과 함께 담는 것도 방법입니다.</li><li>카드 즉시 할인·적립금을 반영한 <b>최종 결제금액</b>을 적어 둡니다.</li></ul><h2>놓치기 쉬운 조건</h2><ul><li>표시 가격은 수집 시점 기준이라 이후 변동될 수 있습니다. 결제 창이 기준입니다.</li><li>단위 가격 표기(개당·100g당)가 붙은 상품은 품질 대비 비교를 위해 단위 가격을 함께 보세요.</li><li>마감 임박·한정 수량 상품은 재고가 빠르게 줄 수 있습니다.</li></ul><p>득템 상세 페이지의 '관측 가격 위치 판정'과 함께 실구매가를 비교해 보세요. <a href="guide-coupon-card.html">쿠폰·카드 중복 할인 체크리스트</a>도 참고하세요.</p>""",
        "faq": [("특가 상품은 배송비가 붙나요?", "상품마다 다릅니다. 카드에 무료배송 표시가 있는지, 결제 창에서 배송비 포함 총액이 얼마인지 확인하세요."),
                ("묶음배송이 되나요?", "같은 판매처 상품을 함께 담으면 무료배송 기준을 채우거나 배송비를 한 번만 내는 경우가 있습니다. 판매처 장바구니에서 확인하세요.")],
    },
]


def guide_article_page(g: dict, base: str, at: datetime, site_name: str, cat_href_map: dict) -> str:
    path = g["slug"]
    title = g["title"]
    body = (f'<nav class="dcrumb"><a href="/">{ESC(site_name)} 홈</a> › <a href="guides.html">질문별 쇼핑 가이드</a></nav>'
            f'<article class="gd"><h1>{ESC(_short_title(title))}</h1>'
            f'<div class="up">{STATIC_UPDATED.strftime("%Y.%m.%d")} 기준 · {ESC(site_name)} 정리</div>'
            f'<p>{ESC(g["desc"])}</p>'
            f'{g["body"]}{_faq_block(g["faq"])}'
            '<p class="gback"><a class="cta" href="/">오늘의 핫딜 전체 보기 →</a></p>'
            '<p class="gnote">이 글은 일반적인 쇼핑 정보이며, 가격·조건은 판매처와 시점에 따라 달라질 수 있습니다.</p></article>')
    nodes = [
        {"@type": "Article", "headline": _short_title(title), "description": g["desc"],
         "dateModified": STATIC_UPDATED.isoformat(timespec="seconds"), "inLanguage": "ko-KR",
         "mainEntityOfPage": base + path, "author": {"@type": "Organization", "name": site_name},
         "publisher": {"@type": "Organization", "name": site_name}},
        _faq_ld(g["faq"]),
    ]
    return _simple_shell(base=base, path=path, title=title, desc=g["desc"], body=body, site_name=site_name,
                         at=at, cat_href_map=cat_href_map, ld_nodes=nodes)


def guides_hub_page(base: str, at: datetime, site_name: str, cat_href_map: dict) -> str:
    cards = "".join(
        f'<a class="guidecard" href="{ESC(g["slug"])}"><span class="gk">질문 가이드</span>'
        f'<strong>{ESC(_short_title(g["title"]))}</strong><span class="gdsc">{ESC(g["desc"])}</span></a>'
        for g in GUIDES)
    faqs = [("쿠팡 골드박스는 몇 시에 열리나요?", "쿠팡 공식 안내 기준 매일 오전 7시에 새 상품으로 바뀝니다. 프로모션 사정에 따라 달라질 수 있습니다."),
            ("득템의 '가장 낮았던 가격'은 어떻게 정하나요?", "매시간 수집하면서 직접 본 가장 낮은 가격입니다. 판매처 정가와 별개로 계산합니다."),
            ("종료된 특가는 어디서 대안을 찾나요?", "종료된 특가 페이지 상단에 같은 카테고리 진행 중인 대안 특가를 연결해 두었습니다.")]
    body = (f'<nav class="dcrumb"><a href="/">{ESC(site_name)} 홈</a> › 질문별 쇼핑 가이드</nav>'
            '<div class="gd"><h1>핫딜·특가 쇼핑 가이드 — 질문 6편</h1>'
            f'<div class="up">{STATIC_UPDATED.strftime("%Y.%m.%d")} 기준 · {ESC(site_name)} 정리</div>'
            '<p>골드박스 시간, 진짜 할인 구분법, 쿠폰·카드 중복, 만료 딜 대안, 1만 원 이하 생필품, 배송비 실구매가 — 핫딜을 볼 때 자주 생기는 질문 6편을 정리했습니다. 원하는 질문을 눌러 확인하세요.</p>'
            f'<div class="guidegrid">{cards}</div>'
            '<h2>품목별 특가 모아보기</h2>'
            '<p><a href="keyword-water.html">생수 특가</a> · <a href="keyword-tissue.html">물티슈·화장지 특가</a> · '
            '<a href="keyword-egg.html">계란·식품 특가</a> · <a href="keyword-ramen.html">라면·간편식 특가</a> · '
            '<a href="keyword-coffee.html">커피·음료 특가</a> · <a href="keyword-snack.html">간식·과자 특가</a></p>'
            f'{_faq_block(faqs)}'
            '<p class="gback"><a class="cta" href="/">오늘의 핫딜 전체 보기 →</a> · <a href="guide.html">기본 쇼핑 가이드</a></p></div>')
    hub_desc = "골드박스 시간, 진짜 할인 구분법, 쿠폰·카드 중복, 만료 딜 대안, 1만 원 이하 생필품, 배송비 실구매가 — 질문 6편 가이드입니다."
    nodes = [{"@type": "CollectionPage", "name": "핫딜·특가 쇼핑 가이드 — 질문 6편", "description": hub_desc, "inLanguage": "ko-KR"},
             _faq_ld(faqs)]
    return _simple_shell(base=base, path="guides.html", title=f"핫딜·특가 쇼핑 가이드 — 질문 6편 | {site_name}",
                         desc=hub_desc,
                         body=body, site_name=site_name, at=at, cat_href_map=cat_href_map, ld_nodes=nodes)


# ---- 품목별 특가 랜딩 (실제 매칭 딜 자동 필터 + 없으면 인기 특가 폴백)
KEYWORD_TOPICS: list[dict] = [
    {"slug": "keyword-water.html", "name": "생수", "cat": "식품",
     "pattern": r"생수|광천수|삼다수|아이시스|백산수|탄산수|미네랄워터|정수기",
     "title": "생수 특가·가격 비교 — 득템",
     "h1": "생수·탄산수 특가",
     "desc": "생수·탄산수·미네랄워터 특가를 관측 가격 이력과 함께 정리했습니다. 매칭 상품이 적으면 인기 특가로 보충합니다.",
     "intro": "생수는 무거워서 배송비와 단위 가격이 중요합니다. 묶음 구성의 개당·1L당 가격과 무료배송 여부를 함께 비교해 보세요. 아래는 지금 수집된 생수·탄산수 관련 특가이며, 매칭 상품이 적으면 다른 인기 특가로 보충해 보여드립니다.",
     "faq": [("생수 특가는 어떤 기준으로 모으나요?", "상품명에 생수·탄산수·먹는샘물 등 관련 단어가 있는 특가를 자동으로 모으고, 없거나 적으면 인기 특가로 보충합니다."),
             ("생수 살 때 무엇을 비교해야 하나요?", "1L당 가격, 묶음 수량, 배송비 포함 총액, 무료배송 조건을 함께 비교하세요.")]},
    {"slug": "keyword-tissue.html", "name": "물티슈·화장지", "cat": "생활",
     "pattern": r"물티슈|미용티슈|화장지|키친타월|핸드타월|휴지|티슈",
     "title": "물티슈·화장지 특가·가격 비교 — 득템",
     "h1": "물티슈·화장지·키친타월 특가",
     "desc": "물티슈·화장지·키친타월 특가를 관측 가격 이력과 함께 정리했습니다. 매칭 상품이 적으면 인기 특가로 보충합니다.",
     "intro": "물티슈와 화장지는 개당 가격과 캡형·리필 여부, 휴대용인지 대용량인지에 따라 쓸 곳이 다릅니다. 아래는 지금 수집된 물티슈·화장지 관련 특가이며, 매칭 상품이 적으면 생활·식품 인기 특가로 보충해 보여드립니다.",
     "faq": [("물티슈 특가는 어떤 기준으로 모으나요?", "상품명에 물티슈·화장지·키친타월 등 관련 단어가 있는 특가를 자동으로 모으고, 적으면 인기 특가로 보충합니다."),
             ("물티슈는 무엇을 비교해야 하나요?", "매수·개당 가격, 캡형·리필 구분, 성분과 사용 용도를 함께 확인하세요.")]},
    {"slug": "keyword-egg.html", "name": "계란·식품", "cat": "식품",
     "pattern": r"계란|달걀|정란|구운란|메추리알|난각|반숙란",
     "title": "계란·달걀·식품 특가·가격 비교 — 득템",
     "h1": "계란·달걀·식품 특가",
     "desc": "계란·달걀 특가와 함께 식품 카테고리 인기 특가를 관측 가격 이력으로 정리했습니다.",
     "intro": "계란은 배송 중 파손 여부와 보관 방법, 알의 크기와 수량이 중요합니다. 아래는 지금 수집된 계란·달걀 관련 특가이고, 매칭 상품이 적으면 식품 카테고리 인기 특가로 함께 보충해 보여드립니다.",
     "faq": [("계란 특가는 어떤 기준으로 모으나요?", "상품명에 계란·달걀·정란 등 관련 단어가 있는 특가를 먼저 모으고, 적으면 식품 카테고리 인기 특가로 보충합니다."),
             ("계란 살 때 확인할 점은?", "수량·알 크기·보관 방법·파손 보상 조건과 배송비 포함 총액을 확인하세요.")]},
    {"slug": "keyword-ramen.html", "name": "라면·간편식", "cat": "식품",
     "pattern": r"라면|컵라면|우동|국수|파스타|만두|교자|떡볶이|밀키트|김밥|컵밥|알탕|누들|소바|짜장|짬뽕|햇반|볶음밥|만능",
     "title": "라면·간편식 특가·가격 비교 — 득템",
     "h1": "라면·간편식 특가",
     "desc": "라면·떡볶이·만두·밀키트 등 간편식 특가를 관측 가격 이력과 함께 정리했습니다.",
     "intro": "라면·간편식은 개당 가격과 유통기한, 묶음 구성이 중요합니다. 아래는 지금 수집된 라면·간편식 관련 특가이며, 매칭 상품이 적으면 식품 카테고리 인기 특가로 보충해 보여드립니다.",
     "faq": [("간편식 특가는 어떤 기준으로 모으나요?", "상품명에 라면·만두·밀키트·떡볶이 등 관련 단어가 있는 특가를 자동으로 모으고, 적으면 식품 인기 특가로 보충합니다."),
             ("라면 살 때 무엇을 비교해야 하나요?", "봉지당·개당 가격, 묶음 수량, 유통기한, 배송비 포함 총액을 비교하세요.")]},
    {"slug": "keyword-coffee.html", "name": "커피·음료", "cat": "식품",
     "pattern": r"커피|아메리카노|원두|드립백|네스프레소|돌체구스토|라테|카페|녹차|홍차|전통차|음료|주스|에이드|콜라|사이다|생강",
     "title": "커피·음료 특가·가격 비교 — 득템",
     "h1": "커피·음료 특가",
     "desc": "커피·원두·캡슐커피·음료 특가를 관측 가격 이력과 함께 정리했습니다.",
     "intro": "커피는 스틱·캡슐·원두·병음료 형태에 따라 환산 가격이 달라집니다. 아래는 지금 수집된 커피·음료 관련 특가이며, 매칭 상품이 적으면 식품 카테고리 인기 특가로 보충해 보여드립니다.",
     "faq": [("커피 특가는 어떤 기준으로 모으나요?", "상품명에 커피·원두·캡슐·음료 등 관련 단어가 있는 특가를 자동으로 모으고, 적으면 식품 인기 특가로 보충합니다."),
             ("커피 가격을 비교할 때 기준은?", "1잔·1스틱·100g당 가격으로 환산해 비교하고, 배송비와 유통기한을 함께 확인하세요.")]},
    {"slug": "keyword-snack.html", "name": "간식·과자", "cat": "식품",
     "pattern": r"간식|과자|스낵|초콜릿|젤리|도넛|호떡|빵|넛츠|팝콘|나쵸|후랑크|비엔나|김",
     "title": "간식·과자 특가·가격 비교 — 득템",
     "h1": "간식·과자·빵 특가",
     "desc": "간식·과자·초콜릿·빵 특가를 관측 가격 이력과 함께 정리했습니다.",
     "intro": "과자·간식은 묶음 수량과 개당 가격, 유통기한을 함께 봐야 합니다. 아래는 지금 수집된 간식·과자 관련 특가이며, 매칭 상품이 적으면 식품 카테고리 인기 특가로 보충해 보여드립니다.",
     "faq": [("간식 특가는 어떤 기준으로 모으나요?", "상품명에 간식·과자·초콜릿·빵 등 관련 단어가 있는 특가를 자동으로 모으고, 적으면 식품 인기 특가로 보충합니다."),
             ("간식 살 때 확인할 점은?", "개당 가격, 유통기한, 포장·랜덤 발송 여부를 확인하세요.")]},
]


# 홈 상단 '품목별 특가' 바로가기 칩 — 사용자 요청으로 품목별 특가 6종만 올린다
# (today.html·coupang-goldbox.html·guides.html 같은 다른 랜딩 링크는 상단에 두지 않는다).
HOME_KEYWORD_CHIPS: list[tuple[str, str]] = [
    ("생수 특가", "keyword-water.html"),
    ("물티슈·화장지", "keyword-tissue.html"),
    ("계란·식품", "keyword-egg.html"),
    ("라면·간편식", "keyword-ramen.html"),
    ("커피·음료", "keyword-coffee.html"),
    ("간식·과자", "keyword-snack.html"),
]


def home_keyword_nav() -> str:
    """홈 상단 품목별 특가 칩 HTML. 키워드 랜딩 페이지가 실제로 만들어지는 항목만 링크한다."""
    known = {t["slug"] for t in KEYWORD_TOPICS}
    links = "".join(
        f'<a href="{ESC(slug)}">{ESC(label)}</a>'
        for label, slug in HOME_KEYWORD_CHIPS if slug in known
    )
    if not links:
        return ""
    return ('<nav class="kwnav" aria-label="품목별 특가 바로가기">'
            '<span class="kwnav-label"><i></i>품목별 특가</span>'
            f'<div class="kwnav-list">{links}</div></nav>')


def match_keyword_items(topic: dict, items: list[dict]) -> list[dict]:
    pat = re.compile(topic["pattern"], re.I)
    return [i for i in rec_first(items) if pat.search(str(i.get("name") or ""))]


def keyword_page(topic: dict, items: list[dict], base: str, at: datetime, site_name: str, cat_href_map: dict) -> str:
    matched = match_keyword_items(topic, items)
    fallback_used = False
    shown = matched[:12]
    if len(shown) < 6:
        cat = topic.get("cat") or "식품"
        pool = [i for i in rec_first(items) if (i.get("category") or "기타") == cat]
        seen = {str(i.get("id")) for i in shown}
        for i in pool:
            if str(i.get("id")) in seen:
                continue
            seen.add(str(i.get("id")))
            shown.append(i)
            fallback_used = True
            if len(shown) >= 8:
                break
    cards = "\n".join(card(i, eager=n < 2) for n, i in enumerate(shown)) or '<p class="empty">표시할 특가가 없습니다.</p>'
    if matched:
        head = f'<h2>{ESC(topic["name"])} 관련 특가 <span class="cnt">{len(matched)}건</span></h2>'
    else:
        head = f'<h2>{ESC(topic["name"])} 관련 특가 <span class="cnt">0건</span></h2>'
    fallback_note = ""
    if fallback_used:
        fallback_note = (f'<p class="kwnote">지금 {ESC(topic["name"])} 매칭 특가가 {len(matched)}건뿐이라 '
                         f'{ESC(topic.get("cat") or "식품")} 카테고리 인기 특가를 함께 보충했습니다. 매시간 새로 수집되면 자동으로 바뀝니다.</p>')
    body = (f'<nav class="dcrumb"><a href="/">{ESC(site_name)} 홈</a> › 품목별 특가 › {ESC(topic["name"])}</nav>'
            f'<div class="kwhead"><h1>{ESC(topic["h1"])} — <span class="hl">관측 가격으로 비교</span></h1>'
            f'<p class="up">{at.strftime("%Y.%m.%d %H:%M")} KST 수집 · {ESC(site_name)} 정리</p>'
            f'<p>{ESC(topic["intro"])}</p></div>'
            f'<section class="kwlist">{head}{fallback_note}<div class="grid">{cards}</div></section>'
            '<section class="kwlinks"><h2>함께 보면 좋은 페이지</h2>'
            f'<p><a href="today.html">오늘의 핫딜</a> · <a href="keyword-water.html">생수</a> · <a href="keyword-tissue.html">물티슈·화장지</a> · '
            '<a href="keyword-egg.html">계란·식품</a> · <a href="keyword-ramen.html">라면·간편식</a> · <a href="keyword-coffee.html">커피·음료</a> · '
            '<a href="keyword-snack.html">간식·과자</a> · <a href="guides.html">질문별 가이드</a></p></section>'
            f'{_faq_block(topic["faq"])}')
    nodes = [{"@type": "CollectionPage", "name": topic["h1"], "description": topic["desc"], "inLanguage": "ko-KR"},
             _faq_ld(topic["faq"])]
    return _simple_shell(base=base, path=topic["slug"], title=topic["title"], desc=topic["desc"], body=body,
                         site_name=site_name, at=at, cat_href_map=cat_href_map, ld_nodes=nodes)


def goldbox_page(items: list[dict], base: str, at: datetime, site_name: str, cat_href_map: dict) -> str:
    gb = [i for i in rec_first(items) if i.get("source") == "goldbox" or i.get("platform") == "coupang"]
    shown = gb[:12]
    fallback = False
    if len(shown) < 4:
        seen = {str(i.get("id")) for i in shown}
        for i in rec_first(items):
            if str(i.get("id")) in seen:
                continue
            seen.add(str(i.get("id")))
            shown.append(i)
            fallback = True
            if len(shown) >= 8:
                break
    cards = "\n".join(card(i, eager=n < 2) for n, i in enumerate(shown)) or '<p class="empty">표시할 특가가 없습니다.</p>'
    faqs = [("쿠팡 골드박스는 몇 시에 열리나요?", "쿠팡 공식 안내 기준 매일 오전 7시에 새 상품으로 바뀌어 약 24시간 동안 판매됩니다. 프로모션 사정에 따라 달라질 수 있습니다."),
            ("쿠팡 골드박스는 누구나 이용할 수 있나요?", "쿠팡 와우 멤버십 회원 대상 하루 특가 코너로 안내되고 있습니다. 상품별 와우회원가와 일반회원가가 다를 수 있습니다."),
            ("골드박스 상품은 언제 품절되나요?", "한정 시간·한정 수량으로 판매되어 인기 상품은 오전에 빠르게 소진될 수 있습니다. 결제 전 남은 수량과 최종 가격을 확인하세요."),
            ("득템의 골드박스 특가는 어떻게 정리되나요?", "수집된 쿠팡 상품을 매시간 반영하고 가격 흐름과 함께 보여줍니다. 쿠팡 상품이 적은 날에는 다른 쇼핑몰 인기 특가도 함께 보여줍니다.")]
    note = ""
    if fallback:
        note = (f'<p class="kwnote">지금 득템에 수집된 쿠팡 상품은 {len(gb)}건입니다. '
                '아래에는 쿠팡 특가와 함께 다른 쇼핑몰 인기 특가도 보여줍니다.</p>')
    body = (f'<nav class="dcrumb"><a href="/">{ESC(site_name)} 홈</a> › 쿠팡 골드박스</nav>'
            '<div class="kwhead gbhead"><h1>쿠팡 골드박스 — 오픈 시간·이용 팁·인기 특가</h1>'
            f'<p class="up">{at.strftime("%Y.%m.%d %H:%M")} KST 수집 · {ESC(site_name)} 정리</p>'
            '<p>쿠팡 골드박스는 <b>매일 오전 7시</b>에 새 상품으로 바뀌는 쿠팡 와우 회원 대상 하루 특가 코너입니다(쿠팡 공식 안내 기준, 프로모션 사정에 따라 변경될 수 있음). 한정 시간·한정 수량으로 판매되어 인기 품목은 일찍 소진되는 경우가 많습니다.</p></div>'
            '<section class="gb tips"><h2>골드박스 이용 팁</h2><ul>'
            '<li><b>오전 7시 직후 먼저 확인:</b> 새 상품이 올라오는 시간에 맞춰 목록을 훑고, 원하는 상품은 조건을 미리 확인해 두세요.</li>'
            '<li><b>와우 가격 확인:</b> 상품마다 회원 유형별 가격이 다를 수 있으니 결제 직전 가격을 확인하세요.</li>'
            '<li><b>한정 수량·한정 시간:</b> 골드박스 화면의 남은 수량과 판매 시간을 확인하세요.</li>'
            '<li><b>배송비 포함 총액:</b> 표시 가격만이 아니라 배송비·쿠폰·카드 할인까지 반영한 최종 결제금액을 비교하세요.</li>'
            '<li><b>가격 이력 비교:</b> 득템 상세 페이지의 관측 가격 위치 판정에서 지금 가격이 관측 최저에 가까운지 확인하세요.</li></ul>'
            '<p><a href="guide-goldbox-time.html">골드박스 오픈 시간 자세히 보기 →</a></p></section>'
            f'<section class="kwlist"><h2>{"쿠팡 특가와 함께 보는 인기 특가" if fallback else "지금 수집된 골드박스·쿠팡 특가"} <span class="cnt">쿠팡 {len(gb)}건</span></h2>{note}<div class="grid">{cards}</div></section>'
            '<section class="kwlinks"><h2>함께 보면 좋은 페이지</h2>'
            '<p><a href="today.html">오늘의 핫딜</a> · <a href="guides.html">질문별 가이드</a> · <a href="guide-goldbox-time.html">골드박스 오픈 시간</a> · <a href="guide-coupon-card.html">쿠폰·카드 중복 할인 체크</a></p></section>'
            f'{_faq_block(faqs)}')
    nodes = [{"@type": "CollectionPage", "name": "쿠팡 골드박스 오픈 시간·이용 팁·인기 특가", "description": "쿠팡 골드박스 오픈 시간, 이용 팁, 지금 수집된 골드박스·쿠팡 특가를 정리했습니다.", "inLanguage": "ko-KR"},
             _faq_ld(faqs)]
    return _simple_shell(base=base, path="coupang-goldbox.html", title=f"쿠팡 골드박스 오픈 시간·이용 팁·인기 특가 — {site_name}",
                         desc="쿠팡 골드박스는 매일 오전 7시에 새 상품으로 바뀝니다. 오픈 시간, 이용 팁, 지금 수집된 골드박스·쿠팡 인기 특가를 한눈에 정리했습니다.",
                         body=body, site_name=site_name, at=at, cat_href_map=cat_href_map, ld_nodes=nodes)


def search_index(items: list[dict], archive: list[dict] | None = None) -> dict:
    """경량 검색 인덱스 — 현재 특가 + 종료 아카이브(제휴 원링크 제외)."""
    rows = []
    for it in rec_first(items):
        slug = DEAL_MAP.get(str(it.get("id") or "")) or deal_slug(it)
        _p, sale_rate = price_panel(it)
        rows.append({
            "n": str(it.get("name") or ""),
            "p": to_int(it.get("price")),
            "c": str(it.get("category") or "기타"),
            "m": plat_label(it),
            "s": slug,
            "r": sale_rate,
            "d": observed_drop(it)[1],
            "e": 0,
        })
    seen = {r["s"] for r in rows}
    for rec in archive or []:
        slug = str(rec.get("slug") or "")
        if not slug or slug in seen:
            continue
        seen.add(slug)
        rows.append({
            "n": str(rec.get("name") or ""),
            "p": to_int(rec.get("price")),
            "c": str(rec.get("category") or "기타"),
            "m": "종료된 특가",
            "s": slug,
            "r": 0,
            "d": 0,
            "e": 1,
        })
    return {"generated_at": BUILD_AT.isoformat(timespec="seconds"), "count": len(rows), "items": rows}


def search_page(base: str, at: datetime, site_name: str, cat_href_map: dict) -> str:
    body = (f'<nav class="dcrumb"><a href="/">{ESC(site_name)} 홈</a> › 통합 검색</nav>'
            '<div class="searchpage" id="searchPage">'
            '<h1>득템 통합 검색</h1>'
            f'<p class="up">{at.strftime("%Y.%m.%d %H:%M")} KST 수집 기준 · {ESC(site_name)}</p>'
            '<form class="sform" action="search.html" method="get" role="search">'
            '<input id="sq" name="q" type="search" placeholder="상품명·쇼핑몰·가격으로 검색 (예: 커피, 토스쇼핑, 5000)" aria-label="특가 검색" autocomplete="off">'
            '<button type="submit">검색</button></form>'
            '<div class="schips" id="schips" role="group" aria-label="빠른 검색">'
            '<button type="button" data-sq="">전체</button><button type="button" data-sq="식품">식품</button><button type="button" data-sq="뷰티">뷰티</button>'
            '<button type="button" data-sq="패션">패션</button><button type="button" data-sq="생활">생활</button><button type="button" data-sq="디지털">디지털</button>'
            '<button type="button" data-sq="여행">여행</button><button type="button" data-sq="1만원 이하">1만원 이하</button></div>'
            '<p class="scount" id="scount" aria-live="polite">검색어를 입력하면 실시간으로 결과가 바뀝니다.</p>'
            '<div class="sresults" id="sresults"></div>'
            '<noscript><p>통합 검색은 자바스크립트를 켜야 동작합니다. 대신 <a href="/">전체 특가</a>나 <a href="today.html">오늘의 핫딜</a>에서 찾아보세요.</p></noscript>'
            '<p class="kwnote">검색은 현재 특가와 종료된 특가 기록을 함께 대상으로 합니다. 종료된 특가는 배지로 구분합니다. 숫자만 입력하면 그 가격 이하를 찾습니다.</p>'
            '</div>')
    return _simple_shell(base=base, path="search.html", title=f"통합 검색 — {site_name}",
                         desc="득템에 수집된 핫딜·특가와 종료된 특가 기록을 상품명·쇼핑몰·카테고리·가격으로 검색합니다.",
                         body=body, site_name=site_name, at=at, cat_href_map=cat_href_map,
                         robots="noindex,follow", og_type="website")


# 사이트 공통 외부 JS 뒤에 붙는 코드(상세 페이지 공유·검색·지연 이미지)
EXTRA_JS = r"""
(function(){
  // ---- 토스트 (복사·찜 안내) ----
  function toast(msg){
    var t=document.getElementById("deuktemToast");
    if(!t){ t=document.createElement("div"); t.id="deuktemToast"; t.className="toast"; t.setAttribute("role","status"); document.body.appendChild(t); }
    t.textContent=msg; t.classList.add("show");
    clearTimeout(t._h); t._h=setTimeout(function(){ t.classList.remove("show"); },2200);
  }
  window.__deuktemToast=toast;
  // ---- 공유: 모바일 공유시트(카카오톡 포함) / 데스크톱 링크 복사+토스트 ----
  document.addEventListener("click", function(e){
    var btn=e.target.closest && e.target.closest(".sharebtn,.sharebtn2,.pageshare");
    if(!btn) return;
    e.preventDefault(); e.stopPropagation();
    var name=btn.dataset.shareName||document.title||"득템 특가";
    var url=btn.dataset.shareUrl||location.href;
    var text=(btn.dataset.sharePrice?btn.dataset.sharePrice+" · ":"")+name;
    if(navigator.share){ navigator.share({title:name,text:text,url:url}).catch(function(){}); return; }
    var done=function(){ toast("링크가 복사됐어요. 카카오톡 등에 붙여넣어 공유하세요."); };
    if(navigator.clipboard&&navigator.clipboard.writeText){
      navigator.clipboard.writeText(url).then(done,function(){ window.prompt("링크를 복사하세요",url); });
    }else{ window.prompt("링크를 복사하세요",url); }
  });
  // ---- 찜하기 (이 브라우저에만 저장) ----
  var FKEY="deuktem-favs-v1";
  function loadFavs(){ try{ return JSON.parse(localStorage.getItem(FKEY)||"{}"); }catch(e){ return {}; } }
  function saveFavs(f){ try{ localStorage.setItem(FKEY,JSON.stringify(f)); }catch(e){} }
  window.__deuktemFavs=loadFavs();
  function paintFavs(){
    document.querySelectorAll("[data-fav-id]").forEach(function(btn){
      var on=!!window.__deuktemFavs[btn.dataset.favId];
      btn.setAttribute("aria-pressed",on?"true":"false");
      btn.classList.toggle("on",on);
      btn.textContent=on?"♥ 찜함":(btn.classList.contains("favbtn-lg")?"♡ 찜하기":"♡ 찜");
    });
    var fc=document.getElementById("favCount");
    if(fc) fc.textContent=Object.keys(window.__deuktemFavs).length;
  }
  document.addEventListener("click",function(e){
    var btn=e.target.closest && e.target.closest("[data-fav-id]");
    if(!btn) return;
    e.preventDefault(); e.stopPropagation();
    var id=btn.dataset.favId, favs=window.__deuktemFavs;
    if(favs[id]){ delete favs[id]; toast("찜을 해제했어요."); }
    else{ favs[id]={name:btn.dataset.favName||"",url:btn.dataset.favUrl||"",price:+btn.dataset.favPrice||0,at:Date.now()}; toast("찜했어요. 이 브라우저에만 저장됩니다."); }
    saveFavs(favs); paintFavs();
    document.dispatchEvent(new CustomEvent("deuktem:favs"));
  });
  paintFavs();
  // ---- GA4 끄기/켜기 토글 ----
  document.querySelectorAll("[data-ga-toggle]").forEach(function(btn){
    function paint(){ var off=false; try{ off=localStorage.getItem("deuktem-ga-off")==="1"; }catch(e){}
      btn.textContent=off?"방문 통계(GA4) 다시 켜기":"방문 통계(GA4) 끄기"; btn.setAttribute("aria-pressed",off?"true":"false"); }
    paint();
    btn.addEventListener("click",function(){
      var off=false; try{ off=localStorage.getItem("deuktem-ga-off")==="1"; }catch(e){}
      try{ if(off) localStorage.removeItem("deuktem-ga-off"); else localStorage.setItem("deuktem-ga-off","1"); }catch(e){}
      paint();
      if(off){ toast("방문 통계를 다시 켰어요."); location.reload(); }
      else toast("이 브라우저에서는 방문 통계를 껐어요.");
    });
  });
  // ---- 맨 위로 버튼 + 고정 필터바 오프셋 ----
  var topBtn=document.createElement("button");
  topBtn.type="button"; topBtn.className="totop"; topBtn.textContent="↑ 맨 위로"; topBtn.setAttribute("aria-label","맨 위로 이동");
  topBtn.addEventListener("click",function(){ window.scrollTo({top:0,behavior:"smooth"}); });
  document.body.appendChild(topBtn);
  function onScroll(){ topBtn.classList.toggle("show",window.scrollY>900); }
  window.addEventListener("scroll",onScroll,{passive:true}); onScroll();
  function setHeadH(){ var h=document.querySelector("header.site"); if(h) document.documentElement.style.setProperty("--head-h",h.offsetHeight+"px"); }
  setHeadH(); window.addEventListener("resize",setHeadH);
  // grid 없는 페이지 지연 이미지
  if(!document.getElementById("grid")){
    var ims=[].slice.call(document.querySelectorAll("img[data-src]"));
    if(ims.length){
      var io=("IntersectionObserver" in window)?new IntersectionObserver(function(es){
        es.forEach(function(en){ if(en.isIntersecting){ var im=en.target; if(im.dataset.srcset) im.srcset=im.dataset.srcset; im.src=im.dataset.src; delete im.dataset.src; io.unobserve(im); } });
      },{rootMargin:"500px 0px"}):null;
      ims.forEach(function(im){ if(io) io.observe(im); else { im.src=im.dataset.src; delete im.dataset.src; } });
    }
  }
  // ---- 통합 검색: 더보기 + 종료 아카이브 ----
  var sp=document.getElementById("searchPage");
  if(sp){
    var all=[],shown=80,qInput=document.getElementById("sq"),scount=document.getElementById("scount"),sres=document.getElementById("sresults");
    function fmt(n){ return (n||0).toLocaleString("ko-KR"); }
    function esc(s){ var d=document.createElement("div"); d.textContent=s==null?"":String(s); return d.innerHTML; }
    function render(){
      var q=(qInput.value||"").trim().toLowerCase();
      var parts=q.split(/\s+/).filter(Boolean);
      var maxP=0;
      parts.forEach(function(t){ var m=t.match(/^(\d[\d,]*)(원|원이하|이하)?$/); if(m) maxP=parseInt(m[1].replace(/,/g,""),10); });
      var under10=q.indexOf("1만원 이하")>-1||q.indexOf("만원이하")>-1;
      var rows=all.filter(function(it){
        var price=+it.p||0;
        if(under10&&!(price>0&&price<=10000)) return false;
        if(maxP>0&&!(price>0&&price<=maxP)) return false;
        if(!parts.length) return true;
        var hay=(it.n+" "+it.m+" "+it.c+" "+(price?fmt(price):"가격확인")+(it.e?" 종료":"")).toLowerCase();
        return parts.every(function(t){
          if(t.match(/^(\d[\d,]*)(원|원이하|이하)?$/)) return true;
          if(t==="1만원"||t==="이하") return true;
          return hay.indexOf(t)>-1;
        });
      });
      var endedN=rows.filter(function(r){return r.e;}).length;
      scount.textContent=(q?("'"+q+"' 검색 결과 "+rows.length+"건"):("전체 "+rows.length+"건"))+(endedN?" (종료된 특가 "+endedN+"건 포함)":"");
      if(!rows.length){
        sres.innerHTML='<div class="noresult"><p class="notitle">조건에 맞는 특가가 없습니다.</p><p class="nodesc">검색어를 짧게 줄이거나 다른 말로 바꿔 보세요.</p><div class="suggest"><button type="button" data-sq="">전체 보기</button><button type="button" data-sq="커피">커피</button><button type="button" data-sq="물티슈">물티슈</button><button type="button" data-sq="1만원 이하">1만원 이하</button></div></div>';
        return;
      }
      var html=rows.slice(0,shown).map(function(it){
        var price=+it.p>0?fmt(it.p)+"원":"가격은 판매처에서 확인";
        var badge=(it.r&&it.r>0?'<span class="sbadge">'+Math.round(it.r)+'% 특가</span>':"")+(it.e?'<span class="sbadge ended">종료된 특가</span>':"");
        return '<a class="sres" href="'+esc(it.s)+'?utm_source=deuktem&amp;utm_medium=search">'+
          '<div class="sres-main"><strong>'+esc(it.n)+'</strong><div class="sres-meta"><span>'+esc(it.m)+'</span><span>'+esc(it.c)+'</span>'+badge+'</div></div>'+
          '<div class="sres-price num">'+price+'</div></a>';
      }).join("");
      if(rows.length>shown) html+='<button type="button" class="smore" id="sMore">결과 더 보기 ('+shown+' / '+rows.length+'건)</button>';
      sres.innerHTML=html;
      var more=document.getElementById("sMore");
      if(more) more.addEventListener("click",function(){ shown+=80; render(); });
    }
    function sync(){
      if(!history.replaceState) return;
      var q=(qInput.value||"").trim();
      history.replaceState(null,"",q?("?q="+encodeURIComponent(q)):location.pathname);
    }
    function apply(){ shown=80; render(); sync(); }
    fetch("search.json",{cache:"no-store"}).then(function(r){ return r.ok?r.json():null; }).then(function(d){
      all=(d&&d.items)||[];
      var q0=(new URLSearchParams(location.search).get("q")||"").trim();
      if(q0&&!qInput.value) qInput.value=q0;
      render();
    }).catch(function(){ scount.textContent="검색 데이터를 불러오지 못했습니다. 잠시 후 다시 시도해 주세요."; });
    var timer=null;
    qInput.addEventListener("input",function(){ clearTimeout(timer); timer=setTimeout(apply,80); });
    document.addEventListener("click",function(e){
      var bb=e.target.closest&&e.target.closest("[data-sq]");
      if(!bb) return;
      qInput.value=bb.dataset.sq||"";
      if(!qInput.value) qInput.focus();
      apply();
    });
  }
})();
"""


NEW_CSS = r"""
/* ---- 업그레이드 2026-12-19: 관측 가격 위치 판정 · 공유 · 가이드 · 품목 랜딩 · 검색 ---- */
.posbox{margin:0 0 18px;padding:16px 18px 13px;border:1px solid #d5e2d9;border-radius:14px;background:linear-gradient(180deg,#f7fbf8,#eef6f1)}
.poshead{display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:6px}
.posk{font-size:12px;font-weight:800;color:#0b4a3b;letter-spacing:.02em}
.posbadge{display:inline-flex;align-items:center;border-radius:20px;padding:3px 10px;font-size:11.5px;font-weight:800}
.posbadge.pos-low{background:#dff3d0;color:#1d6b2f}
.posbadge.pos-mid{background:#e8f0ea;color:#35594a}
.posbadge.pos-high{background:#fbeee9;color:#a8482f}
.posbadge.pos-na{background:#eceeed;color:#5c6b63}
.posverdict{margin:0 0 12px;font-size:13px;line-height:1.6;color:#26332c;font-weight:700}
.posbar{position:relative;height:12px;border-radius:8px;background:linear-gradient(90deg,#cfe9c4 0%,#f3e7b5 55%,#f0c7b4 100%);margin:26px 6px 10px}
.posfill{position:absolute;left:0;top:0;bottom:0;border-radius:8px;background:rgba(11,74,59,.16)}
.posavg{position:absolute;top:-5px;bottom:-5px;width:2px;background:#47665a;border-radius:2px;transform:translateX(-1px)}
.poscur{position:absolute;top:-22px;transform:translateX(-50%);white-space:nowrap;z-index:2}
.poscur b{display:inline-block;background:#0B4A3B;color:#fff;border-radius:6px;padding:2px 8px;font-size:11px;font-weight:800;font-variant-numeric:tabular-nums}
.posscale{display:flex;justify-content:space-between;gap:8px;font-size:11.5px;color:#4c6157;font-variant-numeric:tabular-nums}
.posscale b{color:#0b4a3b;font-weight:800;margin-right:2px}
.posmeta{font-size:11px;color:#6c7d74;margin-top:7px}
.posbox-na .posverdict{font-weight:600;color:#4c6157;margin:2px 0 0}
.dshare{display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin:10px 0 2px}
.sharebtn2{display:inline-flex;align-items:center;gap:6px;border:1px solid #cfded5;background:#fff;color:#0b4a3b;border-radius:20px;padding:8px 14px;font-size:12.5px;font-weight:800;cursor:pointer}
.sharebtn2:hover,.sharebtn2.copied{background:#0b4a3b;color:#fff;border-color:#0b4a3b}
.dshare-link{font-size:12px;font-weight:700;color:#0b4a3b}
/* 카테고리 보완(작은 카테고리) */
.catsupp{margin:8px 0 18px;padding:14px 16px;border:1px solid #e1e8e3;border-radius:14px;background:#f8fbf9}
.catsupp h3{font-size:13px;margin:0 0 6px;color:#0b4a3b}
.catsupp ul{list-style:none;margin:8px 0 0;padding:0;display:grid;grid-template-columns:1fr 1fr;gap:6px 12px}
.catsupp li a{display:flex;justify-content:space-between;gap:8px;font-size:12.5px;color:#26332c;text-decoration:none;border-bottom:1px dashed #dde6e0;padding:5px 0}
.catsupp li a:hover{color:#0b4a3b}
.catsupp .sp-cat{font-size:10.5px;color:#6c7d74;flex:none}
.catsupp p{font-size:11.5px;color:#6c7d74;margin:8px 0 0;line-height:1.6}
@media(max-width:600px){.catsupp ul{grid-template-columns:1fr}}
/* 공통 간단 레이아웃 */
.simplehead{border-bottom:1px solid var(--line);background:#fff}
.simplehead .wrap{display:flex;align-items:center;gap:16px;flex-wrap:wrap;padding-top:12px;padding-bottom:12px}
.simplehead .logo{display:inline-flex;align-items:center;gap:8px}
.simplehead .simplenav{display:flex;flex-wrap:wrap;gap:4px 12px;font-size:12.5px;font-weight:700}
.simplehead .simplenav a{color:#35594a}
.simplehead .search{flex:1 1 200px;max-width:300px;margin-left:auto}
.spwrap{max-width:1080px;margin:0 auto;padding:22px 18px 46px}
.simplefoot{margin-top:30px;border-top:1px solid var(--line);background:#f7faf8;padding:18px 0 28px;font-size:11.5px;color:#6c7d74;line-height:1.8}
.simplefoot .flinks{font-size:12.5px;font-weight:700}
.simplefoot .flinks a{color:#0b4a3b}
.spwrap .dcrumb{font-size:12px;color:#64736b;margin-bottom:14px}
.spwrap .dcrumb a{color:#0b4a3b;font-weight:700}
.spwrap .gd{max-width:820px;margin:0 auto}
.gd h1{font-size:24px;letter-spacing:-.4px;margin:6px 0 4px;line-height:1.4}
.gd .up{font-size:12px;color:#8a948e;margin-bottom:20px}
.gd h2{font-size:17px;margin:26px 0 8px}
.gd ul,.gd ol{padding-left:20px;margin:8px 0}
.gd li{margin:5px 0}
.gd p{margin:9px 0;font-size:14px;line-height:1.85;color:#26332c}
.gd a{color:#0b4a3b;font-weight:700}
.gd .gnote{font-size:11.5px;color:#7b8a82;line-height:1.7}
.gd .cta{display:inline-block;background:#0B4A3B;color:#fff;font-weight:800;padding:12px 18px;border-radius:10px;margin:10px 0;font-size:14px}
.gd .gback{margin-top:20px}
.gfaq{margin:30px 0 0;border-top:1px solid #e1e8e3;padding-top:16px}
.gfaq .step{border:1px solid #e1e8e3;border-radius:12px;padding:12px 14px;margin:8px 0;background:#fafcfb}
.gfaq h3{font-size:14px;margin:0 0 5px;color:#0b4a3b}
.gfaq p{margin:0;font-size:13px;color:#3d4a43;line-height:1.75}
.guidegrid{display:grid;grid-template-columns:repeat(2,1fr);gap:12px;margin:16px 0 22px}
.guidecard{display:flex;flex-direction:column;gap:6px;border:1px solid #dce5df;border-radius:14px;padding:15px 16px;background:#fff;color:#26332c;text-decoration:none!important;transition:transform .15s,box-shadow .15s}
.guidecard:hover{transform:translateY(-2px);box-shadow:0 8px 20px #133c2c14;border-color:#0b4a3b}
.guidecard .gk{font-size:10.5px;font-weight:800;color:#0b4a3b;letter-spacing:.04em}
.guidecard strong{font-size:14.5px;line-height:1.45}
.guidecard .gdsc{font-size:12px;color:#64736b;line-height:1.65}
@media(max-width:640px){.guidegrid{grid-template-columns:1fr}}
.kwhead h1{font-size:24px;line-height:1.4;letter-spacing:-.4px;margin:4px 0 6px}
.kwhead .hl{color:#0b4a3b}
.kwhead .up{font-size:12px;color:#8a948e;margin:0 0 10px}
.kwhead p{font-size:13.5px;line-height:1.8;color:#3d4a43;margin:0 0 8px}
.kwlist{margin:20px 0 26px}
.kwlist h2{font-size:17px;margin:0 0 10px}
.kwlist .cnt{font-size:12px;color:#0b4a3b;background:#e8f2ec;border-radius:20px;padding:2px 8px;margin-left:4px;vertical-align:middle}
.kwnote{font-size:12px;color:#6c7d74;background:#f6f9f7;border:1px dashed #dce5df;border-radius:10px;padding:9px 12px;line-height:1.65}
.kwlinks{margin:24px 0}
.kwlinks h2{font-size:15px;margin:0 0 6px}
.kwlinks a{color:#0b4a3b;font-weight:700}
.gb ul{padding-left:19px;font-size:13.5px;line-height:1.85;color:#3d4a43}
.gb h2{font-size:17px;margin:18px 0 8px}
/* 통합 검색 */
.searchpage h1{font-size:24px;letter-spacing:-.4px;margin:4px 0 4px}
.searchpage .up{font-size:12px;color:#8a948e;margin:0 0 14px}
.sform{display:flex;gap:8px;margin:12px 0}
.sform input{flex:1;height:46px;border:1px solid #cfded5;border-radius:12px;padding:0 14px;font-size:15px;background:#fff}
.sform input:focus{outline:2px solid #0b4a3b;outline-offset:1px}
.sform button{height:46px;padding:0 20px;border:0;border-radius:12px;background:#0b4a3b;color:#fff;font-weight:800;font-size:14px;cursor:pointer}
.schips{display:flex;flex-wrap:wrap;gap:6px;margin:8px 0 14px}
.schips button{border:1px solid #dce5df;background:#fff;color:#0b4a3b;border-radius:20px;padding:6px 12px;font-size:12px;font-weight:700;cursor:pointer}
.schips button:hover{background:#eff6f1}
.scount{font-size:12.5px;color:#4c6157;font-weight:700;margin:6px 0 10px}
.sresults{display:flex;flex-direction:column;gap:8px}
.sres{display:flex;align-items:center;justify-content:space-between;gap:12px;border:1px solid #dce5df;border-radius:12px;background:#fff;padding:11px 14px;color:#26332c;text-decoration:none}
.sres:hover{border-color:#0b4a3b;box-shadow:0 4px 12px #133c2c12}
.sres-main{min-width:0}
.sres-main strong{display:block;font-size:13.5px;line-height:1.5;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.sres-meta{display:flex;flex-wrap:wrap;gap:5px;margin-top:4px;font-size:10.5px;color:#64736b}
.sres-meta span{background:#eff6f1;color:#0b4a3b;border-radius:20px;padding:2px 7px;font-weight:700}
.sres-meta .sbadge{background:#fbeee9;color:#a8482f}
.sres-price{font-size:14px;font-weight:800;color:#0b4a3b;white-space:nowrap;flex:none}
@media(max-width:600px){.sres{align-items:flex-start;flex-direction:column;gap:4px}.sres-price{font-size:14px}}

/* ---- 공유 토스트·찜·실구매가·가격흐름·맨위로 (2026-12-27) ---- */
.toast{position:fixed;left:50%;bottom:26px;transform:translate(-50%,16px);z-index:200;background:#0b4a3b;color:#fff;font-size:13px;font-weight:700;padding:11px 18px;border-radius:24px;box-shadow:0 10px 28px #133c2c33;opacity:0;pointer-events:none;transition:opacity .2s,transform .2s;max-width:92vw;text-align:center}
.toast.show{opacity:1;transform:translate(-50%,0)}
.totop{position:fixed;right:16px;bottom:20px;z-index:190;border:1px solid #cfded5;background:#fff;color:#0b4a3b;font-weight:800;font-size:12.5px;padding:10px 14px;border-radius:24px;box-shadow:0 8px 22px #133c2c22;cursor:pointer;opacity:0;pointer-events:none;transition:opacity .2s}
.totop.show{opacity:1;pointer-events:auto}
.favbtn{border:1px solid #dce5df;background:#fff;color:#5d6f66;border-radius:20px;padding:5px 11px;font-size:11.5px;font-weight:800;cursor:pointer;margin-right:auto}
.favbtn.on{background:#fdeef2;border-color:#f3c2d0;color:#c2185b}
.favbtn-lg{padding:8px 14px;font-size:12.5px}
.cardfoot{justify-content:space-between!important}
.terms{display:flex;flex-wrap:wrap;gap:5px;align-items:center;margin:2px 0 10px}
.finalprice{display:inline-flex;flex-wrap:wrap;gap:4px 7px;align-items:baseline;background:#0b4a3b;color:#fff;border-radius:8px;padding:5px 9px;font-size:11.5px;font-weight:700}
.finalprice strong{font-size:15px}
.finalprice small{opacity:.82;font-size:10px}
.termchip{display:inline-flex;background:#fff4e0;color:#8a5a00;border:1px solid #f0dcb2;border-radius:20px;padding:3px 8px;font-size:10.5px;font-weight:800}
.termchip.coupon{background:#fdeef2;color:#a4133c;border-color:#f3c2d0}
.tf-initial{display:flex;align-items:center;justify-content:center;width:44px;height:44px;border-radius:50%;background:#dcebe2;color:#0b4a3b;font-size:20px;font-weight:800}
.phchart{width:100%;height:auto;background:#f8fbf9;border:1px solid #e1e8e3;border-radius:12px}
.phchart circle{fill:#0b4a3b}
.phlab{font-size:12px;fill:#4c6157;font-weight:700}
.phtable{width:100%;border-collapse:collapse;font-size:12.5px;margin-top:10px}
.phtable th,.phtable td{border-bottom:1px solid #e7ede9;padding:7px 8px;text-align:left}
.phtable th{background:#f6f9f7}
.extnote{margin-top:14px;background:#fffaf0;border:1px solid #f0dcb2;border-radius:12px;padding:12px 14px}
.extnote h3{margin:0 0 6px;font-size:13px}
.extnote ul{margin:0;padding-left:17px}
.extnote p{font-size:11.5px;color:#6c7d74;margin:8px 0 0}
.filterbar{position:static;padding:2px 0;margin:0}
.filterbar .filters{margin-bottom:8px}
.pageshare{flex:none}
@media(max-width:720px){.pageshare{display:inline-flex;padding:11px 16px;font-size:13px}.hero-cta .pageshare{order:3}}
.smore{display:block;width:100%;padding:12px;border:1px solid #cfded5;background:#fff;color:#0b4a3b;font-weight:800;border-radius:12px;cursor:pointer}
.sres-meta .ended{background:#eceeed;color:#5c6b63}
.gatoggle{border:1px solid #cfded5;background:#fff;color:#0b4a3b;border-radius:20px;padding:8px 14px;font-weight:800;cursor:pointer}
"""


# --------------------------------------------------------------------- main
def main() -> int:
    global BUILD_AT, GA_SNIPPET, ASSET_VER, SHARE_BASE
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
    # 인라인 base64(data URI) 이미지를 docs/assets/thumbs/ 파일로 분리 — 홈 HTML 비대화 해소
    n_ext = externalize_images(items, out)
    if n_ext:
        print(f"[img] 인라인 base64 이미지 {n_ext}건 → assets/thumbs 파일로 분리")
    tpl = (ROOT / "template.html").read_text(encoding="utf-8")
    css = (ROOT / "assets" / "base.css").read_text(encoding="utf-8")
    css += "\n.banner-thumb img{object-fit:contain;height:100%;width:100%}.banner-thumb{background:#fff}.card:hover .banner-thumb img{transform:none}"

    # ---- 외부 캐시 파일: 인라인 CSS·JS 를 assets/base.css · assets/site.js 로 분리
    _sm = re.search(r"<style>(.*?)</style>", tpl, re.S)
    tpl_extra = _sm.group(1).replace("{{CSS}}", "") if _sm else ""
    site_css = css + "\n" + tpl_extra + "\n" + NEW_CSS
    ASSET_VER = hashlib.md5(site_css.encode("utf-8")).hexdigest()[:8]
    (out / "assets").mkdir(parents=True, exist_ok=True)
    (out / "assets" / "base.css").write_text(site_css, encoding="utf-8")
    tpl_js_blocks = re.findall(r"<script>(.*?)</script>", tpl, re.S)
    tpl_inline_js_full = re.findall(r"<script>.*?</script>", tpl, re.S)
    site_js = "\n".join(tpl_js_blocks) + "\n" + EXTRA_JS
    (out / "assets" / "site.js").write_text(site_js, encoding="utf-8")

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
        # 개인정보처리방침의 끄기 토글(localStorage deuktem-ga-off)을 존중해 로드 자체를 건너뛴다
        GA_SNIPPET = ('<script>(function(){var id="' + ga_id + '";'
                      'try{if(localStorage.getItem("deuktem-ga-off")==="1"){window["ga-disable-"+id]=true;return;}}catch(e){}'
                      'var s=document.createElement("script");s.async=true;'
                      's.src="https://www.googletagmanager.com/gtag/js?id="+id;document.head.appendChild(s);'
                      'window.dataLayer=window.dataLayer||[];function gtag(){dataLayer.push(arguments);}'
                      "gtag('js',new Date());gtag('config',id);})();</script>")
    base = _site_base(site)
    SHARE_BASE = base
    schedule_label = str(cfg.get("schedule_label", "매시간"))
    page_title = f"오늘의 핫딜·특가 모음 — 매시간 갱신 | {site_name}"
    og_desc = _clip80(f"여러 쇼핑몰 핫딜·특가를 매시간 모아 가격 이력과 함께 보여줍니다. "
                      f"오늘의 특가 {len(items)}건 · {at.strftime('%m.%d %H:%M')} 갱신.")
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

    home_h1 = '오늘의 핫딜·특가 모음,<br><span class="hl">가격 흐름</span>까지 보고 고르세요.'
    home_sub = (f'여러 쇼핑몰 핫딜·특가를 모아 가격 이력과 함께 보여줍니다. '
                '판매처 정가만이 아니라 <b style="color:#fff">득템이 직접 본 가격 흐름</b>과 배송비 포함 실구매가를 함께 보여줍니다.')

    repl = {
        "{{CSS}}": css,
        "{{TITLE}}": ESC(page_title),
        "{{SITE}}": ESC(site_name),
        "{{TAGLINE}}": ESC(site.get("tagline", "")),
        "{{CANON}}": ESC(base),
        "{{OG_DESC}}": ESC(og_desc),
        "{{OG_IMAGE}}": ESC(base + "assets/og-cover.png"),
        "{{JSONLD}}": jsonld(items, base, page_title, faq=FAQS, site_name=site_name, site_desc=og_desc),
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
        "{{STATS}}": stats_html(items),
        "{{DATA_JSON}}": json.dumps({"count": len(items), "generated_at": data.get("generated_at", ""), "note": data.get("note", "")}, ensure_ascii=False).replace("</", "<\\/"),
        "{{PARTNERS}}": lp_partners,
        "{{GA_SNIPPET}}": GA_SNIPPET,
        "{{CAT_NAV}}": cat_nav,
        "{{CAT_LINKS}}": cat_links,
        "{{KEYWORD_NAV}}": home_keyword_nav(),
        "{{H1}}": home_h1,
        "{{HERO_SUB}}": home_sub,
        "{{HERO_EYEBROW}}": f"여러 쇼핑몰 핫딜 · {upd} 수집",
        "{{CAT_INTRO}}": "",
        "{{FAQ_HTML}}": faq_html(FAQS),
        "{{SEARCH_PLACEHOLDER}}": ESC(placeholder),
        "{{SEARCH_SUGGEST}}": suggest_html,
        "{{SRC_CHIPS}}": src_chips(items),
        "{{SHARE_URL}}": ESC(share_url("", base)),
        "{{SHARE_TITLE}}": ESC(page_title),
    }
    v_tokens = visitor_card(at, base)
    repl.update(v_tokens)

    def finalize(page_html: str, tokens: dict) -> str:
        """남은 토큰 정리 + 방문 통계가 없으면 빈 섹션을 통째로 뺀다.

        템플릿에 인라인으로 있던 CSS·JS 는 외부 캐시 파일(assets/base.css · assets/site.js)로
        빼고 HTML 에는 link·script 주소만 남긴다(홈 HTML 38KB+29KB 감소).
        """
        if tokens.get("{{V_TOTAL}}") == "—":
            page_html = re.sub(r"<!--VISITOR_SECTION-->.*?<!--/VISITOR_SECTION-->", "", page_html, flags=re.S)
        else:
            page_html = page_html.replace("<!--VISITOR_SECTION-->", "").replace("<!--/VISITOR_SECTION-->", "")
        # 품목별 특가 칩은 홈 전용 — 비어 있으면 블록째 뺀다
        if not str(tokens.get("{{KEYWORD_NAV}}") or "").strip():
            page_html = re.sub(r"<!--KW_NAV-->.*?<!--/KW_NAV-->", "", page_html, flags=re.S)
        else:
            page_html = page_html.replace("<!--KW_NAV-->", "").replace("<!--/KW_NAV-->", "")
        # 카테고리 페이지처럼 순위 섹션이 비어 있으면 빈 블록을 남기지 않는다
        if not str(tokens.get("{{RANKS}}") or "").strip():
            page_html = re.sub(r"<!--RANKS_SECTION-->.*?<!--/RANKS_SECTION-->", "", page_html, flags=re.S)
        else:
            page_html = page_html.replace("<!--RANKS_SECTION-->", "").replace("<!--/RANKS_SECTION-->", "")
        # 인라인 <style> → 외부 CSS 링크
        page_html = re.sub(r"<style>.*?</style>",
                           f'<link rel="stylesheet" href="{asset_href("base.css")}">',
                           page_html, count=1, flags=re.S)
        # 인라인 <script> 블록 제거 후 site.js 한 번만 로드
        for blk in tpl_inline_js_full:
            page_html = page_html.replace(blk, "")
        page_html = page_html.replace("</body>",
                                      f'<script src="{asset_href("site.js")}" defer></script>\n</body>', 1)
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
        cat_title = seo["title"].format(site=site_name)
        lead = seo["lead"]
        cat_desc = _clip80(seo["desc"].format(n=len(subset), time=upd, site=site_name))
        cat_disp = seo.get("name") or cname
        cat_intro = (
            f'  <section class="catintro"><h2>{ESC(cname)} 특가 안내</h2>'
            f'<p>{ESC(lead)}</p>'
            f'<p style="margin-top:8px">지금 {ESC(cname)} 특가 <b>{len(subset)}건</b> · '
            f'{ESC(upd)} 수집 · 다른 카테고리: '
            + " · ".join(f'<a href="{ESC(cat_href_map[c])}">{ESC(c)}</a>' for c in cat_href_map if c != cname)
            + '</p></section>'
        )
        # 상품이 너무 적은 카테고리(여행·생활·디지털 등)는 빈약해 보이지 않게 다른 카테고리 인기 특가를 보완 안내한다.
        if len(subset) < 6:
            sup_seen = {str(x.get("id")) for x in subset}
            sup_rows = []
            for o in rec_first([x for x in items if (x.get("category") or "기타") != cname]):
                if str(o.get("id")) in sup_seen:
                    continue
                sup_seen.add(str(o.get("id")))
                sup_rows.append(o)
                if len(sup_rows) >= 4:
                    break
            if sup_rows:
                rows_html = "".join(
                    f'<li><a href="{ESC(DEAL_MAP.get(str(o.get("id") or "")) or deal_slug(o))}">'
                    f'{ESC(str(o.get("name") or "")[:46])}'
                    f'<span class="sp-cat">{ESC(o.get("category") or "기타")} · {display_price(o)}</span></a></li>'
                    for o in sup_rows)
                cat_intro += (
                    f'  <section class="catsupp"><h3>{ESC(cname)} 카테고리는 지금 {len(subset)}건 — 다른 카테고리 인기 특가로 보충해 보세요</h3>'
                    f'<p>수집된 상품이 적은 카테고리입니다. 매시간 새로 수집되면 자동으로 채워지며, 아래는 다른 카테고리의 인기 특가입니다.</p>'
                    f'<ul>{rows_html}</ul></section>'
                )
        sub_drops = [observed_drop(i)[1] for i in subset if observed_drop(i)[1] > 0]
        sub_avg = round(sum(sub_drops) / len(sub_drops)) if sub_drops else 0
        sub_rocket = sum(1 for i in subset if i.get("rocket"))
        sub_manual = [i for i in subset if i.get("manual")]
        h_sub = hero_pick(subset)
        cat_repl = dict(repl)
        cat_repl.update({
            # 홈의 전체 통계를 그대로 쓰면 카테고리 페이지에서 숫자가 어긋난다 → 이 페이지 기준으로 다시 계산
            "{{STATS}}": stats_html(subset, f"{cname} 특가"),
            "{{TITLE}}": ESC(cat_title),
            "{{CANON}}": ESC(cbase),
            "{{OG_DESC}}": ESC(cat_desc),
            "{{JSONLD}}": jsonld(subset, cbase, cat_title, faq=list(seo["faq"]),
                                  breadcrumbs=[(f"{site_name} 홈", base), (f"{cname} 핫딜", cbase)],
                                  site_name=site_name, site_desc=cat_desc),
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
            "{{H1}}": f'{ESC(_short_title(cat_title))}.',
            "{{HERO_SUB}}": f'{ESC(cat_disp)} 핫딜 <b style="color:#fff">{len(subset)}건</b>을 추천순으로 정리했습니다. ' + ESC(lead),
            "{{HERO_EYEBROW}}": f"{ESC(cat_disp)} · {len(subset)}건 · {upd} 수집",
            "{{KEYWORD_NAV}}": "",  # 품목별 특가 칩은 홈 상단에만
            "{{CAT_INTRO}}": cat_intro,
            "{{FAQ_HTML}}": faq_html(seo["faq"]),
            "{{SRC_CHIPS}}": src_chips(subset),
            "{{SHARE_URL}}": ESC(share_url(f"cat-{slug}.html", base)),
            "{{SHARE_TITLE}}": ESC(cat_title),
            "{{OG_IMAGE}}": ESC(base + f"assets/og-cat-{slug}.png"),
        })
        (out / f"cat-{slug}.html").write_text(render(cat_repl), encoding="utf-8")

    # ---- 개별 상품 페이지 + 종료 상품 아카이브
    pool = sorted(items, key=lambda x: (-observed_drop(x)[1], (x.get("price") or float("inf"))))

    def related_for(item: dict, limit: int = 6) -> list[tuple[str, str]]:
        out_rel: list[tuple[str, str]] = []
        for o in pool:
            if o is item:
                continue
            out_rel.append((str(o.get("name") or ""), DEAL_MAP.get(str(o.get("id") or "")) or deal_slug(o)))
            if len(out_rel) >= limit:
                break
        return out_rel

    def related_alt_for(rec: dict, limit: int = 6) -> tuple[list[tuple[str, str, int]], str]:
        """종료된 딜 상단 대안 특가 — 같은 카테고리 진행 중인 딜 우선, 부족하면 인기 특가로 보충."""
        cat = str(rec.get("category") or "기타")
        same = [x for x in rec_first(items) if (x.get("category") or "기타") == cat]
        out_alt: list[tuple[str, str, int]] = []
        seen_ids: set[str] = set()
        for o in same:
            oid = str(o.get("id") or "")
            seen_ids.add(oid)
            out_alt.append((str(o.get("name") or ""), DEAL_MAP.get(oid) or deal_slug(o), to_int(o.get("price"))))
            if len(out_alt) >= limit:
                break
        title = f"같은 카테고리({cat}) 진행 중인 대안 특가" if out_alt else "지금 진행 중인 인기 특가"
        if len(out_alt) < 3:
            for o in rec_first(items):
                oid = str(o.get("id") or "")
                if oid in seen_ids:
                    continue
                seen_ids.add(oid)
                out_alt.append((str(o.get("name") or ""), DEAL_MAP.get(oid) or deal_slug(o), to_int(o.get("price"))))
                if len(out_alt) >= limit:
                    break
        if not out_alt:
            title = ""
        return out_alt, title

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
        alt_rows, alt_title = related_alt_for(rec)
        (out / slug).write_text(
            ended_page(rec, base, css, at, site_name, cat_href_map.get(cname, "/"),
                       alt_rows, alt_title or None), encoding="utf-8")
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

    # ---- 오늘의 핫딜(today.html) · 날짜별(daily-YYYY-MM-DD.html)
    date_str = at.strftime("%Y-%m-%d")

    def _listing_tokens(title: str, desc: str, path: str, subset: list[dict], h1: str,
                        hero_sub: str, eyebrow: str, intro: str) -> dict:
        cbase = base + path
        sub_counts: dict[str, int] = {}
        sub_labels: dict[str, str] = {}
        for it in subset:
            k = plat_key(it)
            sub_counts[k] = sub_counts.get(k, 0) + 1
            sub_labels.setdefault(k, plat_label(it))
        sub_known = [p for p in PLAT_ORDER if p in sub_counts]
        sub_malls = sorted((k for k in sub_counts if k not in sub_known), key=lambda k: -sub_counts[k])
        sub_plats = sub_known + sub_malls
        sub_cats = sorted({(it.get("category") or "기타") for it in subset})
        sub_drops = [observed_drop(i)[1] for i in subset if observed_drop(i)[1] > 0]
        sub_avg = round(sum(sub_drops) / len(sub_drops)) if sub_drops else 0
        sub_rocket = sum(1 for i in subset if i.get("rocket"))
        h_sub = hero_pick(subset)
        t2 = dict(repl)
        t2.update({
            "{{TITLE}}": ESC(title),
            "{{CANON}}": ESC(cbase),
            "{{OG_DESC}}": ESC(desc),
            "{{JSONLD}}": jsonld(subset, cbase, title, faq=FAQS,
                                 breadcrumbs=[(f"{site_name} 홈", base), (_short_title(title), cbase)],
                                 site_name=site_name, site_desc=desc),
            "{{STATS}}": stats_html(subset, "표시 중인 특가"),
            "{{COUNT}}": str(len(subset)),
            "{{CARD_COUNT}}": f"{len(subset)}건",
            "{{CARD_TOTAL}}": f"{len(subset)}건",
            "{{HERO}}": hero(h_sub) if h_sub else "",
            "{{CARDS}}": ("\n".join(card(i, eager=n < 8, hot=str(i.get("id")) in hot_ids) for n, i in enumerate(subset))
                          if subset else '<p class="empty">표시할 특가가 없습니다.</p>'),
            "{{RANKS}}": "",
            "{{PLAT_FILTERS}}": "".join(
                f'<button data-plat="{ESC(pl)}" aria-pressed="false">{ESC(sub_labels[pl])}'
                f'<span class="pcount num">{sub_counts[pl]}</span></button>' for pl in sub_plats),
            "{{CATS}}": "".join(f'<button data-filter="{ESC(c)}" aria-pressed="false">{ESC(c)}</button>' for c in sub_cats),
            "{{H1}}": h1,
            "{{HERO_SUB}}": hero_sub,
            "{{HERO_EYEBROW}}": eyebrow,
            "{{CAT_INTRO}}": intro,
            "{{FAQ_HTML}}": faq_html(FAQS),
            "{{SRC_CHIPS}}": src_chips(subset),
            "{{SHARE_URL}}": ESC(share_url(path, base)),
            "{{SHARE_TITLE}}": ESC(title),
        })
        return t2

    daily_name = f"daily-{date_str}.html"
    daily_links = sorted({p.name for p in out.glob("daily-*.html")} | {daily_name}, reverse=True)[:8]
    recent_daily = " · ".join(
        f'<a href="{ESC(nm)}">{ESC(nm[6:16].replace("-", "."))}</a>' for nm in sorted(daily_links, reverse=True))
    today_intro = (
        f'  <section class="catintro"><h2>오늘의 핫딜 — {ESC(at.strftime("%Y년 %m월 %d일"))}</h2>'
        f'<p>지금 수집된 유효한 특가 <b>{len(items)}건</b>을 추천순으로 정리했습니다. {"· ".join(f"<a href={chr(34)}{ESC(cat_href_map[c])}{chr(34)}>{ESC(c)} 핫딜</a>" for c in cat_href_map)}</p>'
        f'<p style="margin-top:8px">날짜별 핫딜: <a href="today.html">오늘</a> · {recent_daily} · '
        f'<a href="coupang-goldbox.html">쿠팡 골드박스 오픈 시간</a> · <a href="guides.html">질문별 쇼핑 가이드</a> · <a href="rss.xml">RSS</a></p></section>'
    )
    today_title = f"오늘의 핫딜 — {at.strftime('%m월 %d일')} 특가 모음 — {site_name}"
    today_desc = (f"오늘({at.strftime('%m.%d %H:%M')}) 기준 유효한 핫딜·특가 {len(items)}건을 추천순으로 모았습니다. "
                  f"관측 가격 이력으로 실제로 내려간 특가를 정리합니다.")[:155]
    t_today = _listing_tokens(
        today_title, today_desc, "today.html", items,
        f'오늘의 핫딜 — <span class="hl">지금 유효한 특가</span>만.',
        f'지금 <b style="color:#fff">{len(items)}건</b>의 유효한 특가를 {ESC(schedule_label)} 다시 확인합니다.',
        f"오늘의 핫딜 · {len(items)}건 · {upd} 수집", today_intro)
    (out / "today.html").write_text(render(t_today), encoding="utf-8")

    day_items = [i for i in rec_first(items) if str(i.get("last_seen") or "")[:10] == date_str]
    if not day_items:
        day_items = list(items)
    daily_intro = (
        f'  <section class="catintro"><h2>{ESC(at.strftime("%Y년 %m월 %d일"))} 핫딜 기록</h2>'
        f'<p>이 날짜에 수집·업데이트된 특가 <b>{len(day_items)}건</b>입니다. 최신 유효 특가는 <a href="today.html">오늘의 핫딜</a>에서 볼 수 있습니다.</p>'
        f'<p style="margin-top:8px">날짜별 핫딜: <a href="today.html">오늘</a> · {recent_daily}</p></section>'
    )
    daily_title = f"{at.strftime('%Y년 %m월 %d일')} 핫딜 — {site_name}"
    daily_desc = (f"{at.strftime('%Y.%m.%d')} 수집·업데이트된 핫딜·특가 {len(day_items)}건을 정리했습니다. "
                  f"관측 가격 이력으로 실제로 내려간 특가를 확인하세요.")[:155]
    t_daily = _listing_tokens(
        daily_title, daily_desc, daily_name, day_items,
        f'{at.strftime("%Y년 %m월 %d일")} 핫딜 — <span class="hl">이 날의 특가</span>.',
        f'{at.strftime("%m월 %d일")} 기준 <b style="color:#fff">{len(day_items)}건</b>의 특가를 정리했습니다.',
        f"{date_str} · {len(day_items)}건 · {upd} 수집", daily_intro)
    (out / daily_name).write_text(render(t_daily), encoding="utf-8")
    # 지난 날짜 페이지는 다시 만들지 않으므로, 옛 빌드가 제목 앞부분을 사이트명으로
    # 넣은 WebSite JSON-LD만 제자리에서 바로잡는다 (멱등).
    for old_daily in out.glob("daily-*.html"):
        if old_daily.name == daily_name:
            continue
        _h = old_daily.read_text(encoding="utf-8")
        _h2 = re.sub(r'(\{"@type": "WebSite", "name": ")[^"]+(")',
                     r"\g<1>" + site_name + r"\g<2>", _h, count=1)
        if _h2 != _h:
            old_daily.write_text(_h2, encoding="utf-8")

    # ---- 품목별 특가 랜딩 · 쿠팡 골드박스 · 질문형 가이드 · 통합 검색 · RSS
    for topic in KEYWORD_TOPICS:
        (out / topic["slug"]).write_text(
            keyword_page(topic, items, base, at, site_name, cat_href_map), encoding="utf-8")
    (out / "coupang-goldbox.html").write_text(
        goldbox_page(items, base, at, site_name, cat_href_map), encoding="utf-8")
    (out / "guides.html").write_text(
        guides_hub_page(base, at, site_name, cat_href_map), encoding="utf-8")
    for g in GUIDES:
        (out / g["slug"]).write_text(
            guide_article_page(g, base, at, site_name, cat_href_map), encoding="utf-8")
    (out / "search.json").write_text(
        json.dumps(search_index(items, [rec for _s, rec in ended]), ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    (out / "search.html").write_text(
        search_page(base, at, site_name, cat_href_map), encoding="utf-8")
    (out / "rss.xml").write_text(rss_xml(items, base, site_name, at), encoding="utf-8")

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
    for path, pri, freq in (("today.html", "0.9", "hourly"), (daily_name, "0.7", "daily"),
                            ("coupang-goldbox.html", "0.8", "daily")):
        sm.append(f"  <url><loc>{quote(base + path, safe=':/')}</loc><lastmod>{_lm(at)}</lastmod>"
                  f"<changefreq>{freq}</changefreq><priority>{pri}</priority></url>")
    # 정적 가이드·고지 페이지는 실제 수정일(STATIC_UPDATED) 고정 — 매시간 바뀌는 lastmod는 신호가 되지 않는다
    for path, pri, freq in (("guides.html", "0.7", "weekly"), ("guide.html", "0.7", "weekly"),
                            ("privacy.html", "0.3", "yearly"), ("terms.html", "0.3", "yearly")):
        sm.append(f"  <url><loc>{quote(base + path, safe=':/')}</loc><lastmod>{_lm(STATIC_UPDATED)}</lastmod>"
                  f"<changefreq>{freq}</changefreq><priority>{pri}</priority></url>")
    # 날짜별 페이지는 45일 보관·index,follow이므로 보관 중인 것은 모두 사이트맵에 넣는다
    # (오늘 것만 넣으면 지난 날짜 페이지는 발견만 되고 색인 신호가 약해진다)
    for old_daily in sorted(out.glob("daily-*.html")):
        if old_daily.name == daily_name:
            continue
        try:
            dd = datetime.strptime(old_daily.stem[6:], "%Y-%m-%d").replace(tzinfo=timezone.utc)
        except ValueError:
            continue
        sm.append(f"  <url><loc>{quote(base + old_daily.name, safe=':/')}</loc>"
                  f"<lastmod>{_lm(dd)}</lastmod>"
                  "<changefreq>monthly</changefreq><priority>0.4</priority></url>")
    for slug, rec in ended:
        last_dt = _parse_dt(rec.get("last_seen"))
        if last_dt and (at - last_dt) <= timedelta(days=30):
            sm.append(f"  <url><loc>{quote(base + slug, safe=':/')}</loc>"
                      f"<lastmod>{_lm(last_dt)}</lastmod>"
                      "<changefreq>monthly</changefreq><priority>0.4</priority></url>")
    for topic in KEYWORD_TOPICS:
        sm.append(f"  <url><loc>{quote(base + topic['slug'], safe=':/')}</loc><lastmod>{_lm(at)}</lastmod>"
                  "<changefreq>daily</changefreq><priority>0.7</priority></url>")
    for g in GUIDES:
        sm.append(f"  <url><loc>{quote(base + g['slug'], safe=':/')}</loc><lastmod>{_lm(STATIC_UPDATED)}</lastmod>"
                  "<changefreq>monthly</changefreq><priority>0.6</priority></url>")
    sm.append("</urlset>")
    (out / "sitemap.xml").write_text("\n".join(sm) + "\n", encoding="utf-8")

    _burl = str((site.get("base_url") or "")).strip()
    if _burl and "github.io" not in _burl:
        (out / "CNAME").write_text(_burl.replace("https://", "").replace("http://", "").strip("/"), encoding="utf-8")
    (out / "manifest.webmanifest").write_text(json.dumps({
        "name": site_name, "short_name": site_name, "start_url": "/", "scope": "/",
        "display": "standalone", "background_color": "#ffffff", "theme_color": "#0B4A3B",
        "icons": [
            {"src": "assets/icon-192.png", "sizes": "192x192", "type": "image/png"},
            {"src": "assets/icon-512.png", "sizes": "512x512", "type": "image/png"},
            {"src": "assets/apple-touch-icon.png", "sizes": "180x180", "type": "image/png"},
        ]}, ensure_ascii=False, indent=1), encoding="utf-8")
    for asset in ("og-cover.png", "apple-touch-icon.png", "icon-192.png", "icon-512.png",
                  *[f"og-cat-{slug}.png" for _c, slug, _s in cat_sets]):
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
    # 날짜별 페이지는 45일 보관 (오늘 것은 방금 생성)
    stale_daily = 0
    for old_pg in sorted(out.glob("daily-*.html")):
        d = old_pg.stem[6:]
        try:
            dd = datetime.strptime(d, "%Y-%m-%d").date()
        except ValueError:
            continue
        if (at.date() - dd).days > 45:
            old_pg.unlink()
            stale_daily += 1
    if stale_daily:
        print(f"[cleanup] 오래된 날짜별 페이지 {stale_daily}건 삭제")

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
