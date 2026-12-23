"""
Pytest configuration for HedgeDoc.
Ensures HedgeDoc root and parent workspace directory are in sys.path.
"""

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

CURRENT_DIR = Path(__file__).resolve().parent
HEDGEDOC_ROOT = CURRENT_DIR.parent
WORKSPACE_ROOT = HEDGEDOC_ROOT.parent

for p in [str(WORKSPACE_ROOT), str(HEDGEDOC_ROOT)]:
    if p not in sys.path:
        sys.path.insert(0, p)

class _StandInOllama(BaseHTTPRequestHandler):
    """Answers like Ollama, with vectors made from the letters of a text and one fixed sentence."""

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        vector = lambda text: [1.0 + text.lower().count(chr(97 + i % 26)) for i in range(768)]
        reply = {
            "/api/embeddings": lambda: {"embedding": vector(body["prompt"])},
            "/api/embed": lambda: {"embeddings": [vector(t) for t in body["input"]]},
            "/api/chat": lambda: {"message": {"content": "An answer from the stand-in model."}, "done": True},
        }[self.path]()
        data = json.dumps(reply).encode() + b"\n"
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


@pytest.fixture
def stand_in_models(monkeypatch, tmp_path):
    """An empty index and stand-in models, so a test needs no Ollama and leaves the real documents alone."""
    from HedgeDoc.configs.app_config import config

    server = ThreadingHTTPServer(("127.0.0.1", 0), _StandInOllama)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    settings = {
        "CHROMA_DIR": tmp_path / "index", "RAG_ENGINE_API_URL": None, "OLLAMA_BASE_URL": f"http://127.0.0.1:{server.server_port}",
        "EMBEDDING_PROVIDER": "ollama", "EMBEDDING_MODEL": "stand-in", "EMBEDDING_DIMENSION": 768,
        "LLM_PROVIDER": "ollama", "LLM_MODEL": "stand-in",
    }
    for name, value in settings.items():
        monkeypatch.setattr(config, name, value)
    yield
    server.shutdown()
    server.server_close()
