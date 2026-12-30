"""추정가 계산 · 정합성 검사 · 결과 저장.

흐름 (refresh 한 번):
  1) 시각 판단  : 지금이 야간장인지, 어느 세션(날짜)인지
  2) 기준가 확보: 15:45(주간 종료) 시점의 각 지표 가격과 코스피200 선물 종가
  3) 시세 수집  : 소스 어댑터에서 지표·관심종목 시세
  4) 검사       : 신선도, 이상 등락, 가중치 누락, 급변, 변동성 범위 등
  5) 계산       : 추정가, 기여도, 목표가
  6) 저장       : 검사를 통과한 경우에만 공개용 JSON 갱신 (실패 시 직전 값 유지)
"""
from __future__ import annotations

import json
import math
import os
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from . import accuracy
from .sources import Quote, Source

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "web" / "data"
STATE = ROOT / "data" / "state.json"


# ---------------------------------------------------------------- 공통
def _hm(s: str) -> time:
    h, m = s.split(":")
    return time(int(h), int(m))


def write_json(path: Path, obj) -> None:
    """반쯤 쓰인 파일을 웹이 읽지 않도록 임시 파일에 쓰고 교체."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return default


@dataclass
class Check:
    id: str
    level: str      # ok | info | warn | error
    msg: str


@dataclass
class Report:
    checks: list[Check] = field(default_factory=list)

    def add(self, id, level, msg):
        self.checks.append(Check(id, level, msg))

    @property
    def ok(self) -> bool:
        return not any(c.level == "error" for c in self.checks)

    def as_list(self):
        return [c.__dict__ for c in self.checks]


# ---------------------------------------------------------------- 1) 시각
@dataclass
class Clock:
    now: datetime           # 현지(KST) aware
    session: str            # 야간 세션 날짜 YYYY-MM-DD (18:00 시작일)
    in_night: bool
    minute: int             # 세션 시작(18:00)부터 지난 분, 0~720
    after_day_close: bool   # 오늘 15:45 이후 ~ 다음날 06:00 (기준가 유효 구간)


def _tz(name: str):
    try:
        return ZoneInfo(name)
    except Exception:  # 윈도우에 시간대 DB(tzdata)가 없을 때: 한국은 서머타임이 없어 +09:00 고정
        return timezone(timedelta(hours=9))


def clock(cfg, now: datetime | None = None) -> Clock:
    tz = _tz(cfg["timezone"])
    now = (now or datetime.now(timezone.utc)).astimezone(tz)
    s = cfg["session"]
    o, c, dc = _hm(s["night_open"]), _hm(s["night_close"]), _hm(s["day_close"])
    start_day = now.date() if now.time() >= c else now.date() - timedelta(days=1)
    start = datetime.combine(start_day, o, tz)
    minute = int((now - start).total_seconds() // 60)
    # 세션 시작일이 평일(월~금)이고 휴장일이 아니며 18:00~06:00 안일 때만 야간장
    holidays = set(read_json(ROOT / "data" / "holidays.json", []))
    in_night = (0 <= minute <= 720 and start_day.weekday() < 5
                and start_day.isoformat() not in holidays)
    after_dc = now.time() >= dc or now.time() < c
    return Clock(now, start_day.isoformat(), in_night, max(0, min(minute, 720)), after_dc)


# ---------------------------------------------------------------- 2) 기준가
def ensure_anchor(cfg, ck: Clock, state: dict, quotes: dict[str, Quote], rep: Report) -> dict:
    """세션별 기준가. 15:45 이후 첫 갱신 때 저장. 없으면 직전 종가로 대체(경고)."""
    a = state.get("anchor")
    if a and a.get("session") == ck.session:
        rep.add("anchor", "ok", f"기준가 사용 ({a['captured_at'][11:16]} 저장)")
        return a
    syms = [i["symbol"] for i in cfg["indicators"]] + [cfg["target"]["symbol"]]
    if ck.after_day_close and not ck.in_night:
        prices = {s: quotes[s].price for s in syms if s in quotes}
        level, note = "ok", "주간 종료 후 기준가 새로 저장"
    else:
        prices = {s: quotes[s].prev_close for s in syms if s in quotes}
        level, note = "warn", "15:45 기준가가 없어 각 시장 직전 종가로 대체 (정확도 낮음)"
    t = cfg["target"]["symbol"]
    if "base_value" in cfg["target"]:
        prices[t] = float(cfg["target"]["base_value"])     # 상대 지수 모드: 거래소 시세 없이 기준값(예: 100)에서 시작
    if t not in prices:
        rep.add("anchor", "error", "코스피200 선물 주간 종가를 가져오지 못함")
        return {}
    a = {"session": ck.session, "captured_at": ck.now.isoformat(), "prices": prices}
    state["anchor"] = a
    rep.add("anchor", level, note)
    return a


# ---------------------------------------------------------------- 4~5) 검사 + 계산
def estimate(cfg, ck: Clock, anchor: dict, quotes: dict[str, Quote], rep: Report):
    base = anchor["prices"][cfg["target"]["symbol"]]
    used_w, total_w, ret, contrib = 0.0, 0.0, 0.0, []
    waiting, hard = [], 0          # waiting: 장이 아직 안 열려 시세가 멈춘 지표 / hard: 그 밖의 이유로 빠진 지표 수
    for ind in cfg["indicators"]:
        s, w = ind["symbol"], ind["weight"]
        total_w += abs(w)
        q, ap = quotes.get(s), anchor["prices"].get(s)
        if q is None or ap is None:
            rep.add(f"src:{s}", "info" if ind.get("optional") else "warn", f"{ind['name']} 시세 없음 → 제외")
            hard += 0 if ind.get("optional") else 1
            continue
        age = (ck.now - q.ts).total_seconds() / 60
        if age > ind["max_age_min"]:
            if ind.get("wait_when_stale"):
                waiting.append(ind["name"])
                rep.add(f"fresh:{s}", "info", f"{ind['name']} 시세 대기 중 ({age:.0f}분 전 마지막 거래) → 제외")
            else:
                hard += 1
                rep.add(f"fresh:{s}", "warn", f"{ind['name']} 시세가 {age:.0f}분 지남 → 제외")
            continue
        r = (q.price / ap - 1) * 100
        if not math.isfinite(r) or abs(r) > ind["max_abs_pct"]:
            rep.add(f"range:{s}", "warn", f"{ind['name']} 등락 {r:+.2f}% 비정상 → 제외")
            hard += 1
            continue
        used_w += abs(w)
        ret += w * r
        contrib.append({"symbol": s, "name": ind["name"], "weight": w, "pct": round(r, 3),
                        "points": round(base * w * r / 100, 2)})
    missing = 1 - used_w / total_w if total_w else 1
    if missing > cfg["checks"]["max_weight_missing"] and waiting and not hard:
        # 미국 시세가 아직 안 나오는 시간(프리마켓 전)·휴장: 오류가 아니라 '대기'. 값은 공개하지 않는다.
        rep.add("coverage", "info", f"미국 시세 대기 중({', '.join(waiting)}) → 추정 보류, 시세가 나오면 자동 재개")
        return None, contrib
    if missing > cfg["checks"]["max_weight_missing"]:
        rep.add("coverage", "error", f"반영 가능한 지표 비중 {(1 - missing) * 100:.0f}% → 추정 보류")
        return None, contrib
    # 빠진 지표가 있으면 남은 가중치 비율로 보정
    if used_w and used_w < total_w:
        scale = total_w / used_w
        ret *= scale
        for c in contrib:
            c["points"] = round(c["points"] * scale, 2)
        rep.add("coverage", "warn", f"지표 비중 {used_w / total_w * 100:.0f}%만 반영 (비율 보정)")
    else:
        rep.add("coverage", "ok", "모든 지표 반영")
    est = base * (1 + ret / 100)
    if not (math.isfinite(est) and est > 0):
        rep.add("sanity", "error", "추정가 계산 오류")
        return None, contrib
    return est, contrib


def realized_vol(closes: list[float]) -> float:
    rets = [math.log(b / a) for a, b in zip(closes, closes[1:]) if a > 0 and b > 0]
    if len(rets) < 2:
        return float("nan")
    m = sum(rets) / len(rets)
    var = sum((r - m) ** 2 for r in rets) / (len(rets) - 1)
    return math.sqrt(var) * math.sqrt(252) * 100


def targets(cfg, open_px: float, rv: float):
    sd = open_px * rv / 100 / math.sqrt(252)
    out = []
    for i, k in reversed(list(enumerate(cfg["targets"]["multipliers"], 1))):
        out.append({"name": f"상승 {i}차", "side": "up", "value": round(open_px + k * sd, 2)})
    out.append({"name": "시가", "side": "open", "value": round(open_px, 2)})
    for i, k in enumerate(cfg["targets"]["multipliers"], 1):
        out.append({"name": f"하락 {i}차", "side": "down", "value": round(open_px - k * sd, 2)})
    return out


# ---------------------------------------------------------------- 전체 실행
def refresh(cfg: dict, src: Source, now: datetime | None = None) -> dict:
    rep = Report()
    ck = clock(cfg, now)
    state = read_json(STATE, {})
    series = read_json(DATA / "series.json", {"session": None, "points": []})
    latest = read_json(DATA / "latest.json", {})

    syms = sorted({i["symbol"] for i in cfg["indicators"]} | {w["symbol"] for w in cfg["watchlist"]}
                  | {cfg["target"]["symbol"]})
    try:
        quotes = src.quotes(syms)
    except Exception as e:  # 소스 전체 장애
        rep.add("source", "error", f"데이터 소스 오류: {e}")
        quotes = {}
    if quotes:
        rep.add("source", "ok", f"{src.name}: {len(quotes)}/{len(syms)}개 시세 수신")

    rep.add("session", "ok" if ck.in_night else "info",
            f"{ck.session} 야간장 " + (f"진행 중 ({ck.minute}분째)" if ck.in_night else "아님 — 새 점 추가 안 함"))

    anchor = ensure_anchor(cfg, ck, state, quotes, rep) if quotes else {}
    est, contrib = (estimate(cfg, ck, anchor, quotes, rep) if anchor else (None, []))

    # 세션이 바뀌면 차트 초기화
    if series.get("session") != ck.session:
        series = {"session": ck.session, "points": []}
        state.pop("open", None)

    if est is not None and series["points"]:
        prev = series["points"][-1][1]
        jump = abs(est / prev - 1) * 100
        if jump > cfg["checks"]["max_estimate_jump_pct"]:
            rep.add("jump", "error", f"직전 대비 {jump:.2f}% 급변 → 이번 값 보류(데이터 확인 필요)")
            est = None
        else:
            rep.add("jump", "ok", f"직전 대비 {jump:.2f}% 변화")

    # 목표가 (시가 = 세션 첫 추정가)
    if est is not None and ck.in_night and "open" not in state and not cfg["targets"].get("open_at_base"):
        state["open"] = {"session": ck.session, "value": round(est, 2)}
    open_px = (state.get("open") or {}).get("value") or (anchor.get("prices", {}).get(cfg["target"]["symbol"]))
    rv = state.get("rv", {}).get("value")
    if "fixed_rv" in cfg["targets"]:
        rv = float(cfg["targets"]["fixed_rv"])
    elif state.get("rv", {}).get("session") != ck.session:
        try:
            rv_new = realized_vol(src.daily_closes(cfg["target"]["symbol"], cfg["targets"]["rv_days"]))
        except Exception:
            rv_new = float("nan")
        c = cfg["checks"]
        if math.isfinite(rv_new) and c["min_rv"] <= rv_new <= c["max_rv"]:
            state["rv"] = {"session": ck.session, "value": round(rv_new, 2)}
            rv = rv_new
            rep.add("rv", "ok", f"실현변동성 {rv_new:.2f} 계산")
        else:
            rep.add("rv", "warn", "실현변동성 계산 불가/범위 밖 → 직전 값 사용" if rv else "실현변동성 없음 → 목표가 생략")
    tg = targets(cfg, open_px, rv) if (open_px and rv) else latest.get("targets", [])

    published = False
    if rep.ok and est is not None:
        if ck.in_night:
            pts = series["points"]
            if pts and pts[-1][0] == ck.minute:
                pts[-1] = [ck.minute, round(est, 2)]      # 같은 분이면 교체
            elif not pts or pts[-1][0] < ck.minute:
                pts.append([ck.minute, round(est, 2)])
            else:
                rep.add("order", "error", "시각이 거꾸로 감 → 저장 안 함")
        if rep.ok:
            published = True
            base_t = anchor.get("prices", {}).get(cfg["target"]["symbol"])
            if ck.in_night and base_t:
                try:   # 사후 오차 집계용 (실패해도 갱신에는 영향 없음)
                    accuracy.record_estimate(STATE.parent / "estimates.json", ck.session, (est / base_t - 1) * 100)
                except OSError:
                    pass

    vals = [p[1] for p in series["points"]]
    watch = []
    for w in cfg["watchlist"]:
        if w["symbol"] == cfg["target"]["symbol"]:
            if est is None and not vals:
                continue
            px = est if est is not None else vals[-1]
            base = anchor.get("prices", {}).get(w["symbol"]) if anchor else None
            pct = (px / base - 1) * 100 if base else 0
        else:
            q = quotes.get(w["symbol"])
            if not q:
                continue
            px, pct = q.price, q.pct
        watch.append({**w, "price": round(px, 6), "pct": round(pct, 3)})

    out = {
        "updated_at": ck.now.isoformat(timespec="seconds"),
        "session": ck.session,
        "in_night": ck.in_night,
        "minute": ck.minute,
        "status": "ok" if published else ("hold" if rep.ok else "error"),
        "source": src.name,
        "estimate": round(est, 2) if est is not None else (latest.get("estimate")),
        "base_close": anchor.get("prices", {}).get(cfg["target"]["symbol"]) if anchor else None,
        "open": open_px,
        "high": max(vals) if vals else None,
        "low": min(vals) if vals else None,
        "rv": rv,
        "targets": tg,
        "contrib": contrib,
        "watchlist": watch or latest.get("watchlist", []),
        "checks": rep.as_list(),
    }
    if published or not latest:
        write_json(DATA / "series.json", series)
        write_json(DATA / "latest.json", out)
    else:
        # 공개 값은 유지하고 검사 결과만 따로 기록
        write_json(DATA / "last_check.json", out)
    write_json(STATE, state)
    return out
