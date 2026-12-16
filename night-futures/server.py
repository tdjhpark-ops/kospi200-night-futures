"""사이트 서버 (추가 설치 없이 파이썬만으로 실행)

  python server.py            → http://localhost:8000          (사이트)
                                http://localhost:8000/?admin=1  (관리자: 갱신 버튼)
  python server.py --auto     → 위 + 야간장 동안 자동 갱신

갱신 버튼은 관리자 비밀번호(.env 파일의 ADMIN_TOKEN)가 맞아야 동작합니다.
"""
import json
import os
import sys
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from refresh import run_once

ROOT = Path(__file__).resolve().parent
WEB = ROOT / "web"
LOCK = threading.Lock()


def load_env():
    p = ROOT / ".env"
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=str(WEB), **kw)

    def end_headers(self):
        if self.path.startswith("/data/"):
            self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def _json(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if self.path != "/api/refresh":
            return self._json(404, {"error": "not found"})
        token = os.environ.get("ADMIN_TOKEN", "")
        if not token or self.headers.get("X-Admin-Token") != token:
            return self._json(403, {"error": "관리자 비밀번호가 맞지 않습니다"})
        if not LOCK.acquire(blocking=False):
            return self._json(409, {"error": "이미 갱신 중입니다"})
        try:
            out = run_once(verbose=True)
            return self._json(200, out)
        except Exception as e:
            return self._json(500, {"error": str(e)})
        finally:
            LOCK.release()

    def log_message(self, fmt, *args):
        if "/data/" not in (args[0] if args else ""):
            super().log_message(fmt, *args)


def auto_loop():
    cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    while True:
        with LOCK:
            try:
                run_once(verbose=True)
            except Exception as e:
                print("자동 갱신 실패:", e)
        time.sleep(cfg.get("auto_refresh_sec", 60))


if __name__ == "__main__":
    load_env()
    port = int(os.environ.get("PORT", "8000"))
    if not os.environ.get("ADMIN_TOKEN"):
        print("※ .env에 ADMIN_TOKEN이 없어 갱신 버튼이 잠겨 있습니다 (.env.example 참고)")
    if "--auto" in sys.argv:
        threading.Thread(target=auto_loop, daemon=True).start()
        print("자동 갱신 켜짐")
    print(f"사이트: http://localhost:{port}   관리자: http://localhost:{port}/?admin=1")
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()
