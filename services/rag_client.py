"""
Client adapter for Document RAG Engine.
Supports direct local Python module execution or remote HTTP REST service.
"""

import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
import requests

from HedgeDoc.configs.app_config import config
from HedgeDoc.services.engine_loader import get_rag_pipeline


class RAGClient:
    """
    Client for interacting with Document RAG Engine.
    """

    def __init__(self, api_url: Optional[str] = None, store_dir: Optional[Path] = None, shared: Optional["RAGClient"] = None):
        # A store of its own is always read directly: a remote engine would mix everyone's documents
        self.api_url = None if store_dir else api_url or config.RAG_ENGINE_API_URL
        self.store_dir = store_dir
        self.shared = shared  # a library searched together with this store
        self._local_pipeline = None
        self._create_lock = threading.Lock()

    def _get_local_pipeline(self):
        with self._create_lock:
            if self._local_pipeline is None:
                pipeline = get_rag_pipeline(self.store_dir)
                if self.shared:
                    pipeline.retriever.partners = [self.shared._get_local_pipeline().retriever]
                self._local_pipeline = pipeline
            return self._local_pipeline

    def get_active_models(self) -> Dict[str, str]:
        """
        Names of the models the RAG engine really uses, for display.
        """
        pipeline = self._get_local_pipeline()
        return {
            "llm": pipeline.llm_provider.model_name,
            "embedding": pipeline.embedding_provider.model_name
        }

    def index_document(self, file_path: Path) -> Dict[str, Any]:
        """
        Index a native document directly into RAG vector store.
        """
        file_path = Path(file_path).resolve()
        if not file_path.exists():
            raise FileNotFoundError(f"Document not found: {file_path}")

        if self.api_url:
            try:
                url = f"{self.api_url.rstrip('/')}/rag/index"
                with open(file_path, "rb") as f:
                    resp = requests.post(url, files={"file": f}, timeout=60)
                resp.raise_for_status()
                return resp.json()
            except Exception:
                pass

        pipeline = self._get_local_pipeline()
        doc = pipeline.loader.load_file(file_path)
        chunk_count = pipeline.index_document(doc)
        return {
            "status": "success",
            "file_name": file_path.name,
            "chunk_count": chunk_count,
            "section_count": doc.total_pages
        }

    def list_indexed_documents(self) -> List[Dict[str, Any]]:
        """
        List all documents currently persisted in the RAG vector store.
        A failure is raised: an unreadable store must not look like an empty one.
        """
        return self._get_local_pipeline().list_documents()

    def list_searchable_documents(self) -> List[Dict[str, Any]]:
        """The documents of this store and of the shared library, the latter marked as shared."""
        shared = self.shared.list_indexed_documents() if self.shared else []
        return self.list_indexed_documents() + [{**d, "shared": True} for d in shared]

    def set_chunk_size(self, size: int) -> None:
        """Length of the passages of documents added from now on. Only while no document is being added."""
        self._get_local_pipeline().chunker.parent_size = size

    def copy_document(self, file_name: str, target: "RAGClient") -> None:
        source, other = self._get_local_pipeline(), target._get_local_pipeline()
        source.vector_store.copy_document(file_name, source.embedding_provider.dimension, other.vector_store)

    def get_document_sections(self, file_name: str) -> List[Dict[str, Any]]:
        """
        Text of one document as it was read, in order.
        """
        pipeline = self._get_local_pipeline()
        return pipeline.vector_store.get_document_sections(file_name, pipeline.embedding_provider.dimension)

    @staticmethod
    def citation_to_dict(c: Any) -> Dict[str, Any]:
        return {
            "source": c.doc_name,
            "page": c.page_number,
            "location": c.location_label,
            "score": c.score,
            "shared": c.partner,
            "text": c.text_snippet
        }

    def delete_document(self, file_name: str) -> bool:
        """
        Delete a document and all its chunks from the RAG vector store.
        """
        return self._get_local_pipeline().delete_document(file_name)

    def clear_all_documents(self) -> bool:
        """
        Clear all documents from the RAG vector store.
        """
        try:
            pipeline = self._get_local_pipeline()
            dim = pipeline.embedding_provider.dimension
            return pipeline.vector_store.clear_all_documents(dim)
        except Exception:
            return False

    def index_ocr_output(self, ocr_data: Dict[str, Any], source_path: str = "ocr_document") -> Dict[str, Any]:
        """
        Index standardized OCROutput JSON into RAG.
        """
        if self.api_url:
            try:
                url = f"{self.api_url.rstrip('/')}/rag/index-ocr"
                resp = requests.post(
                    url,
                    json={"ocr_data": ocr_data, "source_path": str(source_path)},
                    timeout=60
                )
                resp.raise_for_status()
                return resp.json()
            except Exception:
                pass

        pipeline = self._get_local_pipeline()
        doc = pipeline.loader.load_from_ocr_json(ocr_data, source_path=source_path)
        chunk_count = pipeline.index_document(doc)
        return {
            "status": "success",
            "file_name": str(source_path),
            "chunk_count": chunk_count
        }

    def query(
        self,
        query_text: str,
        top_k: int = 4,
        chat_history: Optional[List[Dict[str, str]]] = None
    ) -> Dict[str, Any]:
        """
        Query the RAG engine with hybrid retrieval and synthesis.
        """
        if self.api_url:
            try:
                url = f"{self.api_url.rstrip('/')}/rag/query"
                resp = requests.post(
                    url,
                    json={"query": query_text, "top_k": top_k, "chat_history": chat_history},
                    timeout=60
                )
                resp.raise_for_status()
                return resp.json()
            except Exception:
                pass

        pipeline = self._get_local_pipeline()
        import doc_rag_pkg.schemas.rag_contracts as rag_contracts
        req = rag_contracts.RAGQueryRequest(
            query=query_text,
            top_k=top_k,
            conversation_history=chat_history or []
        )
        res = pipeline.query(req)

        citations_list = [self.citation_to_dict(c) for c in res.citations]

        return {
            "answer": res.answer,
            "citations": citations_list,
            "mode": res.mode,
            "model_used": res.model_used,
            "latency_seconds": res.latency_seconds
        }

    def stream_query(
        self,
        query_text: str,
        top_k: int = 4,
        chat_history: Optional[List[Dict[str, str]]] = None,
        doc_name: Optional[str] = None,
        tuning: Optional[Dict[str, Any]] = None
    ) -> Tuple[List[Dict[str, Any]], Any]:
        """
        Executes hybrid retrieval and streams response tokens in real-time.
        tuning: optional temperature, top_p, max_tokens, coarse_k and semantic_share for this question.
        Returns:
            Tuple of (citations_list, token_generator)
        """
        pipeline = self._get_local_pipeline()
        import doc_rag_pkg.schemas.rag_contracts as rag_contracts

        req = rag_contracts.RAGQueryRequest(
            query=query_text,
            top_k=top_k,
            filter_doc_name=doc_name,
            conversation_history=chat_history or [],
            **(tuning or {})
        )

        stream_gen = pipeline.stream_query(req)
        # First yielded element is always List[Citation]
        citations_list = [self.citation_to_dict(c) for c in next(stream_gen)]

        return citations_list, stream_gen

