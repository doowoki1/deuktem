"""IndexNow 자동 제출 — sitemap.xml 의 모든 URL을 Bing·Yandex·Seznam에 일괄 제출.

Google은 IndexNow 미지원(제출해도 무시)이지만, Bing·야후·Yandex·Seznam은
즉시 반영된다. 매 빌드 후 워크플로에서 자동 실행되므로 새 딜이 몇 분 안에
Bing 색인 큐에 들어간다. 실패해도 배포에는 영향 없음(--best-effort).

  python3 indexnow.py                 # sitemap 전체 제출
  python3 indexnow.py --check         # 키 파일 존재만 확인
"""
from __future__ import annotations

import json
import sys
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent
KEYFILE = ROOT / "indexnow-key.txt"
SITEMAP = ROOT / "docs" / "sitemap.xml"
HOST = "deuk-tem.co.kr"
ENDPOINT = "https://api.indexnow.org/indexnow"  # 공용 엔드포인트 → Bing·Yandex 등 전파


def load_urls() -> list[str]:
    ns = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
    tree = ET.parse(SITEMAP)
    return [loc.text.strip() for loc in tree.findall(".//s:loc", ns) if loc.text]


def main() -> int:
    if "--check" in sys.argv:
        ok = KEYFILE.is_file() and (ROOT / "docs" / (KEYFILE.read_text().strip() + ".txt")).is_file()
        print("indexnow key:", "OK" if ok else "MISSING")
        return 0 if ok else 1

    if not KEYFILE.is_file():
        print("indexnow: 키 파일 없음 — 건너뜀")
        return 0
    key = KEYFILE.read_text().strip()
    urls = load_urls()
    if not urls:
        print("indexnow: sitemap 비어 있음 — 건너뜀")
        return 0

    payload = {
        "host": HOST,
        "key": key,
        "keyLocation": f"https://{HOST}/{key}.txt",
        "urlList": urls,
    }
    req = urllib.request.Request(
        ENDPOINT,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            print(f"indexnow: {r.status} — {len(urls)} URL 제출 완료 (Bing·Yandex)")
            return 0
    except Exception as e:
        print(f"indexnow: 제출 실패({e}) — 다음 빌드에서 재시도")
        return 0  # 배포 실패로 만들지 않는다


if __name__ == "__main__":
    sys.exit(main())
