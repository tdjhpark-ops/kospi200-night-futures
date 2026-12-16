"""갱신 한 번 실행:  python refresh.py
자동 반복 실행:    python refresh.py --loop   (config.json의 auto_refresh_sec 간격)
"""
import json
import sys
import time
from pathlib import Path

from engine.core import refresh
from engine.sources import get_source

ROOT = Path(__file__).resolve().parent
ICON = {"ok": "✔", "info": "·", "warn": "!", "error": "✖"}


def run_once(verbose=True):
    cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    out = refresh(cfg, get_source(cfg["source"]["name"]))
    if verbose:
        print(f"[{out['updated_at']}] 상태={out['status']}  추정가={out['estimate']}  소스={out['source']}")
        for c in out["checks"]:
            print(f"  {ICON.get(c['level'], '?')} {c['msg']}")
    return out


if __name__ == "__main__":
    if "--loop" in sys.argv:
        cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
        while True:
            try:
                run_once()
            except Exception as e:
                print("갱신 실패:", e)
            time.sleep(cfg.get("auto_refresh_sec", 60))
    else:
        out = run_once()
        sys.exit(0 if out["status"] != "error" else 1)
