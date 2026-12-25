"""공공데이터포털(금융위원회_지수시세정보)에서 코스피200 일별 종가를 받아 data/history/KOSPI200.csv로 저장.

내부 연구(백테스트) 전용입니다. 이 데이터는 이용허락 제4유형(출처표시·상업적 이용금지·변경금지)이라
공개 사이트에 표시하거나 재배포하면 안 됩니다. data/history/ 는 .gitignore 되어 있어 저장소에 올라가지 않습니다.

  1) data.go.kr 에서 "금융위원회_지수시세정보" 활용신청 → 마이페이지의 일반 인증키(Decoding)
  2) .env 에  DATA_GO_KR_SERVICE_KEY=인증키
  3) python tools/fetch_kospi200.py
출처: 금융위원회_지수시세정보 (한국거래소 원천데이터)
"""
import csv
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from tools.fetch_history import load_env  # noqa: E402

URL = "https://apis.data.go.kr/1160100/service/GetMarketIndexInfoService/getStockMarketIndex"
INDEX_NAME = "코스피 200"
DAYS_BACK = 560


def http_get(url: str) -> dict:
    try:
        with urllib.request.urlopen(url, timeout=15) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"공공데이터포털 HTTP {e.code} 오류 (키 승인 여부·활용신청을 확인하세요)") from None
    except urllib.error.URLError as e:
        raise RuntimeError(f"연결 오류: {e.reason}") from None
    except json.JSONDecodeError:
        raise RuntimeError("JSON이 아닌 응답입니다 (키가 아직 승인되지 않았거나 잘못된 키일 수 있습니다)") from None


def parse(body: dict) -> list[tuple[str, float]]:
    """응답에서 (YYYY-MM-DD, 종가) 목록 추출. 필드명: basDt(기준일), clpr(종가)."""
    resp = body.get("response", {})
    code = resp.get("header", {}).get("resultCode")
    if code not in (None, "00"):
        raise RuntimeError(f"공공데이터포털 오류 {code}: {resp.get('header', {}).get('resultMsg')}")
    items = resp.get("body", {}).get("items", {})
    items = items.get("item", []) if isinstance(items, dict) else []
    if isinstance(items, dict):
        items = [items]
    out = []
    for it in items:
        try:
            d, c = str(it["basDt"]), float(str(it["clpr"]).replace(",", ""))
        except (KeyError, ValueError):
            continue
        if c > 0:
            out.append((f"{d[:4]}-{d[4:6]}-{d[6:8]}", c))
    return sorted(set(out))


def fetch(key: str, fetcher=http_get, today: date | None = None) -> list[tuple[str, float]]:
    today = today or date.today()
    q = urlencode({"serviceKey": key, "resultType": "json", "numOfRows": 1000, "pageNo": 1,
                   "idxNm": INDEX_NAME, "beginBasDt": (today - timedelta(days=DAYS_BACK)).strftime("%Y%m%d"),
                   "endBasDt": today.strftime("%Y%m%d")})
    return parse(fetcher(f"{URL}?{q}"))


def main():
    load_env()
    key = os.environ.get("DATA_GO_KR_SERVICE_KEY", "")
    if not key:
        sys.exit(".env에 DATA_GO_KR_SERVICE_KEY가 없습니다")
    rows = fetch(key)
    if not rows:
        sys.exit("받은 행이 없습니다 (지수 이름 표기가 다를 수 있습니다: INDEX_NAME 확인)")
    out = ROOT / "data" / "history"
    out.mkdir(parents=True, exist_ok=True)
    with (out / "KOSPI200.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["date", "close"])
        w.writerows(rows)
    print(f"KOSPI200: {len(rows)}행 저장 ({rows[0][0]} ~ {rows[-1][0]})")


if __name__ == "__main__":
    main()
