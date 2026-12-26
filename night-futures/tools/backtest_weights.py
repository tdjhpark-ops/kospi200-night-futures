"""가중치 회귀 (순수 파이썬, 추가 설치 없음).

  python tools/fetch_history.py            → data/history/*.csv 저장 (Twelve Data 키 필요)
  python tools/backtest_weights.py          → 회귀 결과 출력 (config.json은 자동으로 바꾸지 않음)

각 CSV: date,close  (오름차순). 정답 데이터는 K200F.csv(직접 준비) 또는 KODEX200.csv(fetch_history가 저장, 내부 연구용).
정렬 규칙: 한국 날짜 D의 등락률(전일 종가→당일 종가)을, D보다 앞선 가장 가까운 미국 거래일의 등락률로 설명.
"""
from __future__ import annotations

import csv
import sys
from pathlib import Path

HIST = Path(__file__).resolve().parent.parent / "data" / "history"
FEATURES = ["QQQ", "SPY", "EWY", "USDKRW", "SMH"]   # SMH=미국 반도체 ETF (코스피200은 반도체 비중이 큼). 파일이 없으면 자동 제외


def load(path: Path) -> list[tuple[str, float]]:
    with path.open(encoding="utf-8") as f:
        return [(r["date"], float(r["close"])) for r in csv.DictReader(f) if r.get("close")]


def load_open(path: Path) -> dict:
    with path.open(encoding="utf-8") as f:
        return {r["date"]: float(r["open"]) for r in csv.DictReader(f) if r.get("open")}


def gap_returns(target, opens):
    """시가 갭 = 당일 시가 / 전일 종가 - 1 (%). 미국장이 만든 '밤사이 변화'에 해당하며 장중 변동이 섞이지 않음."""
    out = {}
    for (_, pc), (d, _c) in zip(target, target[1:]):
        o = opens.get(d)
        if o and pc > 0:
            out[d] = (o / pc - 1) * 100
    return out


def returns(series):
    return {d: (c / p - 1) * 100 for (_, p), (d, c) in zip(series, series[1:]) if p > 0}


def build_rows(target, feats, strict=True, ty=None):
    """target: [(date, close)], feats: {sym: [(date, close)]} → (X, y, dates). ty를 주면 정답 등락률로 그대로 사용."""
    ty = ty if ty is not None else returns(target)
    fr = {s: returns(v) for s, v in feats.items()}
    X, y, dates = [], [], []
    for d, r in sorted(ty.items()):
        row = []
        for s in feats:
            prior = [k for k in fr[s] if (k < d if strict else k <= d)]
            row.append(fr[s][max(prior)] if prior else None)
        if None in row:
            continue
        X.append(row); y.append(r); dates.append(d)
    return X, y, dates


RIDGE = 0.05   # QQQ·SPY처럼 거의 같은 지표가 +큰값/-큰값으로 서로 상쇄하는 것을 막는 규제 (평균 대각값 대비 비율)


def ols(X, y, ridge=0.0):
    """절편 없는 최소제곱 (정규방정식 + 가우스 소거). ridge>0이면 능형 규제. 반환: 계수 리스트."""
    n = len(X[0])
    A = [[sum(r[i] * r[j] for r in X) for j in range(n)] + [sum(r[i] * v for r, v in zip(X, y))] for i in range(n)]
    if ridge:
        lam = ridge * sum(A[i][i] for i in range(n)) / n
        for i in range(n):
            A[i][i] += lam
    for i in range(n):
        piv = max(range(i, n), key=lambda k: abs(A[k][i]))
        if abs(A[piv][i]) < 1e-12:
            raise ValueError("특이 행렬: 지표들이 서로 너무 비슷하거나 데이터가 부족합니다")
        A[i], A[piv] = A[piv], A[i]
        for k in range(n):
            if k != i:
                f = A[k][i] / A[i][i]
                A[k] = [a - f * b for a, b in zip(A[k], A[i])]
    return [A[i][n] / A[i][i] for i in range(n)]


def evaluate(X, y, w):
    pred = [sum(a * b for a, b in zip(r, w)) for r in X]
    mae = sum(abs(p - v) for p, v in zip(pred, y)) / len(y)
    base = sum(abs(v) for v in y) / len(y)   # 아무것도 안 맞췄을 때(0 예측)의 오차
    return mae, base


def extra_metrics(X, y, w):
    """방향 적중률(부호 일치)과 오차 중앙값 — 큰 이상치에 덜 흔들리는 지표."""
    pred = [sum(a * b for a, b in zip(r, w)) for r in X]
    hits = sum(1 for p, v in zip(pred, y) if p * v > 0) / len(y)
    errs = sorted(abs(p - v) for p, v in zip(pred, y))
    base = sorted(abs(v) for v in y)
    mid = lambda xs: xs[len(xs) // 2] if len(xs) % 2 else (xs[len(xs) // 2 - 1] + xs[len(xs) // 2]) / 2
    return hits, mid(errs), mid(base)


TARGET_FILES = ["K200F.csv", "KOSPI200.csv", "KODEX200.csv"]   # 선물 > 지수(공공데이터) > ETF 순, 모두 내부 연구용


def pick_target(hist: Path):
    for name in TARGET_FILES:
        if (hist / name).exists():
            return hist / name
    return None


def corr(a, b):
    n = len(a)
    ma, mb = sum(a) / n, sum(b) / n
    va = sum((x - ma) ** 2 for x in a)
    vb = sum((x - mb) ** 2 for x in b)
    return sum((x - ma) * (y - mb) for x, y in zip(a, b)) / ((va * vb) ** 0.5) if va and vb else float("nan")


def diagnose(target, feats, ty_override=None):
    """데이터·정렬이 맞는지, 어떤 조합이 나은지 확인용 진단 출력."""
    print("--- 진단 ---")
    ty_map = ty_override if ty_override is not None else returns(target)
    ty = list(ty_map.values())
    print(f"정답 등락률: 평균절대 {sum(abs(v) for v in ty) / len(ty):.2f}%, 최대 {max(ty):+.1f}% / 최소 {min(ty):+.1f}%, "
          f"|5%| 초과 {sum(abs(v) > 5 for v in ty)}일")
    big = sorted(zip(list(ty_map.keys()), ty), key=lambda t: -abs(t[1]))[:5]
    closes = dict(target)
    print("가장 큰 등락 5일: " + ", ".join(f"{d} {r:+.1f}%(종가 {closes[d]:.2f})" for d, r in big))
    print(f"정답 데이터 행 {len(target)}개, 날짜 중복 {len(target) - len(set(d for d, _ in target))}건")
    fr = {n: returns(v) for n, v in feats.items()}
    print("큰 등락일의 직전 미국 거래일 등락 (같은 방향·비슷한 크기면 실제 시장 움직임일 가능성):")
    for d, r in big:
        parts = []
        for n in feats:
            prior = [k for k in fr[n] if k < d]
            parts.append(f"{n} {fr[n][max(prior)]:+.1f}%" if prior else f"{n} -")
        print(f"  {d} 코스피200 {r:+.1f}% ← " + ", ".join(parts))
    for strict, label in ((True, "직전 미국 거래일(정상)"), (False, "같은 날짜 미국(비교용)")):
        X, y, _ = build_rows(target, feats, strict, ty_map)
        cs = ", ".join(f"{s} {corr([r[i] for r in X], y):+.2f}" for i, s in enumerate(feats))
        print(f"상관계수 [{label}]: {cs}")
    names = list(feats)
    combos = [names, [n for n in names if n != "SPY"], ["QQQ", "EWY", "USDKRW"], ["QQQ", "SMH", "EWY", "USDKRW"], ["SMH", "EWY", "USDKRW"], ["SMH"], ["QQQ", "USDKRW"], ["EWY"], ["QQQ"], ["USDKRW"]]
    seen = set()
    print("조합별 검증 오차 (낮을수록 좋음, 기준=예측 안 함)")
    for c in combos:
        c = [n for n in c if n in feats]
        if not c or tuple(c) in seen:
            continue
        seen.add(tuple(c))
        X, y, _ = build_rows(target, {n: feats[n] for n in c}, True, ty_map)
        cut = int(len(y) * 0.7)
        try:
            w = ols(X[:cut], y[:cut], RIDGE)
        except ValueError:
            continue
        mae, base = evaluate(X[cut:], y[cut:], w)
        hits, _, _ = extra_metrics(X[cut:], y[cut:], w)
        print(f"  {'+'.join(c):22s} 검증 {mae:.3f}%p  (기준 {base:.3f}%p)  방향 {hits * 100:.0f}%  가중치 " + " ".join(f"{v:+.2f}" for v in w))


def main():
    tp = pick_target(HIST)
    if tp is None:
        sys.exit("data/history/ 에 K200F.csv 또는 KODEX200.csv 가 없습니다 (python tools/fetch_history.py 먼저 실행)")
    print(f"정답 데이터: {tp.name}")
    target = load(tp)
    feats = {s: load(HIST / f"{s}.csv") for s in FEATURES if (HIST / f"{s}.csv").exists()}
    ty = None
    if "--gap" in sys.argv:
        opens = load_open(tp)
        if not opens:
            sys.exit("CSV에 open(시가) 열이 없습니다. python tools\\fetch_kospi200.py 를 다시 실행하세요")
        ty = gap_returns(target, opens)
        print("정답 = 시가 갭 (당일 시가 / 전일 종가 - 1)")
    X, y, dates = build_rows(target, feats, True, ty)
    if len(y) < 60:
        sys.exit(f"표본 {len(y)}개 — 최소 60거래일 이상 필요합니다")
    cut = int(len(y) * 0.7)                       # 앞 70% 학습, 뒤 30% 검증(과적합 확인)
    w = ols(X[:cut], y[:cut], RIDGE)
    print(f"표본 {len(y)}개 ({dates[0]} ~ {dates[-1]}), 학습 {cut} / 검증 {len(y) - cut}")
    for s, c in zip(feats, w):
        print(f"  {s:7s} 가중치 {c:+.3f}")
    for name, sl in (("학습", slice(0, cut)), ("검증", slice(cut, None))):
        mae, base = evaluate(X[sl], y[sl], w)
        print(f"  {name} 평균절대오차 {mae:.3f}%p  (예측 안 했을 때 {base:.3f}%p)")
        hits, med, mbase = extra_metrics(X[sl], y[sl], w)
        print(f"       방향 적중률 {hits * 100:.0f}%  (찍기 50%), 오차 중앙값 {med:.3f}%p  (예측 안 했을 때 {mbase:.3f}%p)")
    if "--diag" in sys.argv:
        diagnose(target, feats, ty)
    print("※ 결과를 보고 config.json의 weight를 직접 수정하세요. 검증 오차가 학습보다 크게 나쁘면 채택하지 마세요.")


if __name__ == "__main__":
    main()
