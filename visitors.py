"""방문자 카운터 일일 스냅샷.
매일 새벽(워크플로) 실행: 카운터 서비스에서 누적 값을 읽어 data/visitors.json에
{date, total} 형태로 하루 1건 추가합니다. 실패하면 조용히 건너뛰고 종료 코드 0.
"""
import json, sys, urllib.parse, urllib.request
from datetime import datetime, timezone, timedelta
from pathlib import Path

ROOT = Path(__file__).parent
DATA = ROOT / "data" / "visitors.json"
KST = timezone(timedelta(hours=9))
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"}
GETLOLI = "https://count.getloli.com/get/@deuktem-doowoki1"


def _sources() -> list[tuple[str, str]]:
    raw = [
        ("getloli", GETLOLI),
        ("jina", "https://r.jina.ai/" + GETLOLI),
        ("corsproxy", "https://corsproxy.io/?" + urllib.parse.quote(GETLOLI, safe="")),
        ("codetabs", "https://api.codetabs.com/v1/proxy?quest=" + urllib.parse.quote(GETLOLI, safe="")),
        ("allorigins", "https://api.allorigins.win/raw?url=" + urllib.parse.quote(GETLOLI, safe="")),
    ]
    return raw


def _parse(body: str):
    try:
        d = json.loads(body)
        c = None
        if isinstance(d, dict):
            if "value" in d:
                c = d["value"]
            elif isinstance(d.get("data"), dict) and "count" in d["data"]:
                c = d["data"]["count"]
            elif "count" in d:
                c = d["count"]
        if c is not None and str(c).isdigit():
            return int(c)
    except Exception:
        pass
    import re
    m = re.search(r"\d[\d, ]{2,}", body.replace("<", " <"))
    if m:
        return int(m.group(0).replace(",", "").replace(" ", ""))
    return None


def fetch_total():
    for name, url in _sources():
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=15) as r:
                body = r.read().decode("utf-8", "ignore")
            total = _parse(body)
            if total is not None:
                return total, name
            print(f"[visitors] {name}: 응답 파싱 실패")
        except Exception as e:
            print(f"[visitors] {name}: {type(e).__name__}")
    return None, None


def main() -> int:
    if "--record" not in sys.argv:
        return 0
    total, via = fetch_total()
    if total is None:
        print("[visitors] 카운터 접근 실패 — 오늘은 기록 건너뜀")
        return 0
    today = datetime.now(KST).strftime("%Y-%m-%d")
    rows = []
    if DATA.is_file():
        try:
            rows = json.loads(DATA.read_text(encoding="utf-8"))
        except Exception:
            rows = []
    if rows and rows[-1].get("date") == today:
        rows[-1]["total"] = total
    else:
        rows.append({"date": today, "total": total})
    DATA.parent.mkdir(parents=True, exist_ok=True)
    DATA.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[visitors] {today} 누적 {total} 기록 (via {via})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
