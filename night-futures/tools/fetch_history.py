"""Twelve Data에서 일별 종가를 받아 data/history/*.csv로 저장 (개발·백테스트 전용).

  python tools/fetch_history.py            (.env의 TWELVE_DATA_API_KEY 사용, 무료 Basic: 분당 8회·일 800회)
"""
import csv
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from engine.sources import TwelveDataSource  # noqa: E402

# (저장 이름, 심볼, 거래소). KODEX200은 Twelve Data 답변상 "내부 사용 전용"이라 공개 표시 금지, 백테스트 정답 데이터로만 사용.
SYMS = [("QQQ", "QQQ", None), ("SPY", "SPY", None), ("EWY", "EWY", None),
        ("USDKRW", "USD/KRW", None), ("KODEX200", "069500", "XKRX")]
DAYS = 400


def load_env():
    p = ROOT / ".env"
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


def main():
    load_env()
    src = TwelveDataSource()
    out = ROOT / "data" / "history"
    out.mkdir(parents=True, exist_ok=True)
    for s, tk, ex in SYMS:
        params = {"symbol": tk, "interval": "1day", "outputsize": DAYS}
        if ex:
            params["exchange"] = ex
        try:
            body = src._call("time_series", **params)
        except RuntimeError as e:
            print(f"{s}: 건너뜀 ({e})")
            continue
        rows = sorted((v["datetime"][:10], v["close"]) for v in body.get("values", []))
        with (out / f"{s}.csv").open("w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["date", "close"])
            w.writerows(rows)
        print(f"{s}: {len(rows)}행 저장")
        time.sleep(8)   # 무료 요금제 분당 한도 보호


if __name__ == "__main__":
    main()
