"""링크 한 줄을 득템 사이트에 등록하는 CLI.

  python3 autolink.py -u "URL"                                  # 링크만 넣고 등록
  python3 autolink.py -u "URL" --name "칸데오 호텔" --price 129000 --category 여행
  python3 autolink.py -u "URL" --pinned --build                 # 등록 후 바로 빌드까지
  python3 autolink.py -u "URL" --dry-run                        # 등록 없이 결과 미리보기
  python3 autolink.py --list                                    # 등록된 항목 보기

동작:
  1. 도메인을 보고 몰·플랫폼 자동 판별 (쿠팡/토스쇼핑/아고다/클룩/NOL/호텔스컴바인/마이리얼트립/도시락이심 …)
  2. 링크프라이스 승인 머천트면 linkmoa.kr 추적 링크로 자동 감싸기
     — 딥링크는 l=9999&l_cd1=3&l_cd2=0&tu= 형식(목적지 URL 1회 인코딩)
     — 이미 제휴 링크(링크모아·쿠팡파트너스·tag 파라미터 등)면 그대로 사용(이중 감싸기 없음)
  3. 페이지에서 상품명·가격·대표이미지 자동 추출 (차단되면 --name/--price로 보완)
  4. data/manual_items.json 에 중복 검사 후 추가 — 같은 페이지(쿼리만 다른 링크)는 건너뜀
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MANUAL = ROOT / "data" / "manual_items.json"
LPFILE = ROOT / "data" / "linkprice.json"
SITE_ID = "A100711437"
KST = dt.timezone(dt.timedelta(hours=9))
# 링크프라이스 딥링크 형식 — l=9999(딥링크 코드) + l_cd1=3/l_cd2=0 + tu=<목적지 URL, 1회 인코딩>
# l=0000&u= 는 링크프라이스가 u를 무시해 몰 홈으로 떨어지므로 쓰지 않는다(2026-12-14 전수 점검).
LP_DEEP_QUERY = "l=9999&l_cd1=3&l_cd2=0&tu="

try:
    import requests
except ImportError:
    requests = None  # 네트워크 추출 없이 --name/--price로 동작

# (도메인 키워드, 플랫폼, 몰이름, 링크프라이스 머천트id)
KNOWN = [
    ("coupang.com", "coupang", "쿠팡", None),
    ("sharelink.toss.im", "toss", "토스쇼핑", "tossshop"),
    ("toss.shopping", "toss", "토스쇼핑", "tossshop"),
    ("shopping.toss.im", "toss", "토스쇼핑", "tossshop"),
    ("tossbuy", "toss", "토스쇼핑", "tossshop"),
    ("agoda.com", "other", "아고다", "agoda"),
    ("klook.com", "other", "클룩", "klook"),
    ("hotelscombined", "other", "호텔스컴바인", "hcombine2"),
    ("yanolja.com", "other", "NOL(야놀자)", "yanolja"),
    ("myrealtrip", "other", "마이리얼트립", "myrealtrip"),
    ("dosirak", "other", "도시락이심", "dosirak1"),
    ("trip.com", "other", "트립닷컴", None),
]

AFF_MARKERS = ("linkmoa.kr", "click.php", "partners.coupang.com", "tag=", "trackingcode", "subid=", "sharelink.toss.im")
UA = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36",
    "Accept-Language": "ko-KR,ko;q=0.9",
}
TITLE_TAILS = [" : 쿠팡!", " | 쿠팡!", " : Coupang", " - 아고다", " | 아고다", " :: 아고다", " - 토스쇼핑", " - 클룩", " | Klook"]


def load_merchants() -> dict[str, dict]:
    """data/linkprice.json → {머천트id: {name, cat, site}}"""
    if not LPFILE.is_file():
        return {}
    try:
        d = json.loads(LPFILE.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}
    rows = d if isinstance(d, list) else d.get("merchants") or d.get("items") or []
    return {str(m.get("id", "")): m for m in rows if isinstance(m, dict) and m.get("id")}


def detect(url: str) -> tuple[str, str, str | None, str]:
    """(플랫폼, 몰이름, 머천트id|None, 설명)"""
    host = urllib.parse.urlparse(url).netloc.lower().removeprefix("www.")
    for key, plat, mall, mid in KNOWN:
        if key in host:
            return plat, mall, mid, f"{mall} 도메인 인식"
    # linkprice.json 의 site 필드로 추가 매칭
    for mid, m in load_merchants().items():
        site = str(m.get("site") or "")
        for token in re.split(r"[,\s]+", site):
            token = token.strip().lower()
            if "://" in token:  # 전체 URL 형태 — 호스트만 추출
                token = urllib.parse.urlparse(token).netloc
            token = token.removeprefix("www.")
            if len(token) > 4 and (host == token or host.endswith("." + token)):  # 도메인 경계 매칭 — cjthemarket≠themarket 방지
                cat = str(m.get("cat") or "")
                return "other", str(m.get("name") or mid), mid, f"링크프라이스 머천트 매칭({cat or '기타'})"
    return "other", host or "기타", None, "알 수 없는 도메인 — 링크 그대로 등록"


def wrap(url: str, mid: str | None) -> tuple[str, str]:
    """승인 머천트 링크를 linkmoa 추적 링크로 감싼다. 이미 제휴 링크면 그대로."""
    if not mid:
        return url, "제휴 감싸기 없음(해당 머천트 없음) — 링크 그대로"
    low = url.lower()
    if any(k in low for k in AFF_MARKERS):
        return url, "이미 제휴 링크 — 그대로 사용"
    out = f"https://linkmoa.kr/click.php?m={mid}&a={SITE_ID}&{LP_DEEP_QUERY}" + urllib.parse.quote(url, safe="")
    return out, f"링크프라이스 딥링크로 감쌈 (m={mid}, 사이트 {SITE_ID})"


def destination(url: str) -> tuple[str, str]:
    """중복 비교용 최종 목적지 (링크모아면 tu=/u= 풀어서, 쿼리 제외)."""
    if "linkmoa.kr" in url.lower():
        q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        u = (q.get("tu") or q.get("u") or [None])[0]
        if u:
            url = u
    p = urllib.parse.urlparse(url)
    return (p.netloc.lower().removeprefix("www."), p.path.rstrip("/"))


def find_dup(items: list[dict], url: str) -> int:
    key = destination(url)
    for i, it in enumerate(items):
        if str(it.get("url", "")).strip() == url or destination(str(it.get("url", ""))) == key:
            return i
    return -1


def fetch_page(url: str) -> dict:
    """og:title / og:image / 가격 자동 추출. 실패하면 빈 dict (크래시 없음)."""
    if requests is None:
        return {}
    try:
        r = requests.get(url, headers=UA, timeout=12, allow_redirects=True)
        if r.status_code != 200 or "text/html" not in r.headers.get("content-type", ""):
            return {}
        html = r.text
    except Exception:
        return {}

    def og(prop: str) -> str:
        m = (re.search(r'<meta[^>]+(?:property|name)=["\']' + prop + r'["\'][^>]*content=["\']([^"\']+)["\']', html, re.I)
             or re.search(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]*(?:property|name)=["\']' + prop + r'["\']', html, re.I))
        return m.group(1).strip() if m else ""

    price = og("product:price:amount") or og("og:price:amount")
    if not price:
        m = re.search(r'"offers"\s*:\s*\{[^}]*?"price"\s*:\s*"?([0-9][0-9,\.]*)"?', html)
        price = m.group(1) if m else ""
    title = og("og:title") or og("title") or ""
    for tail in TITLE_TAILS:
        if title.endswith(tail):
            title = title[: -len(tail)]
    return {"title": title.strip(), "image": og("og:image"), "price": price}


def to_int(v) -> int:
    try:
        return int(float(str(v).replace(",", "").replace("원", "").strip()))
    except (TypeError, ValueError):
        return 0


def load_manual() -> dict:
    if MANUAL.is_file():
        try:
            d = json.loads(MANUAL.read_text(encoding="utf-8"))
            if isinstance(d, dict) and isinstance(d.get("items"), list):
                return d
        except json.JSONDecodeError:
            pass
    return {"version": 1, "updated_at": "", "items": []}


def save_manual(d: dict) -> None:
    d["version"] = 1
    d["updated_at"] = dt.datetime.now(KST).isoformat(timespec="seconds")
    MANUAL.write_text(json.dumps(d, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(description="링크 한 줄 → 득템 등록")
    ap.add_argument("-u", "--url")
    ap.add_argument("--name", default="")
    ap.add_argument("--price", type=int, default=0)
    ap.add_argument("--base", type=int, default=0, help="비교 정가(선택)")
    ap.add_argument("--category", default="")
    ap.add_argument("--memo", default="")
    ap.add_argument("--image", default="")
    ap.add_argument("--days", type=int, default=0, help="며칠 뒤 마감으로 등록 (0=마감 없음)")
    ap.add_argument("--pinned", action="store_true", help="목록 맨 앞 고정")
    ap.add_argument("--force", action="store_true", help="같은 페이지라도 강제로 추가")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--build", action="store_true", help="등록 후 build.py 실행")
    ap.add_argument("--list", action="store_true")
    a = ap.parse_args()

    if a.list:
        d = load_manual()
        for i, it in enumerate(d["items"], 1):
            print(f"{i:2}. [{it.get('mall_name') or it.get('platform')}] {it.get('name')} · {it.get('category')}")
        print(f"합계 {len(d['items'])}건")
        return 0

    if not a.url or not a.url.startswith(("http://", "https://")):
        print("::error::-u URL 은 http(s) 링크 필수입니다.")
        return 2

    plat, mall, mid, note = detect(a.url)
    final_url, wrap_note = wrap(a.url, mid)
    print(f"[mall] {mall} ({plat}) — {note}")
    print(f"[link] {wrap_note}")
    print(f"[final] {final_url[:120]}{'…' if len(final_url) > 120 else ''}")

    fetched = fetch_page(final_url if "linkmoa.kr" not in final_url else a.url)
    name = a.name or fetched.get("title", "")
    image = a.image or fetched.get("image", "")
    price = a.price or to_int(fetched.get("price"))
    if not name:
        if a.dry_run:
            name = "(이름 자동 추출 실패 — --name 또는 '이름' 칸에 직접 입력)"
            print("[warn] 판매처가 추출을 차단했습니다 — 등록 시 이름을 직접 입력하세요.")
        else:
            print("::error::페이지에서 상품명을 읽지 못했습니다(판매처 차단 가능).")
            print("        '이름' 칸에 직접 입력해서 다시 실행하세요. 예: --name '칸데오 호텔 오사카 더 타워'")
            return 1
    if not price:
        print("[warn] 가격 미확인 — '가격은 판매처에서 확인'으로 표시됩니다.")
    category = a.category
    if not category:
        m = load_merchants().get(mid or "", {})
        category = "여행" if str(m.get("cat", "")).startswith("여행") else "기타"
    print(f"[item] {name} · {category} · {price or '가격미확인'}")

    if a.dry_run:
        print("[dry-run] 실제 등록하지 않았습니다.")
        return 0

    d = load_manual()
    dup = find_dup(d["items"], a.url)
    if dup >= 0 and not a.force:
        print(f"[skip] 이미 등록된 페이지입니다({dup+1}번 항목). 다른 상품이면 --force 를 붙이세요.")
        return 0

    ends = ""
    if a.days > 0:
        ends = (dt.datetime.now(KST) + dt.timedelta(days=a.days)).isoformat(timespec="seconds")
    item = {
        "platform": plat,
        "mall_name": mall,
        "name": name,
        "url": final_url,
        "price": price,
        "original_price": a.base or None,
        "image": image,
        "category": category,
        "pinned": a.pinned,
        "memo": a.memo,
        "ends_at": ends,
    }
    d["items"].append(item)
    save_manual(d)
    print(f"[ok] data/manual_items.json {len(d['items'])}번째 항목으로 등록 완료")

    if a.build:
        import subprocess
        subprocess.run([sys.executable, str(ROOT / "build.py")], check=True)
        print("[build] docs/ 재생성 완료 — 커밋·배포하면 사이트에 반영됩니다.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
