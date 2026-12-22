"""
Tests that model settings from .env / environment reach the RAG engine.
"""

from HedgeDoc.configs.app_config import config
from HedgeDoc.services.rag_client import RAGClient


def test_env_model_settings_reach_engine(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "CHROMA_DIR", tmp_path)
    monkeypatch.setattr(config, "EMBEDDING_PROVIDER", "ollama")
    monkeypatch.setattr(config, "EMBEDDING_MODEL", "bge-m3")
    monkeypatch.setattr(config, "EMBEDDING_DIMENSION", None)
    monkeypatch.setattr(config, "LLM_PROVIDER", "ollama")
    monkeypatch.setattr(config, "LLM_MODEL", "qwen2.5:3b")

    assert RAGClient().get_active_models() == {"llm": "qwen2.5:3b", "embedding": "bge-m3"}
