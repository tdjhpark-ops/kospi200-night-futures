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
from urllib.parse import unquote, urlencode

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from tools.fetch_history import load_env  # noqa: E402

# 서비스 버전이 바뀌어 왔습니다: 구 주소(.../service/...)는 폐기, 활용신청 화면의 End Point는 V3 → V3를 먼저, 안 되면 V2 시도
URLS = ["https://apis.data.go.kr/1160100/GetMarketIndexInfoService_V3/getStockMarketIndex_V3",
        "https://apis.data.go.kr/1160100/GetMarketIndexInfoService_V2/getStockMarketIndex_V2"]
INDEX_NAMES = ["코스피 200", "코스피200", "KOSPI 200"]   # 표기가 확실치 않아 차례로 시도
DAYS_BACK = 420


def _snippet(raw: bytes, url: str) -> str:
    """서버가 준 오류 본문 앞부분 (인증키가 섞여 있으면 가림)."""
    txt = raw.decode("utf-8", "replace").strip().replace("\n", " ")[:300]
    from urllib.parse import parse_qs, urlparse
    for k in parse_qs(urlparse(url).query).get("serviceKey", []):
        txt = txt.replace(k, "***")
    return txt


def http_get(url: str) -> dict:
    try:
        with urllib.request.urlopen(url, timeout=15) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"공공데이터포털 HTTP {e.code}: {_snippet(e.read(), url)}") from None
    except urllib.error.URLError as e:
        raise RuntimeError(f"연결 오류: {e.reason}") from None
    try:
        return json.loads(raw.decode("utf-8"))
    except json.JSONDecodeError:
        raise RuntimeError(f"JSON이 아닌 응답: {_snippet(raw, url)}") from None


def _norm(name: str) -> str:
    return "".join(str(name).split()).upper()


def parse(body: dict, only_name: str | None = None, with_open: bool = False) -> list[tuple]:
    """응답에서 (YYYY-MM-DD, 종가) 목록 추출. 필드명: basDt(기준일), clpr(종가), idxNm(지수명).
    only_name을 주면 지수명이 정확히 같은 행만 사용 (idxNm 검색이 부분 일치로 다른 지수를 섞어 줄 수 있음)."""
    resp = body.get("response", {})
    code = resp.get("header", {}).get("resultCode")
    if code not in (None, "00"):
        raise RuntimeError(f"공공데이터포털 오류 {code}: {resp.get('header', {}).get('resultMsg')}")
    items = resp.get("body", {}).get("items", {})
    items = items.get("item", []) if isinstance(items, dict) else []
    if isinstance(items, dict):
        items = [items]
    out = {}
    for it in items:
        if only_name and "idxNm" in it and _norm(it["idxNm"]) != _norm(only_name):
            continue
        try:
            d, c = str(it["basDt"]), float(str(it["clpr"]).replace(",", ""))
        except (KeyError, ValueError):
            continue
        if c > 0:
            try:
                o = float(str(it.get("mkp", "")).replace(",", ""))
            except ValueError:
                o = 0.0
            out[f"{d[:4]}-{d[4:6]}-{d[6:8]}"] = (c, o if o > 0 else None)   # 날짜당 1행 (같은 날 중복이면 마지막 값)
    if items and not out:
        names = sorted({str(i.get("idxNm")) for i in items if "idxNm" in i})[:8]
        raise RuntimeError(f"조건에 맞는 행이 없습니다. 응답 필드: {list(items[0].keys())}, 응답 지수명 예: {names}")
    if with_open:
        return sorted((d, c, o) for d, (c, o) in out.items())
    return sorted((d, c) for d, (c, o) in out.items())


def fetch(key: str, fetcher=http_get, today: date | None = None, with_open: bool = False) -> list[tuple]:
    today = today or date.today()
    key = key.strip().strip("\"'")
    if "%" in key:          # Encoding 키를 넣었어도 동작하도록 Decoding 값으로 되돌림
        key = unquote(key)
    last = None
    for url in URLS:
        for name in INDEX_NAMES:
            q = urlencode({"serviceKey": key, "resultType": "json", "numOfRows": 500, "pageNo": 1,
                           "idxNm": name, "beginBasDt": (today - timedelta(days=DAYS_BACK)).strftime("%Y%m%d"),
                           "endBasDt": today.strftime("%Y%m%d")})
            try:
                rows = parse(fetcher(f"{url}?{q}"), only_name=name, with_open=with_open)
            except RuntimeError as e:
                last = e
                if "HTTP 403" in str(e) or "HTTP 404" in str(e) or "오류 12" in str(e):
                    break       # 이 주소는 키/서비스가 맞지 않음 → 다음 주소로
                continue
            if rows:
                return rows
    if last:
        raise last
    return []


def inspect(key: str, fetcher=http_get, today: date | None = None) -> None:
    """원본 응답을 그대로 보여줌: 어떤 지수가 오는지, 가장 크게 튄 날 주변의 원본 행."""
    today = today or date.today()
    key = key.strip().strip("\"'")
    if "%" in key:
        key = unquote(key)
    for url in URLS:
        q = urlencode({"serviceKey": key, "resultType": "json", "numOfRows": 500, "pageNo": 1,
                       "idxNm": INDEX_NAMES[0], "beginBasDt": (today - timedelta(days=DAYS_BACK)).strftime("%Y%m%d"),
                       "endBasDt": today.strftime("%Y%m%d")})
        try:
            body = fetcher(f"{url}?{q}")
        except RuntimeError as e:
            print(f"{url.split('/')[-2]}: {e}")
            continue
        items = body.get("response", {}).get("body", {}).get("items", {})
        items = items.get("item", []) if isinstance(items, dict) else []
        if isinstance(items, dict):
            items = [items]
        print(f"{url.split('/')[-2]}: 원본 {len(items)}행, 지수명 종류 {sorted({str(i.get('idxNm')) for i in items})}")
        print("응답 필드:", list(items[0].keys()) if items else "-")
        items = sorted(items, key=lambda i: str(i.get("basDt")))
        cl = []
        for i in items:
            try:
                cl.append(float(str(i["clpr"]).replace(",", "")))
            except (KeyError, ValueError):
                cl.append(None)
        best, at = 0, None
        for k in range(1, len(cl)):
            if cl[k] and cl[k - 1]:
                ch = abs(cl[k] / cl[k - 1] - 1)
                if ch > best:
                    best, at = ch, k
        if at is not None:
            print(f"가장 크게 튄 날 주변 원본 (등락 {best * 100:.1f}%):")
            keep = ("basDt", "idxNm", "idxCsf", "clpr", "vs", "fltRt", "mkp", "hipr", "lopr")
            for i in items[max(0, at - 2):at + 3]:
                print("  ", {k: i.get(k) for k in keep if k in i})
        return


def describe_key(key: str) -> str:
    """키 자체는 출력하지 않고 형태만 알려줘서 복사 실수를 찾게 함."""
    k = key.strip()
    kinds = []
    if k != key:
        kinds.append("앞뒤 공백 있음")
    if k[:1] in "\"'" or k[-1:] in "\"'":
        kinds.append("따옴표 포함")
    kinds.append("% 포함(Encoding 값)" if "%" in k else "% 없음")
    kinds.append("+,/,= 포함(Decoding 값 형태)" if any(c in k for c in "+/=") else "특수문자 없음")
    return f"키 확인: 길이 {len(k)}자, " + ", ".join(kinds)


def main():
    load_env()
    key = os.environ.get("DATA_GO_KR_SERVICE_KEY", "")
    if not key:
        sys.exit(".env에 DATA_GO_KR_SERVICE_KEY가 없습니다")
    print(describe_key(key))
    if "--inspect" in sys.argv:
        inspect(key)
        return
    rows = fetch(key, with_open=True)
    if not rows:
        sys.exit("받은 행이 없습니다 (지수 이름 표기가 다를 수 있습니다: INDEX_NAME 확인)")
    jumps = [(r2[0], (r2[1] / r1[1] - 1) * 100) for r1, r2 in zip(rows, rows[1:]) if abs(r2[1] / r1[1] - 1) > 0.08]
    for d, j in jumps:
        print(f"경고: {d} 하루 등락 {j:+.1f}% — 지수 데이터가 섞였을 수 있습니다")
    out = ROOT / "data" / "history"
    out.mkdir(parents=True, exist_ok=True)
    with (out / "KOSPI200.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["date", "close", "open"])
        w.writerows((d, c, "" if o is None else o) for d, c, o in rows)
    print(f"KOSPI200: {len(rows)}행 저장 ({rows[0][0]} ~ {rows[-1][0]})")
    print(f"첫 종가 {rows[0][1]:,.2f} / 마지막 종가 {rows[-1][1]:,.2f}  (코스피200 지수는 보통 수백~천 단위 값입니다)")


if __name__ == "__main__":
    main()
