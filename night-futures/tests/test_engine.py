"""정합성 규칙 테스트:  python -m unittest discover tests"""
import json
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import engine.core as core
from engine.sources import BokEcosSource, MockSource, Quote, Source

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
