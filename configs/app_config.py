"""
Central Configuration for the HedgeDoc Integration Application.
Loads settings from .env and environment variables.
"""

from pathlib import Path
import os
from typing import Optional
from dotenv import load_dotenv

# Base paths
HEDGEDOC_DIR = Path(__file__).resolve().parent.parent
WORKSPACE_ROOT = HEDGEDOC_DIR.parent

# Load environment
env_file = HEDGEDOC_DIR / ".env" if (HEDGEDOC_DIR / ".env").exists() else WORKSPACE_ROOT / ".env"
load_dotenv(env_file)


class AppConfig:
    def __init__(self):
        self.reload()

    def reload(self):
        env_f = HEDGEDOC_DIR / ".env" if (HEDGEDOC_DIR / ".env").exists() else WORKSPACE_ROOT / ".env"
        load_dotenv(env_f, override=True)

        # Paths encapsulated inside HedgeDoc
        self.DATA_DIR = Path(os.getenv("HEDGEDOC_DATA_DIR") or HEDGEDOC_DIR / "data").resolve()
        self.RAW_DOCS_DIR = self.DATA_DIR / "raw_docs"
        self.CHROMA_DIR = self.DATA_DIR / "chroma_db"
        self.ACCOUNTS_DB = self.DATA_DIR / "accounts.db"
        self.USERS_DIR = self.DATA_DIR / "users"  # one folder of documents per invited person
        self.USER_DATA_DB = self.DATA_DIR / "userdata.db"  # settings and conversations
        self.BACKUP_DIR = Path(os.getenv("BACKUP_DIR") or Path.home() / "HedgeDoc Backups")
        self.BACKUPS_KEPT: int = max(int(os.getenv("BACKUPS_KEPT") or 7), 1)

        self.RAW_DOCS_DIR.mkdir(parents=True, exist_ok=True)
        self.CHROMA_DIR.mkdir(parents=True, exist_ok=True)

        # Service endpoints (Optional remote REST service URLs)
        self.QUALITY_GATE_API_URL: Optional[str] = os.getenv("QUALITY_GATE_API_URL")
        self.OCR_ENGINE_API_URL: Optional[str] = os.getenv("OCR_ENGINE_API_URL")
        self.RAG_ENGINE_API_URL: Optional[str] = os.getenv("RAG_ENGINE_API_URL")

        # Use over the network: the HTTPS addresses of a tunnel to this computer, and limits per invited person
        # The first address is the one in links to shared documents
        self.PUBLIC_HOST = os.getenv("HEDGEDOC_PUBLIC_HOST", "").split(",")[0].strip().lower().removeprefix("https://").rstrip("/")
        self.PUBLIC_HOSTS = {
            h.strip().lower().removeprefix("https://").rstrip("/")
            for h in os.getenv("HEDGEDOC_PUBLIC_HOST", "").split(",") if h.strip()
        }
        self.DAILY_QUESTIONS: int = int(os.getenv("DAILY_QUESTIONS") or 300)
        self.DAILY_UPLOADS: int = int(os.getenv("DAILY_UPLOADS") or 50)
        self.USER_STORAGE_MB: int = int(os.getenv("USER_STORAGE_MB") or 2048)

        # LLM & Embedding Settings. Unset values fall back to the RAG engine's own YAML configs.
        self.LLM_PROVIDER: Optional[str] = os.getenv("LLM_PROVIDER") or None
        self.LLM_MODEL: Optional[str] = os.getenv("LLM_MODEL") or None
        self.EMBEDDING_PROVIDER: Optional[str] = os.getenv("EMBEDDING_PROVIDER") or None
        self.EMBEDDING_MODEL: Optional[str] = os.getenv("EMBEDDING_MODEL") or None
        dimension = os.getenv("EMBEDDING_DIMENSION")
        self.EMBEDDING_DIMENSION: Optional[int] = int(dimension) if dimension else None
        self.OLLAMA_BASE_URL: Optional[str] = os.getenv("OLLAMA_BASE_URL") or None
        num_ctx = os.getenv("OLLAMA_NUM_CTX")
        self.OLLAMA_NUM_CTX: Optional[int] = int(num_ctx) if num_ctx else None
        temperature = os.getenv("LLM_TEMPERATURE")
        self.LLM_TEMPERATURE: Optional[float] = float(temperature) if temperature else None
        self.CHROMA_COLLECTION_NAME: Optional[str] = os.getenv("CHROMA_COLLECTION_NAME") or None

        # OCR of scans: page images are sent to this vision model server, so it is off unless enabled
        self.OCR_BASE_URL: Optional[str] = os.getenv("OCR_BASE_URL") or None
        self.ENABLE_OCR: bool = os.getenv("ENABLE_OCR", "false").lower() == "true" and bool(self.OCR_BASE_URL)
        # Local OCR (Tesseract): a folder with <language>.traineddata files. Nothing leaves the machine.
        self.OCR_TESSDATA_DIR: Optional[str] = os.getenv("OCR_TESSDATA_DIR") or None
        self.OCR_LANGUAGE: str = os.getenv("OCR_LANGUAGE") or "vie"
        self.OCR_MODEL: Optional[str] = os.getenv("OCR_MODEL") or None
        self.OCR_WINDOW_SIZE: int = int(os.getenv("OCR_WINDOW_SIZE") or 3)
        self.OCR_MIN_CHAR_THRESHOLD: int = int(os.getenv("OCR_MIN_CHAR_THRESHOLD") or 15)

        # Retrieval Settings
        self.TOP_K_RETRIEVAL: int = int(os.getenv("TOP_K_RETRIEVAL", "4"))
        self.USE_HYBRID_SEARCH: bool = os.getenv("USE_HYBRID_SEARCH", "true").lower() == "true"
        self.HYBRID_DENSE_WEIGHT: float = float(os.getenv("HYBRID_DENSE_WEIGHT", "0.6"))

        # Quality Gate Thresholds
        self.QUALITY_REJECT_THRESHOLD: float = float(os.getenv("QUALITY_REJECT_THRESHOLD", "2.0"))
        self.QUALITY_ENHANCE_THRESHOLD: float = float(os.getenv("QUALITY_ENHANCE_THRESHOLD", "3.2"))


config = AppConfig()
