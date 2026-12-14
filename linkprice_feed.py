"""링크프라이스 상품피드 → 득템 특가 카드 변환기

  python linkprice_feed.py feed.xml --merchant hcombine2 --name 호텔스컴바인 --category 여행
  python linkprice_feed.py feed.csv --merchant myrealtrip --name 마이리얼트립 --category 여행

파일은 링크프라이스 대시보드(마이페이지 > 상품피드)에서 받은 XML/CSV.
결과는 data/feed_items.json — build.py가 실시간 특가 목록에 자동 병합한다.
"""
from __future__ import annotations
import argparse, csv, hashlib, html, json, re, sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parent
KST = timezone(__import__("datetime").timedelta(hours=9))
AFF = "A100711437"
# 링크프라이스 딥링크 형식 — l=0000&u=는 목적지가 무시되어 몰 홈으로 떨어진다(2026-12-14 점검).
# l=9999&l_cd1=3&l_cd2=0&tu=<목적지 URL 1회 인코딩>만 상품 상세로 전달된다.
DEEP_QUERY = "l=9999&l_cd1=3&l_cd2=0&tu="


def to_int(v, d=0):
    try:
        return int(float(str(v).replace(",", "").replace("원", "").strip()))
    except (TypeError, ValueError):
        return d


def wrap(url: str, merchant: str) -> str:
    u = str(url or "").strip()
    if not u.startswith(("http://", "https://")):
        return ""
    if f"a={AFF}" in u:
        return u
    return f"https://linkmoa.kr/click.php?m={merchant}&a={AFF}&{DEEP_QUERY}{quote(u, safe='')}"


def pick(row: dict, keys: list[str]) -> str:
    for k in keys:
        for rk, rv in row.items():
            if rk and rk.lower().strip() == k.lower() and rv:
                return str(rv).strip()
    return ""


def rows_from_csv(path: Path) -> list[dict]:
    head = path.open(encoding="utf-8-sig", errors="replace").readline()
    delim = "|" if "|" in head else ("\t" if "\t" in head else ",")
    return list(csv.DictReader(path.open(encoding="utf-8-sig", errors="replace"), delimiter=delim))


def rows_from_xml(path: Path) -> list[dict]:
    text = path.read_text(encoding="utf-8", errors="replace")
    out = []
    for m in re.finditer(r"<(product|item)(?:\s[^>]*)?>([\s\S]*?)</\1>", text):
        row = {}
        for t in re.finditer(r"<([A-Za-z0-9_가-힣]+)>(?:<!\[CDATA\[)?([\s\S]*?)(?:\]\]>)?</\1>", m.group(2)):
            row[t.group(1)] = html.unescape(t.group(2)).strip()
        if row:
            out.append(row)
    return out


NAME = ["상품명", "product_name", "name", "goodsnm", "goods_nm", "title"]
PRICE = ["판매가격", "판매가", "product_price", "price", "sale_price"]
ORIG = ["원가", "정가", "소비자가", "product_orig_price", "orig_price", "market_price", "list_price"]
IMG = ["이미지", "대표이미지", "product_image", "image", "small_image", "img_url"]
URL = ["상품url", "링크url", "상품링크", "product_url", "link", "url", "product_link"]
CODE = ["상품코드", "product_code", "code", "pid", "goodsno"]


def convert(files, merchant, mname, category, existing):
    at = datetime.now(KST)
    out = list(existing)
    for path in files:
        path = Path(path)
        rows = rows_from_csv(path) if path.suffix.lower() in (".csv", ".tsv", ".txt") else rows_from_xml(path)
        n = 0
        for row in rows:
            name, url = pick(row, NAME), pick(row, URL)
            price = to_int(pick(row, PRICE))
            if not name or price <= 0:
                continue
            url = wrap(url or pick(row, IMG), merchant)
            if not url:
                continue
            orig = to_int(pick(row, ORIG))
            code = pick(row, CODE) or hashlib.md5((name + str(price)).encode()).hexdigest()[:10]
            img = pick(row, IMG)
            drop = round((1 - price / orig) * 100) if orig > price else 0
            iid = f"lp-{merchant}-{code}"
            item = {"id": iid, "name": name[:200], "price": price, "original_price": orig or None,
                    "base_price": max(orig, price), "high": max(orig, price), "low": price,
                    "drop": max(orig, price) - price, "drop_pct": drop,
                    "image": img if img.startswith("http") else "", "url": url,
                    "category": category, "keyword": "", "source": "linkprice",
                    "platform": "other", "platform_label": mname, "mall_name": mname,
                    "rocket": False, "free_shipping": False, "history": [],
                    "first_seen": at.isoformat(timespec="seconds"),
                    "last_seen": at.isoformat(timespec="seconds"), "manual": False}
            out = [x for x in out if x.get("id") != iid] + [item]
            n += 1
        print(f"[feed] {path.name}: {n}건 ({merchant}/{mname})")
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="+")
    ap.add_argument("--merchant", required=True)
    ap.add_argument("--name", required=True)
    ap.add_argument("--category", default="기타")
    ap.add_argument("--out", default=str(ROOT / "data" / "feed_items.json"))
    a = ap.parse_args()
    out_path = Path(a.out)
    existing = []
    if out_path.is_file():
        try:
            existing = json.loads(out_path.read_text(encoding="utf-8"))
        except Exception:
            existing = []
    merged = convert(a.files, a.merchant, a.name, a.category, existing)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(merged, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[done] 총 {len(merged)}건 → {out_path}")


if __name__ == "__main__":
    sys.exit(main())
