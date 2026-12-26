@echo off
chcp 65001 >nul
cd /d %~dp0
echo 데이터를 받고 백테스트를 돌립니다. 1~2분 걸립니다...
set PYTHONIOENCODING=utf-8
(
  echo ===== fetch_history =====
  python tools\fetch_history.py
  echo.
  echo ===== fetch_kospi200 =====
  python tools\fetch_kospi200.py
  echo.
  echo ===== backtest --gap --diag =====
  python tools\backtest_weights.py --gap --diag
) > research_result.txt 2>&1
echo.
echo 끝났습니다. research_result.txt 파일을 메모장으로 열어 내용을 복사해서 보내주세요. (키는 들어 있지 않습니다)
notepad research_result.txt
pause
