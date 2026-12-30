"""정합성 규칙 테스트:  python -m unittest discover tests"""
import json
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import engine.core as core
from engine.sources import BokEcosSource, MockSource, Quote, Source, TwelveDataSource

ROOT = Path(__file__).resolve().parent.parent
CFG = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
KST = ZoneInfo("Asia/Seoul")


def kst(y, m, d, hh, mm):
    return datetime(y, m, d, hh, mm, tzinfo=KST)


class FixedSource(Source):
    name = "fixed"

    def __init__(self, prices, ts, prev=None):
        self.prices, self.ts, self.prev = prices, ts, prev or prices

    def quotes(self, symbols):
        return {s: Quote(s, p, self.prev[s], self.ts.astimezone(timezone.utc), self.name)
                for s, p in self.prices.items() if s in symbols}

    def daily_closes(self, symbol, days):
        return MockSource().daily_closes(symbol, days)


BASE = {"K200F": 765.45, "NQ": 25000.0, "ES": 6800.0, "USDKRW": 1350.0, "EWY": 120.0}


class EngineTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        core.DATA = self.tmp / "web" / "data"
        core.STATE = self.tmp / "state.json"

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def run_at(self, when, prices, prev=None):
        return core.refresh(CFG, FixedSource(prices, when, prev), now=when)

    def test_session_clock(self):
        self.assertTrue(core.clock(CFG, kst(2026, 12, 16, 23, 0)).in_night)       # 수 23:00
        self.assertTrue(core.clock(CFG, kst(2026, 12, 17, 5, 30)).in_night)       # 목 05:30 (수요일 세션)
        self.assertEqual(core.clock(CFG, kst(2026, 12, 17, 5, 30)).session, "2026-12-16")
        self.assertFalse(core.clock(CFG, kst(2026, 12, 16, 12, 0)).in_night)      # 낮
        self.assertFalse(core.clock(CFG, kst(2026, 12, 19, 23, 0)).in_night)      # 토요일 밤
        self.assertTrue(core.clock(CFG, kst(2026, 12, 19, 5, 0)).in_night)        # 토 새벽 = 금요일 세션

    def test_anchor_then_estimate_moves_with_indicators(self):
        self.run_at(kst(2026, 12, 16, 16, 0), BASE)                               # 15:45 이후 기준가 저장
        up = dict(BASE, NQ=25000 * 1.01, ES=6800 * 1.01)
        out = self.run_at(kst(2026, 12, 16, 19, 0), up)
        self.assertEqual(out["status"], "ok")
        self.assertGreater(out["estimate"], 765.45)
        expected = 765.45 * (1 + (0.48 + 0.30) * 1.0 / 100)
        self.assertAlmostEqual(out["estimate"], expected, places=2)

    def test_stale_and_abnormal_quotes_are_excluded(self):
        self.run_at(kst(2026, 12, 16, 16, 0), BASE)
        bad = dict(BASE, ES=6800 * 1.5)                                           # +50% 이상치
        out = self.run_at(kst(2026, 12, 16, 19, 0), bad)
        ids = {c["id"]: c["level"] for c in out["checks"]}
        self.assertEqual(ids.get("range:ES"), "warn")
        self.assertEqual(out["status"], "ok")                                     # 나머지로 계산

    def test_too_many_missing_holds(self):
        self.run_at(kst(2026, 12, 16, 16, 0), BASE)
        only = {"K200F": 765.45, "USDKRW": 1350.0}
        out = self.run_at(kst(2026, 12, 16, 19, 0), only)
        self.assertNotEqual(out["status"], "ok")

    def test_jump_is_held_and_public_value_kept(self):
        self.run_at(kst(2026, 12, 16, 16, 0), BASE)
        first = self.run_at(kst(2026, 12, 16, 19, 0), BASE)
        crash = dict(BASE, NQ=25000 * 0.95, ES=6800 * 0.95)                       # -5% 한 번에
        out = self.run_at(kst(2026, 12, 16, 19, 1), crash)
        self.assertEqual(out["status"], "error")
        latest = json.loads((core.DATA / "latest.json").read_text(encoding="utf-8"))
        self.assertEqual(latest["estimate"], first["estimate"])                   # 공개 값 유지

    def test_same_minute_replaces_point(self):
        self.run_at(kst(2026, 12, 16, 16, 0), BASE)
        self.run_at(kst(2026, 12, 16, 19, 0), BASE)
        self.run_at(kst(2026, 12, 16, 19, 0) + timedelta(seconds=30), BASE)
        pts = json.loads((core.DATA / "series.json").read_text(encoding="utf-8"))["points"]
        self.assertEqual(len(pts), 1)

    def test_targets_symmetric(self):
        tg = core.targets(CFG, 765.4, 22.93)
        up1 = next(t for t in tg if t["name"] == "상승 1차")["value"]
        dn1 = next(t for t in tg if t["name"] == "하락 1차")["value"]
        self.assertAlmostEqual(up1 - 765.4, 765.4 - dn1, places=1)
        self.assertAlmostEqual(up1 - 765.4, 765.4 * 0.2293 / 252 ** 0.5, places=1)


if __name__ == "__main__":
    unittest.main()


class BokEcosTest(unittest.TestCase):
    ROWS = {"StatisticSearch": {"list_total_count": 3, "row": [
        {"TIME": "20261215", "DATA_VALUE": "1,350.5"},
        {"TIME": "20261216", "DATA_VALUE": "1352.0"},
        {"TIME": "20261214", "DATA_VALUE": "1349.0"},
        {"TIME": "20261213", "DATA_VALUE": "-"},
    ]}}

    def test_quote_uses_latest_and_previous_day(self):
        src = BokEcosSource(fetch=lambda url: self.ROWS, api_key="k")
        q = src.quotes(["USDKRW", "NQ"])
        self.assertEqual(set(q), {"USDKRW"})
        self.assertEqual(q["USDKRW"].price, 1352.0)
        self.assertEqual(q["USDKRW"].prev_close, 1350.5)

    def test_daily_closes_sorted_and_skips_bad_rows(self):
        src = BokEcosSource(fetch=lambda url: self.ROWS, api_key="k")
        self.assertEqual(src.daily_closes("USDKRW", 5), [1349.0, 1350.5, 1352.0])

    def test_error_response_and_missing_key(self):
        src = BokEcosSource(fetch=lambda url: {"RESULT": {"CODE": "INFO-200", "MESSAGE": "no data"}}, api_key="k")
        with self.assertRaises(RuntimeError):
            src.quotes(["USDKRW"])
        with self.assertRaises(RuntimeError):
            BokEcosSource(fetch=lambda url: self.ROWS, api_key="").quotes(["USDKRW"])

    def test_key_not_in_error_output_url_only_in_request(self):
        seen = []
        src = BokEcosSource(fetch=lambda url: seen.append(url) or self.ROWS, api_key="SECRET")
        src.quotes(["USDKRW"])
        self.assertIn("/SECRET/", seen[0])


class TwelveDataTest(unittest.TestCase):
    def fake(self, url):
        if "/quote" in url:
            return {"symbol": "QQQ", "close": "520.5", "previous_close": "518.0", "timestamp": 1766000000}
        return {"status": "ok", "values": [{"datetime": "2026-12-18", "close": "3"},
                                           {"datetime": "2026-12-17", "close": "2"},
                                           {"datetime": "2026-12-16", "close": "1"}]}

    def test_quotes_map_symbols_and_skip_unknown(self):
        q = TwelveDataSource(fetch=self.fake, api_key="k").quotes(["QQQ", "NQ"])
        self.assertEqual(set(q), {"QQQ"})
        self.assertEqual((q["QQQ"].price, q["QQQ"].prev_close), (520.5, 518.0))
        self.assertEqual(q["QQQ"].ts.tzinfo, timezone.utc)

    def test_daily_closes_oldest_first(self):
        self.assertEqual(TwelveDataSource(fetch=self.fake, api_key="k").daily_closes("QQQ", 2), [1.0, 2.0, 3.0])

    def test_api_error_drops_quote_and_missing_key_raises(self):
        err = lambda url: {"code": 429, "message": "rate limit", "status": "error"}
        self.assertEqual(TwelveDataSource(fetch=err, api_key="k").quotes(["QQQ"]), {})
        with self.assertRaises(RuntimeError):
            TwelveDataSource(fetch=err, api_key="k").daily_closes("QQQ", 2)
        with self.assertRaises(RuntimeError):
            TwelveDataSource(fetch=self.fake, api_key="").daily_closes("QQQ", 2)


class BacktestTest(unittest.TestCase):
    def test_ols_recovers_known_weights(self):
        import random
        from tools.backtest_weights import ols
        rng = random.Random(1)
        X = [[rng.gauss(0, 1), rng.gauss(0, 1)] for _ in range(200)]
        y = [0.6 * a - 0.2 * b for a, b in X]
        w = ols(X, y)
        self.assertAlmostEqual(w[0], 0.6, places=6)
        self.assertAlmostEqual(w[1], -0.2, places=6)

    def test_alignment_uses_prior_us_day(self):
        from tools.backtest_weights import build_rows
        target = [("2026-12-15", 100), ("2026-12-16", 101), ("2026-12-17", 102.01)]
        us = [("2026-12-14", 10), ("2026-12-15", 11), ("2026-12-16", 11.0)]
        X, y, dates = build_rows(target, {"QQQ": us})
        self.assertEqual(dates, ["2026-12-16", "2026-12-17"])
        self.assertAlmostEqual(X[0][0], 10.0)    # 12/16 한국장은 12/15 미국 등락(+10%)으로 설명
        self.assertAlmostEqual(X[1][0], 0.0)     # 12/17 한국장은 12/16 미국 등락(0%)

    def test_pick_target_prefers_futures_then_kodex(self):
        from tools.backtest_weights import pick_target
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d, True)
        self.assertIsNone(pick_target(d))
        (d / "KODEX200.csv").write_text("date,close\n")
        self.assertEqual(pick_target(d).name, "KODEX200.csv")
        (d / "K200F.csv").write_text("date,close\n")
        self.assertEqual(pick_target(d).name, "K200F.csv")


class TwelveDataHttpErrorTest(unittest.TestCase):
    def _fake_urlopen(self, code, body):
        import io
        import urllib.error

        def f(url, timeout=10):
            raise urllib.error.HTTPError(url, code, "x", {}, io.BytesIO(body))
        return f

    def test_http_404_with_json_body_becomes_readable_error(self):
        import urllib.request
        from unittest import mock
        body = b'{"code": 404, "message": "symbol not found on your plan", "status": "error"}'
        with mock.patch.object(urllib.request, "urlopen", self._fake_urlopen(404, body)):
            with self.assertRaises(RuntimeError) as cm:
                TwelveDataSource(api_key="SECRETKEY").daily_closes("QQQ", 2)
        self.assertIn("symbol not found", str(cm.exception))
        self.assertNotIn("SECRETKEY", str(cm.exception))

    def test_http_error_without_json_does_not_leak_url(self):
        import urllib.request
        from unittest import mock
        with mock.patch.object(urllib.request, "urlopen", self._fake_urlopen(404, b"<html>")):
            with self.assertRaises(RuntimeError) as cm:
                TwelveDataSource(api_key="SECRETKEY").daily_closes("QQQ", 2)
        self.assertIn("404", str(cm.exception))
        self.assertNotIn("SECRETKEY", str(cm.exception))


class Kospi200FetchTest(unittest.TestCase):
    BODY = {"response": {"header": {"resultCode": "00", "resultMsg": "NORMAL SERVICE."},
            "body": {"items": {"item": [{"basDt": "20261224", "clpr": "3,100.50"},
                                        {"basDt": "20261223", "clpr": "3090.25"},
                                        {"basDt": "20261222", "clpr": "-"}]}}}}

    def test_parse_sorted_and_skips_bad(self):
        from tools.fetch_kospi200 import parse
        self.assertEqual(parse(self.BODY), [("2026-12-23", 3090.25), ("2026-12-24", 3100.5)])

    def test_error_code_raises_and_key_not_in_url_error(self):
        from tools.fetch_kospi200 import fetch, parse
        with self.assertRaises(RuntimeError):
            parse({"response": {"header": {"resultCode": "30", "resultMsg": "SERVICE KEY IS NOT REGISTERED"}}})
        seen = []
        fetch("MYKEY", fetcher=lambda u: seen.append(u) or self.BODY)
        self.assertIn("idxNm=", seen[0])

    def test_pick_target_order(self):
        from tools.backtest_weights import pick_target
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d, True)
        (d / "KODEX200.csv").write_text("date,close\n")
        (d / "KOSPI200.csv").write_text("date,close\n")
        self.assertEqual(pick_target(d).name, "KOSPI200.csv")

    def test_fetch_tries_next_index_name_and_hides_key(self):
        from tools.fetch_kospi200 import _snippet, fetch
        calls = []

        def f(url):
            calls.append(url)
            if len(calls) == 1:
                raise RuntimeError("HTTP 400")
            return self.BODY
        self.assertEqual(len(fetch("K", fetcher=f)), 2)
        self.assertEqual(len(calls), 2)
        self.assertNotIn("SECRET", _snippet(b"bad key SECRET here", "http://x/?serviceKey=SECRET"))

    def test_unknown_fields_are_reported(self):
        from tools.fetch_kospi200 import parse
        body = {"response": {"header": {"resultCode": "00"},
                "body": {"items": {"item": [{"baseDate": "20261224", "closePrice": "1"}]}}}}
        with self.assertRaises(RuntimeError) as cm:
            parse(body)
        self.assertIn("baseDate", str(cm.exception))

    def test_encoded_key_is_normalized_once(self):
        from urllib.parse import parse_qs, urlparse
        from tools.fetch_kospi200 import fetch
        seen = []
        fetch(' "abc%2Bdef%3D%3D" ', fetcher=lambda u: seen.append(u) or self.BODY)
        self.assertEqual(parse_qs(urlparse(seen[0]).query)["serviceKey"], ["abc+def=="])

    def test_describe_key_never_prints_key(self):
        from tools.fetch_kospi200 import describe_key
        msg = describe_key(" SECRET+abc== ")
        self.assertNotIn("SECRET", msg)
        self.assertIn("공백", msg)

    def test_falls_back_to_v2_when_v3_rejects_key(self):
        from tools.fetch_kospi200 import fetch
        seen = []

        def f(url):
            seen.append(url)
            if "_V3" in url:
                raise RuntimeError("공공데이터포털 HTTP 403: SERVICE_KEY_IS_NOT_REGISTERED_ERROR")
            return self.BODY
        self.assertEqual(len(fetch("K", fetcher=f)), 2)
        self.assertTrue("_V3" in seen[0] and "_V2" in seen[-1])
        self.assertEqual(sum("_V3" in u for u in seen), 1)   # 403이면 V3의 나머지 이름은 건너뜀


class DiagTest(unittest.TestCase):
    def test_corr_and_strict_flag(self):
        from tools.backtest_weights import build_rows, corr
        self.assertAlmostEqual(corr([1, 2, 3], [2, 4, 6]), 1.0)
        self.assertAlmostEqual(corr([1, 2, 3], [3, 2, 1]), -1.0)
        target = [("2026-12-15", 100), ("2026-12-16", 101)]
        us = [("2026-12-14", 10), ("2026-12-15", 11), ("2026-12-16", 12)]
        strict, _, _ = build_rows(target, {"Q": us}, True)
        loose, _, _ = build_rows(target, {"Q": us}, False)
        self.assertAlmostEqual(strict[0][0], 10.0)     # 12/15 미국 등락
        self.assertAlmostEqual(loose[0][0], (12 / 11 - 1) * 100)  # 같은 날(12/16) 등락

    def test_exact_index_name_filter_and_one_row_per_date(self):
        from tools.fetch_kospi200 import parse
        body = {"response": {"header": {"resultCode": "00"}, "body": {"items": {"item": [
            {"idxNm": "코스피 200", "basDt": "20261224", "clpr": "700.5"},
            {"idxNm": "코스피 200 중소형주", "basDt": "20261224", "clpr": "1500"},
            {"idxNm": "코스피 200", "basDt": "20261223", "clpr": "699"}]}}}}
        self.assertEqual(parse(body, only_name="코스피200"), [("2026-12-23", 699.0), ("2026-12-24", 700.5)])
        with self.assertRaises(RuntimeError):
            parse(body, only_name="다른지수")

    def test_inspect_prints_raw_rows_around_biggest_jump(self):
        import contextlib
        import io
        from tools.fetch_kospi200 import inspect
        items = [{"idxNm": "코스피 200", "basDt": f"2026120{d}", "clpr": c, "fltRt": "0.1"}
                 for d, c in ((1, "700"), (2, "701"), (3, "840"), (4, "841"))]
        body = {"response": {"header": {"resultCode": "00"}, "body": {"items": {"item": items}}}}
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            inspect("K", fetcher=lambda u: body)
        out = buf.getvalue()
        self.assertIn("가장 크게 튄 날", out)
        self.assertIn("840", out)
        self.assertNotIn("serviceKey", out)


class GapTargetTest(unittest.TestCase):
    def test_gap_returns_use_open_over_prev_close(self):
        from tools.backtest_weights import gap_returns
        target = [("2026-12-01", 100.0), ("2026-12-02", 120.0), ("2026-12-03", 121.0)]
        g = gap_returns(target, {"2026-12-02": 101.0, "2026-12-03": 121.0})
        self.assertAlmostEqual(g["2026-12-02"], 1.0)      # 시가 101 / 전일 종가 100
        self.assertAlmostEqual(g["2026-12-03"], (121 / 120 - 1) * 100)

    def test_parse_with_open_and_missing_open(self):
        from tools.fetch_kospi200 import parse
        body = {"response": {"header": {"resultCode": "00"}, "body": {"items": {"item": [
            {"idxNm": "코스피 200", "basDt": "20261224", "clpr": "700", "mkp": "698.5"},
            {"idxNm": "코스피 200", "basDt": "20261223", "clpr": "699"}]}}}}
        self.assertEqual(parse(body, with_open=True), [("2026-12-23", 699.0, None), ("2026-12-24", 700.0, 698.5)])
        self.assertEqual(parse(body), [("2026-12-23", 699.0), ("2026-12-24", 700.0)])

    def test_build_rows_accepts_custom_target_returns(self):
        from tools.backtest_weights import build_rows
        target = [("2026-12-15", 100), ("2026-12-16", 101)]
        us = [("2026-12-14", 10), ("2026-12-15", 11)]
        X, y, d = build_rows(target, {"Q": us}, True, {"2026-12-16": 0.5})
        self.assertEqual((y, d), ([0.5], ["2026-12-16"]))


class RidgeTest(unittest.TestCase):
    def test_ridge_handles_identical_columns_and_splits_weight(self):
        import random
        from tools.backtest_weights import ols
        rng = random.Random(2)
        a = [rng.gauss(0, 1) for _ in range(100)]
        X = [[v, v] for v in a]                 # 완전히 같은 두 지표
        y = [1.0 * v for v in a]
        with self.assertRaises(ValueError):
            ols(X, y)                            # 규제 없으면 특이 행렬
        w = ols(X, y, ridge=0.05)
        self.assertAlmostEqual(w[0], w[1], places=6)    # 서로 상쇄하지 않고 나눠 가짐
        self.assertAlmostEqual(w[0] + w[1], 1.0, delta=0.1)


class ExtraMetricsTest(unittest.TestCase):
    def test_hit_rate_and_median(self):
        from tools.backtest_weights import extra_metrics
        X = [[1.0], [1.0], [-1.0], [1.0]]
        y = [1.0, -1.0, -1.0, 2.0]
        hits, med_err, med_base = extra_metrics(X, y, [1.0])
        self.assertAlmostEqual(hits, 0.75)       # 4개 중 3개 방향 일치
        self.assertAlmostEqual(med_err, 0.5)     # 오차 [0,2,0,1] 중앙값
        self.assertAlmostEqual(med_base, 1.0)


class UsEtfConfigTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        core.DATA = self.tmp / "web" / "data"
        core.STATE = self.tmp / "state.json"
        self.cfg = json.loads((ROOT / "config.us_etf.json").read_text(encoding="utf-8"))

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_base_100_estimate_follows_us_etfs_and_won(self):
        when = datetime(2026, 1, 6, 19, 0, tzinfo=ZoneInfo("Asia/Seoul"))
        prev = {"QQQ": 600.0, "SMH": 300.0, "USDKRW": 1400.0}
        # 기준가 저장(15:45 이후 첫 갱신) → 이후 ETF +1%, 원화 약세 +0.5%
        first = datetime(2026, 1, 6, 16, 0, tzinfo=ZoneInfo("Asia/Seoul"))
        core.refresh(self.cfg, FixedSource(prev, first, prev), now=first)
        up = {"QQQ": 606.0, "SMH": 303.0, "USDKRW": 1407.0}
        out = core.refresh(self.cfg, FixedSource(up, when, prev), now=when)
        self.assertEqual(out["base_close"], 100.0)
        self.assertAlmostEqual(out["estimate"], 100 * (1 + (0.23 + 0.39 - 0.41 * 0.5) / 100), places=2)
        self.assertEqual(out["status"], "ok")
        self.assertTrue(out["targets"])      # fixed_rv 로 목표가 계산됨


class PremarketGapTest(unittest.TestCase):
    """한국 18:00~미국 프리마켓 시작 전: ETF 시세가 멈춰 있으면 오류가 아니라 '대기'."""

    class Src(Source):
        name = "gap"

        def __init__(self, prices, ts_by, prev):
            self.prices, self.ts_by, self.prev = prices, ts_by, prev

        def quotes(self, symbols):
            return {s: Quote(s, p, self.prev[s], self.ts_by[s].astimezone(timezone.utc), self.name)
                    for s, p in self.prices.items() if s in symbols}

        def daily_closes(self, symbol, days):
            return MockSource().daily_closes(symbol, days)

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        core.DATA = self.tmp / "web" / "data"
        core.STATE = self.tmp / "state.json"
        self.cfg = json.loads((ROOT / "config.us_etf.json").read_text(encoding="utf-8"))
        self.kst = ZoneInfo("Asia/Seoul")

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def run_at(self, hour, minute, etf_age_min, pct):
        now = datetime(2026, 1, 6, hour, minute, tzinfo=self.kst)
        prev = {"QQQ": 600.0, "SMH": 300.0, "USDKRW": 1400.0}
        px = {"QQQ": 600.0 * (1 + pct / 100), "SMH": 300.0 * (1 + pct / 100), "USDKRW": 1400.0}
        etf_ts = now - timedelta(minutes=etf_age_min)
        return core.refresh(self.cfg, self.Src(px, {"QQQ": etf_ts, "SMH": etf_ts, "USDKRW": now}, prev), now=now)

    def test_stale_etfs_wait_without_error_then_resume(self):
        self.run_at(16, 0, 5, 0)                      # 기준가 저장
        out = self.run_at(19, 0, 600, 0)              # ETF 마지막 거래 10시간 전 = 프리마켓 전
        self.assertEqual(out["status"], "hold")        # error가 아님
        levels = {c["id"]: c["level"] for c in out["checks"]}
        self.assertEqual(levels["coverage"], "info")
        self.assertNotIn("error", levels.values())
        self.assertEqual(json.loads((core.DATA / "series.json").read_text())["points"], [])   # 점 추가 안 함
        out = self.run_at(21, 5, 2, 1.0)              # 프리마켓 시작 → 자동 재개
        self.assertEqual(out["status"], "ok")
        self.assertEqual(len(json.loads((core.DATA / "series.json").read_text())["points"]), 1)

    def test_open_is_base_when_open_at_base(self):
        self.run_at(16, 0, 5, 0)
        out = self.run_at(21, 5, 2, 1.0)
        self.assertEqual(out["open"], 100.0)

    def test_stale_without_wait_flag_still_warns_and_blocks(self):
        for i in self.cfg["indicators"]:
            i.pop("wait_when_stale", None)
        self.run_at(16, 0, 5, 0)
        out = self.run_at(19, 0, 600, 0)
        self.assertEqual(out["status"], "error")      # 기존 동작 유지: 신선도 실패 + 비중 부족 = 오류


class TwelveDataPrepostTest(unittest.TestCase):
    def test_etf_requests_prepost_and_falls_back_without_it(self):
        urls = []

        def fetch(url):
            urls.append(url)
            if "prepost" in url:
                return {"code": 400, "message": "plan", "status": "error"}
            return {"close": "10", "previous_close": "9", "timestamp": 1766000000}
        q = TwelveDataSource(fetch=fetch, api_key="k").quotes(["QQQ", "USDKRW"])
        self.assertEqual(set(q), {"QQQ", "USDKRW"})
        self.assertTrue(any("prepost=true" in u and "QQQ" in u for u in urls))
        self.assertFalse(any("prepost" in u and "USD" in u for u in urls))   # 환율에는 붙이지 않음


class AccuracyTest(unittest.TestCase):
    def test_score_summarize_and_no_double_count(self):
        from engine import accuracy as acc
        est = {f"2026-01-{d:02d}": 1.0 for d in range(1, 26)}           # 25세션, 추정 +1.0%
        gaps = {k: (0.5 if i % 5 else -0.5) for i, k in enumerate(est)}  # 5개는 방향 틀림
        log = acc.score(est, [], gaps)
        self.assertEqual(len(log), 25)
        self.assertEqual(len(acc.score(est, log, gaps)), 25)               # 같은 세션 두 번 채점 안 함
        s = acc.summarize(log)
        self.assertTrue(s["ready"])
        self.assertEqual(s["hit_rate"], 80)
        self.assertAlmostEqual(s["mae"], (20 * 0.5 + 5 * 1.5) / 25, places=3)

    def test_not_ready_below_min_and_missing_actual_skipped(self):
        from engine import accuracy as acc
        log = acc.score({"2026-01-02": 1.0, "2026-01-03": 1.0}, [], {"2026-01-02": 0.2})
        self.assertEqual(len(log), 1)
        s = acc.summarize(log)
        self.assertFalse(s["ready"])
        self.assertIsNone(s["mae"])

    def test_actual_gaps_and_engine_records_final_estimate(self):
        import csv as _csv
        from tools.record_actual import actual_gaps
        d = Path(tempfile.mkdtemp())
        p = d / "K.csv"
        p.write_text("date,close,open\n2026-01-05,100,99\n2026-01-06,102,101\n2026-01-07,103,102.0\n")
        g = actual_gaps(p)
        self.assertAlmostEqual(g["2026-01-05"], 1.0)          # 다음날 시가 101 / 오늘 종가 100
        # 엔진이 세션 추정을 기록하는지
        core.DATA = d / "web" / "data"
        core.STATE = d / "state.json"
        cfg = json.loads((ROOT / "config.us_etf.json").read_text(encoding="utf-8"))
        kst = ZoneInfo("Asia/Seoul")
        prev = {"QQQ": 600.0, "SMH": 300.0, "USDKRW": 1400.0}
        t1 = datetime(2026, 1, 6, 16, 0, tzinfo=kst)
        core.refresh(cfg, FixedSource(prev, t1, prev), now=t1)
        t2 = datetime(2026, 1, 6, 22, 0, tzinfo=kst)
        up = {"QQQ": 606.0, "SMH": 303.0, "USDKRW": 1400.0}
        core.refresh(cfg, FixedSource(up, t2, prev), now=t2)
        rec = json.loads((d / "estimates.json").read_text())
        self.assertAlmostEqual(rec["2026-01-06"], 0.62, places=2)
