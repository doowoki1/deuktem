"""링크프라이스 provider 단위 테스트 — 네트워크 호출 없이 normalize만 검증."""
import datetime, pathlib, sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from providers import linkprice

AT = datetime.datetime(2026, 12, 9, 12, 0, 0)


def test_merchant_normalize():
    m = {"merchant_id": "wizwid", "merchant_name": "위즈위드", "category_name": "패션",
         "max_commission_pc": "2%", "deeplink_yn": "Y",
         "click_url": "http://click.linkprice.com/click.php?m=wizwid&a=A100000131"}
    out = linkprice.normalize_merchant(m)
    assert out["merchant_id"] == "wizwid" and out["deeplink"] is True and out["commission_pc"] == "2%"


def test_hotdeal_row_variants():
    # 발급 스키마를 모르므로 후보 키 2가지 패턴 모두 처리하는지 확인
    a = {"goods_name": "겨울 패딩", "goods_price": "89,000", "list_price": "129,000",
         "goods_image": "http://img/a.jpg", "goods_url": "http://click.linkprice.com/click.php?m=x",
         "merchant_name": "테스트몰"}
    b = {"product_name": "제품B", "price": "12000", "image": "http://img/b.png",
         "buyurl": "http://click.linkprice.com/click.php?m=y"}
    for row in (a, b):
        n = linkprice.normalize(row, AT)
        assert n and n["price"] > 0 and n["url"].startswith("http") and n["name"]
    assert linkprice.normalize(a, AT)["base_price"] == 129000
    assert linkprice.normalize(a, AT)["category"] == "패션"


def test_bad_rows_skipped():
    assert linkprice.normalize({"goods_name": "이름만"}, AT) is None
    assert linkprice.normalize({"goods_url": "http://x", "goods_price": "0"}, AT) is None


def test_disabled_by_default():
    got, warn = linkprice.collect({}, AT)
    assert got == [] and warn == []


def run():
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for f in fns:
        f(); print("ok -", f.__name__)
    print(f"{len(fns)}개 통과")


if __name__ == "__main__":
    run()
