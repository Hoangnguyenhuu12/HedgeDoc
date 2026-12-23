"""
Web server of HedgeDoc: serves the interface in web/ and the JSON API behind it.
It only listens on 127.0.0.1. Without accounts, only this computer can use it. Once there are
accounts (scripts/manage_accounts.py), everyone signs in, and other people can come in through an HTTPS
tunnel whose address is in HEDGEDOC_PUBLIC_HOST. Each person has a separate store of documents, and
everyone can also ask the shared library, which only the owner of the computer changes.
"""

import json
import logging
import queue
import re
import shutil
import tempfile
import threading
import zipfile
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, Dict, Iterator, List, Optional
from urllib.parse import urlparse

import httpx
import pymupdf
from fastapi import Depends, FastAPI, HTTPException, Request, UploadFile
from fastapi import Path as PathParam
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from HedgeDoc.agents.language_utils import clean_doc_title
from HedgeDoc.configs.app_config import config
from HedgeDoc.server import autostart, backup
from HedgeDoc.server.accounts import Accounts, RateLimit, User
from HedgeDoc.server.settings import Limits, Tuning, default_limits, default_tuning
from HedgeDoc.server.userdata import UserData
from HedgeDoc.services.rag_client import RAGClient
from HedgeDoc.workflows.document_pipeline import DocumentPipelineOrchestrator

logger = logging.getLogger("hedgedoc")

WEB_DIR = Path(__file__).resolve().parent.parent / "web"
KINDS = {
    ".pdf": "pdf", ".docx": "word", ".xlsx": "excel", ".xls": "excel",
    ".png": "image", ".jpg": "image", ".jpeg": "image",
}
LOCAL_HOSTS = {"localhost", "127.0.0.1", "[::1]", "testserver"}
FORWARDED = ("x-forwarded-for", "x-forwarded-host", "forwarded", "cf-connecting-ip")
MAX_UPLOAD_BYTES = 200 * 1024 * 1024
MAX_UNPACKED_BYTES = 500 * 1024 * 1024  # Word and Excel files are zip files
MAX_BODY_BYTES = 1024 * 1024  # of requests that are not uploads
MAX_CONVERSATION_BYTES = 2 * 1024 * 1024
MAX_GUEST_PAGES = 1000
MAX_WAITING_UPLOADS = 3  # per person
MAX_ANSWERS_EACH, MAX_ANSWERS = 2, 6  # being written at the same time
OLLAMA_OFF = "Bộ trả lời chưa chạy. Hãy mở lại HedgeDoc (hoặc mở Ollama) rồi thử lại."

app = FastAPI(title="HedgeDoc", docs_url=None, redoc_url=None, openapi_url=None)

_create_lock = threading.Lock()
_ingest_lock = threading.Lock()
_change_lock = threading.Lock()  # removing or moving documents; a backup needs both locks


# ---------------------------------------------------- accounts and access
LOCAL_USER = User("owner", "", owner=True)  # while there are no accounts
OPEN_PATHS = {"/api/me", "/api/login"}
BEFORE_NEW_PASSWORD = OPEN_PATHS | {"/api/password", "/api/logout"}

# Guessing passwords: per address, per name from one address, and per name from everywhere
login_by_ip = RateLimit(30, 900)
login_by_name_and_ip = RateLimit(5, 900)
login_by_name = RateLimit(50, 3600)
checking = threading.BoundedSemaphore(8)  # checking a password is slow on purpose: strangers must not fill the server
requests_by_ip = RateLimit(120, 60)  # not signed in
requests_by_user = RateLimit(300, 60)

_accounts: Optional[Accounts] = None
_userdata: Optional[UserData] = None


def get_accounts() -> Accounts:
    global _accounts
    with _create_lock:
        if _accounts is None:
            _accounts = Accounts(config.ACCOUNTS_DB)
        return _accounts


def get_userdata() -> UserData:
    global _userdata
    with _create_lock:
        if _userdata is None:
            _userdata = UserData(config.USER_DATA_DB)
        return _userdata


def cookie_name(request: Request) -> str:
    # Browsers accept a __Host- cookie only over HTTPS and only from this very address
    return "__Host-hedgedoc" if request.url.scheme == "https" else "hedgedoc"


def refusal(request: Request) -> Optional[JSONResponse]:
    """Decides who may do what, before anything of the request's body is read. Sets request.state.user."""
    def no(code: int, text: str) -> JSONResponse:
        return JSONResponse({"detail": text}, status_code=code)

    headers, path = request.headers, request.scope["path"]
    host = headers.get("host", "").lower()
    name = host.rsplit(":", 1)[0]
    origin = headers.get("origin")
    public = name in config.PUBLIC_HOSTS
    # Other web pages open in the same browser must not read or change the documents
    if not (public or name in LOCAL_HOSTS) or (origin and urlparse(origin).netloc.lower() != host):
        return no(403, "Forbidden")

    # A tunnel connects from this computer too, but it says whom it speaks for
    request.state.direct = not public and not any(h in headers for h in FORWARDED)
    request.state.user = None
    accounts = get_accounts()
    if not accounts.exist():
        if not request.state.direct:
            return no(403, "HedgeDoc chưa có tài khoản nào nên chưa nhận kết nối từ máy khác.")
        request.state.user = LOCAL_USER
    elif not request.state.direct and request.url.scheme != "https":
        return no(403, "HedgeDoc chỉ nhận kết nối HTTPS từ máy khác.")
    if not path.startswith("/api/"):
        return None  # the interface itself holds nothing private

    if request.state.user is None:
        user = request.state.user = accounts.session_user(request.cookies.get(cookie_name(request)))
        if user is None and not requests_by_ip.take(request.client.host):
            return no(429, "Bạn thao tác quá nhanh. Hãy đợi một phút rồi thử lại.")
        if user is None and path not in OPEN_PATHS:
            return no(401, "Bạn cần đăng nhập.")
        if user and not requests_by_user.take(user.id):
            return no(429, "Bạn thao tác quá nhanh. Hãy đợi một phút rồi thử lại.")
        if user and user.must_change and path not in BEFORE_NEW_PASSWORD:
            return no(403, "Bạn cần đổi mật khẩu tạm trước.")

    if "transfer-encoding" in headers:
        return no(411, "Length required")
    size = headers.get("content-length", "0")
    limit = (
        MAX_UPLOAD_BYTES + MAX_BODY_BYTES if path == "/api/documents"
        else MAX_CONVERSATION_BYTES if path.startswith("/api/conversations/") else MAX_BODY_BYTES
    )
    if not size.isdigit() or int(size) > limit:
        return no(413, "File lớn hơn 200 MB. Bạn hãy chia nhỏ file rồi thêm lại." if path == "/api/documents" else "Too large")
    return None


@app.middleware("http")
async def guard(request: Request, call_next):
    response = await run_in_threadpool(refusal, request) or await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' blob: data:; "
        "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
    )
    if request.url.scheme == "https":
        response.headers["Strict-Transport-Security"] = "max-age=31536000"
    path = request.url.path
    if path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    elif not path.startswith(("/fonts/", "/assets/")):  # built files carry a hash in their name
        response.headers.setdefault("Cache-Control", "no-cache")
    return response


class SignIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class NewPassword(BaseModel):
    current: str = Field(min_length=1, max_length=256)
    new: str = Field(min_length=1, max_length=256)


def public_user(user: Optional[User]) -> Optional[Dict[str, Any]]:
    return user and {"id": user.id, "name": user.name, "owner": user.owner, "must_change": user.must_change}


@app.get("/api/me")
def me(request: Request) -> Dict[str, Any]:
    return {"user": public_user(request.state.user)}


@app.post("/api/login")
def login(body: SignIn, request: Request) -> JSONResponse:
    accounts, ip, name = get_accounts(), request.client.host, body.name.strip().lower()
    allowed = login_by_ip.take(ip) and login_by_name_and_ip.take((name, ip))
    # Strangers trying a name must not keep its owner out of their own computer
    if not allowed or not (request.state.direct or login_by_name.take(name)):
        raise HTTPException(429, "Bạn đã thử quá nhiều lần. Hãy đợi 15 phút rồi thử lại.")
    if not checking.acquire(blocking=False):
        raise HTTPException(503, "Máy đang bận. Bạn thử lại sau vài giây nhé.")
    try:
        user = accounts.check(name, body.password)
    finally:
        checking.release()
    if user is None:
        accounts.note("Sai mật khẩu", name, ip)
        raise HTTPException(401, "Tên đăng nhập hoặc mật khẩu không đúng.")
    login_by_name_and_ip.forget((name, ip))
    accounts.note("Đăng nhập", user.name, ip)
    response = JSONResponse({"user": public_user(user)})
    response.set_cookie(
        cookie_name(request), accounts.open_session(user), max_age=30 * 86400, path="/",
        httponly=True, samesite="strict", secure=request.url.scheme == "https",
    )
    return response


@app.post("/api/logout")
def logout(request: Request) -> JSONResponse:
    get_accounts().close_session(request.cookies.get(cookie_name(request)))
    response = JSONResponse({"ok": True})
    response.delete_cookie(
        cookie_name(request), path="/", httponly=True, samesite="strict", secure=request.url.scheme == "https"
    )
    return response


@app.post("/api/password")
def change_password(body: NewPassword, request: Request) -> Dict[str, bool]:
    accounts, user, ip = get_accounts(), request.state.user, request.client.host
    if not user.name:
        raise HTTPException(404, "Chưa có tài khoản nào.")
    if not login_by_name_and_ip.take((user.id, "password")):
        raise HTTPException(429, "Bạn đã thử quá nhiều lần. Hãy đợi 15 phút rồi thử lại.")
    if accounts.check(user.name, body.current) is None:
        accounts.note("Sai mật khẩu khi đổi", user.name, ip)
        raise HTTPException(400, "Mật khẩu hiện tại không đúng.")
    if body.new == body.current:
        raise HTTPException(400, "Mật khẩu mới phải khác mật khẩu hiện tại.")
    try:
        accounts.set_password(user.id, body.new, keep=request.cookies.get(cookie_name(request)))
    except ValueError as problem:
        raise HTTPException(400, str(problem))
    login_by_name_and_ip.forget((user.id, "password"))
    accounts.note("Đổi mật khẩu", user.name, ip)
    return {"ok": True}


# ------------------------------------------------- each person's own store
@dataclass
class Space:
    """
    The documents of one person, or the shared library. A person's questions search their own store and
    the library, never the store of anyone else.
    """
    user: User
    files: Path
    pipeline: DocumentPipelineOrchestrator
    shared: bool = False


_spaces: Dict[str, Space] = {}


LIBRARY = User("shared", "", owner=False)  # no account can have this id


def get_shared() -> Space:
    with _create_lock:
        return _shared()


def _shared() -> Space:
    if LIBRARY.id not in _spaces:
        files = config.SHARED_DIR / "raw_docs"
        files.mkdir(parents=True, exist_ok=True)
        pipeline = DocumentPipelineOrchestrator(rag_client=RAGClient(store_dir=config.SHARED_DIR / "chroma_db"))
        _spaces[LIBRARY.id] = Space(LIBRARY, files, pipeline, shared=True)
    return _spaces[LIBRARY.id]


def get_space(user: User) -> Space:
    with _create_lock:
        space = _spaces.get(user.id)
        if space is None:
            library = getattr(_shared().pipeline, "rag_client", None)
            if user.owner:
                pipeline = DocumentPipelineOrchestrator(rag_client=RAGClient(shared=library))
                space = Space(user, config.RAW_DOCS_DIR, pipeline)
            else:
                folder = config.USERS_DIR / user.id
                (folder / "raw_docs").mkdir(parents=True, exist_ok=True)
                pipeline = DocumentPipelineOrchestrator(rag_client=RAGClient(store_dir=folder / "chroma_db", shared=library))
                space = Space(user, folder / "raw_docs", pipeline)
            _spaces[user.id] = space
        return space


def signed_in(request: Request) -> User:
    if request.state.user is None:
        raise HTTPException(401, "Bạn cần đăng nhập.")
    return request.state.user


def owner_only(user: User = Depends(signed_in)) -> User:
    if not user.owner:
        raise HTTPException(403, "Chỉ chủ máy làm được việc này.")
    return user


def own_space(user: User = Depends(signed_in)) -> Space:
    return get_space(user)


def readable_space(shared: bool = False, user: User = Depends(signed_in)) -> Space:
    """The person's own store, or the shared library with ?shared=true."""
    return get_shared() if shared else get_space(user)


def changeable_space(shared: bool = False, user: User = Depends(signed_in)) -> Space:
    return readable_space(shared, owner_only(user) if shared else user)


Me = Depends(signed_in)
Owner = Depends(owner_only)
Own = Depends(own_space)
Readable = Depends(readable_space)
Changeable = Depends(changeable_space)


def tuning_of(user: User) -> Tuning:
    return Tuning(**{**default_tuning().model_dump(), **get_userdata().settings(user.id)})


def limits() -> Limits:
    """What the owner set in the interface, else what .env says."""
    stored = get_userdata().settings("limits")
    return Limits(**stored) if stored else default_limits()


class Slots:
    """How many jobs each person, and everyone together, may have at the same time."""

    def __init__(self, each: int, total: int):
        self.each, self.total = each, total
        self._busy: Counter = Counter()
        self._lock = threading.Lock()

    def take(self, user: User) -> bool:
        with self._lock:
            if self._busy[user.id] >= self.each or self._busy.total() >= self.total:
                return False
            self._busy[user.id] += 1
            return True

    def free(self, user: User) -> None:
        with self._lock:
            self._busy[user.id] -= 1


uploads = Slots(MAX_WAITING_UPLOADS, 20)
answers = Slots(MAX_ANSWERS_EACH, MAX_ANSWERS)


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
def status(request: Request) -> Dict[str, Any]:
    # Whether questions and passages stay on the computer in front of the user
    local = request.state.direct and {config.LLM_PROVIDER, config.EMBEDDING_PROVIDER} == {"ollama"}
    return {"problem": models_problem(), "local": local}


# --------------------------------------------------------------- documents
def original_file(space: Space, name: str) -> Optional[Path]:
    path = space.files / Path(name).name
    return path if path.is_file() else None


def describe(space: Space, name: str) -> Dict[str, Any]:
    kind = KINDS.get(Path(name).suffix.lower(), "other")
    original = original_file(space, name)
    return {
        "name": name,
        "title": clean_doc_title(name),
        "kind": kind,
        "shared": space.shared,
        "has_original": original is not None,
        "has_pages": original is not None and kind in ("pdf", "image"),
    }


def has_document(space: Space, name: str) -> bool:
    return any(d["file_name"] == name for d in space.pipeline.list_indexed_documents())


def require_document(space: Space, name: str) -> None:
    if not has_document(space, name):
        raise HTTPException(404, "Không tìm thấy tài liệu này.")


def require_original(space: Space, name: str) -> Path:
    require_document(space, name)
    path = original_file(space, name)
    if path is None:
        raise HTTPException(404, "Không còn file gốc của tài liệu này.")
    return path


@app.get("/api/documents")
def documents(own: Space = Own) -> List[Dict[str, Any]]:
    try:
        return [
            describe(space, d["file_name"])
            for space in (get_shared(), own) for d in space.pipeline.list_indexed_documents()
        ]
    except Exception as exc:
        raise HTTPException(500, explain(exc))


def ingest(space: Space, user: User, temp_dir: Path, path: Path) -> Iterator[Dict[str, Any]]:
    """Runs the pipeline in a thread, started at once, and passes its progress on as it happens."""
    events: "queue.Queue[Optional[Dict[str, Any]]]" = queue.Queue()

    def work():
        try:
            with _ingest_lock:
                space.pipeline.rag_client.set_chunk_size(tuning_of(user).chunk_size)
                result = space.pipeline.process_document(
                    path,
                    progress_callback=lambda text, part: events.put({"type": "progress", "text": text, "part": part})
                )
                if result["status"] == "success":
                    shutil.move(str(path), str(space.files / path.name))
                    recommendation = (result.get("quality_assessment") or {}).get("recommendation")
                    scanned = (result.get("ocr_summary") or {}).get("scanned_pages")
                    events.put({
                        "type": "done",
                        "document": describe(space, path.name),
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
            uploads.free(user)
            events.put(None)

    # The thread finishes the job even if the browser is closed meanwhile
    threading.Thread(target=work, daemon=True).start()
    return iter(events.get, None)


RESERVED_NAME = re.compile(r"(?:con|prn|aux|nul|com\d|lpt\d)(?:\..*)?", re.IGNORECASE)
SIGNATURES = {
    ".docx": (b"PK",), ".xlsx": (b"PK",), ".xls": (b"\xd0\xcf\x11\xe0", b"PK"),
    ".png": (b"\x89PNG",), ".jpg": (b"\xff\xd8",), ".jpeg": (b"\xff\xd8",),
}


def file_problem(path: Path, user: User) -> Optional[str]:
    """Files that are not what their name says, or that would unpack into far more than was sent."""
    with open(path, "rb") as f:
        start = f.read(1024)
    suffix = path.suffix.lower()
    if not (b"%PDF" in start if suffix == ".pdf" else start.startswith(SIGNATURES[suffix])):
        return "Nội dung file không đúng với đuôi file. File có thể đã hỏng."
    if start.startswith(b"PK"):
        try:
            with zipfile.ZipFile(path) as z:
                if sum(entry.file_size for entry in z.infolist()) > MAX_UNPACKED_BYTES:
                    return "File này giải nén ra quá lớn nên không nhận."
        except zipfile.BadZipFile:
            return "Không mở được file này. File có thể đã hỏng."
    if suffix == ".pdf" and not user.owner:
        try:
            with pymupdf.open(path) as pdf:
                if len(pdf) > MAX_GUEST_PAGES:
                    return f"File dài hơn {MAX_GUEST_PAGES} trang. Bạn hãy chia nhỏ rồi thêm lại."
        except Exception:
            return "Không mở được file này. File có thể đã hỏng hoặc không phải PDF."
    return None


UNLIMITED = 10 ** 9


def stored_bytes(space: Space, but: str = "") -> int:
    return sum(f.stat().st_size for f in space.files.iterdir() if f.name != but)


@app.post("/api/documents")
def add_document(file: UploadFile, space: Space = Own) -> StreamingResponse:
    name = Path((file.filename or "").replace("\\", "/")).name
    if Path(name).suffix.lower() not in KINDS:
        raise HTTPException(415, "Chỉ nhận file PDF, Word (.docx), Excel và ảnh (.png, .jpg).")
    if len(name) > 150 or re.search(r'[<>:"|?*\x00-\x1f]', name) or RESERVED_NAME.fullmatch(name):
        raise HTTPException(400, "Tên file quá dài hoặc có ký tự lạ. Bạn hãy đổi tên rồi thêm lại.")
    problem = models_problem()
    if problem:
        raise HTTPException(503, problem)
    user, most = space.user, limits()
    # A new version of a document the owner shares replaces the shared one
    if user.owner and not has_document(space, name) and has_document(get_shared(), name):
        space = get_shared()
    if not user.owner:
        used = stored_bytes(space, but=name)
        if most.storage_mb is not None and used + (file.size or 0) > most.storage_mb * 1024 * 1024:
            raise HTTPException(413, f"Bạn đã dùng gần hết {most.storage_mb} MB. Hãy xóa bớt tài liệu cũ rồi thêm lại.")
        if not get_accounts().use(user.id, "uploads", UNLIMITED if most.uploads is None else most.uploads):
            raise HTTPException(429, f"Hôm nay bạn đã thêm đủ {most.uploads} file. Mai bạn thêm tiếp nhé.")
    if not uploads.take(user):
        raise HTTPException(429, "Đang có nhiều file chờ xử lý. Bạn đợi các file trước xong rồi thêm tiếp nhé.")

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
        problem = file_problem(temp_dir / name, user)
        if problem:
            raise HTTPException(400, problem)
    except BaseException:
        shutil.rmtree(temp_dir, ignore_errors=True)
        uploads.free(user)
        raise
    return ndjson(ingest(space, user, temp_dir, temp_dir / name))


@app.delete("/api/documents/{name}")
def remove_document(name: str, space: Space = Changeable) -> Dict[str, bool]:
    """
    Forgets a document. The owner's original file stays in the data folder; other people cannot
    see that folder, so theirs is really deleted.
    """
    require_document(space, name)
    try:
        with _change_lock:
            ok = space.pipeline.delete_document(name)
            original = original_file(space, name)
            if ok and original and not (space.user.owner or space.shared):
                original.unlink()
        return {"ok": ok}
    except Exception as exc:
        raise HTTPException(500, explain(exc))


class Sharing(BaseModel):
    shared: bool


@app.put("/api/documents/{name}/sharing")
def share_document(name: str, body: Sharing, user: User = Owner) -> Dict[str, Any]:
    """Moves a document of the owner into the shared library, or back. Its index moves along, so this is quick."""
    here, there = (get_space(user), get_shared()) if body.shared else (get_shared(), get_space(user))
    with _change_lock:
        require_document(here, name)
        if has_document(there, name):
            raise HTTPException(409, "Bên kia đã có một tài liệu cùng tên. Hãy xóa hoặc đổi tên một trong hai.")
        original = original_file(here, name)
        try:
            if original:
                shutil.copy2(original, there.files / name)
            here.pipeline.rag_client.copy_document(name, there.pipeline.rag_client)
        except Exception as exc:
            there.pipeline.delete_document(name)
            raise HTTPException(500, explain(exc))
        here.pipeline.delete_document(name)
        if original:
            original.unlink()
        return describe(there, name)


@app.get("/api/documents/{name}/text")
def document_text(name: str, space: Space = Readable) -> List[Dict[str, Any]]:
    require_document(space, name)
    return [
        {"location": readable_location(s["location"]), "text": passage(s["text"])}
        for s in space.pipeline.rag_client.get_document_sections(name)
    ]


@app.get("/api/documents/{name}/pages")
def page_count(name: str, space: Space = Readable) -> Dict[str, int]:
    with pymupdf.open(require_original(space, name)) as doc:
        return {"count": len(doc)}


class Marks(BaseModel):
    texts: List[str] = Field(default_factory=list, max_length=20)


def render_page(space: Space, name: str, number: int, texts: List[str]) -> Response:
    with pymupdf.open(require_original(space, name)) as doc:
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
def page_image(name: str, number: int, space: Space = Readable) -> Response:
    return render_page(space, name, number, [])


@app.post("/api/documents/{name}/pages/{number}")
def marked_page_image(name: str, number: int, marks: Marks, space: Space = Readable) -> Response:
    """The page with the given passages highlighted; X-Marked says whether they were found."""
    return render_page(space, name, number, marks.texts)


@app.get("/api/documents/{name}/file")
def download(name: str, space: Space = Readable) -> FileResponse:
    return FileResponse(require_original(space, name), filename=name)


# -------------------------------------------------------------------- chat
class Turn(BaseModel):
    role: str = Field(pattern="^(user|assistant)$")
    content: str = Field(max_length=50_000)


class Question(BaseModel):
    question: str = Field(min_length=1, max_length=4000)
    history: List[Turn] = Field(default_factory=list, max_length=50)
    document: Optional[str] = None
    shared: bool = False  # whether that document is in the shared library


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


def to_sources(space: Space, citations: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Citations grouped by place in the document, best first."""
    places: Dict[Any, Dict[str, Any]] = {}
    for c in citations:
        home = get_shared() if c.get("shared") else space
        key = (home.shared, c["source"], c["page"], c.get("location"))
        text = passage(c["text"])
        if key in places:
            places[key]["texts"].append(text)
        else:
            places[key] = {**describe(home, c["source"]), "page": c["page"], "location": readable_location(c.get("location")), "texts": [text]}
    return list(places.values())


def answer(space: Space, user: User, q: Question) -> Iterator[Dict[str, Any]]:
    # Taken here and not before: this always gives it back, even when the browser is closed meanwhile
    if not answers.take(user):
        yield {"type": "error", "text": "Máy đang bận trả lời các câu khác. Bạn đợi một chút rồi hỏi lại nhé."}
        return
    try:
        tuning = tuning_of(user)
        result = space.pipeline.stream_query(
            query_text=q.question,
            top_k=tuning.top_k,
            tuning=tuning.for_question(),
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
            "sources": relevant_sources(to_sources(space, result["citations"]), text),
            "followups": result["suggested_followups"],
        }
    except Exception as exc:
        yield {"type": "error", "text": explain(exc)}
    finally:
        answers.free(user)


@app.post("/api/chat")
def chat(q: Question, user: User = Me) -> StreamingResponse:
    space = get_shared() if q.document and q.shared else get_space(user)
    if q.document:
        require_document(space, q.document)
    most = limits().questions
    if not user.owner and not get_accounts().use(user.id, "questions", UNLIMITED if most is None else most):
        raise HTTPException(429, f"Hôm nay bạn đã hỏi đủ {most} câu. Mai bạn hỏi tiếp nhé.")
    return ndjson(answer(space, user, q))


# ----------------------------------------------------------- conversations
class SavedConversation(BaseModel):
    title: str = Field(max_length=200)
    updated: float
    messages: List[Dict[str, Any]] = Field(max_length=1000)


ConversationId = Annotated[str, PathParam(pattern=r"^[0-9a-f-]{36}$")]


@app.get("/api/conversations")
def conversations(user: User = Me) -> List[Dict[str, Any]]:
    return get_userdata().conversations(user.id)


@app.get("/api/conversations/{id}")
def conversation(id: ConversationId, user: User = Me) -> List[Dict[str, Any]]:
    messages = get_userdata().messages(user.id, id)
    if messages is None:
        raise HTTPException(404, "Không tìm thấy cuộc trò chuyện này.")
    return messages


@app.put("/api/conversations/{id}")
def save_conversation(id: ConversationId, body: SavedConversation, user: User = Me) -> Dict[str, bool]:
    get_userdata().save_conversation(user.id, id, body.title, body.updated, body.messages)
    return {"ok": True}


@app.delete("/api/conversations/{id}")
def remove_conversation(id: ConversationId, user: User = Me) -> Dict[str, bool]:
    get_userdata().remove_conversation(user.id, id)
    return {"ok": True}


# ---------------------------------------------------------------- settings
def make_backup() -> Path:
    with _ingest_lock, _change_lock:
        return backup.make(config.DATA_DIR, config.BACKUP_DIR, config.BACKUPS_KEPT)


def backup_status() -> Dict[str, Any]:
    return {"folder": str(config.BACKUP_DIR), "last": backup.latest(config.BACKUP_DIR), "error": backup.last_error}


@app.get("/api/settings")
def settings(request: Request, user: User = Me) -> Dict[str, Any]:
    result: Dict[str, Any] = {
        "tuning": tuning_of(user), "defaults": default_tuning(), "model": config.LLM_MODEL,
        "limits": limits().model_dump(), "usage": None, "computer": None,
    }
    if user.owner:
        # The startup entry belongs to whoever sits at the computer
        can_start = autostart.AVAILABLE and request.state.direct
        result["computer"] = {"backup": backup_status(), "autostart": autostart.is_on() if can_start else None}
    else:
        used = get_accounts().used(user.id)
        result["usage"] = {
            "questions": used.get("questions", 0), "uploads": used.get("uploads", 0),
            "storage_mb": round(stored_bytes(get_space(user)) / 1024 ** 2, 1),
        }
    return result


@app.put("/api/settings")
def save_settings(body: Tuning, user: User = Me) -> Tuning:
    get_userdata().save_settings(user.id, body.model_dump())
    return body


@app.delete("/api/settings")
def reset_settings(user: User = Me) -> Tuning:
    get_userdata().forget_settings(user.id)
    return default_tuning()


@app.put("/api/limits")
def save_limits(body: Limits, user: User = Owner) -> Limits:
    get_userdata().save_settings("limits", body.model_dump())
    return body


@app.post("/api/backup")
def back_up_now(user: User = Owner) -> Dict[str, Any]:
    try:
        backup.run(make_backup)
    except Exception:
        raise HTTPException(500, "Chưa sao lưu được. Hãy kiểm tra thư mục sao lưu và dung lượng còn trống.")
    return backup_status()


class Switch(BaseModel):
    on: bool


@app.put("/api/autostart")
def set_autostart(body: Switch, request: Request, user: User = Owner) -> Dict[str, bool]:
    if not (autostart.AVAILABLE and request.state.direct):
        raise HTTPException(403, "Chỉ bật tắt được ngay trên máy chạy HedgeDoc.")
    autostart.switch(body.on)
    return {"on": autostart.is_on()}


app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")
