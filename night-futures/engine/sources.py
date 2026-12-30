"""시세 데이터 소스 어댑터.

새 데이터 제공처를 붙일 때는 Source를 상속한 클래스를 하나 만들고
SOURCES에 등록한 뒤 config.json의 source.name만 바꾸면 됩니다.
다른 사이트 화면을 긁어오는(스크래핑) 어댑터는 만들지 않습니다.
"""
from __future__ import annotations

import math
import os
import random
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone


@dataclass
class Quote:
    symbol: str
    price: float
    prev_close: float          # 해당 시장의 직전 종가 (등락률 계산용)
    ts: datetime               # 시세 시각 (UTC, timezone-aware)
    source: str

    @property
    def pct(self) -> float:
        return (self.price / self.prev_close - 1) * 100 if self.prev_close else 0.0


class Source:
    name = "base"

    def quotes(self, symbols: list[str]) -> dict[str, Quote]:
        """요청한 심볼의 현재 시세. 못 가져온 심볼은 결과에서 빠집니다."""
        raise NotImplementedError

    def daily_closes(self, symbol: str, days: int) -> list[float]:
        """최근 일별 종가(오래된 것 → 최신). 실현변동성 계산용."""
        raise NotImplementedError


# ---------------------------------------------------------------- mock
_BASE = {
    "K200F": 100.0, "QQQ": 620.0, "SPY": 690.0, "SMH": 330.0, "NQ": 25730.0, "ES": 6890.0, "EWY": 119.3, "VIX": 18.4,
    "USDKRW": 1339.7, "DXY": 98.3, "US10Y": 4.21, "CL": 76.1, "GC": 3703.0,
    "NG": 3.84, "BTC": 44930.0, "ETH": 2457.0,
}


class MockSource(Source):
    """개발용. 실행할 때마다 조금씩 움직이는 그럴듯한 가짜 시세."""
    name = "mock"

    def __init__(self, seed: int | None = None):
        self.rng = random.Random(seed)

    def quotes(self, symbols):
        now = datetime.now(timezone.utc)
        t = now.timestamp() / 600
        out = {}
        for s in symbols:
            base = _BASE.get(s)
            if base is None:
                continue
            drift = 0.004 * math.sin(t + hash(s) % 7) + self.rng.uniform(-0.0015, 0.0015)
            out[s] = Quote(s, base * (1 + drift), base, now, self.name)
        return out

    def daily_closes(self, symbol, days):
        base = _BASE.get(symbol, 100.0)
        rng = random.Random(symbol)
        v, out = base, []
        for _ in range(days + 1):
            v *= math.exp(rng.gauss(0, 0.0145))
            out.append(v)
        return out


# ---------------------------------------------------------------- yahoo (개발 확인용)
_YAHOO = {
    "NQ": "NQ=F", "ES": "ES=F", "EWY": "EWY", "VIX": "^VIX", "USDKRW": "KRW=X",
    "DXY": "DX-Y.NYB", "US10Y": "^TNX", "CL": "CL=F", "GC": "GC=F", "NG": "NG=F",
    "BTC": "BTC-USD", "ETH": "ETH-USD", "K200F": "^KS200",
}


class YahooSource(Source):
    """yfinance 라이브러리 사용. 비공식·지연 가능·상업 이용 불가 → 개발 중 값 확인용으로만."""
    name = "yahoo"

    def __init__(self):
        import yfinance  # pip install yfinance
        self.yf = yfinance

    def quotes(self, symbols):
        out = {}
        for s in symbols:
            tk = _YAHOO.get(s)
            if not tk:
                continue
            try:
                h = self.yf.Ticker(tk).history(period="5d", interval="1m", prepost=True)
                d = self.yf.Ticker(tk).history(period="5d", interval="1d")
                if h.empty or len(d) < 2:
                    continue
                last = h.iloc[-1]
                ts = h.index[-1].to_pydatetime().astimezone(timezone.utc)
                price = float(last["Close"])
                if s == "US10Y":
                    price /= 10 if price > 20 else 1
                out[s] = Quote(s, price, float(d["Close"].iloc[-2]), ts, self.name)
            except Exception:
                continue
        return out

    def daily_closes(self, symbol, days):
        tk = _YAHOO.get(symbol)
        d = self.yf.Ticker(tk).history(period=f"{days * 2}d", interval="1d")
        return [float(x) for x in d["Close"].tail(days + 1)]


# ---------------------------------------------------------------- 한국은행 ECOS (원/달러 일별)
class BokEcosSource(Source):
    """한국은행 ECOS Open API — 원/달러 환율(일별)만 제공합니다. 공식 API라 스크래핑이 아닙니다.

    한계: 일 단위 공표값이라 야간 실시간 추정(신선도 검사)에는 쓸 수 없고,
    NQ·ES·EWY·코스피200 선물은 제공하지 않습니다. 기준가 보정·실현변동성 보조용입니다.
    키는 .env의 ECOS_API_KEY. 통계표 코드는 ECOS 통계표 검색으로 한 번 확인하세요.
    """
    name = "bok"
    BASE_URL = "https://ecos.bok.or.kr/api/StatisticSearch"
    STAT_CODE = "731Y001"      # 주요국 통화의 대원화환율(일별)  ※ ECOS에서 확인 필요
    ITEM_USDKRW = "0000001"    # 원/미국달러(매매기준율)         ※ ECOS에서 확인 필요

    def __init__(self, fetch=None, api_key: str | None = None):
        self.key = api_key or os.environ.get("ECOS_API_KEY", "")
        self._fetch = fetch or self._http_get

    @staticmethod
    def _http_get(url: str) -> dict:
        import json
        import urllib.request
        with urllib.request.urlopen(url, timeout=10) as r:
            return json.loads(r.read().decode("utf-8"))

    def _daily(self, days: int) -> list[tuple[str, float]]:
        """최근 영업일 (YYYYMMDD, 환율) 목록, 오래된 것 → 최신."""
        if not self.key:
            raise RuntimeError("ECOS_API_KEY가 .env에 없습니다")
        end = datetime.now(timezone.utc).astimezone(timezone(timedelta(hours=9))).date()
        start = end - timedelta(days=days * 2 + 10)
        url = (f"{self.BASE_URL}/{self.key}/json/kr/1/{days * 2 + 10}/{self.STAT_CODE}/D/"
               f"{start:%Y%m%d}/{end:%Y%m%d}/{self.ITEM_USDKRW}")
        body = self._fetch(url)
        if "StatisticSearch" not in body:  # 오류 응답: {"RESULT": {"CODE": ..., "MESSAGE": ...}}
            raise RuntimeError(f"ECOS 오류: {body.get('RESULT', body)}")
        rows = body["StatisticSearch"].get("row", [])
        out = []
        for r in rows:
            try:
                v = float(str(r["DATA_VALUE"]).replace(",", ""))
            except (KeyError, ValueError):
                continue
            if v > 0:
                out.append((r["TIME"], v))
        return sorted(out)

    def quotes(self, symbols):
        if "USDKRW" not in symbols:
            return {}
        rows = self._daily(2)
        if len(rows) < 2:
            return {}
        d, price = rows[-1]
        ts = datetime.strptime(d, "%Y%m%d").replace(hour=15, minute=30,
                                                    tzinfo=timezone(timedelta(hours=9)))
        return {"USDKRW": Quote("USDKRW", price, rows[-2][1], ts.astimezone(timezone.utc), self.name)}

    def daily_closes(self, symbol, days):
        if symbol != "USDKRW":
            raise NotImplementedError("bok 소스는 USDKRW만 제공합니다")
        return [v for _, v in self._daily(days)][-(days + 1):]


# ---------------------------------------------------------------- Twelve Data (정식 API)
_TD_SYMBOL = {"QQQ": "QQQ", "SMH": "SMH", "SPY": "SPY", "EWY": "EWY", "USDKRW": "USD/KRW", "VIX": "VIXY",
              "BTC": "BTC/USD", "ETH": "ETH/USD", "GC": "XAU/USD", "CL": "WTI/USD"}


class TwelveDataSource(Source):
    """Twelve Data REST API. 공식 API라 스크래핑이 아닙니다. 키는 .env의 TWELVE_DATA_API_KEY.

    주의(이메일 답변 기준, 서면 확인 전): 선물(NQ/ES)은 제공되지 않으므로 ETF(QQQ/SPY)로 대체합니다.
    미국 시간외는 07:00~20:00 ET라 한국 겨울 야간장 앞 약 3시간은 ETF 시세가 멈춰 있습니다(신선도 검사에서 제외).
    공개 표시 시 Twelve Data 출처 표기가 필요합니다. 무료(Basic)는 상업 공개 불가 — 개발·백테스트 전용.
    """
    name = "twelvedata"
    BASE_URL = "https://api.twelvedata.com"

    def __init__(self, fetch=None, api_key: str | None = None):
        self.key = api_key or os.environ.get("TWELVE_DATA_API_KEY", "")
        self._fetch = fetch or self._http_get

    @staticmethod
    def _http_get(url: str) -> dict:
        import json
        import urllib.error
        import urllib.request
        try:
            with urllib.request.urlopen(url, timeout=10) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            # 404 등: 서버가 JSON으로 이유를 주면 그대로 돌려줘서 _call이 메시지를 보여주게 함 (URL·키는 노출 안 함)
            try:
                body = json.loads(e.read().decode("utf-8"))
                if isinstance(body, dict):
                    body.setdefault("code", e.code)
                    body.setdefault("status", "error")
                    body.setdefault("message", f"HTTP {e.code}")
                    return body
            except Exception:
                pass
            raise RuntimeError(f"Twelve Data HTTP {e.code} 오류") from None
        except urllib.error.URLError as e:
            raise RuntimeError(f"Twelve Data 연결 오류: {e.reason}") from None

    def _call(self, path: str, **params) -> dict:
        if not self.key:
            raise RuntimeError("TWELVE_DATA_API_KEY가 .env에 없습니다")
        from urllib.parse import urlencode
        body = self._fetch(f"{self.BASE_URL}/{path}?{urlencode({**params, 'apikey': self.key})}")
        if body.get("status") == "error" or ("code" in body and "message" in body):
            # 키가 오류 메시지에 섞이지 않도록 메시지만 사용
            raise RuntimeError(f"Twelve Data 오류 {body.get('code')}: {body.get('message')}")
        return body

    # 미국 ETF는 시간외(프리/애프터) 시세까지 요청. 플랜이 지원하지 않으면 정규장 시세로 다시 시도.
    # (prepost 지원 여부는 Twelve Data 서면 확인 전 — 미확인)
    _US_ETF = {"QQQ", "SPY", "EWY", "SMH"}

    def _quote(self, sym, tk):
        if sym in self._US_ETF:
            try:
                return self._call("quote", symbol=tk, prepost="true")
            except RuntimeError:
                pass
        return self._call("quote", symbol=tk)

    def quotes(self, symbols):
        out = {}
        for s in symbols:
            tk = _TD_SYMBOL.get(s)
            if not tk:
                continue
            try:
                q = self._quote(s, tk)
                price, prev = float(q["close"]), float(q["previous_close"])
                ts = datetime.fromtimestamp(int(q["timestamp"]), tz=timezone.utc)
            except (KeyError, ValueError, TypeError, RuntimeError):
                continue
            if price > 0 and prev > 0:
                out[s] = Quote(s, price, prev, ts, self.name)
        return out

    def daily_closes(self, symbol, days):
        tk = _TD_SYMBOL.get(symbol)
        if not tk:
            raise NotImplementedError(f"twelvedata 소스는 {symbol}을 제공하지 않습니다")
        body = self._call("time_series", symbol=tk, interval="1day", outputsize=days + 1)
        vals = [float(v["close"]) for v in body.get("values", []) if float(v["close"]) > 0]
        return list(reversed(vals))  # API는 최신순 → 오래된 것부터


SOURCES = {"mock": MockSource, "yahoo": YahooSource, "bok": BokEcosSource, "twelvedata": TwelveDataSource}


def get_source(name: str) -> Source:
    if name not in SOURCES:
        raise ValueError(f"알 수 없는 데이터 소스: {name} (가능: {', '.join(SOURCES)})")
    return SOURCES[name]()
