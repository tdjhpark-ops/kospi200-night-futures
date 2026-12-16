@echo off
chcp 65001 >nul
cd /d %~dp0
if not exist .env copy .env.example .env >nul
echo 사이트를 켭니다. 이 창을 닫으면 사이트도 꺼집니다.
start "" http://localhost:8000/?admin=1
python server.py --auto
if errorlevel 1 (
  echo.
  echo 파이썬이 설치되어 있지 않은 것 같아요. python.org 에서 설치 후 다시 실행하세요.
  pause
)
