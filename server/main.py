"""
Web server of HedgeDoc: serves the interface in web/ and the JSON API behind it.
It only listens on 127.0.0.1. Without accounts, only this computer can use it. Once there are
accounts (scripts/manage_accounts.py), everyone signs in, and other people can come in through an HTTPS
tunnel whose address is in HEDGEDOC_PUBLIC_HOST. Each person has a separate store of documents, and
can share single documents with others. What people other than the owner of the computer add is encrypted
with keys that only their password or recovery code opens (accounts.py, vault.py).
"""

import datetime
import json
import logging
import mimetypes
import queue
import re
import shutil
import tempfile
import threading
import time
import traceback
import zipfile
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, Dict, Iterator, List, Literal, Optional, Union
from urllib.parse import quote, urlparse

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
from HedgeDoc.server import autostart, backup, probe
from HedgeDoc.server.accounts import Accounts, RateLimit, User
from HedgeDoc.server.settings import Limits, Tuning, default_limits, default_tuning
from HedgeDoc.server.sharing import Share, Shares
from HedgeDoc.server.spaces import SealedSpace, Space
from HedgeDoc.server.userdata import UserData
from HedgeDoc.server.vault import Vault, link_secret
from HedgeDoc.services.rag_client import SharedDocument
from HedgeDoc.workflows.document_pipeline import DocumentPipelineOrchestrator

logger = logging.getLogger("hedgedoc")

WEB_DIR = Path(__file__).resolve().parent.parent / "web"
KINDS = {
    ".pdf": "pdf", ".docx": "word", ".xlsx": "excel", ".xls": "excel",
    ".png": "image", ".jpg": "image", ".jpeg": "image",
}
CHARS_PER_TOKEN = 2.5  # a cautious size for Vietnamese text, as in the RAG engine
LOCAL_HOSTS = {"localhost", "127.0.0.1", "[::1]", "testserver"}
FORWARDED = ("x-forwarded-for", "x-forwarded-host", "forwarded", "cf-connecting-ip")
MAX_UPLOAD_BYTES = 200 * 1024 * 1024
MAX_UNPACKED_BYTES = 500 * 1024 * 1024  # Word and Excel files are zip files
MAX_BODY_BYTES = 1024 * 1024  # of requests that are not uploads
MAX_CONVERSATION_BYTES = 2 * 1024 * 1024
MAX_GUEST_PAGES = 1000
MAX_GUEST_CHUNKS, MAX_CHUNKS = 10_000, 60_000  # per document: indexing one keeps the others waiting
MAX_WAITING_UPLOADS = 3  # per person
MAX_ANSWERS_EACH, MAX_ANSWERS = 2, 6  # being written at the same time
OLLAMA_OFF = "Bộ trả lời chưa chạy. Hãy mở lại HedgeDoc (hoặc mở Ollama) rồi thử lại."

app = FastAPI(title="HedgeDoc", docs_url=None, redoc_url=None, openapi_url=None)

IDLE = 30 * 60  # seconds until the documents of someone who does nothing leave the memory

_create_lock = threading.Lock()
_ingest_lock = threading.Lock()
_change_lock = threading.Lock()  # removing documents; a backup needs both locks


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
_shares: Optional[Shares] = None
_vault: Optional[Vault] = None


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


def get_shares() -> Shares:
    global _shares
    data = get_userdata()
    with _create_lock:
        if _shares is None or _shares._db != data._db:
            _shares = Shares(data)
        return _shares


def get_vault() -> Vault:
    global _vault
    data = get_userdata()
    with _create_lock:
        if _vault is None or _vault._db != data._db or _vault.folder != Path(config.USERS_DIR):
            _vault = Vault(data, config.USERS_DIR)
        return _vault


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
    # After the owner of the computer reset the password, one of these two
    recovery: str = Field(default="", max_length=100)
    start_over: bool = False


class Password(BaseModel):
    password: str = Field(min_length=1, max_length=256)


def public_user(user: Optional[User]) -> Optional[Dict[str, Any]]:
    return user and {
        "id": user.id, "name": user.name, "owner": user.owner, "must_change": user.must_change,
        "needs_recovery": user.needs_recovery,
    }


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
    response = JSONResponse({"user": public_user(user), "recovery": user.recovery})
    response.set_cookie(
        cookie_name(request), accounts.open_session(user), max_age=30 * 86400, path="/",
        httponly=True, samesite="strict", secure=request.url.scheme == "https",
    )
    return response


@app.post("/api/logout")
def logout(request: Request) -> JSONResponse:
    get_accounts().close_session(request.cookies.get(cookie_name(request)))
    if request.state.user:
        close_spaces(request.state.user.id)
    response = JSONResponse({"ok": True})
    response.delete_cookie(
        cookie_name(request), path="/", httponly=True, samesite="strict", secure=request.url.scheme == "https"
    )
    return response


def check_again(user: User, password: str, ip: str) -> User:
    """Whoever sits at a browser that is signed in must still know the password for this."""
    if not user.name:
        raise HTTPException(404, "Chưa có tài khoản nào.")
    if not login_by_name_and_ip.take((user.id, "password")):
        raise HTTPException(429, "Bạn đã thử quá nhiều lần. Hãy đợi 15 phút rồi thử lại.")
    checked = get_accounts().check(user.name, password)
    if checked is None:
        get_accounts().note("Sai mật khẩu khi đổi", user.name, ip)
        raise HTTPException(400, "Mật khẩu hiện tại không đúng.")
    return checked


def start_over(user: User) -> None:
    """Nobody can open what this person had any more, so it goes. Also what others shared with them."""
    with _change_lock:
        for document in get_vault().erase(user.id):
            get_shares().forget(user.id, document)
        get_shares().forget_person(user.id)
        get_userdata().forget_conversations(user.id)
        get_accounts().forget_key(user.id)
    close_spaces(user.id)


@app.post("/api/password")
def change_password(body: NewPassword, request: Request) -> Dict[str, Any]:
    accounts, ip, token = get_accounts(), request.client.host, request.cookies.get(cookie_name(request))
    user = check_again(request.state.user, body.current, ip)
    key = user.key
    if user.needs_recovery and not body.start_over:
        key = accounts.recover(user.id, body.recovery)
        if key is None:
            raise HTTPException(400, "Mã khôi phục không đúng.")
    if body.new == body.current:
        raise HTTPException(400, "Mật khẩu mới phải khác mật khẩu hiện tại.")
    try:
        accounts.set_password(user.id, body.new, keep=token, key=key)
    except ValueError as problem:
        raise HTTPException(400, str(problem))
    recovery = None
    if key is None:
        if user.needs_recovery:
            start_over(user)
        fresh = accounts.check(user.name, body.new)  # makes the key
        accounts.remember_key(token, fresh.key)
        recovery = fresh.recovery
    login_by_name_and_ip.forget((user.id, "password"))
    accounts.note("Đổi mật khẩu", user.name, ip)
    return {"ok": True, "recovery": recovery}


@app.post("/api/recovery")
def new_recovery(body: Password, request: Request) -> Dict[str, str]:
    """A new recovery code, for someone who lost theirs but still knows the password."""
    user = check_again(request.state.user, body.password, request.client.host)
    if not user.sealed:
        raise HTTPException(400, "Tài khoản chủ máy không cần mã khôi phục.")
    login_by_name_and_ip.forget((user.id, "password"))
    get_accounts().note("Tạo mã khôi phục mới", user.name, request.client.host)
    return {"recovery": get_accounts().new_recovery(user)}


# ------------------------------------------------- each person's own store
_spaces: Dict[str, Union[Space, SealedSpace]] = {}


def get_space(user: User) -> Union[Space, SealedSpace]:
    if user.sealed:
        return sealed_space(user.id, user, user)
    with _create_lock:
        if user.id not in _spaces:
            _spaces[user.id] = Space(user, config.RAW_DOCS_DIR, DocumentPipelineOrchestrator())
        return _spaces[user.id]


def sealed_space(name: str, host: User, reader: User, only: Optional[str] = None) -> SealedSpace:
    vault = get_vault()
    with _create_lock:
        space = _spaces.get(name)
        if space is None or space.reader.key != reader.key:
            space = _spaces[name] = SealedSpace(host, reader, vault, only)
        space.seen = time.monotonic()
        return space


def close_spaces(user_id: str) -> None:
    """Decrypted documents, and the key to them, leave the memory."""
    with _create_lock:
        for name in [n for n, s in _spaces.items() if isinstance(s, SealedSpace) and s.reader.id == user_id]:
            del _spaces[name]


def close_idle_spaces() -> None:
    with _create_lock:
        for name, space in list(_spaces.items()):
            if isinstance(space, SealedSpace) and time.monotonic() - space.seen > IDLE:
                del _spaces[name]


@dataclass(frozen=True)
class Place:
    """Where a document is and what the person asking may do with it: "owner", "editor" or "viewer"."""
    space: Union[Space, SealedSpace]
    role: str = "owner"
    share: Optional[Share] = None
    host: Optional[str] = None  # whose document it is, if it is someone else's
    name: str = ""  # of the document, if it is someone else's


def shared_places(user: User, share_id: Optional[str] = None) -> Dict[str, Place]:
    """What others share with this person, by the id of the share."""
    places = {}
    for share, role in get_shares().reachable(user.id, share_id):
        host = get_accounts().get(share.owner)
        if host is None:
            continue
        if host.sealed:
            space = sealed_space(f"{user.id}/{share.name}", host, user, only=share.name)
        else:
            space = get_space(host)
        # Not there if it was deleted, or if this person has not been given the key yet
        name = next((name for name, ref in space.listed().items() if ref == share.name), None)
        if name:
            places[share.id] = Place(space, role, share, host.name, name)
    return places


def find_place(user: User, name: str, share_id: Optional[str]) -> Place:
    """The document of that name in the person's own store, or the shared one with that id."""
    if not share_id:
        return Place(get_space(user))
    place = shared_places(user, share_id).get(share_id)
    if place is None or place.name != name:
        # The same words whether it never existed or is not shared any more
        raise HTTPException(404, "Không tìm thấy tài liệu này, hoặc bạn không còn được chia sẻ.")
    return place


def hand_out_keys(user: User) -> None:
    """
    Gives the people this person shares with the keys they do not have yet. Someone who had never
    signed in at the time of sharing has no key to lock them with until later.
    """
    readers = get_shares().readers(user.id)
    if not user.key or not readers:
        return
    vault, public = get_vault(), get_accounts().public_keys()
    for document, people in readers.items():
        held = vault.holders(document)
        missing = [p for p in people if p in public and held.get(p) != public[p]]
        opened = vault.open(document, user) if missing else None
        for person in missing if opened else ():
            vault.hand_over(opened, person, public[person])


def signed_in(request: Request) -> User:
    if request.state.user is None:
        raise HTTPException(401, "Bạn cần đăng nhập.")
    return request.state.user


def owner_only(user: User = Depends(signed_in)) -> User:
    if not user.owner:
        raise HTTPException(403, "Chỉ chủ máy làm được việc này.")
    return user


def readable_place(name: str, share: Optional[str] = None, user: User = Depends(signed_in)) -> Place:
    return find_place(user, name, share)


Me = Depends(signed_in)
Owner = Depends(owner_only)
Readable = Depends(readable_place)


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


def log_failure(exc: BaseException, user: User) -> None:
    """The message of an error can quote a document or its name, which for other people is nobody's business."""
    if user.sealed:
        logger.error("Request failed: %s\n%s", type(exc).__name__, "".join(traceback.format_tb(exc.__traceback__)))
    else:
        logger.error("Request failed", exc_info=exc)


def explain(exc: Exception, user: User) -> str:
    """What to tell the user about a failure; the technical detail goes to the log."""
    log_failure(exc, user)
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
def describe(place: Place, name: str, is_shared: Optional[bool] = None) -> Dict[str, Any]:
    space, share = place.space, place.share
    if share is None and is_shared is None:
        is_shared = space.listed().get(name) in get_shares().shared_names(space.user.id)
    kind = KINDS.get(Path(name).suffix.lower(), "other")
    has_original = space.has_original(name)
    return {
        "name": name,
        "title": clean_doc_title(name),
        "kind": kind,
        "share": share and share.id,
        "role": place.role,
        "host": place.host,
        "is_shared": share is not None or is_shared,
        "has_original": has_original,
        "has_pages": has_original and kind in ("pdf", "image"),
    }


def require_document(space: Union[Space, SealedSpace], name: str) -> str:
    """Returns what a share calls the document."""
    ref = space.listed().get(name)
    if ref is None:
        raise HTTPException(404, "Không tìm thấy tài liệu này.")
    return ref


def require_original(space: Union[Space, SealedSpace], name: str) -> Union[Path, bytes]:
    require_document(space, name)
    original = space.original(name)
    if original is None:
        raise HTTPException(404, "Không còn file gốc của tài liệu này.")
    return original


def open_original(space: Union[Space, SealedSpace], name: str) -> pymupdf.Document:
    original = require_original(space, name)
    if isinstance(original, bytes):
        return pymupdf.open(stream=original, filetype=Path(name).suffix.lstrip(".").lower())
    return pymupdf.open(original)


@app.get("/api/documents")
def documents(user: User = Me) -> List[Dict[str, Any]]:
    try:
        if user.sealed:
            hand_out_keys(user)
        own, shared = get_space(user), get_shares().shared_names(user.id)
        return [describe(Place(own), name, ref in shared) for name, ref in own.listed().items()] + [
            describe(place, place.name) for place in shared_places(user).values()
        ]
    except Exception as exc:
        raise HTTPException(500, explain(exc, user))


def ingest(place: Place, user: User, temp_dir: Path, path: Path) -> Iterator[Dict[str, Any]]:
    """Runs the pipeline in a thread, started at once, and passes its progress on as it happens."""
    events: "queue.Queue[Optional[Dict[str, Any]]]" = queue.Queue()
    space = place.space
    private = user.sealed or space.user.sealed

    def still_allowed() -> bool:
        """An editor may have lost the document while the file was waiting."""
        return place.share is None or getattr(shared_places(user, place.share.id).get(place.share.id), "role", "") == "editor"

    def tell(text: str, part: float) -> None:
        events.put({"type": "progress", "text": text, "part": part})

    def work():
        try:
            tell("Đang kiểm tra tài liệu…", 0.1)
            problem = probe.problem(path)
            if problem:
                logger.warning("%s refused: %s", "A file" if private else path.name, problem)
                return events.put({"type": "error", "text": problem})
            if _ingest_lock.locked():
                tell("Đang chờ file khác xong…", 0.1)
            with _ingest_lock:
                if not still_allowed():
                    return events.put({"type": "error", "text": "Bạn không còn quyền sửa tài liệu này."})
                worker = space.worker()
                worker.rag_client.prepare(
                    tuning_of(user).chunk_size, MAX_CHUNKS if user.owner else MAX_GUEST_CHUNKS,
                    lambda part: tell(f"Đang ghi nhớ nội dung… {round(part * 100)}%", part)
                )
                result = worker.process_document(path, progress_callback=tell)
                if result["status"] == "success":
                    with _change_lock:
                        space.keep(path, worker)
                    recommendation = (result.get("quality_assessment") or {}).get("recommendation")
                    scanned = (result.get("ocr_summary") or {}).get("scanned_pages")
                    events.put({
                        "type": "done",
                        "document": describe(place, path.name),
                        "notice": result.get("notice") or (
                            "Bản scan hơi mờ, nên kiểm tra lại số liệu trên trang gốc."
                            if scanned and recommendation == "enhance_before_ocr" else None
                        ),
                    })
                else:
                    if private:
                        logger.warning("A file could not be read")
                    else:
                        logger.warning("%s: %s %s", path.name, result.get("message"), result.get("detail", ""))
                    events.put({"type": "error", "text": result.get("message")})
        except Exception as exc:
            events.put({"type": "error", "text": explain(exc, space.user if space.user.sealed else user)})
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


def count_use(user: User, kind: str, most: Optional[int]) -> bool:
    """Counts one use; False if the person has none left today. The owner is counted but never limited."""
    return get_accounts().use(user.id, kind, UNLIMITED if user.owner or most is None else most)


@app.post("/api/documents")
def add_document(file: UploadFile, share: Optional[str] = None, user: User = Me) -> StreamingResponse:
    """Adds a document, or a new version of the one with that name; with ?share=, of someone else's document."""
    name = Path((file.filename or "").replace("\\", "/")).name
    if Path(name).suffix.lower() not in KINDS:
        raise HTTPException(415, "Chỉ nhận file PDF, Word (.docx), Excel và ảnh (.png, .jpg).")
    if len(name) > 150 or re.search(r'[<>:"|?*\x00-\x1f]', name) or RESERVED_NAME.fullmatch(name):
        raise HTTPException(400, "Tên file quá dài hoặc có ký tự lạ. Bạn hãy đổi tên rồi thêm lại.")
    problem = models_problem()
    if problem:
        raise HTTPException(503, problem)
    place, most = find_place(user, name, share), limits()
    if place.role == "viewer":
        raise HTTPException(403, "Bạn chỉ được xem tài liệu này.")
    if not place.space.user.owner:  # the room is that of the person whose document it is
        used = place.space.used(but=name)
        if most.storage_mb is not None and used + (file.size or 0) > most.storage_mb * 1024 * 1024:
            whose = "Bạn đã dùng" if share is None else "Chủ tài liệu đã dùng"
            raise HTTPException(413, f"{whose} gần hết {most.storage_mb} MB. Cần xóa bớt tài liệu cũ rồi thêm lại.")
    if not count_use(user, "uploads", most.uploads):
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
    return ndjson(ingest(place, user, temp_dir, temp_dir / name))


@app.delete("/api/documents/{name}")
def remove_document(name: str, user: User = Me) -> Dict[str, bool]:
    """
    Forgets a document. The owner's original file stays in the data folder; other people cannot
    see that folder, so theirs is really deleted.
    """
    space = get_space(user)
    with _change_lock:
        ref = require_document(space, name)
        try:
            ok = space.remove(name)
            if ok:
                get_shares().forget(user.id, ref)
            return {"ok": ok}
        except Exception as exc:
            raise HTTPException(500, explain(exc, user))


Role = Literal["viewer", "editor"]


class Person(BaseModel):
    name: str = Field(max_length=64)
    role: Role


class Sharing(BaseModel):
    people: List[Person] = Field(max_length=100)
    access: Literal["restricted", "everyone", "link"]
    role: Role  # of "everyone" and "link"


def sharing_of(request: Request, user: User, ref: str) -> Dict[str, Any]:
    shares, accounts = get_shares(), get_accounts()
    share = shares.of_document(user.id, ref)
    ready, secret = set(accounts.public_keys()), None
    if user.sealed and share:
        ready, opened = set(get_vault().holders(ref)), get_vault().open(ref, user)
        secret = opened and get_vault().link_key(opened, user)
    names = {u.id: u.name for u in accounts.users()}
    # "localhost" in a link would lead other people to their own computer
    base = f"https://{config.PUBLIC_HOST}" if config.PUBLIC_HOST else str(request.base_url).rstrip("/")
    return {
        "people": [
            # Waiting: has never signed in, so there is no key yet to give them the document with
            {"name": names[i], "role": r, "waiting": user.sealed and i not in ready}
            for i, r in shares.people(share).items() if i in names
        ] if share else [],
        "access": share.access if share else "restricted",
        "role": share.role if share else "viewer",
        # What follows the # stays in the browser: the link opens the document, and the server does not log it
        "link": f"{base}/?doc={share.id}" + (f"#{link_secret(secret)}" if secret else "") if share else None,
        # Only the owner knows who has an account; other people type the name of who they mean
        "known": [u.name for u in accounts.users() if u.id != user.id] if user.owner else [],
    }


def require_accounts(user: User) -> None:
    if not user.name:
        raise HTTPException(400, "Cần có tài khoản cho mọi người trước. Hãy mở Manage Accounts.bat.")


@app.get("/api/documents/{name}/sharing")
def sharing(name: str, request: Request, user: User = Me) -> Dict[str, Any]:
    require_accounts(user)
    return sharing_of(request, user, require_document(get_space(user), name))


@app.put("/api/documents/{name}/sharing")
def change_sharing(name: str, body: Sharing, request: Request, user: User = Me) -> Dict[str, Any]:
    """Only the person who added a document decides who else may use it."""
    require_accounts(user)
    ids = {u.name: u.id for u in get_accounts().users()}
    people = {}
    for person in body.people:
        wanted = person.name.strip().lower()
        if wanted == user.name:
            raise HTTPException(400, "Bạn là chủ của tài liệu này rồi.")
        if wanted not in ids:
            raise HTTPException(400, f"Không có tài khoản nào tên {wanted}.")
        people[ids[wanted]] = person.role
    with _change_lock:
        ref = require_document(get_space(user), name)
        get_shares().save(user.id, ref, body.access, body.role, people)
        if user.sealed:
            readers, public = get_shares().readers(user.id).get(ref, set()), get_accounts().public_keys()
            get_vault().grant(
                get_vault().open(ref, user), user, {p: public[p] for p in readers if p in public},
                everyone=body.access == "everyone", link=body.access == "link"
            )
    return sharing_of(request, user, ref)


class LinkKey(BaseModel):
    key: str = Field(default="", max_length=100)  # what follows the # in the link


@app.post("/api/shares/{id}")
def open_shared(id: str, body: Optional[LinkKey] = None, user: User = Me) -> Dict[str, Any]:
    """Follows a link to a document. From then on it is in the person's list."""
    share = get_shares().get(id)
    if share and share.owner == user.id:  # the link of their own document
        for name, ref in get_space(user).listed().items():
            if ref == share.name:
                return describe(Place(get_space(user)), name)
    elif share and share.access == "link":
        host = get_accounts().get(share.owner)
        if host and (not host.sealed or get_vault().follow_link(share.name, body.key if body else "", user)):
            get_shares().open_link(id, user.id)
    place = shared_places(user, id).get(id)
    if place is None:
        raise HTTPException(404, "Link này không còn dùng được, hoặc tài liệu chưa được chia sẻ với bạn.")
    return describe(place, place.name)


@app.delete("/api/shares/{id}")
def leave_shared(id: str, user: User = Me) -> Dict[str, bool]:
    """Takes a document of someone else off one's own list."""
    share = get_shares().get(id)
    if share and share.owner != user.id:
        get_shares().leave(id, user.id)
        get_vault().take_back(share.name, user.id)
    return {"ok": True}


@app.get("/api/documents/{name}/text")
def document_text(name: str, place: Place = Readable) -> List[Dict[str, Any]]:
    require_document(place.space, name)
    return [
        {"location": readable_location(s["location"]), "text": passage(s["text"])}
        for s in place.space.ready().rag_client.get_document_sections(name)
    ]


@app.get("/api/documents/{name}/pages")
def page_count(name: str, place: Place = Readable) -> Dict[str, int]:
    with open_original(place.space, name) as doc:
        return {"count": len(doc)}


class Marks(BaseModel):
    texts: List[str] = Field(default_factory=list, max_length=20)


def render_page(space: Space, name: str, number: int, texts: List[str]) -> Response:
    with open_original(space, name) as doc:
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
        # A page can be drawn very long; this many pixels are plenty
        zoom = min(zoom, (20_000_000 / max(page.rect.width * page.rect.height, 1)) ** 0.5)
        image = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom)).tobytes("jpg")
        return Response(image, media_type="image/jpeg", headers={"X-Marked": "1" if quads else "0"})


@app.get("/api/documents/{name}/pages/{number}")
def page_image(name: str, number: int, place: Place = Readable) -> Response:
    return render_page(place.space, name, number, [])


@app.post("/api/documents/{name}/pages/{number}")
def marked_page_image(name: str, number: int, marks: Marks, place: Place = Readable) -> Response:
    """The page with the given passages highlighted; X-Marked says whether they were found."""
    return render_page(place.space, name, number, marks.texts)


@app.get("/api/documents/{name}/file")
def download(name: str, place: Place = Readable) -> Response:
    original = require_original(place.space, name)
    if isinstance(original, Path):
        return FileResponse(original, filename=name)
    return Response(
        original, media_type=mimetypes.guess_type(name)[0] or "application/octet-stream",
        headers={"Content-Disposition": f"attachment; filename*=utf-8''{quote(name, safe='')}"}
    )


# -------------------------------------------------------------------- chat
class Turn(BaseModel):
    role: str = Field(pattern="^(user|assistant)$")
    content: str = Field(max_length=50_000)


class Question(BaseModel):
    question: str = Field(min_length=1, max_length=4000)
    history: List[Turn] = Field(default_factory=list, max_length=50)
    document: Optional[str] = None
    share: Optional[str] = None  # which shared document it is, if it is not one's own
    summary: str = Field(default="", max_length=8000)  # of what came before the history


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


def to_sources(space: Space, citations: List[Dict[str, Any]], shared: Dict[str, Place]) -> List[Dict[str, Any]]:
    """Citations grouped by place in the document, best first."""
    places: Dict[Any, Dict[str, Any]] = {}
    known, public = space.listed(), get_shares().shared_names(space.user.id)
    for c in citations:
        home = shared.get(c["share"]) if c.get("share") else Place(space)
        if home is None:
            continue
        key = (c.get("share"), c["source"], c["page"], c.get("location"))
        text = passage(c["text"])
        if key in places:
            places[key]["texts"].append(text)
        else:
            places[key] = {**describe(home, c["source"], known.get(c["source"]) in public), "page": c["page"], "location": readable_location(c.get("location")), "texts": [text]}
    return list(places.values())


RECENT_TURNS = 2  # kept word for word when the rest is summarised


def remembered(space: Space, q: Question, tuning: Tuning) -> Iterator[Dict[str, Any]]:
    """
    Tells the browser when it shortened the history, and returns the turns to give to the model.
    A long history leaves less room for passages and makes a small model slower and less exact.
    """
    turns = [t.model_dump() for t in q.history]
    if q.summary:
        turns.insert(0, {"role": "summary", "content": q.summary})
    if not tuning.auto_compact:
        return turns[-6:]
    size = sum(len(t["content"]) for t in turns) / CHARS_PER_TOKEN
    if size <= tuning.compact_at or len(q.history) <= RECENT_TURNS:
        return turns
    yield {"type": "compacting"}
    try:
        summary = space.pipeline.coordinator.research_agent.compact(turns[:-RECENT_TURNS])[:8000]
    except Exception as exc:
        log_failure(exc, space.user)
        return turns[-6:]
    if not summary:
        return turns[-6:]
    yield {"type": "compacted", "summary": summary, "kept": RECENT_TURNS}
    return [{"role": "summary", "content": summary}] + turns[-RECENT_TURNS:]


def answer(space: Space, user: User, q: Question) -> Iterator[Dict[str, Any]]:
    # Taken here and not before: this always gives it back, even when the browser is closed meanwhile
    if not answers.take(user):
        yield {"type": "error", "text": "Máy đang bận trả lời các câu khác. Bạn đợi một chút rồi hỏi lại nhé."}
        return
    try:
        tuning, shared = tuning_of(user), shared_places(user)
        history = yield from remembered(space, q, tuning)
        result = space.ready().stream_query(
            query_text=q.question,
            top_k=tuning.top_k,
            tuning=tuning.for_question(),
            chat_history=history,
            doc_name=q.document,
            shared=[SharedDocument(key, p.name, p.space.ready().rag_client) for key, p in shared.items()],
            share=q.share if q.document else None
        )
        yield {"type": "started"}
        text = ""
        for token in result["stream"]:
            text += token
            yield {"type": "token", "text": token}
        yield {
            "type": "done",
            "sources": relevant_sources(to_sources(space, result["citations"], shared), text),
            "followups": result["suggested_followups"],
        }
    except Exception as exc:
        yield {"type": "error", "text": explain(exc, user)}
    finally:
        answers.free(user)


@app.post("/api/chat")
def chat(q: Question, user: User = Me) -> StreamingResponse:
    space, most = get_space(user), limits().questions
    if q.document:
        require_document(find_place(user, q.document, q.share).space, q.document)
    if not count_use(user, "questions", most):
        raise HTTPException(429, f"Hôm nay bạn đã hỏi đủ {most} câu. Mai bạn hỏi tiếp nhé.")
    return ndjson(answer(space, user, q))


# ----------------------------------------------------------- conversations
class SavedConversation(BaseModel):
    title: str = Field(max_length=200)
    updated: float
    messages: List[Dict[str, Any]] = Field(max_length=1000)


ConversationId = Annotated[str, PathParam(pattern=r"^[0-9a-f-]{36}$")]


def conversation_key(user: User) -> Optional[bytes]:
    return user.key if user.sealed else None


@app.get("/api/conversations")
def conversations(user: User = Me) -> List[Dict[str, Any]]:
    return get_userdata().conversations(user.id, conversation_key(user))


@app.get("/api/conversations/{id}")
def conversation(id: ConversationId, user: User = Me) -> List[Dict[str, Any]]:
    messages = get_userdata().messages(user.id, id, conversation_key(user))
    if messages is None:
        raise HTTPException(404, "Không tìm thấy cuộc trò chuyện này.")
    return messages


@app.put("/api/conversations/{id}")
def save_conversation(id: ConversationId, body: SavedConversation, user: User = Me) -> Dict[str, bool]:
    get_userdata().save_conversation(user.id, id, body.title, body.updated, body.messages, conversation_key(user))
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
        "limits": limits().model_dump(), "computer": None,
    }
    if user.owner:
        # The startup entry belongs to whoever sits at the computer
        can_start = autostart.AVAILABLE and request.state.direct
        result["computer"] = {"backup": backup_status(), "autostart": autostart.is_on() if can_start else None}
    return result


def next_midnight() -> float:
    """When the daily counts start again, by the clock of this computer."""
    tomorrow = datetime.date.today() + datetime.timedelta(days=1)
    return datetime.datetime.combine(tomorrow, datetime.time()).timestamp()


@app.get("/api/usage")
def usage(user: User = Me) -> Dict[str, Any]:
    def used(who: User) -> Dict[str, Any]:
        today = get_accounts().used(who.id)
        return {
            "questions": today.get("questions", 0), "uploads": today.get("uploads", 0),
            "storage_mb": round((get_vault().size(who.id) if who.sealed else get_space(who).used()) / 1024 ** 2, 1),
        }

    nothing = Limits(questions=None, uploads=None, storage_mb=None)
    return {
        "used": used(user),
        "limits": nothing if user.owner else limits().model_dump(),
        "resets": next_midnight(),
        "people": [{"name": u.name, **used(u)} for u in get_accounts().users() if not u.owner] if user.owner else None,
        "guest_limits": limits().model_dump() if user.owner else None,
    }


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
