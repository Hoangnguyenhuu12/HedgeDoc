"""
Engine Loader Utility for HedgeDoc.
Safely loads each independent Document AI engine into its own isolated Python package namespace
to prevent collision between their internal `src/` modules.
"""

from pathlib import Path
import importlib.util
import sys
from typing import Any, Optional

from HedgeDoc.configs.app_config import WORKSPACE_ROOT


def _load_package(pkg_name: str, src_dir: Path):
    if pkg_name in sys.modules:
        return sys.modules[pkg_name]

    init_file = src_dir / "__init__.py"
    if not init_file.exists():
        init_file.touch()

    spec = importlib.util.spec_from_file_location(
        pkg_name,
        str(init_file),
        submodule_search_locations=[str(src_dir)]
    )
    mod = importlib.util.module_from_spec(spec)
    sys.modules[pkg_name] = mod
    spec.loader.exec_module(mod)
    return mod


def get_quality_gate_pipeline() -> Any:
    """Returns an instance of DocumentQualityPipeline from document-quality-gate."""
    pkg_dir = WORKSPACE_ROOT / "document-quality-gate" / "src"
    _load_package("doc_qg_pkg", pkg_dir)
    import doc_qg_pkg.pipeline.quality_pipeline as qg_p
    return qg_p.DocumentQualityPipeline()


def get_ocr_pipeline(enable_vlm: bool = False) -> Any:
    """Returns an instance of DocumentOCRPipeline from document-ocr-engine."""
    pkg_dir = WORKSPACE_ROOT / "document-ocr-engine" / "src"
    _load_package("doc_ocr_pkg", pkg_dir)
    import doc_ocr_pkg.pipeline.ocr_pipeline as ocr_p
    options = {
        "window_size": config.OCR_WINDOW_SIZE,
        "min_char_threshold": config.OCR_MIN_CHAR_THRESHOLD
    }
    if config.OCR_TESSDATA_DIR:
        options["tessdata_dir"] = config.OCR_TESSDATA_DIR
        options["tesseract_language"] = config.OCR_LANGUAGE
    if config.OCR_BASE_URL:
        options["vlm_base_url"] = config.OCR_BASE_URL
    if config.OCR_MODEL:
        options["vlm_model"] = config.OCR_MODEL
    return ocr_p.DocumentOCRPipeline(enable_vlm=enable_vlm, **options)


from HedgeDoc.configs.app_config import config


def get_rag_pipeline(store_dir: Optional[Path] = None, in_memory: bool = False) -> Any:
    """Returns an instance of DocumentRAGPipeline from document-rag-engine, with its index in store_dir or only in memory."""
    pkg_dir = WORKSPACE_ROOT / "document-rag-engine" / "src"
    _load_package("doc_rag_pkg", pkg_dir)
    import doc_rag_pkg.pipeline.rag_pipeline as rag_p
    rag_dir = WORKSPACE_ROOT / "document-rag-engine"
    return rag_p.DocumentRAGPipeline.from_configs(
        embedding_config_path=rag_dir / "configs" / "embedding.yaml",
        retrieval_config_path=rag_dir / "configs" / "retrieval.yaml",
        llm_config_path=rag_dir / "configs" / "llm.yaml",
        vector_store_dir=store_dir or config.CHROMA_DIR,
        embedding_provider=config.EMBEDDING_PROVIDER,
        embedding_model=config.EMBEDDING_MODEL,
        embedding_dimension=config.EMBEDDING_DIMENSION,
        llm_provider=config.LLM_PROVIDER,
        llm_model=config.LLM_MODEL,
        ollama_base_url=config.OLLAMA_BASE_URL,
        ollama_num_ctx=config.OLLAMA_NUM_CTX,
        llm_temperature=config.LLM_TEMPERATURE,
        collection_name=config.CHROMA_COLLECTION_NAME,
        in_memory=in_memory
    )
