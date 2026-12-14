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
from urllib.parse import quote
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent
KST = timezone(timedelta(hours=9))
ESC = lambda s: html.escape(str(s or ""), quote=True)  # noqa: E731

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
            "rocket": False,
            "free_shipping": False,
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
 " .drel{margin:8px 0 0;padding-left:18px}.drel li{margin:5px 0}.drel a{color:#0b4a3b}")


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

def compare_section(item: dict) -> str:
    """딜 페이지 하단 '판매처 비교' — 같은 카테고리 제휴몰 추적 링크 타일."""
    cat = str(item.get("category") or "")
    rows = lp_merchants()
    same = [m for m in rows if cat and cat[:2] in str(m.get("cat") or "")]
    seen_ids: set[str] = set()
    picked: list[dict] = []
    for m in same + rows:
        mid = str(m["id"])
        if mid in seen_ids:
            continue
        seen_ids.add(mid)
        picked.append(m)
        if len(picked) >= 6:
            break
    if not picked:
        return ""
    chips = "".join(
        f'<a class="lpchip" href="https://linkmoa.kr/click.php?m={ESC(mid)}&a={SITE_AFF}&l=0000" target="_blank" rel="nofollow sponsored noopener">'
        f'<b>{ESC(str(m.get("name") or mid))}</b>'
        + (f'<em>{ESC(str(m.get("comm")))}</em>' if m.get("comm") else "")
        + '</a>'
        for m in picked)
    return ('  <section class="dsec"><h2>판매처 비교 — 다른 곳 가격도 확인</h2>'
            '<p class="dnote">같은 상품이 판매처마다 가격이 다를 수 있습니다. 구매 전 아래 판매처에서도 가격을 비교해 보세요.</p>'
            f'<div class="lpchips">{chips}</div></section>\n')

def deal_page(item: dict, base: str, css: str, at: datetime, site_name: str,
              cat_name: str, cat_href: str,
              related: list[tuple[str, str]] | None = None) -> str:
    """상품 1건짜리 랜딩 페이지. 검색 롱테일(상품명 검색) 유입용 — hotdeal.dad /deal/ID 대응."""
    name = str(item.get("name") or "")
    pricing, rate = price_panel(item)
    price = to_int(item.get("price"))
    mall = plat_label(item)
    _ls = str(item.get("last_seen") or "")
    seen = ((_ls[5:10].replace("-", ".") + " ") if len(_ls) >= 16 else "") + (_ls[11:16] or at.strftime("%H:%M"))
    short = name if len(name) <= 38 else name[:37] + "…"
    title = f"{short} 최저가 특가 — {site_name}"
    desc = (f"{short} {won(price)}원" + (f"({rate:g}% 할인)" if rate else "")
            + f" · {mall} 핫딜 — 가격 이력·최저가는 {site_name}")
    if len(desc) > 80:
        desc = desc[:79] + "…"
    img = str(item.get("image") or "")
    og_img = img if img.startswith("https://") else base + "assets/og-cover.png"
    url = str(item.get("url") or base)
    canon = base + deal_slug(item)
    low = to_int(item.get("low")) or price
    high = to_int(item.get("high")) or to_int(item.get("base_price")) or price
    chg = change_badge(item)
    ld = {"@context": "https://schema.org", "@type": "Product", "name": name,
          "image": ([og_img] if og_img.startswith("https://") else []),
          "offers": {"@type": "Offer", "price": str(price), "priceCurrency": "KRW",
                     "availability": "https://schema.org/InStock", "url": url}}
    ld_s = json.dumps(ld, ensure_ascii=False).replace("</", "<\\/")
    orig = to_int(item.get("original_price")) or (to_int(item.get("base_price")) if item.get("source") == "adpick_sdk" else 0)
    why = (f"이 상품의 현재가는 <b>{won(price)}원</b>이며 정가 {won(orig)}원 대비 {rate:g}% 내려간 시점입니다."
           if orig > price else
           f"이 상품의 현재가는 <b>{won(price)}원</b>이며, 48시간 관측 최저가는 {won(low)}원입니다.")
    rel_html = ""
    if related:
        rows = "".join(f'<li><a href="{ESC(u)}">{ESC(n)}</a></li>' for n, u in related)
        rel_html = ('  <section class="dsec"><h2>지금 많이 내려간 다른 특가</h2>'
                    f'<ul class="drel">{rows}</ul></section>\n')
    rel_html = compare_section(item) + rel_html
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
<div class="topbar"><div class="wrap"><p>이 페이지는 <b>쿠팡파트너스 및 애드픽 제휴몰 링크</b>를 포함하며, 구매 발생 시 운영자가 일정액의 수수료를 받습니다. 표시 가격은 수집 시점 기준입니다.</p></div></div>
<main class="dwrap">
  <nav class="dcrumb"><a href="/">득템 홈</a> › <a href="{ESC(cat_href)}">{ESC(cat_name)} 핫딜</a></nav>
  <div class="dgrid">
    <div class="dimg"><img src="{ESC(img or base + 'assets/og-cover.png')}" alt="{ESC(name)}" referrerpolicy="no-referrer" onerror="this.style.display='none'"></div>
    <div>
      <h1 class="dh1">{ESC(name)}</h1>
      {pricing}
      <div class="dspark">{spark(item.get("history"))} {chg} <span>48시간 관측 최저 {won(low)}원 · 최고 {won(high)}원</span></div>
      <a class="dcta" href="{ESC(url)}" target="_blank" rel="nofollow sponsored noopener">판매처에서 최저가 확인하기 →</a>
      <div class="dmeta">{ESC(mall)} · {seen} KST 확인 · 카테고리 {ESC(cat_name)} · 가격·재고는 판매처에서 확인하세요</div>
    </div>
  </div>
  <section class="dsec">
    <h2>{ESC(short)} — 지금 얼마까지 내려왔나?</h2>
    <p>{ESC(site_name)}은 쿠팡 골드박스와 11번가·SSG·CJ ONSTYLE·알리익스프레스 등 제휴몰의 <b>핫딜·최저가 특가</b>를 매시간 자동 수집합니다. {why}</p>
    <p>가격은 수집 시점 기준이며 이후 변동될 수 있습니다. <a href="/">오늘의 핫딜 전체 보기</a> · <a href="{ESC(cat_href)}">{ESC(cat_name)} 핫딜 모아보기</a></p>
  </section>
{rel_html}  <div class="dfoot">상품 링크는 제휴 링크이며 구매 시 운영자가 수수료를 받습니다(판매처 부담 — 방문자 결제가는 동일).<br>
  사업자등록번호 441-06-03229 · 상호 프로다팜 · 대표 김두원 · 문의 k.doowon@gmail.com</div>
</main>
</body>
</html>
"""


def guide_page(base: str, css: str, at: datetime, site_name: str, cat_href_map: dict) -> str:
    """정적 콘텐츠 페이지: 정보성 롱테일 검색(핫딜 잘 사는 법 등) 유입용."""
    title = "핫딜·최저가 쇼핑 가이드 — 잘 사는 법"
    desc = "핫딜·최저가 특가 놓치지 않는 법 — 골드박스 활용, 할인율 구별법, 결제 전 체크리스트 정리."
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
<div class="topbar"><div class="wrap"><p>이 페이지의 판매처 링크 중 일부는 <b>제휴 링크</b>이며, 구매 발생 시 운영자가 일정액의 수수료를 받습니다.</p></div></div>
<main class="gd">
  <nav class="dcrumb"><a href="/">득템 홈</a> › 쇼핑 가이드</nav>
  <h1>핫딜·최저가 쇼핑 가이드 — 잘 사는 법</h1>
  <div class="up">{at.strftime('%Y.%m.%d')} 기준 · {ESC(site_name)} 정리</div>

  <h2>핫딜은 어디서 터지나?</h2>
  <p>국내에서 규모가 큰 핫딜은 크게 세 곳에서 나옵니다. 첫째, <b>쿠팡 골드박스</b> — 매일 자정에 오늘의 특가로 갈아끼워지고 인기 품목은 오전~낮 사이에 소진되는 경우가 많습니다. 둘째, <b>11번가·SSG·CJ ONSTYLE 같은 제휴몰의 기획전</b> — 시즌 전환(환절기·명절·블랙프라이데이) 직전에 폭이 큰 딜이 몰립니다. 셋째, <b>브랜드 공식몰의 시즌아웃·리퍼 세일</b> — 수량이 적지만 정가 대비 하락폭이 가장 큽니다. 득템은 이 중 제휴 API로 연결된 곳을 매시간 자동 수집해, 가격이 크게 내려간 순서로 정리해 드립니다.</p>

  <h2>할인율, 왜 조심해야 하나</h2>
  <p>판매자가 표시하는 "정가"는 행사 기간에 맞춰 올려진 경우가 있습니다. 그래서 <b>같은 30% 할인이라도 실제 폭은 다를 수 있습니다</b>. 득템은 판매처가 준 정가 대신 <b>우리가 직접 관측한 최고가(48시간 이력)</b>를 기준으로 하락폭을 계산해, 마케팅용 할인율과 실제 하락을 구분해 보여줍니다. 상품마다 붙어 있는 스파크라인과 최저·최고가가 그 근거입니다.</p>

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



LP_DISC = "링크프라이스 제휴 링크이며 이용·구매 발생 시 운영자가 커미션을 받습니다(판매처 부담)."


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
        comm = ('<em>' + ESC(m["comm"]) + '</em>') if m.get("comm") else ""
        logo = ""
        if dom:
            logo = "https://www.google.com/s2/favicons?domain=" + dom + "&sz=64"
        if not logo:
            return ('<a class="lpchip" href="' + ESC(m["link"]) + '" target="_blank" rel="nofollow sponsored noopener" title="' + ESC(name) + '">'
                    '<span class="lplogo"><span class="lplogo-f">' + ESC(initial) + '</span></span>'
                    '<span class="lpnm">' + ESC(name) + '</span>' + comm + '</a>')
        onerr = "this.style.display='none';this.nextElementSibling.style.display='flex'"
        return ('<a class="lpchip" href="' + ESC(m["link"]) + '" target="_blank" rel="nofollow sponsored noopener" title="' + ESC(name) + '">'
                '<span class="lplogo"><img src="' + ESC(logo) + '" alt="' + ESC(name) + '" loading="lazy" decoding="async" '
                'referrerpolicy="no-referrer" onerror="' + onerr + '">'
                '<span class="lplogo-f" style="display:none">' + ESC(initial) + '</span></span>'
                '<span class="lpnm">' + ESC(name) + '</span>' + comm + '</a>')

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
            '<p class="lpdesc">링크프라이스를 통해 공식 제휴 중인 쇼핑몰·여행 플랫폼입니다. 로고를 누르면 각 판매처로 바로 이동하며, 이용·구매 발생 시 운영자가 커미션을 받습니다(방문자 결제 가격은 동일).</p>'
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

def card(item: dict, eager: bool = False, hot: bool = False) -> str:
    badge, sub = label_for(item)
    plat = item.get("platform") or "coupang"
    pcls = plat if plat in PLAT_CLASS else "other"
    pname = plat_label(item)
    pkey = plat_key(item)
    drop = item.get("drop_pct", 0) or 0
    high = item.get("high") or item.get("base_price") or item.get("price")
    ls = str(item.get("last_seen") or "")
    seen = (ls[5:10].replace("-", ".") + " " + ls[11:16]) if len(ls) >= 16 else ls[11:16]
    flags = []
    today_str = datetime.now(KST).strftime("%Y-%m-%d")
    if (item.get("last_seen") or "")[:10] == today_str:
        flags.append('<span class="fresh">오늘 업데이트</span>')
    if item.get("rocket"):
        flags.append('<span class="ship">로켓배송</span>')
    if item.get("free_shipping"):
        flags.append("<span>무료배송</span>")
    flags.append(f'<span class="mono">{seen} 확인</span>')
    meta = '<span class="sepdot"></span>'.join(flags)
    dh = DEAL_MAP.get(str(item.get("id") or ""))
    if dh:
        meta += f'<span class="sepdot"></span><a class="deallink" href="{ESC(dh)}">상세·가격이력</a>'

    pricing, drop = price_panel(item)
    sale_badge = f'<span class="reference-badge num">{drop:g}% 특가</span>' if drop else ""
    hot_badge = '<span class="hotbadge num">HOT</span>' if hot else ""
    hist48 = [p for d, p in (item.get("history") or [])[-20:]
              if (lambda dd: dd and dd >= datetime.now(KST) - timedelta(hours=48))(_parse_dt(d))]
    hist48_ok = bool(item.get("price")) and len(hist48) >= 2 and item["price"] <= min(hist48)
    if item.get("manual"):
        tail = item.get("ends_label") or "직접 확인"
        sparkrow = (
            '<div class="sparkrow"><span class="manualnote">'
            f'{ESC(item.get("memo") or "직접 등록한 특가")}</span>'
            f'<span class="sparklab">{ESC(tail)}</span></div>'
        )
    else:
        sparkrow = (
            '<div class="sparkrow">'
            f'{spark(item.get("history"))}'
            f'{change_badge(item)}'
            f'<span class="sparklab{"" if not hist48_ok else " lowlab"}">{won(item.get("low") or item["price"])}원 {"최근 48시간 최저" if hist48_ok else "최저"}</span>'
            '</div>'
        )
    image_url = img_src(item.get('image'))
    image_attrs = f'src="{image_url}" loading="eager"' if eager else f'data-src="{image_url}" class="preload-image"'
    fallback = '' if eager else f'<noscript><img src="{image_url}" alt="{ESC(item["name"])}" loading="lazy" decoding="async"></noscript>'
    thumb_class = "thumb banner-thumb" if item.get("image_kind") == "affiliate_banner" else "thumb"
    return f"""      <article class="card" data-cat="{ESC(item.get('category'))}" data-price="{item['price']}" data-drop="{drop}" data-ts="{ESC(item.get('last_seen'))}" data-plat="{ESC(pkey)}">
        <a class="card-link" href="{ESC(item.get('url'))}" target="_blank" rel="nofollow sponsored noopener" aria-label="{ESC(item['name'])}">
          <div class="{thumb_class}">
            <span class="thumb-fallback" aria-hidden="true"><span class="tf-icon"></span>이미지 준비 중</span>
            <img {image_attrs} alt="{ESC(item['name'])}" decoding="async" referrerpolicy="no-referrer">{fallback}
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
        <button class="sharebtn" type="button" aria-label="이 상품 공유"
          data-share-name="{ESC(item['name'])}" data-share-url="{ESC(item.get('url'))}"
          data-share-price="{display_price(item)}">
          <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 16V4M12 4L7 9M12 4l5 5"/><path d="M5 14v5a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1v-5"/></svg>
        </button>
      </article>"""


def hero(item: dict) -> str:
    pricing, rate = price_panel(item)
    sale_badge = f'<span class="reference-badge num">{rate:g}% 특가</span>' if rate else ""
    platform = item.get("platform_label") or PLAT_NAMES.get(item.get("platform"), "특가")
    return f"""<a class="feature" href="{ESC(item.get('url'))}" target="_blank" rel="nofollow sponsored noopener">
      <div class="ftop"><span class="feature-kicker">오늘 눈여겨볼 특가</span><span class="feature-platform">{ESC(platform)}</span></div>
      <div class="fimg"><span class="thumb-fallback" aria-hidden="true"><span class="tf-icon"></span>이미지 준비 중</span>{sale_badge}<img src="{img_src(item.get('image'))}" alt="{ESC(item['name'])}" loading="eager" fetchpriority="high" decoding="async" referrerpolicy="no-referrer"></div>
      <p class="ftitle">{ESC(item['name'])}</p>
      {pricing}
      <div class="feature-action">판매처에서 상품 확인 <span aria-hidden="true">→</span></div>
    </a>"""


def ranks(items: list[dict]) -> str:
    groups: dict[str, list[dict]] = {}
    for it in items:
        groups.setdefault(it.get("category") or "기타", []).append(it)
    top = sorted(groups.items(), key=lambda kv: -len(kv[1]))[:3]
    cols = []
    def rank_discount(r):
        rate = price_panel(r)[1]
        return f"{rate:g}% 할인" if rate else ""
    for cat, rows in top:
        rows = sorted(rows, key=lambda x: (-(x.get("drop_pct") or 0), (x.get("price") or float("inf"))))[:3]
        body = "".join(
            f"""<a class="rrow" href="{ESC(r.get('url'))}" target="_blank" rel="nofollow sponsored noopener">
            <span class="rk">{n+1}</span><img src="{img_src(r.get('image'))}" alt="" loading="lazy" decoding="async">
            <div><div class="rt">{ESC(r['name'])}</div>
            <div class="rp num">{display_price(r)} <span class="rp-drop">{rank_discount(r)}</span></div></div></a>"""
            for n, r in enumerate(rows)
        )
        cols.append(f'<div class="rankcol"><h3>{ESC(cat)} <span>TOP 3</span></h3>{body}</div>')
    return "".join(cols)



FAQS: list[tuple[str, str]] = [
    ("득템은 핫딜·최저가 특가를 어떻게 모으나요?",
     "쿠팡 골드박스와 애드픽 제휴몰(11번가·이유몰·CJ ONSTYLE·SSG·보리보리·알리익스프레스 등)의 공식 제휴 API를 통해 매시간 자동으로 수집합니다. 가격 하락 폭이 큰 상품부터 보여줍니다."),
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


def jsonld(items: list[dict], base: str, title: str, faq: list | None = None) -> str:
    """검색엔진용 구조화 데이터(WebSite + ItemList). 상위 30건만 넣어 페이지 크기를 줄인다."""
    rows = []
    for n, it in enumerate(items[:30], 1):
        price = to_int(it.get("price"))
        url = str(it.get("url") or "")
        dslug = DEAL_MAP.get(str(it.get("id") or ""))
        page_url = base + dslug if dslug else url
        node = {"@type": "Product", "name": str(it.get("name") or ""), "url": page_url}
        image = str(it.get("image") or "")
        if image.startswith("https://"):
            node["image"] = image
        if price > 0:
            node["offers"] = {
                "@type": "Offer", "price": str(price), "priceCurrency": "KRW",
                "availability": "https://schema.org/InStock", "url": url,
            }
        rows.append({"@type": "ListItem", "position": n, "item": node})
    ld = {
        "@context": "https://schema.org",
        "@graph": [
            {"@type": "WebSite", "name": title.split(" — ")[0], "url": base, "inLanguage": "ko-KR"},
            {"@type": "ItemList", "name": title, "numberOfItems": len(items), "itemListElement": rows},
        ] + ([{"@type": "FAQPage", "mainEntity": [
                {"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}}
                for q, a in faq
            ]}] if faq else []),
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


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(ROOT / "config.yaml"))
    ap.add_argument("--out", default=str(ROOT / "docs"))
    ap.add_argument("--demo-preview", action="store_true")
    ap.add_argument("--manual", default=str(MANUAL_DEFAULT), help="수동 큐레이션 JSON 경로")
    args = ap.parse_args()

    cfg = yaml.safe_load(Path(args.config).read_text(encoding="utf-8")) or {}
    site = cfg.get("site", {})
    data = json.loads((ROOT / "data" / "deals.json").read_text(encoding="utf-8"))
    api_items = data.get("items") or []

    at_guess = datetime.fromisoformat(data["generated_at"]) if data.get("generated_at") else datetime.now(KST)
    manual_items, manual_warn = load_manual(Path(args.manual), at=at_guess)
    for w in manual_warn:
        print(f"[manual] {w}")
    # 고정(pinned) 수동 항목을 맨 앞에, 나머지는 API 수집분 뒤에 붙인다.
    try:
        feed_items = json.loads((ROOT / "data" / "feed_items.json").read_text(encoding="utf-8")) if (ROOT / "data" / "feed_items.json").is_file() else []
    except Exception:
        feed_items = []
    items = [i for i in manual_items if i["pinned"]] + [i for i in manual_items if not i["pinned"]] + api_items + feed_items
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

    at = datetime.fromisoformat(data["generated_at"]) if data.get("generated_at") else datetime.now(KST)
    cats = sorted({i.get("category") for i in items if i.get("category")})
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
    stats = data.get("stats") or {}
    top = next((i for i in items if i.get("source") == "goldbox"), items[0] if items else None)

    tick = "".join(
        f'<span><b>{ESC((i.get("last_seen") or "")[11:16])}</b>{ESC(label_for(i)[0])} · {ESC(i["name"][:26])} '
        f'{display_price(i)}</span>'
        for i in items[:9]
    )

    hot_ids = {str(i.get("id")) for i in sorted(items, key=lambda x: -(x.get("drop_pct") or 0))[:8]}
    lp_partners = partners_section()
    global GA_SNIPPET
    ga_id = str((site.get("ga_id") or "")).strip()
    ga_snippet = ""
    if ga_id.startswith("G-"):
        ga_snippet = ('<script async src="https://www.googletagmanager.com/gtag/js?id=' + ga_id + '"></script>\n'
                      '<script>window.dataLayer=window.dataLayer||[];function gtag(){dataLayer.push(arguments);}'
                      'gtag(\'js\',new Date());gtag(\'config\',\'' + ga_id + '\');</script>')
    GA_SNIPPET = ga_snippet
    base = _site_base(site)
    page_title = f"{site.get('name','득템')} — 오늘의 핫딜 · 최저가 특가 모음"  # 검색용 타이틀은 키워드 고정 (브랜드 tagline은 별도)
    og_desc = (f"쿠팡 골드박스와 제휴몰 핫딜·최저가 특가를 매시간 자동 수집해 하락폭 큰 순으로 보여줍니다. "
               f"{len(items)}건 · {at.strftime('%m.%d %H:%M')} 갱신.")
    repl = {
        "{{CSS}}": css,
        "{{TITLE}}": ESC(page_title),
        "{{SITE}}": ESC(site.get("name", "득템")),
        "{{TAGLINE}}": ESC(site.get("tagline", "")),
        "{{CANON}}": ESC(base),
        "{{OG_DESC}}": ESC(og_desc),
        "{{OG_IMAGE}}": ESC(base + "assets/og-cover.png"),
        "{{JSONLD}}": jsonld(items, base, page_title, faq=FAQS),
        "{{UPDATED}}": at.strftime("%m.%d %H:%M"),
        "{{DATE_LABEL}}": at.strftime("%Y.%m.%d %H:%M"),
        "{{SCHEDULE}}": ESC(cfg.get("schedule_label", "매시간")),
        "{{YEAR}}": str(at.year),
        "{{COUNT}}": str(len(items)),
        "{{NOTE}}": ESC(data.get("note") or ""),
        "{{CARD_COUNT}}": f"{len(items)}건",
        "{{HERO}}": hero(top) if top else "",
        "{{CARDS}}": "\n".join(card(i, eager=n < 8, hot=str(i.get("id")) in hot_ids) for n, i in enumerate(items)) if items else '<p class="empty">표시할 특가가 없습니다. 다음 수집을 기다려 주세요.</p>',
        "{{RANKS}}": ranks(items) if items else "",
        "{{TICKER}}": tick + tick if tick else "",
        "{{PLAT_FILTERS}}": "".join(
            f'<button data-plat="{ESC(pl)}" aria-pressed="false">{ESC(labels[pl])}'
            f'<span class="pcount num">{counts[pl]}</span></button>'
            for pl in plats
        ),
        "{{CATS}}": "".join(f'<button data-filter="{ESC(c)}" aria-pressed="false">{ESC(c)}</button>' for c in cats),
        "{{STATS}}": (
            f'<div class="stat"><div class="v num">{stats.get("count", len(items))}<small>건</small></div>'
            f'<div class="k">수집된 특가</div></div>'
            f'<div class="stat"><div class="v num">{stats.get("rocket", 0)}<small>건</small></div>'
            f'<div class="k">로켓배송</div></div>'
            f'<div class="stat"><div class="v num">{stats.get("avg_drop", 0)}<small>%</small></div>'
            f'<div class="k">평균 가격 하락</div></div>'
            + (f'<div class="stat"><div class="v num">{len(manual_items)}<small>건</small></div>'
               f'<div class="k">직접 등록</div></div>' if manual_items else "")
        ),
        "{{DATA_JSON}}": json.dumps({"count": len(items), "generated_at": data.get("generated_at", ""), "note": data.get("note", "")}, ensure_ascii=False).replace("</", "<\\/"),
        "{{PARTNERS}}": lp_partners,
        "{{GA_SNIPPET}}": ga_snippet,
    }

    repl.update(visitor_card(at, base))
    page = tpl
    for k, v in repl.items():
        page = page.replace(k, v)

    # ---- 카테고리 페이지 자동 생성 (상위 최대 8개, 3건 이상) ----
    cat_counts: dict[str, int] = {}
    for i in items:
        cat_counts[i.get("category") or "기타"] = cat_counts.get(i.get("category") or "기타", 0) + 1
    # URL 고정 방식: config.yaml categories 목록을 그대로 사용 (건수와 무관, 항상 생성)
    cat_pages = list(cfg.get("categories") or [])
    cat_href_map: dict[str, str] = {}
    cat_urls: list[str] = []
    for cname in cat_pages:
        slug = re.sub(r"[^\w-]", "", cname) or f"cat{abs(hash(cname)) % 1000}"
        subset = [i for i in items if (i.get("category") or "기타") == cname]
        sub_counts: dict[str, int] = {}
        sub_labels: dict[str, str] = {}
        for i in subset:
            k = plat_key(i)
            sub_counts[k] = sub_counts.get(k, 0) + 1
            sub_labels.setdefault(k, plat_label(i))
        sub_known = [p for p in PLAT_ORDER if p in sub_counts]
        sub_malls = sorted((k for k in sub_counts if k not in sub_known), key=lambda k: -sub_counts[k])
        sub_plats = sub_known + sub_malls
        sub_data = dict(data)
        sub_data["items"] = subset
        cat_title = f"{cname} 핫딜 · 최저가 특가 — {site.get('name','득템')}"
        cat_desc = (f"{cname} 핫딜과 최저가 특가 {len(subset)}건을 매시간 자동 수집해 하락폭 큰 순으로 보여줍니다. "
                    f"{at.strftime('%m.%d %H:%M')} 갱신.")
        cat_base = base + f"cat-{slug}.html"
        cat_repl = dict(repl)
        cat_repl.update({
            "{{TITLE}}": ESC(cat_title),
            "{{CANON}}": ESC(cat_base),
            "{{OG_DESC}}": ESC(cat_desc),
            "{{JSONLD}}": jsonld(subset, cat_base, cat_title, faq=FAQS),
            "{{CARD_COUNT}}": f"{len(subset)}건",
            "{{COUNT}}": str(len(subset)),
            "{{HERO}}": hero(subset[0]) if subset else "",
            "{{CARDS}}": "\n".join(card(i, eager=n < 8, hot=str(i.get("id")) in hot_ids) for n, i in enumerate(subset)) if subset else '<p class="empty">표시할 특가가 없습니다.</p>',
            "{{RANKS}}": ranks(subset) if subset else "",
            "{{TICKER}}": tick,
            "{{PLAT_FILTERS}}": "".join(
                f'<button data-plat="{ESC(pl)}" aria-pressed="false">{ESC(sub_labels[pl])}'
                f'<span class="pcount num">{sub_counts[pl]}</span></button>'
                for pl in sub_plats
            ),
            "{{CATS}}": "".join(f'<button data-filter="{ESC(c)}" aria-pressed="false">{ESC(c)}</button>' for c in [cname]),
            "{{DATA_JSON}}": json.dumps({"count": len(subset), "generated_at": data.get("generated_at", "")}, ensure_ascii=False).replace("</", "<\\/"),
        })
        cat_page = tpl
        for k, v in cat_repl.items():
            cat_page = cat_page.replace(k, v)
        (out / f"cat-{slug}.html").write_text(cat_page, encoding="utf-8")
        cat_urls.append(f"cat-{slug}.html")
        cat_href_map[cname] = f"cat-{slug}.html"

    # 카테고리 페이지 내부 링크 (크롤러 발견 경로 확보 — sitemap만 의존하지 않음)
    cat_nav = "".join(
        f'<a href="{ESC(u)}">{ESC(u[4:-5])}</a>'
        for u in cat_urls
    )
    page = page.replace("{{CAT_NAV}}", cat_nav)
    (out / "index.html").write_text(page, encoding="utf-8")
    # 카테고리 페이지 본문에도 동일한 내부 링크 채우기
    for u in cat_urls:
        fp = out / u
        if fp.is_file():
            fp.write_text(fp.read_text(encoding="utf-8").replace("{{CAT_NAV}}", cat_nav), encoding="utf-8")
    # ---- 개별 상품 페이지(딜 랜딩): 상품명 롱테일 검색 유입용 ----
    deal_urls: list[str] = []
    pool = sorted(items, key=lambda x: (-(x.get("drop_pct") or 0), (x.get("price") or 10**12)))
    for i in items:
        slug = DEAL_MAP.get(str(i.get("id") or "")) or deal_slug(i)
        cname = i.get("category") or "기타"
        related: list[tuple[str, str]] = []
        for o in pool:
            if o is i:
                continue
            oslug = DEAL_MAP.get(str(o.get("id") or "")) or deal_slug(o)
            related.append((str(o.get("name") or ""), oslug))
            if len(related) >= 6:
                break
        (out / slug).write_text(
            deal_page(i, base, css, at, site.get("name", "득템"), cname,
                      cat_href_map.get(cname, ""), related),
            encoding="utf-8")
        deal_urls.append(slug)

    # ---- 쇼핑 가이드(정적 콘텐츠): 롱테일 정보성 검색 유입용 ----
    (out / "guide.html").write_text(
        guide_page(base, css, at, site.get("name", "득템"), cat_href_map), encoding="utf-8")
    (out / "404.html").write_text(
        notfound_page(base, css, at, site.get("name", "득템"), cat_href_map), encoding="utf-8")

    (out / "data.json").write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    (out / ".nojekyll").write_text("", encoding="utf-8")

    # 검색 노출·공유용 부속 파일
    (out / "favicon.svg").write_text(FAVICON, encoding="utf-8")
    (out / "robots.txt").write_text(
        "User-agent: *\nAllow: /\nDisallow: /admin.html\n\n"
        f"Sitemap: {base}sitemap.xml\n", encoding="utf-8")
    (out / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"  <url><loc>{base}</loc><lastmod>{at.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S+00:00')}</lastmod>"
        "<changefreq>hourly</changefreq><priority>1.0</priority></url>\n"
        + "".join(
            f"  <url><loc>{quote(base + u, safe=':/')}</loc><lastmod>{at.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S+00:00')}</lastmod>"
            "<changefreq>hourly</changefreq><priority>0.8</priority></url>\n"
            for u in cat_urls
        )
        + "".join(
            f"  <url><loc>{quote(base + u, safe=':/')}</loc><lastmod>{at.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S+00:00')}</lastmod>"
            "<changefreq>hourly</changefreq><priority>0.6</priority></url>\n"
            for u in deal_urls
        )
        + f"  <url><loc>{quote(base + 'guide.html', safe=':/')}</loc><lastmod>{at.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S+00:00')}</lastmod><changefreq>weekly</changefreq><priority>0.7</priority></url>\n"
        + "</urlset>\n", encoding="utf-8")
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
    # 오래된 딜 페이지 정리 — 현재 아이템에 없는 deal 페이지 삭제
    # (가격 격리·중복 제거로 빠진 상품의 옛 페이지가 남아 JSON-LD 오염·404 혼란을 일으키는 걸 방지)
    expected_deals = {deal_slug(i) for i in items}
    stale_n = 0
    for old_pg in sorted(out.glob("deal-*.html")):
        if old_pg.name not in expected_deals:
            old_pg.unlink()
            stale_n += 1
    if stale_n:
        print(f"[cleanup] 오래된 딜 페이지 {stale_n}건 삭제")

    if Path(args.manual).is_file():
        shutil.copy2(Path(args.manual), out / "manual_items.json")
    # IndexNow 키 파일 (Bing·Yandex 즉시 색인용) — 매 빌드마다 docs에 유지
        key = Path(ROOT / "indexnow-key.txt").read_text(encoding="utf-8").strip()
        (out / (key + ".txt")).write_text(key + "\n", encoding="utf-8")

    demo_assets = ROOT / "assets" / "demo"
    if demo_assets.is_dir():
        shutil.copytree(demo_assets, out / "assets" / "demo", dirs_exist_ok=True)

    left = ["{{"] if "{{" in page else []
    print(f"[build] {out/'index.html'} · {len(items)}건 · {len(page)//1024}KB" + (f" · 미치환 {left}" if left else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
