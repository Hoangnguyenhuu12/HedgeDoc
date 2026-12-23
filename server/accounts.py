"""
Accounts, sessions and usage limits, kept in one SQLite file (data/accounts.db).
Only hashes of passwords and session tokens are stored. Each account also has a secret key that opens
its documents (vault.py) and conversations. It is stored only locked: with the password, with a
recovery code that is shown once, and with the token of each session. Whoever has just this file, or
resets a password, cannot get at it. Accounts are made on this computer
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
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Deque, Dict, Iterator, List, Optional

from HedgeDoc.server import sealing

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
CREATE TABLE IF NOT EXISTS keys(
    user_id TEXT PRIMARY KEY, public BLOB NOT NULL, salt BLOB NOT NULL, by_password BLOB, by_recovery BLOB);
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
    needs_recovery: bool = False  # the password was reset, so only the recovery code still opens the key
    key: Optional[bytes] = field(default=None, repr=False, compare=False)
    recovery: Optional[str] = field(default=None, repr=False, compare=False)  # only when it was just made

    @property
    def sealed(self) -> bool:
        """Everyone's documents and conversations are encrypted, except those of the owner of the computer."""
        return not self.owner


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


# No letters or digits that look alike
LETTERS = "abcdefghjkmnpqrstuvwxyz23456789"


def new_code(groups: int) -> str:
    return "-".join("".join(secrets.choice(LETTERS) for _ in range(4)) for _ in range(groups))


def _key_from_code(code: str) -> bytes:
    """Eight groups are 158 random bits: too many to guess, so this need not be slow."""
    return sealing.derive(re.sub(r"[^a-z0-9]", "", code.lower()).encode(), "recovery code")


class Accounts:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)
            if "key" not in {r["name"] for r in db.execute("PRAGMA table_info(sessions)")}:
                db.execute("ALTER TABLE sessions ADD COLUMN key BLOB")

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

    def set_password(
        self, user_id: str, password: str, must_change: bool = False, keep: Optional[str] = None, key: Optional[bytes] = None
    ) -> None:
        """
        Signs the account out everywhere, except in the session whose token is given in `keep`.
        Without `key`, the key of the account can only be opened with the recovery code afterwards.
        """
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
            db.execute("UPDATE keys SET by_password=NULL WHERE user_id=?", (user_id,))
            db.execute("UPDATE sessions SET key=NULL WHERE user_id=?", (user_id,))
            if key:
                salt = secrets.token_bytes(16)
                db.execute(
                    "UPDATE keys SET salt=?, by_password=? WHERE user_id=?",
                    (salt, sealing.seal(self._password_key(password, salt), key, user_id), user_id)
                )
        if key and keep:
            self.remember_key(keep, key)

    def lock(self, user_id: str, locked: bool) -> None:
        with self._db() as db:
            db.execute("UPDATE users SET locked=? WHERE id=?", (locked, user_id))
            if locked:
                db.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))

    def check(self, name: str, password: str) -> Optional[User]:
        """
        The account with its key, if the password is right and it is not locked. Never says which was wrong.
        The key is made here the first time; not with a temporary password, which someone else knows.
        """
        with self._db() as db:
            row = db.execute("SELECT * FROM users WHERE name=?", (name.strip().lower(),)).fetchone()
        right = password_matches(clean_password(password), row["password"] if row else _NOBODY)
        if not (row and right) or row["locked"]:
            return None
        user = self._user(row)
        return replace(user, needs_recovery=self._has_key(user.id)) if user.must_change else self._unlock(user, clean_password(password))

    # --------------------------------------------------------------- keys
    @staticmethod
    def _password_key(password: str, salt: bytes) -> bytes:
        # Another salt than that of the hash beside it, which would otherwise be this key
        with _hashing:
            return sealing.key_from_password(password, salt, SCRYPT)

    def _has_key(self, user_id: str) -> bool:
        with self._db() as db:
            return db.execute("SELECT 1 FROM keys WHERE user_id=?", (user_id,)).fetchone() is not None

    def _unlock(self, user: User, password: str) -> User:
        with self._db() as db:
            row = db.execute("SELECT * FROM keys WHERE user_id=?", (user.id,)).fetchone()
        if row and row["by_password"]:
            key = sealing.unseal(self._password_key(password, row["salt"]), row["by_password"], user.id)
            if key:
                return replace(user, key=key)
        if row and user.sealed:
            return replace(user, needs_recovery=True, must_change=True)
        # The owner's own documents need no key: a new one loses nothing, and what others share comes again
        key, salt, code = sealing.new_key(), secrets.token_bytes(16), new_code(8)
        with self._db() as db:
            db.execute("INSERT OR REPLACE INTO keys VALUES(?,?,?,?,?)", (
                user.id, sealing.public_of(key), salt, sealing.seal(self._password_key(password, salt), key, user.id),
                sealing.seal(_key_from_code(code), key, user.id) if user.sealed else None
            ))
        return replace(user, key=key, recovery=code if user.sealed else None)

    def recover(self, user_id: str, code: str) -> Optional[bytes]:
        with self._db() as db:
            row = db.execute("SELECT by_recovery FROM keys WHERE user_id=?", (user_id,)).fetchone()
        return sealing.unseal(_key_from_code(code), row["by_recovery"], user_id) if row and row["by_recovery"] else None

    def new_recovery(self, user: User) -> str:
        """The code before this one stops working."""
        code = new_code(8)
        with self._db() as db:
            db.execute("UPDATE keys SET by_recovery=? WHERE user_id=?", (sealing.seal(_key_from_code(code), user.key, user.id), user.id))
        return code

    def forget_key(self, user_id: str) -> None:
        with self._db() as db:
            db.execute("DELETE FROM keys WHERE user_id=?", (user_id,))

    def public_keys(self) -> Dict[str, bytes]:
        """Of everyone who has signed in with a password of their own."""
        with self._db() as db:
            return {r["user_id"]: r["public"] for r in db.execute("SELECT user_id, public FROM keys")}

    def remember_key(self, token: str, key: bytes) -> None:
        """Locked with the token, which only the browser has: signing in again after a restart is not needed."""
        digest = self._digest(token)
        with self._db() as db:
            db.execute("UPDATE sessions SET key=? WHERE token=?", (sealing.seal(self._token_key(token), key, digest), digest))

    @staticmethod
    def _token_key(token: str) -> bytes:
        return sealing.derive(token.encode(), "session")

    # ----------------------------------------------------------- sessions
    @staticmethod
    def _digest(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    def open_session(self, user: User) -> str:
        token, now = secrets.token_urlsafe(32), time.time()
        with self._db() as db:
            db.execute("DELETE FROM sessions WHERE seen<? OR created<?", (now - SESSION_IDLE, now - SESSION_MAX))
            db.execute("INSERT INTO sessions(token, user_id, created, seen) VALUES(?,?,?,?)", (self._digest(token), user.id, now, now))
        if user.key:
            self.remember_key(token, user.key)
        return token

    def session_user(self, token: Optional[str]) -> Optional[User]:
        if not token:
            return None
        digest, now = self._digest(token), time.time()
        with self._db() as db:
            row = db.execute(
                "SELECT users.*, sessions.seen, sessions.key FROM sessions JOIN users ON users.id=sessions.user_id "
                "WHERE token=? AND seen>? AND sessions.created>? AND locked=0",
                (digest, now - SESSION_IDLE, now - SESSION_MAX),
            ).fetchone()
            if row and now - row["seen"] > 3600:
                db.execute("UPDATE sessions SET seen=? WHERE token=?", (now, digest))
        if row is None:
            return None
        user = self._user(row)
        if user.must_change:
            return replace(user, needs_recovery=self._has_key(user.id))
        key = row["key"] and sealing.unseal(self._token_key(token), row["key"], digest)
        if key is None:
            with self._db() as db:
                lost = db.execute("SELECT 1 FROM keys WHERE user_id=? AND by_password IS NULL", (user.id,)).fetchone()
            # A session from before there were keys ends here: signing in once makes one
            return replace(user, needs_recovery=True, must_change=True) if lost and user.sealed else None
        return replace(user, key=key)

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
