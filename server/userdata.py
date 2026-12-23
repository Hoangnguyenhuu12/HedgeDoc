"""
Settings and conversations of each person, kept in one SQLite file (data/userdata.db).
With a key, the title and messages of a conversation are encrypted; the times are not.
"""

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Union

from HedgeDoc.server import sealing

KEPT_CONVERSATIONS = 100  # per person; the oldest go first

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings(owner TEXT PRIMARY KEY, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS conversations(
    user_id TEXT NOT NULL, id TEXT NOT NULL, title TEXT NOT NULL, updated REAL NOT NULL, messages TEXT NOT NULL,
    PRIMARY KEY(user_id, id));
"""


class UserData:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA secure_delete=ON")  # what is deleted is overwritten too
        try:
            with db:
                yield db
        finally:
            db.close()

    # ----------------------------------------------------------- settings
    def settings(self, owner: str) -> Dict[str, Any]:
        with self._db() as db:
            row = db.execute("SELECT data FROM settings WHERE owner=?", (owner,)).fetchone()
        return json.loads(row["data"]) if row else {}

    def save_settings(self, owner: str, data: Dict[str, Any]) -> None:
        with self._db() as db:
            db.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (owner, json.dumps(data)))

    def forget_settings(self, owner: str) -> None:
        with self._db() as db:
            db.execute("DELETE FROM settings WHERE owner=?", (owner,))

    # ------------------------------------------------------ conversations
    @staticmethod
    def _close(text: str, key: Optional[bytes], about: str) -> Union[str, bytes]:
        return sealing.seal(sealing.derive(key, "conversations"), text.encode(), about) if key else text

    @staticmethod
    def _read(stored: Union[str, bytes], key: Optional[bytes], about: str) -> Optional[str]:
        """None if this key does not open it."""
        if isinstance(stored, str):
            return stored
        text = sealing.unseal(sealing.derive(key, "conversations"), stored, about) if key else None
        return None if text is None else text.decode()

    def conversations(self, user_id: str, key: Optional[bytes] = None) -> List[Dict[str, Any]]:
        """Newest first, without their messages."""
        with self._db() as db:
            rows = db.execute(
                "SELECT id, title, updated FROM conversations WHERE user_id=? ORDER BY updated DESC", (user_id,)
            ).fetchall()
        opened = [{**dict(r), "title": self._read(r["title"], key, f"{user_id}:{r['id']}:title")} for r in rows]
        return [c for c in opened if c["title"] is not None]

    def messages(self, user_id: str, conversation: str, key: Optional[bytes] = None) -> Optional[List[Dict[str, Any]]]:
        with self._db() as db:
            row = db.execute(
                "SELECT messages FROM conversations WHERE user_id=? AND id=?", (user_id, conversation)
            ).fetchone()
        text = self._read(row["messages"], key, f"{user_id}:{conversation}:messages") if row else None
        return None if text is None else json.loads(text)

    def save_conversation(
        self, user_id: str, conversation: str, title: str, updated: float, messages: List[Dict[str, Any]],
        key: Optional[bytes] = None
    ) -> None:
        about, text = f"{user_id}:{conversation}", json.dumps(messages, ensure_ascii=False)
        with self._db() as db:
            db.execute(
                "INSERT OR REPLACE INTO conversations VALUES(?,?,?,?,?)",
                (user_id, conversation, self._close(title, key, f"{about}:title"), updated, self._close(text, key, f"{about}:messages")),
            )
            db.execute(
                "DELETE FROM conversations WHERE user_id=? AND id NOT IN "
                "(SELECT id FROM conversations WHERE user_id=? ORDER BY updated DESC LIMIT ?)",
                (user_id, user_id, KEPT_CONVERSATIONS),
            )

    def remove_conversation(self, user_id: str, conversation: str) -> None:
        with self._db() as db:
            db.execute("DELETE FROM conversations WHERE user_id=? AND id=?", (user_id, conversation))

    def forget_conversations(self, user_id: str) -> None:
        with self._db() as db:
            db.execute("DELETE FROM conversations WHERE user_id=?", (user_id,))
