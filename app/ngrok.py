from __future__ import annotations

import os
import socket
import sys
import threading
import time
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
ROOT_DIR = APP_DIR.parent


def _wait_port(host: str, port: int, timeout: float = 15.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with socket.create_connection((host, port), timeout=0.3):
                return True
        except OSError:
            time.sleep(0.1)
    return False


def main() -> None:
    try:
        from dotenv import load_dotenv

        # Same precedence as app/Agent/config.py: shell variables win, then the
        # project-local app/.env, then the workspace .env. Loading only the
        # workspace file made a token stored in app/.env invisible here.
        load_dotenv(APP_DIR / ".env", override=False)
        load_dotenv(ROOT_DIR / ".env", override=False)
    except ImportError:
        pass

    port = int(os.environ.get("PORT", "8081"))
    token = os.environ.get("NGROK_AUTHTOKEN", "").strip()
    if not token:
        searched = " hoặc ".join(
            str(path / ".env") for path in (APP_DIR, ROOT_DIR)
        )
        sys.exit(
            "Thiếu NGROK_AUTHTOKEN.\n"
            "  Lấy token: https://dashboard.ngrok.com/get-started/your-authtoken\n"
            f"  Thêm NGROK_AUTHTOKEN=<token> vào {searched}"
        )

    from pyngrok import conf, ngrok
    import uvicorn

    conf.get_default().auth_token = token

    def run_server() -> None:
        uvicorn.run(
            "app.api:app",
            host="127.0.0.1",
            port=port,
        )

    thread = threading.Thread(target=run_server, daemon=True)
    thread.start()

    if not _wait_port("127.0.0.1", port):
        sys.exit(f"API không lắng nghe được trên 127.0.0.1:{port} sau khi khởi động.")

    try:
        tunnel = ngrok.connect(port, proto="http")
    except OSError as exc:
        if sys.platform == "win32" and getattr(exc, "winerror", None) in {193, 225}:
            sys.exit(
                "Windows Security đã chặn hoặc cách ly ngrok.exe.\n"
                f"  Binary: {conf.get_default().ngrok_path}\n"
                "  Mở Windows Security > Virus & threat protection > Protection history.\n"
                "  Chỉ cho phép file sau khi xác minh file được tải từ ngrok chính thức."
            )
        raise
    print("Ngrok public URL:", tunnel.public_url)
    print(f"Local API: http://127.0.0.1:{port}")

    try:
        thread.join()
    except KeyboardInterrupt:
        pass
    finally:
        ngrok.kill()


if __name__ == "__main__":
    main()
