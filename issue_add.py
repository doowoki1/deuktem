"""GitHub 이슈 폼 → autolink 등록 브리지.

이슈 본문(YAML 폼 렌더 결과)을 파싱해 autolink.py 로 등록한다.
동작 결과는 result.txt 에 한국어 안내문으로 남기고, 워크플로가 그 내용을
이슈 코멘트로 달고 이슈를 닫는다.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import autolink as al  # noqa: E402


def parse_form(body: str) -> dict[str, str]:
    """GitHub 이슈 폼 본문(### 항목 형식) → {항목: 값}. 네트워크 불필요."""
    out: dict[str, list[str]] = {}
    cur: str | None = None
    for line in body.splitlines():
        s = line.strip()
        if s.startswith("### "):
            cur = s[4:].strip()
            out[cur] = []
        elif cur is not None:
            if s and s != "_No response_":
                out[cur].append(line.strip())
    return {k: "\n".join(v).strip() for k, v in out.items() if "\n".join(v).strip()}


def to_int(v) -> int:
    return al.to_int(v)


def main() -> int:
    body = os.environ.get("ISSUE_BODY", "")
    fields = parse_form(body)
    url = fields.get("링크", "")
    name = fields.get("상품명", "")
    price = to_int(fields.get("가격", ""))
    category = fields.get("카테고리", "")
    memo = fields.get("한 줄 설명", "")
    pinned = fields.get("맨 앞 고정", "아니오") == "예"

    result: list[str] = []
    if not url.startswith(("http://", "https://")):
        result.append("❌ 링크가 비어 있거나 http(s) 형식이 아닙니다. 다시 이슈를 등록해 주세요.")
        Path("result.txt").write_text("\n".join(result), encoding="utf-8")
        return 2

    plat, mall, mid, note = al.detect(url)
    final_url, wrap_note = al.wrap(url, mid)
    result.append(f"🛒 몰: **{mall}** — {note}")
    result.append(f"🔗 {wrap_note}")

    fetched = al.fetch_page(final_url if "linkmoa.kr" not in final_url else url)
    item_name = name or fetched.get("title", "")
    image = fetched.get("image", "")
    item_price = price or to_int(fetched.get("price"))
    if not item_name:
        result.append("❌ 페이지에서 상품명을 읽지 못했습니다(판매처 차단). 이슈의 '상품명' 칸에 이름을 적어 다시 등록해 주세요.")
        Path("result.txt").write_text("\n".join(result), encoding="utf-8")
        return 1
    if not item_price:
        result.append("ℹ️ 가격 미확인 — 카드에 '가격은 판매처에서 확인'으로 표시됩니다.")
    if not category or category == "자동":
        m = al.load_merchants().get(mid or "", {})
        category = "여행" if str(m.get("cat", "")).startswith("여행") else "기타"

    d = al.load_manual()
    dup = al.find_dup(d["items"], url)
    if dup >= 0:
        result.append(f"⏭️ 이미 등록된 페이지입니다({dup+1}번 항목: {d['items'][dup].get('name','')}). 새로 추가하지 않았습니다.")
        Path("result.txt").write_text("\n".join(result), encoding="utf-8")
        return 0

    d["items"].append({
        "platform": plat,
        "mall_name": mall,
        "name": item_name,
        "url": final_url,
        "price": item_price,
        "original_price": None,
        "image": image,
        "category": category,
        "pinned": pinned,
        "memo": memo,
        "ends_at": "",
    })
    al.save_manual(d)
    result.append(f"✅ 등록 완료: **{item_name}** · {category} · {al.won(item_price) + '원' if item_price else '가격은 판매처에서 확인'}")
    result.append("🔄 홈페이지 갱신 중 — 보통 3~5분 후 https://deuk-tem.co.kr 에서 확인하세요.")
    Path("result.txt").write_text("\n".join(result), encoding="utf-8")
    print("CHANGED=true")
    return 0


if __name__ == "__main__":
    sys.exit(main())
