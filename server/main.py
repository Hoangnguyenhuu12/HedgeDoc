"""
Web server of HedgeDoc: serves the interface in web/ and the JSON API behind it.
It is meant for this computer only: it has no login, so it listens on 127.0.0.1.
"""

import json
import logging
import queue
import re
import shutil
import tempfile
import threading
from collections import Counter
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional
from urllib.parse import urlparse

import httpx
import pymupdf
from fastapi import FastAPI, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from HedgeDoc.agents.language_utils import clean_doc_title
from HedgeDoc.configs.app_config import config
from HedgeDoc.workflows.document_pipeline import DocumentPipelineOrchestrator

logger = logging.getLogger("hedgedoc")

WEB_DIR = Path(__file__).resolve().parent.parent / "web"
KINDS = {
    ".pdf": "pdf", ".docx": "word", ".xlsx": "excel", ".xls": "excel",
    ".png": "image", ".jpg": "image", ".jpeg": "image",
}
LOCAL_HOSTS = {"localhost", "127.0.0.1", "[::1]", "testserver"}
MAX_UPLOAD_BYTES = 200 * 1024 * 1024
OLLAMA_OFF = "Bộ trả lời chưa chạy. Hãy mở lại HedgeDoc (hoặc mở Ollama) rồi thử lại."

app = FastAPI(title="HedgeDoc", docs_url=None, redoc_url=None, openapi_url=None)

_orchestrator: Optional[DocumentPipelineOrchestrator] = None
_create_lock = threading.Lock()
_ingest_lock = threading.Lock()


def get_orchestrator() -> DocumentPipelineOrchestrator:
    global _orchestrator
    with _create_lock:
        if _orchestrator is None:
            _orchestrator = DocumentPipelineOrchestrator()
        return _orchestrator


@app.middleware("http")
async def only_this_computer(request: Request, call_next):
    """Keeps other web pages open in the same browser from reading or changing the documents."""
    host = request.headers.get("host", "")
    origin = request.headers.get("origin")
    if host.rsplit(":", 1)[0] not in LOCAL_HOSTS or (origin and urlparse(origin).netloc != host):
        return JSONResponse({"detail": "Forbidden"}, status_code=403)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    if not request.url.path.startswith(("/fonts/", "/assets/")):  # built files carry a hash in their name
        response.headers.setdefault("Cache-Control", "no-cache")
    return response


def explain(exc: Exception) -> str:
    """What to tell the user about a failure; the technical detail goes to the log."""
    logger.exception("Request failed", exc_info=exc)
    if isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout, ConnectionError)):
        return OLLAMA_OFF
    if isinstance(exc, httpx.TimeoutException):
        return "Máy trả lời quá lâu nên đã dừng. Bạn thử hỏi ngắn gọn hơn, hoặc hỏi trong một tài liệu."
    return "Có lỗi khi xử lý. Bạn thử lại nhé."


def ndjson(events: Iterator[Dict[str, Any]]) -> StreamingResponse:
    return StreamingResponse(
        (json.dumps(e, ensure_ascii=False) + "\n" for e in events), media_type="application/x-ndjson"
    )


# ------------------------------------------------------------------ status
def models_problem() -> Optional[str]:
    """None when the local models can be used, else what to tell the user."""
    if "ollama" not in (config.LLM_PROVIDER, config.EMBEDDING_PROVIDER):
        return None
    try:
        base = (config.OLLAMA_BASE_URL or "http://127.0.0.1:11434").rstrip("/")
        installed = {m["name"].removesuffix(":latest") for m in httpx.get(f"{base}/api/tags", timeout=3).json()["models"]}
    except Exception:
        return OLLAMA_OFF
    needed = [
        model for provider, model in (
            (config.LLM_PROVIDER, config.LLM_MODEL), (config.EMBEDDING_PROVIDER, config.EMBEDDING_MODEL)
        ) if provider == "ollama" and model
    ]
    missing = [m for m in needed if m.removesuffix(":latest") not in installed]
    return f"Máy chưa có mô hình {', '.join(missing)}. Hãy cài bằng lệnh: ollama pull {missing[0]}" if missing else None


@app.get("/api/status")
def status() -> Dict[str, Any]:
    # Whether questions and passages stay on this computer
    return {"problem": models_problem(), "local": {config.LLM_PROVIDER, config.EMBEDDING_PROVIDER} == {"ollama"}}


# --------------------------------------------------------------- documents
def original_file(name: str) -> Optional[Path]:
    path = config.RAW_DOCS_DIR / Path(name).name
    return path if path.is_file() else None


def describe(name: str) -> Dict[str, Any]:
    kind = KINDS.get(Path(name).suffix.lower(), "other")
    original = original_file(name)
    return {
        "name": name,
        "title": clean_doc_title(name),
        "kind": kind,
        "has_original": original is not None,
        "has_pages": original is not None and kind in ("pdf", "image"),
    }


def require_document(name: str) -> None:
    if name not in {d["file_name"] for d in get_orchestrator().list_indexed_documents()}:
        raise HTTPException(404, "Không tìm thấy tài liệu này.")


def require_original(name: str) -> Path:
    require_document(name)
    path = original_file(name)
    if path is None:
        raise HTTPException(404, "Không còn file gốc của tài liệu này.")
    return path


@app.get("/api/documents")
def documents() -> List[Dict[str, Any]]:
    try:
        return [describe(d["file_name"]) for d in get_orchestrator().list_indexed_documents()]
    except Exception as exc:
        raise HTTPException(500, explain(exc))


def ingest(temp_dir: Path, path: Path) -> Iterator[Dict[str, Any]]:
    """Runs the pipeline in a thread and passes its progress on as it happens."""
    events: "queue.Queue[Optional[Dict[str, Any]]]" = queue.Queue()

    def work():
        try:
            with _ingest_lock:
                result = get_orchestrator().process_document(
                    path,
                    progress_callback=lambda text, part: events.put({"type": "progress", "text": text, "part": part})
                )
                if result["status"] == "success":
                    shutil.move(str(path), str(config.RAW_DOCS_DIR / path.name))
                    recommendation = (result.get("quality_assessment") or {}).get("recommendation")
                    scanned = (result.get("ocr_summary") or {}).get("scanned_pages")
                    events.put({
                        "type": "done",
                        "document": describe(path.name),
                        "notice": result.get("notice") or (
                            "Bản scan hơi mờ, nên kiểm tra lại số liệu trên trang gốc."
                            if scanned and recommendation == "enhance_before_ocr" else None
                        ),
                    })
                else:
                    logger.warning("%s: %s %s", path.name, result.get("message"), result.get("detail", ""))
                    events.put({"type": "error", "text": result.get("message")})
        except Exception as exc:
            events.put({"type": "error", "text": explain(exc)})
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)
            events.put(None)

    # The thread finishes the job even if the browser is closed meanwhile
    threading.Thread(target=work, daemon=True).start()
    while (event := events.get()) is not None:
        yield event


@app.post("/api/documents")
def add_document(file: UploadFile) -> StreamingResponse:
    name = Path((file.filename or "").replace("\\", "/")).name
    if Path(name).suffix.lower() not in KINDS:
        raise HTTPException(415, "Chỉ nhận file PDF, Word (.docx), Excel và ảnh (.png, .jpg).")
    problem = models_problem()
    if problem:
        raise HTTPException(503, problem)

    temp_dir = Path(tempfile.mkdtemp(prefix="hedgedoc_"))
    size = 0
    try:
        with open(temp_dir / name, "wb") as out:
            while chunk := file.file.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES:
                    raise HTTPException(413, "File lớn hơn 200 MB. Bạn hãy chia nhỏ file rồi thêm lại.")
                out.write(chunk)
        if not size:
            raise HTTPException(400, "File này trống.")
    except BaseException:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise
    return ndjson(ingest(temp_dir, temp_dir / name))


@app.delete("/api/documents/{name}")
def remove_document(name: str) -> Dict[str, bool]:
    """Forgets a document. The original file stays in the data folder."""
    require_document(name)
    try:
        return {"ok": get_orchestrator().delete_document(name)}
    except Exception as exc:
        raise HTTPException(500, explain(exc))


@app.get("/api/documents/{name}/text")
def document_text(name: str) -> List[Dict[str, Any]]:
    require_document(name)
    return [
        {"location": readable_location(s["location"]), "text": passage(s["text"])}
        for s in get_orchestrator().rag_client.get_document_sections(name)
    ]


@app.get("/api/documents/{name}/pages")
def page_count(name: str) -> Dict[str, int]:
    with pymupdf.open(require_original(name)) as doc:
        return {"count": len(doc)}


class Marks(BaseModel):
    texts: List[str] = Field(default_factory=list, max_length=20)


def render_page(name: str, number: int, texts: List[str]) -> Response:
    with pymupdf.open(require_original(name)) as doc:
        if not 1 <= number <= len(doc):
            raise HTTPException(404, "Không có trang này.")
        page = doc[number - 1]
        # Highlight the passages line by line, the way they were extracted. Scans have no text to find.
        quads = []
        if doc.is_pdf:
            lines = {line.strip() for text in texts for line in text.splitlines()}
            for line in lines:
                if len(line) >= 12:
                    quads += page.search_for(line, quads=True)
        if quads:
            page.add_highlight_annot(quads).update()
        # About 1400 pixels wide: sharp on a high-density screen
        zoom = min(1400 / max(page.rect.width, 1), 4)
        image = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom)).tobytes("jpg")
        return Response(image, media_type="image/jpeg", headers={"X-Marked": "1" if quads else "0"})


@app.get("/api/documents/{name}/pages/{number}")
def page_image(name: str, number: int) -> Response:
    return render_page(name, number, [])


@app.post("/api/documents/{name}/pages/{number}")
def marked_page_image(name: str, number: int, marks: Marks) -> Response:
    """The page with the given passages highlighted; X-Marked says whether they were found."""
    return render_page(name, number, marks.texts)


@app.get("/api/documents/{name}/file")
def download(name: str) -> FileResponse:
    return FileResponse(require_original(name), filename=name)


# -------------------------------------------------------------------- chat
class Turn(BaseModel):
    role: str
    content: str


class Question(BaseModel):
    question: str = Field(min_length=1, max_length=4000)
    history: List[Turn] = Field(default_factory=list, max_length=50)
    document: Optional[str] = None


def passage(text: str) -> str:
    """Stored text without the "# Tài liệu: ..." line that indexing puts in front of it."""
    return re.sub(r"\A(?:\s*#+ (?:Tài liệu|Bảng dữ liệu):.*(?:\n|\Z))+", "", text).strip()


NOT_IN_DOCUMENTS = re.compile(
    r"không (?:có|chứa|cung cấp|tìm thấy|đề cập|được đề cập|được nêu|nêu|liên quan)"
    r"|no information|not (?:mention|found|provide|contain|related)",
    re.IGNORECASE
)


def relevant_sources(sources: List[Dict[str, Any]], text: str) -> List[Dict[str, Any]]:
    """
    Leaves out passages that were found but that the answer does not draw on, judged by the word
    pairs they share with it. A pair found in several passages says little about which one was used,
    so it counts for less. Keeps everything when nothing is shared, e.g. for a translated answer.
    """
    def pairs(s: str) -> set:
        words = re.findall(r"\w+", s.lower())
        return set(zip(words, words[1:]))

    said = pairs(text)
    shared = [said & pairs(" ".join(s["texts"])) for s in sources]
    if sources and NOT_IN_DOCUMENTS.search(text[:300]) and max(map(len, shared)) < 0.4 * len(said):
        return []  # "The documents do not say" has nothing to check
    found_in = Counter(p for own in shared for p in own)
    weights = [sum(1 / found_in[p] for p in own) for own in shared]
    return [s for s, w in zip(sources, weights) if w * 5 >= max(weights)]


def readable_location(location: str) -> str:
    """Place names from the index in plain words."""
    sheet = re.fullmatch(r"Sheet '(.+)' \(Dòng (\d+) - (\d+)\)", location or "")
    if sheet:
        rows = sheet[2] if sheet[2] == sheet[3] else f"{sheet[2]}–{sheet[3]}"
        return f"Trang tính {sheet[1]}, dòng {rows}"
    location = re.sub(r"^Mục: ", "", location or "")
    return "Phần mở đầu" if location == "Mục mở đầu" else location


def to_sources(citations: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Citations grouped by place in the document, best first."""
    places: Dict[Any, Dict[str, Any]] = {}
    for c in citations:
        key = (c["source"], c["page"], c.get("location"))
        text = passage(c["text"])
        if key in places:
            places[key]["texts"].append(text)
        else:
            places[key] = {**describe(c["source"]), "page": c["page"], "location": readable_location(c.get("location")), "texts": [text]}
    return list(places.values())


def answer(q: Question) -> Iterator[Dict[str, Any]]:
    try:
        result = get_orchestrator().stream_query(
            query_text=q.question,
            top_k=config.TOP_K_RETRIEVAL,
            chat_history=[t.model_dump() for t in q.history],
            doc_name=q.document
        )
        yield {"type": "started"}
        text = ""
        for token in result["stream"]:
            text += token
            yield {"type": "token", "text": token}
        yield {
            "type": "done",
            "sources": relevant_sources(to_sources(result["citations"]), text),
            "followups": result["suggested_followups"],
        }
    except Exception as exc:
        yield {"type": "error", "text": explain(exc)}


@app.post("/api/chat")
def chat(q: Question) -> StreamingResponse:
    if q.document:
        require_document(q.document)
    return ndjson(answer(q))


app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")
