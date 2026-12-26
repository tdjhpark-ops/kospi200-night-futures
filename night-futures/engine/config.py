"""설정 파일 읽기. 환경변수 NF_CONFIG 로 다른 설정 파일(예: config.us_etf.json)을 고를 수 있습니다."""
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_config() -> dict:
    name = os.environ.get("NF_CONFIG", "config.json")
    return json.loads((ROOT / name).read_text(encoding="utf-8"))
