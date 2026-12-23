"""
Who may use a document besides the person who added it: chosen people, everyone with an account, or
anyone signed in who opened its link. Kept in data/userdata.db beside settings and conversations.
"""

import secrets
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from HedgeDoc.server.userdata import UserData

SCHEMA = """
CREATE TABLE IF NOT EXISTS shares(
    id TEXT PRIMARY KEY, owner TEXT NOT NULL, name TEXT NOT NULL,
    access TEXT NOT NULL, role TEXT NOT NULL, UNIQUE(owner, name));
CREATE TABLE IF NOT EXISTS share_people(
    share TEXT NOT NULL, user_id TEXT NOT NULL, role TEXT NOT NULL, PRIMARY KEY(share, user_id));
CREATE TABLE IF NOT EXISTS share_opened(share TEXT NOT NULL, user_id TEXT NOT NULL, PRIMARY KEY(share, user_id));
"""

# A share with the role it gives one person: their own one, or the one of everybody if that allows more
REACHABLE = """
SELECT s.*, p.role AS own_role, s.access = 'everyone' OR (s.access = 'link' AND o.user_id IS NOT NULL) AS general
FROM shares s
LEFT JOIN share_people p ON p.share = s.id AND p.user_id = :user
LEFT JOIN share_opened o ON o.share = s.id AND o.user_id = :user
WHERE s.owner != :user AND (own_role IS NOT NULL OR general)
"""


@dataclass(frozen=True)
class Share:
    id: str  # cannot be guessed: it is what a link carries
    owner: str
    name: str
    access: str  # "restricted", "everyone" or "link"
    role: str  # what "everyone" and "link" allow: "viewer" or "editor"


class Shares:
    def __init__(self, data: UserData):
        self._db = data._db
        with self._db() as db:
            db.executescript(SCHEMA)

    @staticmethod
    def _share(row) -> Share:
        return Share(row["id"], row["owner"], row["name"], row["access"], row["role"])

    def of_document(self, owner: str, name: str) -> Optional[Share]:
        with self._db() as db:
            row = db.execute("SELECT * FROM shares WHERE owner=? AND name=?", (owner, name)).fetchone()
        return self._share(row) if row else None

    def people(self, share: Share) -> Dict[str, str]:
        with self._db() as db:
            return {r["user_id"]: r["role"] for r in db.execute(
                "SELECT user_id, role FROM share_people WHERE share=? ORDER BY rowid", (share.id,)
            )}

    def shared_names(self, owner: str) -> set:
        """Names of a person's documents that someone else can use now."""
        with self._db() as db:
            return {r["name"] for r in db.execute(
                "SELECT name FROM shares WHERE owner=? AND "
                "(access != 'restricted' OR EXISTS(SELECT 1 FROM share_people WHERE share=id))", (owner,)
            )}

    def save(self, owner: str, name: str, access: str, role: str, people: Dict[str, str]) -> Share:
        with self._db() as db:
            db.execute(
                "INSERT INTO shares VALUES(?,?,?,?,?) "
                "ON CONFLICT(owner, name) DO UPDATE SET access=excluded.access, role=excluded.role",
                (secrets.token_urlsafe(16), owner, name, access, role),
            )
            share = self._share(db.execute("SELECT * FROM shares WHERE owner=? AND name=?", (owner, name)).fetchone())
            db.execute("DELETE FROM share_people WHERE share=?", (share.id,))
            db.executemany("INSERT INTO share_people VALUES(?,?,?)", [(share.id, u, r) for u, r in people.items()])
            if access != "link":
                db.execute("DELETE FROM share_opened WHERE share=?", (share.id,))
        return share

    def forget(self, owner: str, name: str) -> None:
        with self._db() as db:
            for table in ("share_people", "share_opened"):
                db.execute(f"DELETE FROM {table} WHERE share=(SELECT id FROM shares WHERE owner=? AND name=?)", (owner, name))
            db.execute("DELETE FROM shares WHERE owner=? AND name=?", (owner, name))

    def reachable(self, user_id: str, share_id: Optional[str] = None) -> List[Tuple[Share, str]]:
        """What others share with this person, with what they may do; only one share if its id is given."""
        with self._db() as db:
            rows = db.execute(REACHABLE + ("AND s.id = :id" if share_id else ""), {"user": user_id, "id": share_id}).fetchall()
        return [
            (self._share(r), "editor" if r["own_role"] == "editor" or (r["general"] and r["role"] == "editor") else "viewer")
            for r in rows
        ]

    def open_link(self, share_id: str, user_id: str) -> None:
        """Remembers who opened a link. Nothing happens if that document is not shared by link."""
        with self._db() as db:
            db.execute(
                "INSERT OR IGNORE INTO share_opened SELECT id, ? FROM shares WHERE id=? AND access='link' AND owner != ?",
                (user_id, share_id, user_id),
            )

    def leave(self, share_id: str, user_id: str) -> None:
        with self._db() as db:
            for table in ("share_people", "share_opened"):
                db.execute(f"DELETE FROM {table} WHERE share=? AND user_id=?", (share_id, user_id))
