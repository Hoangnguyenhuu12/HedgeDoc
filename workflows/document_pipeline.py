"""
Document Pipeline Orchestrator.
Orchestrates the complete modular Document AI flow:
1. Document Quality Gate (Assess readiness, detect blur/contrast/resolution/shadow)
2. Quality Routing Decision (Reject vs Enhance vs Direct OCR)
3. OCR Engine (Extract structured markdown, blocks, tables)
4. RAG Engine (Parent-child chunking, ChromaDB vector indexing)
"""

from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence
import pymupdf as fitz

from HedgeDoc.configs.app_config import config
from HedgeDoc.services.quality_gate_client import QualityGateClient
from HedgeDoc.services.ocr_client import OCRClient
from HedgeDoc.services.rag_client import RAGClient, SharedDocument
from HedgeDoc.agents.coordinator import MultiAgentCoordinator


WORD_SUFFIXES = (".docx", ".doc")
EXCEL_SUFFIXES = (".xlsx", ".xls")


def _too_long(exc: Exception) -> Optional[str]:
    # By name: the engine is loaded under a namespace of its own
    if type(exc).__name__ == "DocumentTooLong":
        return "Tài liệu này dài hơn mức cho phép. Bạn hãy chia nhỏ rồi thêm lại."
    return None


def _office_stats(file_path: Path) -> Dict[str, Any]:
    """
    Count the real content of a Word or Excel file for display.
    Values that cannot be read are None, never a made-up number.
    """
    stats: Dict[str, Any] = {"char_count": None, "total_tables": None, "sheet_count": None}
    try:
        if file_path.suffix.lower() in WORD_SUFFIXES:
            import docx
            doc = docx.Document(str(file_path))
            chars = sum(len(p.text.strip()) for p in doc.paragraphs)
            for table in doc.tables:
                for row in table.rows:
                    # row.cells repeats merged cells, so count each underlying cell once
                    chars += sum(len(c.text.strip()) for c in {id(c._tc): c for c in row.cells}.values())
            stats.update(char_count=chars, total_tables=len(doc.tables))
        elif file_path.suffix.lower() == ".xls":
            import xlrd
            book = xlrd.open_workbook(str(file_path))
            chars = 0
            for sheet in book.sheets():
                for r in range(sheet.nrows):
                    for v in sheet.row_values(r):
                        # .xls stores every number as a float: count 1500, not 1500.0
                        chars += len(str(int(v) if isinstance(v, float) and v.is_integer() else v).strip())
            stats.update(char_count=chars, sheet_count=book.nsheets)
        else:
            import openpyxl
            wb = openpyxl.load_workbook(file_path, data_only=True)
            try:
                chars = sum(
                    len(str(cell.value).strip())
                    for ws in wb.worksheets
                    for cell in ws._cells.values() if cell.value is not None
                )
                stats.update(char_count=chars, sheet_count=len(wb.worksheets))
            finally:
                wb.close()
    except Exception:
        pass
    return stats


class DocumentPipelineOrchestrator:
    """
    Coordinates Quality Gate, OCR Engine, RAG Engine, and Multi-Agent Collaborative System.
    """

    def __init__(
        self,
        quality_client: Optional[QualityGateClient] = None,
        ocr_client: Optional[OCRClient] = None,
        rag_client: Optional[RAGClient] = None,
        coordinator: Optional[MultiAgentCoordinator] = None,
    ):
        self.quality_client = quality_client or QualityGateClient()
        self.ocr_client = ocr_client or OCRClient()
        self.rag_client = rag_client or RAGClient()
        self.coordinator = coordinator or MultiAgentCoordinator(rag_client=self.rag_client)

    def process_document(
        self,
        file_path: Path,
        force_reindex: bool = False,
        progress_callback: Optional[Callable[[str, float], None]] = None
    ) -> Dict[str, Any]:
        """
        Executes end-to-end ingestion pipeline:
        File -> Quality Gate -> Decision -> OCR Engine -> RAG Indexing.
        """
        file_path = Path(file_path).resolve()
        if not file_path.exists():
            return {
                "status": "error",
                "message": f"Tệp không tồn tại: {file_path}",
                "file_name": file_path.name
            }

        if file_path.suffix.lower() == ".pdf":
            problem = None
            try:
                with fitz.open(file_path) as pdf:
                    if pdf.needs_pass:
                        problem = "File PDF này có mật khẩu. Bạn hãy lưu một bản không có mật khẩu rồi thêm lại."
                    elif not len(pdf):
                        problem = "File PDF này không có trang nào."
            except Exception:
                problem = "Không mở được file này. File có thể đã hỏng hoặc không phải PDF."
            if problem:
                return {"status": "error", "message": problem, "file_name": file_path.name}

        # ----------------------------------------------------------------------
        # STEP 1: AI DOCUMENT QUALITY GATE
        # ----------------------------------------------------------------------
        if progress_callback:
            progress_callback("Đang kiểm tra tài liệu…", 0.2)

        is_office = file_path.suffix.lower() in WORD_SUFFIXES + EXCEL_SUFFIXES
        if is_office:
            # The Quality Gate scores scans; Word and Excel text is read directly, without OCR
            assessment = {
                "status": "not_applicable",
                "overall_quality": None,
                "ocr_readiness": None,
                "detected_issues": [],
                "recommendation": "direct_to_ocr"
            }
        else:
            try:
                assessment = self.quality_client.assess_document(file_path)
            except Exception as exc:
                assessment = {
                    "status": "failed",
                    "overall_quality": None,
                    "ocr_readiness": None,
                    "detected_issues": [f"Lỗi kiểm định: {str(exc)}"],
                    "recommendation": "direct_to_ocr"
                }

        recommendation = assessment.get("recommendation", "direct_to_ocr")

        # Check if file has a native digital text layer (non-scanned or hybrid document)
        has_digital_text = False
        total_digital_chars = 0
        total_pages_count = 1
        scanned_pages = 0
        can_ocr = bool(config.ENABLE_OCR or config.OCR_TESSDATA_DIR or config.OCR_ENGINE_API_URL)
        if file_path.suffix.lower() == ".pdf":
            try:
                chk_doc = fitz.open(file_path)
                total_pages_count = len(chk_doc)
                total_digital_chars = sum(len(chk_doc[i].get_text("text").strip()) for i in range(total_pages_count))
                # Pages that are only a picture: direct text reading would silently skip them
                scanned_pages = sum(
                    1 for pg in chk_doc
                    if len(pg.get_text("text").strip()) < config.OCR_MIN_CHAR_THRESHOLD and pg.get_images()
                )
                chk_doc.close()
                if total_digital_chars >= 50:
                    has_digital_text = True
            except Exception:
                pass
        elif is_office:
            has_digital_text = True

        # ----------------------------------------------------------------------
        # STEP 2: QUALITY ROUTING & EXTRACTION SELECTION
        # ----------------------------------------------------------------------
        # Case A: Scanned document rejected by Quality Gate with no digital text
        if recommendation == "reject_and_request_reupload" and not has_digital_text:
            if progress_callback:
                progress_callback("Bản scan quá mờ.", 1.0)
            return {
                "status": "rejected",
                "message": "Bản scan này quá mờ hoặc quá nhạt để đọc. Bạn hãy chụp hoặc scan lại rõ hơn rồi thêm lại nhé.",
                "file_name": file_path.name,
                "quality_assessment": assessment,
                "ocr_summary": None,
                "rag_indexing": None
            }

        # Case B: Document has native digital text (Direct digital chunking fallback)
        if has_digital_text and not (scanned_pages and can_ocr):
            if progress_callback:
                progress_callback("Đang đọc nội dung…", 0.6)
            try:
                rag_indexing = self.rag_client.index_document(file_path)
                chunk_count = rag_indexing.get("chunk_count", 0) if isinstance(rag_indexing, dict) else 0
                ocr_summary = {
                    "total_pages": total_pages_count,
                    "total_blocks": chunk_count,
                    "total_tables": 0,
                    "char_count": total_digital_chars,
                    "backend_used": "Văn bản số (PyMuPDF)"
                }
                if is_office:
                    stats = _office_stats(file_path)
                    is_word = file_path.suffix.lower() in WORD_SUFFIXES
                    # Word files store no page count, so show sections instead
                    sections = rag_indexing.get("section_count") if isinstance(rag_indexing, dict) else None
                    ocr_summary.update({
                        "pages_label": "Số mục" if is_word else "Số trang tính",
                        "total_pages": sections if is_word else stats["sheet_count"],
                        "total_tables": stats["total_tables"],
                        "char_count": stats["char_count"],
                        "backend_used": "Word (đọc trực tiếp)" if is_word else "Excel (đọc trực tiếp)"
                    })
                if progress_callback:
                    progress_callback("Xong", 1.0)
                return {
                    "status": "success",
                    "file_name": file_path.name,
                    "extraction_mode": "digital_text",
                    "notice": (
                        f"{scanned_pages} trang là ảnh scan nên chưa đọc được." if scanned_pages else None
                    ),
                    "quality_assessment": assessment,
                    "ocr_summary": ocr_summary,
                    "rag_indexing": rag_indexing
                }
            except Exception as exc:
                return {
                    "status": "error",
                    "message": _too_long(exc) or "Không đọc được nội dung file này. File có thể đã hỏng hoặc sai định dạng.",
                    "detail": str(exc),
                    "file_name": file_path.name,
                    "quality_assessment": assessment
                }

        # Case C: Scanned document without digital text -> Route through OCR Engine
        if progress_callback:
            progress_callback("Đang nhận dạng chữ…", 0.5)

        try:
            def on_page(done: int, total: int, msg: str):
                if progress_callback:
                    progress_callback(msg, 0.5 + 0.3 * done / max(total, 1))

            ocr_output = self.ocr_client.process_document(file_path, progress_callback=on_page)
        except Exception as exc:
            return {
                "status": "error",
                "message": "Không nhận dạng được chữ trong file này. File có thể đã hỏng.",
                "detail": str(exc),
                "file_name": file_path.name,
                "quality_assessment": assessment
            }

        # A scan nobody could read must not be reported as indexed
        if not any((p.get("text") or "").strip() for p in ocr_output.get("pages", [])):
            errors = [e for e in ((p.get("metadata") or {}).get("error") for p in ocr_output.get("pages", [])) if e]
            reason = (
                f"Máy chủ OCR gặp lỗi: {errors[0][:150]}" if errors
                else "OCR đã chạy nhưng không tìm thấy chữ." if can_ocr
                else "Đây là bản scan hoặc ảnh, cần bật OCR (đặt OCR_TESSDATA_DIR trong .env)."
            )
            return {
                "status": "error",
                "message": f"Không đọc được chữ nào trong tài liệu nên chưa nạp. {reason}",
                "file_name": file_path.name,
                "quality_assessment": assessment
            }

        # ----------------------------------------------------------------------
        # STEP 4: DOCUMENT RAG ENGINE INDEXING
        # ----------------------------------------------------------------------
        if progress_callback:
            progress_callback("Đang ghi nhớ nội dung…", 0.8)

        try:
            rag_indexing = self.rag_client.index_ocr_output(
                ocr_data=ocr_output,
                source_path=file_path.name
            )
        except Exception as exc:
            return {
                "status": "error",
                "message": _too_long(exc) or "Không lưu được nội dung tài liệu. Bạn thử thêm lại nhé.",
                "detail": str(exc),
                "file_name": file_path.name,
                "quality_assessment": assessment,
                "ocr_summary": {
                    "pages": len(ocr_output.get("pages", [])),
                    "blocks": len(ocr_output.get("pages", []))
                }
            }

        if progress_callback:
            progress_callback("Xong", 1.0)

        pages_list = ocr_output.get("pages", [])
        total_pages_ocr = ocr_output.get("total_pages", len(pages_list))
        total_tables = sum(len(p.get("tables", [])) for p in pages_list)
        total_layout = sum(len(p.get("layout_elements", [])) for p in pages_list)
        char_count = len(ocr_output.get("full_text", "")) or sum(len(p.get("text", "")) for p in pages_list)
        n_scanned = sum(1 for p in pages_list if p.get("is_scanned"))
        uses_tesseract = any((p.get("metadata") or {}).get("backend") == "tesseract" for p in pages_list)
        if n_scanned:
            engine = "Tesseract" if uses_tesseract else "VLM"
            backend_used = f"OCR {engine}" if n_scanned == len(pages_list) else f"Văn bản số + OCR {engine} ({n_scanned} trang)"
        else:
            backend_used = "Văn bản số (PyMuPDF)"

        return {
            "status": "success",
            "file_name": file_path.name,
            "quality_assessment": assessment,
            "ocr_summary": {
                "total_pages": total_pages_ocr,
                "total_blocks": total_layout or len(pages_list),
                "total_tables": total_tables,
                "char_count": char_count,
                "scanned_pages": n_scanned,
                "backend_used": backend_used
            },
            "rag_indexing": rag_indexing
        }

    def list_indexed_documents(self) -> List[Dict[str, Any]]:
        """List distinct documents persisted in the RAG store."""
        return self.rag_client.list_indexed_documents()

    def delete_document(self, file_name: str) -> bool:
        """Delete a document from ChromaDB knowledge base."""
        return self.rag_client.delete_document(file_name)

    def clear_all_documents(self) -> bool:
        """Clear all documents from ChromaDB knowledge base."""
        return self.rag_client.clear_all_documents()

    def query(
        self,
        query_text: str,
        top_k: int = 4,
        chat_history: Optional[List[Dict[str, str]]] = None
    ) -> Dict[str, Any]:
        """
        Executes query retrieval and synthesis against the RAG knowledge base via Multi-Agent system.
        """
        return self.coordinator.process(
            query=query_text,
            top_k=top_k,
            chat_history=chat_history,
            indexed_docs=self.list_indexed_documents()
        )

    def stream_query(
        self,
        query_text: str,
        top_k: int = 4,
        chat_history: Optional[List[Dict[str, str]]] = None,
        doc_name: Optional[str] = None,
        tuning: Optional[Dict[str, Any]] = None,
        shared: Sequence[SharedDocument] = (),
        share: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Executes query retrieval and synthesis with real-time token streaming.
        """
        return self.coordinator.process_stream(
            query=query_text,
            top_k=top_k,
            chat_history=chat_history,
            doc_name=doc_name,
            tuning=tuning,
            shared=shared,
            share=share
        )

