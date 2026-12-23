"""
Who may use a document besides the person who added it: chosen people, everyone with an account, or
anyone signed in who opened its link. Kept in data/userdata.db beside settings and conversations.
`name` is the file name of a document of the owner of the computer, and the id of an encrypted one (vault.py).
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

    def get(self, share_id: str) -> Optional[Share]:
        with self._db() as db:
            row = db.execute("SELECT * FROM shares WHERE id=?", (share_id,)).fetchone()
        return self._share(row) if row else None

    def readers(self, owner: str) -> Dict[str, set]:
        """Who was chosen or came through the link, for each document this person shares."""
        found: Dict[str, set] = {}
        with self._db() as db:
            for r in db.execute(
                "SELECT s.name, p.user_id FROM shares s JOIN "
                "(SELECT share, user_id FROM share_people UNION SELECT share, user_id FROM share_opened) p ON p.share=s.id "
                "WHERE s.owner=?", (owner,)
            ):
                found.setdefault(r["name"], set()).add(r["user_id"])
        return found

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

    def forget_person(self, user_id: str) -> None:
        """
        For someone who starts over without their key: whoever reset the password could be the one
        who signs in now, and must not be handed what others shared with this person.
        """
        with self._db() as db:
            for table in ("share_people", "share_opened"):
                db.execute(f"DELETE FROM {table} WHERE user_id=?", (user_id,))
