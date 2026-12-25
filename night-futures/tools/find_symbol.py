"""Twelve Data에서 종목 표기를 찾아 줍니다.  예:  python tools/find_symbol.py 069500
(.env의 TWELVE_DATA_API_KEY 사용. 결과 표의 symbol/exchange/mic_code 값을 fetch_history.py에 쓰면 됩니다.)
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from engine.sources import TwelveDataSource  # noqa: E402
from tools.fetch_history import load_env  # noqa: E402


def main():
    if len(sys.argv) < 2:
        sys.exit("사용법: python tools/find_symbol.py 069500")
    load_env()
    body = TwelveDataSource()._call("symbol_search", symbol=sys.argv[1], outputsize=30)
    rows = body.get("data", [])
    if not rows:
        print("결과 없음")
    for r in rows:
        print(f"symbol={r.get('symbol')!r}  이름={r.get('instrument_name')!r}  거래소={r.get('exchange')!r}  "
              f"mic={r.get('mic_code')!r}  국가={r.get('country')!r}  종류={r.get('instrument_type')!r}")


if __name__ == "__main__":
    main()
