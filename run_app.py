"""
Starts HedgeDoc and opens it in the browser.
Usage:
    python HedgeDoc/run_app.py [--port 8501] [--no-browser]
"""

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent))

import httpx
import uvicorn

from HedgeDoc.configs.app_config import config


def responds(url: str) -> bool:
    try:
        return httpx.get(url, timeout=2).status_code < 500
    except httpx.HTTPError:
        return False


def start_ollama() -> None:
    """Starts the local model server unless it already runs. OLLAMA_MODELS in .env says where models are."""
    url = (config.OLLAMA_BASE_URL or "http://127.0.0.1:11434").rstrip("/")
    if "ollama" not in (config.LLM_PROVIDER, config.EMBEDDING_PROVIDER) or responds(url):
        return
    exe = shutil.which("ollama")
    if not exe or not any(host in url for host in ("127.0.0.1", "localhost")):
        print("Chưa thấy Ollama. Hãy cài hoặc mở Ollama để HedgeDoc trả lời được.")
        return
    print("Đang mở Ollama...")
    subprocess.Popen(
        [exe, "serve"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
    )
    for _ in range(20):
        if responds(url):
            return
        time.sleep(0.5)


def forget_leftovers() -> None:
    """A file being added is in the temporary folder, unencrypted, and stays there if HedgeDoc is closed meanwhile."""
    for folder in Path(tempfile.gettempdir()).glob("hedgedoc_*"):
        if folder.is_dir() and time.time() - folder.stat().st_mtime > 3600:  # not of another HedgeDoc at work
            shutil.rmtree(folder, ignore_errors=True)


def every_minute(action) -> None:
    while True:
        time.sleep(60)
        action()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=int(os.getenv("PORT") or 8501))
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    address = f"http://localhost:{args.port}"

    if responds(f"{address}/api/status"):
        print(f"HedgeDoc đang chạy sẵn tại {address}")
        if not args.no_browser:
            webbrowser.open(address)
        return

    forget_leftovers()
    start_ollama()
    from HedgeDoc.server import backup
    from HedgeDoc.server.main import LOCAL_USER, app, close_idle_spaces, get_accounts, get_space, make_backup
    if config.PUBLIC_HOSTS and not get_accounts().exist():
        print("Chưa có tài khoản nào nên HedgeDoc chưa nhận người khác. Hãy mở: Manage Accounts.bat")
    threading.Thread(target=get_space, args=[LOCAL_USER], daemon=True).start()  # so the first page opens faster
    threading.Thread(target=every_minute, args=[close_idle_spaces], daemon=True).start()
    backup.start_daily(make_backup, config.BACKUP_DIR)
    if not args.no_browser:
        threading.Timer(1.5, webbrowser.open, [address]).start()
    print(f"HedgeDoc: {address}  (đóng cửa sổ này để tắt)")
    if config.PUBLIC_HOST:
        print(f"Link cho người khác: https://{config.PUBLIC_HOST}")
    # Only this computer can connect. A tunnel on it says who the visitor is and whether they use HTTPS.
    uvicorn.run(
        app, host="127.0.0.1", port=args.port, log_level="warning",
        proxy_headers=True, forwarded_allow_ips="127.0.0.1", server_header=False, limit_concurrency=100
    )


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
