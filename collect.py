"""특가 수집기 — 쿠팡파트너스 API → data/deals.json

설계 원칙
  1. 크롤링하지 않는다. 공식 제휴 API만 쓴다.
  2. 시간당 호출 한도(검색 API 10회)를 코드가 스스로 지킨다.
     → data/state.json 에 요청 시각을 남기고, 60분 창에서 예산을 넘으면
       이번 실행을 조용히 끝내고 캐시된 데이터로 빌드한다.
  3. API가 죽어도 사이트는 살아 있다. 마지막 정상 데이터를 유지한다.

사용
  python collect.py                 # 실제 수집
  python collect.py --demo          # 키 없이 샘플 데이터 생성 (빌드 확인용)
  python collect.py --dry-run       # 호출 계획만 출력
"""
from __future__ import annotations

import argparse
import json
import os
import random
import sys
import time
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

from coupang import CoupangError, CoupangPartners
from providers import adpick, adpick_reco, adpick_sdk, linkprice, toss

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
CACHE = DATA / "deals.json"
STATE = DATA / "state.json"
KST = timezone(timedelta(hours=9))
WINDOW = 3600  # 초


# --------------------------------------------------------------------- utils
def now_kst() -> datetime:
    return datetime.now(KST)


def load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def save_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def load_config(path: Path) -> dict:
    with path.open(encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def _host(url: str) -> str:
    """URL → 소문자 호스트 (포트·사용자정보 제거). 잘못된 URL이면 빈 문자열."""
    try:
        parts = urllib.parse.urlsplit(url.strip())
    except ValueError:
        return ""
    netloc = parts.netloc.rsplit("@", 1)[-1]
    return netloc.split(":")[0].lower()


# ------------------------------------------------------------------- budget
class Budget:
    """60분 슬라이딩 윈도우 안에서 나간 API 호출 수를 추적한다."""

    def __init__(self, limit: int, state_path: Path):
        self.limit = limit
        self.path = state_path
        state = load_json(state_path, {"calls": []})
        cutoff = time.time() - WINDOW
        self.calls = [t for t in state.get("calls", []) if isinstance(t, (int, float)) and t > cutoff]

    def remaining(self) -> int:
        return max(0, self.limit - len(self.calls))

    def take(self) -> bool:
        if self.remaining() <= 0:
            return False
        self.calls.append(time.time())
        self.save()
        return True

    def save(self) -> None:
        save_json(self.path, {"calls": self.calls})


# --------------------------------------------------- 수동 등록 링크 변환
# data/manual_items.json 은 사람이 직접 넣는 큐레이션 목록이다. 여기에 일반 쿠팡
# 상품 URL(coupang.com/vp/products/...)을 그대로 넣어도 수익이 새지 않도록,
# 수집 때 쿠팡파트너스 deeplink API 로 제휴 단축링크(link.coupang.com/...)를 만든다.
MANUAL = DATA / "manual_items.json"
AFFILIATE_HOSTS = ("link.coupang.com", "partners.coupang.com", "coupa.ng")
DEEPLINK_BATCH = 100  # deeplink API 1회 최대 URL 수


def is_affiliate_link(url: str) -> bool:
    """이미 제휴(수익) 링크인가 — 그렇다면 변환할 필요가 없다."""
    host = _host(url)
    return any(host == h or host.endswith("." + h) for h in AFFILIATE_HOSTS)


def is_coupang_host(url: str) -> bool:
    host = _host(url)
    return host == "coupang.com" or host.endswith(".coupang.com")


def is_plain_coupang_url(url: str) -> bool:
    """제휴 링크가 아닌 일반 쿠팡 상품 URL 인가."""
    url = (url or "").strip()
    if not url.lower().startswith(("http://", "https://")):
        return False
    if is_affiliate_link(url) or not is_coupang_host(url):
        return False
    return "/vp/products/" in urllib.parse.urlsplit(url).path


def _manual_rows(doc) -> list | None:
    rows = doc.get("items") if isinstance(doc, dict) else doc
    return rows if isinstance(rows, list) else None


def _read_manual(path: Path = MANUAL) -> tuple[list | None, str]:
    """(항목 배열, 경고). 실패해도 예외를 올리지 않는다."""
    if not path.is_file():
        return None, f"{path.name} 없음 — 수동 링크 변환 건너뜀"
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        return None, f"{path.name} 읽기 실패({type(e).__name__}) — 수동 링크 변환 건너뜀"
    rows = _manual_rows(doc)
    if rows is None:
        return None, f"{path.name} 형식 오류 — items 배열이 필요합니다"
    return rows, ""


def pending_manual_coupang_urls(path: Path = MANUAL) -> list[str]:
    """변환이 필요한 수동 상품 URL 목록 (중복 제거)."""
    rows, _ = _read_manual(path)
    out: list[str] = []
    for r in rows or []:
        if not isinstance(r, dict) or str(r.get("platform", "")).lower().strip() != "coupang":
            continue
        url = str(r.get("url") or "").strip()
        if is_plain_coupang_url(url) and url not in out:
            out.append(url)
    return out


def convert_manual_coupang_links(
    client=None,
    budget: Budget | None = None,
    *,
    path: Path = MANUAL,
    at: datetime | None = None,
) -> dict:
    """manual_items.json 의 일반 쿠팡 상품 URL → 제휴 단축링크로 바꿔 저장한다.

    원칙
      · platform == "coupang" 이면서 아직 제휴 링크가 아닌 상품 URL 만 대상.
      · 이미 변환된(link.coupang.com/coupa.ng/partners) 항목은 손대지 않는다.
      · 예산(Budget)과 403/429 가드를 지킨다 — 예산이 없으면 다음 실행으로 미룬다.
      · 키가 없거나 변환이 실패해도 예외를 올리지 않는다(수집·빌드는 계속, 경고만).

    반환: {"candidates", "converted", "skipped", "calls", "changed", "warnings"}
    """
    at = at or now_kst()
    res = {"candidates": 0, "converted": 0, "skipped": 0, "calls": 0, "changed": False, "warnings": []}

    doc = None
    if path.is_file():
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as e:
            res["warnings"].append(f"{path.name} 읽기 실패({type(e).__name__}) — 수동 링크 변환 건너뜀")
            return res
    rows = _manual_rows(doc)
    if rows is None:
        res["warnings"].append(f"{path.name} 없음/형식 오류 — 수동 링크 변환 건너뜀")
        return res

    targets: list[str] = []
    for n, r in enumerate(rows, 1):
        if not isinstance(r, dict) or str(r.get("platform", "")).lower().strip() != "coupang":
            continue
        url = str(r.get("url") or "").strip()
        if is_plain_coupang_url(url):
            if url not in targets:
                targets.append(url)
        elif is_coupang_host(url) and not is_affiliate_link(url):
            # 상품 페이지가 아닌 쿠팡 URL(검색·장바구니 등)은 건드리지 않고 알리기만 한다.
            res["skipped"] += 1
            res["warnings"].append(f"#{n} 쿠팡 상품 URL 형식이 아니라 변환 생략: {url[:80]}")

    res["candidates"] = len(targets)
    if not targets:
        return res
    if client is None or budget is None:
        res["warnings"].append(f"쿠팡 API 키/예산 없음 — 제휴 링크 변환 {len(targets)}건 보류")
        return res

    mapping: dict[str, str] = {}
    for i in range(0, len(targets), DEEPLINK_BATCH):
        chunk = targets[i:i + DEEPLINK_BATCH]
        if budget.remaining() <= 0:
            res["warnings"].append(f"시간당 예산 소진 — 남은 {len(targets) - i}건은 다음 실행으로 보류")
            break
        budget.take()
        try:
            mapping.update(client.deeplink(chunk) or {})
            res["calls"] += 1
            print(f"[ok] manual deeplink {len(chunk)}건 요청 → 매핑 {len(mapping)}건")
        except CoupangError as e:
            res["warnings"].append(f"수동 링크 deeplink 실패(HTTP {e.status}) — 원본 URL 유지")
            if e.rate_limited:
                res["warnings"].append("쿠팡 호출 한도/차단(403·429) — 남은 변환 즉시 중단")
            break
        except Exception as e:  # 네트워크·응답 형식 등 어떤 오류도 수집을 멈추지 않는다
            res["warnings"].append(f"수동 링크 deeplink 오류({type(e).__name__}) — 원본 URL 유지")
            break

    missed = [u for u in targets if u not in mapping]
    if missed:
        res["warnings"].append(f"단축링크를 받지 못한 {len(missed)}건은 원본 URL 유지")
    if not mapping:
        return res

    applied: set[str] = set()  # 같은 URL 이 여러 행에 있어도 1건으로 센다
    for r in rows:
        if not isinstance(r, dict):
            continue
        url = str(r.get("url") or "").strip()
        new = mapping.get(url)
        if new and new != url:
            r["url"] = new
            res["changed"] = True
            if url not in applied:
                applied.add(url)
                res["converted"] += 1

    if res["changed"]:
        if isinstance(doc, dict):
            doc["items"] = rows
            doc["updated_at"] = at.isoformat(timespec="seconds")
            save_json(path, doc)
        else:
            save_json(path, rows)
    return res


# ---------------------------------------------------------------- transform
def to_int(v, default: int = 0) -> int:
    try:
        return int(float(str(v).replace(",", "").replace("원", "").strip()))
    except (TypeError, ValueError):
        return default


def normalize(raw: dict, category: str, keyword: str, source: str) -> dict | None:
    """쿠팡 응답 1건 → 사이트 스키마."""
    pid = str(raw.get("productId") or "").strip()
    name = str(raw.get("productName") or "").strip()
    price = to_int(raw.get("productPrice"))
    if not pid or not name or price <= 0:
        return None

    image = str(raw.get("productImage") or "").strip()
    if image.startswith("//"):
        image = "https:" + image

    return {
        "id": pid,
        "name": name,
        "price": price,
        "base_price": 0,          # 검색 API는 정가를 주지 않는다 → 추적 이력으로 계산
        "image": image,
        "url": str(raw.get("productUrl") or "").strip(),
        "rocket": bool(raw.get("isRocket")),
        "free_shipping": bool(raw.get("isFreeShipping")),
        "category": category,
        "keyword": keyword,
        "source": source,          # goldbox | search | best
        "first_seen": "",
        "last_seen": "",
        "low": price,              # 관측된 최저가
        "high": price,             # 관측된 최고가
        "history": [],             # [[ts, price], ...] 최근 40개
    }


def merge(cache: dict[str, dict], fresh: list[dict], at: datetime) -> dict[str, dict]:
    """새로 받은 상품을 캐시에 합치고, 가격 이력을 남긴다."""
    ts = at.isoformat(timespec="seconds")
    for item in fresh:
        old = cache.get(item["id"])
        if old:
            item["first_seen"] = old.get("first_seen") or ts
            item["low"] = min(old.get("low", item["price"]), item["price"])
            item["high"] = max(old.get("high", item["price"]), item["price"])
            item["history"] = (old.get("history") or [])[-39:]
            if not item["history"] or item["history"][-1][1] != item["price"]:
                item["history"].append([ts, item["price"]])
            # 오래된 링크/이미지가 비어 있으면 기존 값 유지
            for f in ("image", "url"):
                if not item[f] and old.get(f):
                    item[f] = old[f]
            item["source"] = item["source"] or old.get("source", "")
        else:
            item["history"] = [[ts, item["price"]]]
            item.setdefault("low", item["price"])
            item.setdefault("high", item["price"])
        item["last_seen"] = ts
        cache[item["id"]] = item
    return cache


def prune(cache: dict[str, dict], at: datetime, hours: int = 12) -> dict[str, dict]:  # 피드에서 사라진 딜은 12시간까지만 유지
    cutoff = at - timedelta(hours=hours)
    out = {}
    for pid, item in cache.items():
        try:
            seen = datetime.fromisoformat(item["last_seen"])
        except (KeyError, ValueError):
            continue
        if seen >= cutoff:
            out[pid] = item
    return out


def derive(item: dict) -> dict:
    """표시용 파생 필드 (할인율·가격 변동)."""
    price, high = item["price"], item.get("high") or item["price"]
    drop = max(0, high - price)
    item["drop"] = drop
    item["drop_pct"] = round(drop / high * 100) if high > 0 and drop > 0 else 0
    # 쿠팡 검색 API에 정가가 없으므로 "관측 최고가 대비"를 할인 근거로 쓴다.
    item["best_price"] = item["price"] <= (item.get("low") or item["price"])
    return item


# -------------------------------------------------------------------- output
def write_output(cache: dict[str, dict], cfg: dict, at: datetime, note: str = "") -> dict:
    items = [derive(v) for v in cache.values()]
    # 노출 우선순위: 골드박스 > 로켓배송 > 나머지, 그 다음 가격 하락 폭
    rank = {"goldbox": 0, "best": 1, "search": 2}
    items.sort(key=lambda i: str(i.get("last_seen") or ""), reverse=True)
    items.sort(key=lambda i: (rank.get(i.get("source", ""), 3), -i.get("drop_pct", 0), i["price"]))  # 안정 정렬: 동순위에서는 신선한 것 유지

    limit = int(cfg.get("collect", {}).get("max_items", 60))
    items = items[:limit]

    prices = [i["price"] for i in items] or [0]
    discounted = [i for i in items if i.get("drop_pct", 0) > 0]
    payload = {
        "generated_at": at.isoformat(timespec="seconds"),
        "generated_at_label": at.strftime("%m.%d %H:%M"),
        "source": "coupang-partners",
        "note": note,
        "stats": {
            "count": len(items),
            "rocket": sum(1 for i in items if i.get("rocket")),
            "drops": len(discounted),
            "avg_drop": round(sum(i["drop_pct"] for i in discounted) / len(discounted)) if discounted else 0,
            "min_price": min(prices),
            "cheapest": next((i["name"] for i in sorted(items, key=lambda x: x["price"])), ""),
        },
        "items": items,
    }
    save_json(CACHE, payload)
    return payload


# ---------------------------------------------------------------------- demo
def demo_payload(at: datetime) -> dict:
    """키 없이 빌드를 확인할 때 쓰는 고정 샘플. 실제 배포에는 쓰지 않는다."""
    fx = load_json(DATA / "demo_items.json", {"items": []})
    items = []
    for i in fx.get("items", []):
        it = dict(i)
        it.setdefault("first_seen", at.isoformat(timespec="seconds"))
        it["last_seen"] = at.isoformat(timespec="seconds")
        it.setdefault("low", it["price"])
        it.setdefault("high", it.get("base_price") or it["price"])
        it.setdefault("history", [[it["first_seen"], it["high"]], [it["last_seen"], it["price"]]])
        it.setdefault("source", "goldbox")
        it.setdefault("rocket", True)
        it.setdefault("free_shipping", True)
        items.append(derive(it))
    payload = {
        "generated_at": at.isoformat(timespec="seconds"),
        "generated_at_label": at.strftime("%m.%d %H:%M"),
        "source": "demo",
        "note": "DEMO — 샘플 데이터입니다. 실제 판매 정보가 아닙니다.",
        "items": items,
    }
    discounted = [i for i in items if i.get("drop_pct", 0) > 0]
    payload["stats"] = {
        "count": len(items),
        "rocket": sum(1 for i in items if i.get("rocket")),
        "drops": len(discounted),
        "avg_drop": round(sum(i["drop_pct"] for i in discounted) / len(discounted)) if discounted else 0,
        "min_price": min([i["price"] for i in items] or [0]),
        "cheapest": min(items, key=lambda x: x["price"])["name"] if items else "",
    }
    save_json(CACHE, payload)
    return payload


# --------------------------------------------------------------------- main
def plan(cfg: dict) -> list[tuple[str, str, str]]:
    """(source, 인자, 카테고리) 호출 계획."""
    c = cfg.get("collect", {})
    steps: list[tuple[str, str, str]] = []
    if c.get("goldbox", True):
        steps.append(("goldbox", "goldbox", "오늘의특가"))
    for cid in c.get("best_categories") or []:
        steps.append(("best", str(cid), ""))
    for kw in c.get("keywords") or []:
        if isinstance(kw, str):
            steps.append(("search", kw, ""))
        else:
            steps.append(("search", str(kw.get("q", "")), str(kw.get("cat", ""))))
    return [s for s in steps if s[1]]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(ROOT / "config.yaml"))
    ap.add_argument("--demo", action="store_true", help="API 없이 샘플 데이터 생성")
    ap.add_argument("--dry-run", action="store_true", help="호출 계획만 출력")
    ap.add_argument("--allow-empty", action="store_true", help="수집 0건이어도 성공 처리")
    ap.add_argument("--malls", action="store_true", help="애드픽 제휴몰 목록 조회(cp_code 확인)")
    ap.add_argument("--json", action="store_true", help="--malls 결과를 JSON으로도 출력")
    args = ap.parse_args()

    if args.malls:
        return adpick.print_malls(as_json=args.json)

    cfg = load_config(Path(args.config))
    at = now_kst()
    steps = plan(cfg)
    prov = cfg.get("providers", {}) or {}
    prov_on = {k: bool((prov.get(k) or {}).get("enabled")) for k in ("adpick_sdk", "adpick_reco", "linkprice", "toss", "adpick")}

    if args.demo:
        p = demo_payload(at)
        print(f"[demo] {p['stats']['count']}건 → {CACHE}")
        pending = pending_manual_coupang_urls()
        if pending:
            print(f"[demo] 수동 쿠팡 링크 변환 {len(pending)}건은 데모라 건너뜀 (원본 URL 유지)", file=sys.stderr)
        return 0

    if args.dry_run:
        budget_n = int(cfg.get("collect", {}).get("max_calls_per_hour", 8))
        print(f"쿠팡 계획 {len(steps)}콜 / 시간당 예산 {budget_n}콜")
        for s_ in steps:
            print("  -", s_)
        if len(steps) > budget_n:
            print("  ! 예산 초과 — config.yaml 의 키워드를 줄이세요.")
        for k, on in prov_on.items():
            print(f"  · {k}: {'ON' if on else 'off'}")
        pending = pending_manual_coupang_urls()
        print(f"  · 수동 쿠팡 링크 변환 대기: {len(pending)}건 (dry-run 이라 호출하지 않음)")
        return 0

    access = os.environ.get("COUPANG_ACCESS_KEY", "")
    secret = os.environ.get("COUPANG_SECRET_KEY", "")
    sub_id = os.environ.get("COUPANG_PARTNER_ID", "") or cfg.get("partner_id", "")

    cache = load_json(CACHE, {"items": []})
    prior = {i["id"]: i for i in cache.get("items", []) if i.get("id")}

    fresh: list[dict] = []
    errors: list[str] = []

    # ---------------------------------------------------------------- 쿠팡
    if access and secret:
        client = CoupangPartners(access, secret, sub_id=sub_id)
        budget = Budget(int(cfg.get("collect", {}).get("max_calls_per_hour", 8)), STATE)
        limit = int(cfg.get("collect", {}).get("per_call", 20))
        coupang_blocked = False  # 403/429 를 만나면 deeplink 추가 호출도 하지 않는다

        for i, (kind, arg, cat) in enumerate(steps):
            if budget.remaining() <= 0:
                print(f"[budget] 한도 소진 — {i}/{len(steps)} 단계에서 중단")
                break
            if i and kind == "search":
                time.sleep(1.2)
            try:
                budget.take()
                if kind == "goldbox":
                    raw, label = client.goldbox(limit=limit), "오늘의특가"
                elif kind == "best":
                    raw, label = client.best_category(int(arg), limit=limit), cat or "베스트"
                else:
                    raw, label = client.search(arg, limit=limit), cat or arg
                got = [n for n in (normalize(r, label, arg if kind == "search" else "", kind) for r in raw) if n]
                for g in got:
                    g.setdefault("platform", "coupang")
                    g.setdefault("platform_label", "쿠팡")
                fresh.extend(got)
                print(f"[ok] coupang:{kind}:{arg} → {len(got)}건")
            except CoupangError as e:
                errors.append(f"{kind}:{arg} {e.status}")
                print(f"[err] coupang:{kind}:{arg} → {e}", file=sys.stderr)
                if e.rate_limited:
                    print("[stop] 쿠팡 호출 한도/차단 — 즉시 중단", file=sys.stderr)
                    coupang_blocked = True
                    break
            except Exception as e:
                errors.append(f"{kind}:{arg} {type(e).__name__}")
                print(f"[err] coupang:{kind}:{arg} → {type(e).__name__}: {e}", file=sys.stderr)

        if fresh and cfg.get("collect", {}).get("use_deeplink", True) and budget.remaining() > 0 and not coupang_blocked:
            targets = [f["url"] for f in fresh if f.get("url")][:100]
            if targets:
                try:
                    budget.take()
                    mapping = client.deeplink(targets)
                    for f in fresh:
                        f["url"] = mapping.get(f["url"], f["url"])
                    print(f"[ok] coupang deeplink {len(mapping)}/{len(targets)}")
                except CoupangError as e:
                    print(f"[warn] deeplink 실패({e.status}) — 원본 URL 유지", file=sys.stderr)
                    if e.rate_limited:
                        coupang_blocked = True

        # ------------------------------------------------ 수동 등록 링크 변환
        # manual_items.json 의 일반 쿠팡 URL → 제휴 단축링크. 예산·가드는 위와 공유한다.
        if coupang_blocked:
            print("[manual-link] 쿠팡 차단(403·429) 직후라 수동 링크 변환은 다음 실행으로 미룸", file=sys.stderr)
        else:
            try:
                conv = convert_manual_coupang_links(client, budget, at=at)
            except Exception as e:  # 변환 실패가 수집·빌드를 멈추지 않게
                print(f"[warn] 수동 쿠팡 링크 변환 실패 — 원본 유지: {type(e).__name__}: {e}", file=sys.stderr)
            else:
                for w in conv["warnings"]:
                    print(f"[manual-link] {w}", file=sys.stderr)
                if conv["candidates"]:
                    print(f"[manual-link] 제휴 링크 변환 {conv['converted']}/{conv['candidates']}건"
                          f" (deeplink {conv['calls']}콜, 예산 잔여 {budget.remaining()})")
    else:
        print("[skip] 쿠팡 키 미설정 — 쿠팡 수집 생략", file=sys.stderr)
        pending = pending_manual_coupang_urls()
        if pending:
            print(f"[manual-link] 쿠팡 키 없음 — 제휴 링크 변환 {len(pending)}건 보류", file=sys.stderr)

    # ------------------------------------------------- 토스쇼핑 / 애드픽
    for key, fn in (("adpick_sdk", adpick_sdk.collect), ("adpick_reco", adpick_reco.collect), ("linkprice", linkprice.collect), ("toss", toss.collect), ("adpick", adpick.collect)):
        if not prov_on.get(key):
            continue
        try:
            got, warns = fn(cfg, at)
            for w in warns:
                print(f"[{key}] {w}", file=sys.stderr)
            fresh.extend(got)
            print(f"[ok] {key} → {len(got)}건")
        except Exception as e:
            errors.append(f"{key} {type(e).__name__}")
            print(f"[err] {key} → {type(e).__name__}: {e}", file=sys.stderr)

    # ------------------------------------------------------------- 저장
    merged = prune(merge(prior, fresh, at), at)
    if not merged and not args.allow_empty:
        print("[fail] 수집 결과 0건 — 기존 데이터도 없음", file=sys.stderr)
        return 1

    p = write_output(merged, cfg, at, note="일부 호출 실패" if errors else "")
    print(f"[done] {p['stats']['count']}건 (신규 {len(fresh)}) → {CACHE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
