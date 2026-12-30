"""어제 야간 추정을 실제 시가 갭과 비교해 오차를 쌓는다 (매일 아침 09:00 이후 실행).

  python tools\fetch_kospi200.py     # 최신 코스피200 종가·시가 받기 (공공데이터포털, 내부 연구용)
  python tools\record_actual.py      # 채점 → web/data/accuracy.json 갱신

세션 S(저녁에 시작한 날짜)의 실제 값 = 다음 거래일 시가 / S일 종가 - 1.
실제 지수값은 저장하지 않고 오차(절대값)와 방향 적중 여부만 data/accuracy_log.json 에 남긴다.
※ 코스피200 데이터는 공공데이터포털 제4유형(상업 이용 금지)이라, 집계 수치를 공개해도 되는지는 KRX에 확인 필요.
"""
import csv
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from engine import accuracy as acc  # noqa: E402


def actual_gaps(csv_path: Path) -> dict:
    rows = []
    with csv_path.open(encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r.get("open"):
                rows.append((r["date"], float(r["close"]), float(r["open"])))
    rows.sort()
    return {d1: (o2 / c1 - 1) * 100 for (d1, c1, _), (_d2, _c2, o2) in zip(rows, rows[1:]) if c1 > 0}


def main():
    src = ROOT / "data" / "history" / "KOSPI200.csv"
    if not src.exists():
        sys.exit("data\\history\\KOSPI200.csv 가 없습니다. 먼저 python tools\\fetch_kospi200.py 를 실행하세요")
    est_path, log_path = ROOT / "data" / "estimates.json", ROOT / "data" / "accuracy_log.json"
    est = acc._read(est_path, {})
    log = acc.score(est, acc._read(log_path, []), actual_gaps(src))
    acc._write(log_path, log)
    summ = acc.summarize(log)
    acc._write(ROOT / "web" / "data" / "accuracy.json", summ)
    print(f"채점된 세션 {len(log)}개 (집계 대상 최근 {summ['n']}개)")
    print("집계:", f"평균 오차 {summ['mae']}%p, 방향 {summ['hit_rate']}%" if summ["ready"] else f"집계 중 ({summ['n']}/{summ['min_n']})")


if __name__ == "__main__":
    main()
