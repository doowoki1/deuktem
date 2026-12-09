"""방문자 카운터 일일 스냅샷.
매일 새벽(워크플로) 실행: 카운터 서비스에서 누적 값을 읽어 data/visitors.json에
{date, total} 형태로 하루 1건 추가합니다. 실패하면 조용히 건너뛰고 종료 코드 0.
"""
import json, sys, urllib.request
from datetime import datetime, timezone, timedelta
from pathlib import Path

ROOT = Path(__file__).parent
DATA = ROOT / "data" / "visitors.json"
KST = timezone(timedelta(hours=9))
NAMES = ["deuktem-doowoki1"]
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"}

def fetch_total() -> int | None:
    for name in NAMES:
        try:
            req = urllib.request.Request(
                f"https://count.getloli.com/get/@{name}", headers=UA)
            with urllib.request.urlopen(req, timeout=12) as r:
                body = r.read().decode("utf-8", "ignore")
            d = json.loads(body)
            for v in (d.get("data"), d):
                if isinstance(v, dict) and str(v.get("count", "")).isdigit():
                    return int(v["count"])
                if isinstance(v, dict) and isinstance(v.get("data"), dict):
                    c = v["data"].get("count")
                    if str(c).isdigit():
                        return int(c)
        except Exception:
            continue
    return None

def main() -> int:
    if "--record" not in sys.argv:
        return 0
    total = fetch_total()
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
    DATA.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[visitors] {today} 누적 {total} 기록")
    return 0

if __name__ == "__main__":
    sys.exit(main())
