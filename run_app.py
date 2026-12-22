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

    start_ollama()
    from HedgeDoc.server.main import app, get_orchestrator
    threading.Thread(target=get_orchestrator, daemon=True).start()  # so the first page opens faster
    if not args.no_browser:
        threading.Timer(1.5, webbrowser.open, [address]).start()
    print(f"HedgeDoc: {address}  (đóng cửa sổ này để tắt)")
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
