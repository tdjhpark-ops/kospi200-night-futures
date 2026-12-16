"""시세 데이터 소스 어댑터.

새 데이터 제공처를 붙일 때는 Source를 상속한 클래스를 하나 만들고
SOURCES에 등록한 뒤 config.json의 source.name만 바꾸면 됩니다.
다른 사이트 화면을 긁어오는(스크래핑) 어댑터는 만들지 않습니다.
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass
from datetime import datetime, timezone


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
    "K200F": 765.45, "NQ": 25730.0, "ES": 6890.0, "EWY": 119.3, "VIX": 18.4,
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


SOURCES = {"mock": MockSource, "yahoo": YahooSource}


def get_source(name: str) -> Source:
    if name not in SOURCES:
        raise ValueError(f"알 수 없는 데이터 소스: {name} (가능: {', '.join(SOURCES)})")
    return SOURCES[name]()
