"""
Accounts, sessions and usage limits, kept in one SQLite file (data/accounts.db).
Only hashes of passwords and session tokens are stored. Accounts are made on this computer
with scripts/manage_accounts.py: there is no way to sign up over the network.
"""

import hashlib
import hmac
import re
import secrets
import sqlite3
import threading
import time
import unicodedata
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Deque, Dict, Iterator, List, Optional

SESSION_IDLE = 7 * 86400  # signed out after a week without use
SESSION_MAX = 30 * 86400
MIN_PASSWORD, MAX_PASSWORD = 10, 128
LOG_LENGTH = 2000

# scrypt with the parameters OWASP recommends for 32 MB of memory
SCRYPT = {"n": 2 ** 15, "r": 8, "p": 3, "maxmem": 64 * 1024 * 1024}
_hashing = threading.Semaphore(2)  # a flood of sign-ins must not use up the memory

COMMON = ("password", "matkhau", "123456", "qwerty", "abc123", "iloveyou", "hedgedoc", "admin", "111111", "000000")

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
    id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE, password TEXT NOT NULL, owner INTEGER NOT NULL,
    locked INTEGER NOT NULL DEFAULT 0, must_change INTEGER NOT NULL DEFAULT 0, created REAL NOT NULL);
CREATE UNIQUE INDEX IF NOT EXISTS one_owner ON users(owner) WHERE owner = 1;
CREATE TABLE IF NOT EXISTS sessions(
    token TEXT PRIMARY KEY, user_id TEXT NOT NULL, created REAL NOT NULL, seen REAL NOT NULL);
CREATE TABLE IF NOT EXISTS usage(
    user_id TEXT, day TEXT, kind TEXT, count INTEGER NOT NULL, PRIMARY KEY(user_id, day, kind));
CREATE TABLE IF NOT EXISTS log(id INTEGER PRIMARY KEY, time REAL NOT NULL, name TEXT, ip TEXT, event TEXT NOT NULL);
"""


@dataclass(frozen=True)
class User:
    id: str
    name: str
    owner: bool
    must_change: bool = False
    locked: bool = False


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    with _hashing:
        return f"{salt.hex()}${hashlib.scrypt(password.encode(), salt=salt, **SCRYPT).hex()}"


def password_matches(password: str, stored: str) -> bool:
    salt, expected = stored.split("$")
    with _hashing:
        found = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), **SCRYPT)
    return hmac.compare_digest(found, bytes.fromhex(expected))


# Checked when the name is unknown, so that the answer takes as long as for a real account
_NOBODY = f"{'00' * 16}${'00' * 64}"


def clean_password(password: str) -> str:
    """The same password typed on another keyboard can be other bytes (é as one character or two)."""
    return unicodedata.normalize("NFC", password)


def password_problem(password: str, name: str) -> Optional[str]:
    plain = password.lower()
    if len(password) < MIN_PASSWORD:
        return f"Mật khẩu cần ít nhất {MIN_PASSWORD} ký tự."
    if len(password) > MAX_PASSWORD:
        return f"Mật khẩu dài tối đa {MAX_PASSWORD} ký tự."
    if name.lower() in plain:
        return "Mật khẩu không được chứa tên đăng nhập."
    if len(set(plain)) < 5 or any(len(plain.replace(word, "")) < 5 for word in COMMON):
        return "Mật khẩu này quá dễ đoán. Bạn thử ghép vài từ không liên quan với nhau."
    return None


def name_problem(name: str) -> Optional[str]:
    if not re.fullmatch(r"[a-z0-9](?:[a-z0-9._-]{1,30})[a-z0-9]", name):
        return "Tên đăng nhập dài 3–32 ký tự, chỉ gồm chữ thường không dấu, số và dấu . _ -"
    return None


class Accounts:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        """One transaction. The management program may change the file while the server runs."""
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def _user(row: sqlite3.Row) -> User:
        return User(row["id"], row["name"], bool(row["owner"]), bool(row["must_change"]), bool(row["locked"]))

    # ----------------------------------------------------------- accounts
    def users(self) -> List[User]:
        with self._db() as db:
            return [self._user(r) for r in db.execute("SELECT * FROM users ORDER BY created")]

    def get(self, user_id: str) -> Optional[User]:
        return next((u for u in self.users() if u.id == user_id), None)

    def exist(self) -> bool:
        with self._db() as db:
            return db.execute("SELECT 1 FROM users LIMIT 1").fetchone() is not None

    def add(self, name: str, password: str, must_change: bool = False) -> User:
        """The first account is the owner's: it takes over the documents already on this computer."""
        name, password = name.strip().lower(), clean_password(password)
        problem = name_problem(name) or password_problem(password, name)
        if problem:
            raise ValueError(problem)
        hashed = hash_password(password)
        try:
            with self._db() as db:
                db.execute("BEGIN IMMEDIATE")
                owner = db.execute("SELECT 1 FROM users LIMIT 1").fetchone() is None
                user = User("owner" if owner else secrets.token_hex(12), name, owner, must_change)
                db.execute(
                    "INSERT INTO users(id, name, password, owner, must_change, created) VALUES(?,?,?,?,?,?)",
                    (user.id, name, hashed, owner, must_change, time.time()),
                )
        except sqlite3.IntegrityError:
            raise ValueError("Tên đăng nhập này đã có người dùng.")
        return user

    def set_password(self, user_id: str, password: str, must_change: bool = False, keep: Optional[str] = None) -> None:
        """Signs the account out everywhere, except in the session whose token is given in `keep`."""
        password = clean_password(password)
        with self._db() as db:
            row = db.execute("SELECT name FROM users WHERE id=?", (user_id,)).fetchone()
        if row is None:
            raise ValueError("Không có tài khoản này.")
        problem = password_problem(password, row["name"])
        if problem:
            raise ValueError(problem)
        hashed = hash_password(password)
        with self._db() as db:
            db.execute("UPDATE users SET password=?, must_change=? WHERE id=?", (hashed, must_change, user_id))
            db.execute("DELETE FROM sessions WHERE user_id=? AND token<>?", (user_id, self._digest(keep or "")))

    def lock(self, user_id: str, locked: bool) -> None:
        with self._db() as db:
            db.execute("UPDATE users SET locked=? WHERE id=?", (locked, user_id))
            if locked:
                db.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))

    def check(self, name: str, password: str) -> Optional[User]:
        """The account, if the password is right and it is not locked. Never says which was wrong."""
        with self._db() as db:
            row = db.execute("SELECT * FROM users WHERE name=?", (name.strip().lower(),)).fetchone()
        right = password_matches(clean_password(password), row["password"] if row else _NOBODY)
        return self._user(row) if row and right and not row["locked"] else None

    # ----------------------------------------------------------- sessions
    @staticmethod
    def _digest(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    def open_session(self, user: User) -> str:
        token, now = secrets.token_urlsafe(32), time.time()
        with self._db() as db:
            db.execute("DELETE FROM sessions WHERE seen<? OR created<?", (now - SESSION_IDLE, now - SESSION_MAX))
            db.execute("INSERT INTO sessions VALUES(?,?,?,?)", (self._digest(token), user.id, now, now))
        return token

    def session_user(self, token: Optional[str]) -> Optional[User]:
        if not token:
            return None
        digest, now = self._digest(token), time.time()
        with self._db() as db:
            row = db.execute(
                "SELECT users.*, sessions.seen FROM sessions JOIN users ON users.id=sessions.user_id "
                "WHERE token=? AND seen>? AND sessions.created>? AND locked=0",
                (digest, now - SESSION_IDLE, now - SESSION_MAX),
            ).fetchone()
            if row and now - row["seen"] > 3600:
                db.execute("UPDATE sessions SET seen=? WHERE token=?", (now, digest))
        return self._user(row) if row else None

    def close_session(self, token: Optional[str]) -> None:
        with self._db() as db:
            db.execute("DELETE FROM sessions WHERE token=?", (self._digest(token or ""),))

    # -------------------------------------------------------- usage and log
    def use(self, user_id: str, kind: str, limit: int) -> bool:
        """Counts one use today, unless the limit is reached. One step, so parallel requests cannot pass it."""
        day = time.strftime("%Y-%m-%d")
        with self._db() as db:
            db.execute("DELETE FROM usage WHERE day<>?", (day,))
            return db.execute(
                "INSERT INTO usage SELECT ?,?,?,1 WHERE ?>0 "
                "ON CONFLICT(user_id, day, kind) DO UPDATE SET count=count+1 WHERE count<?",
                (user_id, day, kind, limit, limit),
            ).rowcount > 0

    def used(self, user_id: str) -> Dict[str, int]:
        """How often each limited thing was done today."""
        with self._db() as db:
            rows = db.execute("SELECT kind, count FROM usage WHERE user_id=? AND day=?", (user_id, time.strftime("%Y-%m-%d")))
            return {r["kind"]: r["count"] for r in rows}

    def note(self, event: str, name: str = "", ip: str = "") -> None:
        with self._db() as db:
            # Names come from strangers: keep them short and on one line
            name = re.sub(r"[^\w.@-]", "?", name)[:40]
            last = db.execute("INSERT INTO log(time, name, ip, event) VALUES(?,?,?,?)", (time.time(), name, ip, event)).lastrowid
            db.execute("DELETE FROM log WHERE id<=?", (last - LOG_LENGTH,))

    def recent(self, count: int = 30) -> List[Dict[str, Any]]:
        with self._db() as db:
            return [dict(r) for r in db.execute("SELECT * FROM log ORDER BY id DESC LIMIT ?", (count,))]


class RateLimit:
    """At most `limit` events per key in `seconds`. Kept in memory."""

    def __init__(self, limit: int, seconds: float):
        self.limit, self.seconds = limit, seconds
        self._events: Dict[Any, Deque[float]] = {}
        self._lock = threading.Lock()

    def take(self, key: Any) -> bool:
        """Counts an event; False when there were too many."""
        now = time.monotonic()
        with self._lock:
            if len(self._events) > 10_000:
                self._events = {k: e for k, e in self._events.items() if e and e[-1] > now - self.seconds}
            events = self._events.setdefault(key, deque())
            while events and events[0] <= now - self.seconds:
                events.popleft()
            if len(events) >= self.limit:
                return False
            events.append(now)
            return True

    def forget(self, key: Any) -> None:
        with self._lock:
            self._events.pop(key, None)
