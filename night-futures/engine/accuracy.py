"""추정 오차를 운영하면서 쌓는 모듈.

- 엔진이 세션마다 '마지막으로 공개한 추정 등락률(%)'을 data/estimates.json 에 남긴다.
- 다음 날 tools/record_actual.py 가 실제 시가 갭과 비교해 오차만 data/accuracy_log.json 에 쌓고,
  집계(평균 절대오차·방향 적중률)만 web/data/accuracy.json 으로 내보낸다. 실제 지수값은 저장·공개하지 않는다.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

KEEP = 400          # 보관 세션 수
MIN_N = 20          # 이 개수 미만이면 화면에 '집계 중'
WINDOW = 60         # 최근 N세션으로 집계


def _read(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _write(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def record_estimate(path: Path, session: str, pct: float) -> None:
    """세션의 최신 추정 등락률(%) 기록. 같은 세션이면 덮어써서 마지막 값이 남는다."""
    d = _read(path, {})
    d[session] = round(pct, 4)
    for k in sorted(d)[:-KEEP]:
        d.pop(k)
    _write(path, d)


def score(estimates: dict, log: list, actual_gaps: dict) -> list:
    """아직 채점 안 된 세션을 실제 시가 갭(%)과 비교. actual_gaps: {세션(날짜): 실제 갭 %}. 새 log 반환."""
    done = {r["session"] for r in log}
    out = list(log)
    for sess in sorted(estimates):
        if sess in done or sess not in actual_gaps:
            continue
        est, act = estimates[sess], actual_gaps[sess]
        out.append({"session": sess, "abs_err": round(abs(est - act), 4),
                    "hit": (est > 0) == (act > 0) if est and act else None})
    return out[-KEEP:]


def summarize(log: list, now: datetime | None = None) -> dict:
    recent = log[-WINDOW:]
    n = len(recent)
    hits = [r["hit"] for r in recent if r.get("hit") is not None]
    ready = n >= MIN_N
    return {
        "n": n, "min_n": MIN_N, "ready": ready,
        "mae": round(sum(r["abs_err"] for r in recent) / n, 3) if ready else None,
        "hit_rate": round(sum(hits) / len(hits) * 100) if ready and hits else None,
        "updated_at": (now or datetime.now(timezone.utc)).isoformat(timespec="seconds"),
    }
