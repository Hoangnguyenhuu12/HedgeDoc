"""
Documents of everyone but the owner of the computer, encrypted on disk so that the owner cannot open them.
Each document has a key of its own. That key is kept only sealed: for the person who added it, for each
person it is shared with, and for its link. Names are encrypted too; sizes and times are not.
"""

import base64
import secrets
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Dict, List, Optional

from HedgeDoc.server import sealing
from HedgeDoc.server.accounts import User
from HedgeDoc.server.userdata import UserData

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents(
    id TEXT PRIMARY KEY, user_id TEXT NOT NULL, version TEXT NOT NULL, name BLOB NOT NULL, size INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS document_keys(
    document TEXT NOT NULL, user_id TEXT NOT NULL, public BLOB NOT NULL, sealed BLOB NOT NULL, PRIMARY KEY(document, user_id));
CREATE TABLE IF NOT EXISTS document_links(
    document TEXT PRIMARY KEY, by_link BLOB NOT NULL, for_owner BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS open_documents(document TEXT PRIMARY KEY, key BLOB NOT NULL);
"""
# open_documents: shared with everyone who has an account. That includes the owner of the computer and any
# account made later, so there is nobody left to hide the key from.


@dataclass(frozen=True)
class Document:
    id: str
    user_id: str
    version: str
    name: str
    key: bytes

    def __repr__(self) -> str:  # never in a log
        return f"Document({self.id})"


class Vault:
    def __init__(self, data: UserData, folder: Path):
        self._db, self.folder = data._db, Path(folder)
        with self._db() as db:
            db.executescript(SCHEMA)

    # ------------------------------------------------------------- reading
    @staticmethod
    def _open(row, key: Optional[bytes]) -> Optional[Document]:
        name = key and sealing.unseal(key, row["name"], f"{row['id']}:name")
        return Document(row["id"], row["user_id"], row["version"], name.decode(), key) if name else None

    def documents(self, user: User) -> List[Document]:
        """What this person added, in that order."""
        if user.key is None:
            return []
        with self._db() as db:
            rows = db.execute(
                "SELECT d.*, k.sealed FROM documents d JOIN document_keys k ON k.document=d.id AND k.user_id=d.user_id "
                "WHERE d.user_id=? ORDER BY d.rowid", (user.id,)
            ).fetchall()
        opened = (self._open(r, sealing.unseal_with(user.key, r["sealed"], r["id"])) for r in rows)
        return [d for d in opened if d]

    def open(self, document: str, user: User) -> Optional[Document]:
        """Somebody's document, if this person holds a key to it."""
        with self._db() as db:
            row = db.execute(
                "SELECT d.*, k.sealed, o.key FROM documents d LEFT JOIN document_keys k ON k.document=d.id AND k.user_id=? "
                "LEFT JOIN open_documents o ON o.document=d.id WHERE d.id=?", (user.id, document)
            ).fetchone()
        if row is None:
            return None
        key = sealing.unseal_with(user.key, row["sealed"], document) if user.key and row["sealed"] else None
        return self._open(row, key or row["key"])

    def _path(self, d: Document, what: str) -> Path:
        return self.folder / d.user_id / f"{d.id}.{d.version}.{what}"

    def read(self, d: Document, what: str) -> bytes:
        """`what` is "file" for the original or "index" for its passages."""
        data = sealing.unseal(d.key, self._path(d, what).read_bytes(), f"{d.id}:{d.version}:{what}")
        if data is None:
            raise ValueError("A stored document was damaged or changed")
        return data

    def size(self, user_id: str, but: str = "") -> int:
        """Bytes of the originals. Known without any key."""
        with self._db() as db:
            return db.execute(
                "SELECT COALESCE(SUM(size), 0) FROM documents WHERE user_id=? AND id<>?", (user_id, but)
            ).fetchone()[0]

    # ------------------------------------------------------------- writing
    def _write(self, d: Document, file: bytes, index: bytes) -> None:
        for what, data in (("file", file), ("index", index)):
            path = self._path(d, what)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(sealing.seal(d.key, data, f"{d.id}:{d.version}:{what}"))

    def _tidy(self, d: Document) -> None:
        """Removes the files of other versions. One that is being read stays until the next time."""
        for path in (self.folder / d.user_id).glob(f"{d.id}.*"):
            if path.name.split(".")[1] != d.version:
                try:
                    path.unlink()
                except OSError:
                    pass

    def add(self, user: User, name: str, file: bytes, index: bytes) -> Document:
        d = Document(secrets.token_hex(12), user.id, secrets.token_hex(6), name, sealing.new_key())
        self._write(d, file, index)
        public = sealing.public_of(user.key)
        with self._db() as db:
            db.execute(
                "INSERT INTO documents VALUES(?,?,?,?,?)",
                (d.id, d.user_id, d.version, sealing.seal(d.key, name.encode(), f"{d.id}:name"), len(file))
            )
            db.execute("INSERT INTO document_keys VALUES(?,?,?,?)", (d.id, user.id, public, sealing.seal_for(public, d.key, d.id)))
        return d

    def replace(self, old: Document, file: bytes, index: bytes) -> Document:
        """A new version, under the same key: whoever could read the old one can read this one."""
        new = replace(old, version=secrets.token_hex(6))
        self._write(new, file, index)
        with self._db() as db:
            db.execute("UPDATE documents SET version=?, size=? WHERE id=?", (new.version, len(file), new.id))
        self._tidy(new)
        return new

    def delete(self, d: Document) -> None:
        with self._db() as db:
            for table in ("document_keys", "document_links", "open_documents"):
                db.execute(f"DELETE FROM {table} WHERE document=?", (d.id,))
            db.execute("DELETE FROM documents WHERE id=?", (d.id,))
        self._tidy(replace(d, version=""))

    def erase(self, user_id: str) -> List[str]:
        """Everything of a person who has lost their key. Returns the ids of the documents."""
        with self._db() as db:
            ids = [r["id"] for r in db.execute("SELECT id FROM documents WHERE user_id=?", (user_id,))]
        for id in ids:
            self.delete(Document(id, user_id, "", "", b""))
        with self._db() as db:
            db.execute("DELETE FROM document_keys WHERE user_id=?", (user_id,))
        return ids

    # ------------------------------------------------------------- sharing
    def grant(self, d: Document, owner: User, people: Dict[str, bytes], everyone: bool, link: bool) -> Document:
        """
        Gives the key to these people (public keys by account), and to nobody else. When someone loses
        access the document gets a new key, so that one they kept opens nothing any more.
        """
        with self._db() as db:
            held = {r["user_id"] for r in db.execute("SELECT user_id FROM document_keys WHERE document=?", (d.id,))}
            was_open = db.execute("SELECT 1 FROM open_documents WHERE document=?", (d.id,)).fetchone()
        old_link = self.link_key(d, owner)
        if held - {owner.id, *people} or (was_open and not everyone) or (old_link and not link):
            fresh = replace(d, version=secrets.token_hex(6), key=sealing.new_key())
            self._write(fresh, self.read(d, "file"), self.read(d, "index"))
            d = fresh
        mine = sealing.public_of(owner.key)
        with self._db() as db:
            db.execute(
                "UPDATE documents SET version=?, name=? WHERE id=?",
                (d.version, sealing.seal(d.key, d.name.encode(), f"{d.id}:name"), d.id)
            )
            for table in ("document_keys", "document_links", "open_documents"):
                db.execute(f"DELETE FROM {table} WHERE document=?", (d.id,))
            db.executemany("INSERT INTO document_keys VALUES(?,?,?,?)", [
                (d.id, who, public, sealing.seal_for(public, d.key, d.id)) for who, public in {**people, owner.id: mine}.items()
            ])
            if everyone:
                db.execute("INSERT INTO open_documents VALUES(?,?)", (d.id, d.key))
            if link:
                key = old_link or sealing.new_key()
                db.execute("INSERT INTO document_links VALUES(?,?,?)", (
                    d.id, sealing.seal(key, d.key, f"{d.id}:link"), sealing.seal_for(mine, key, f"{d.id}:link")
                ))
        self._tidy(d)
        return d

    def holders(self, document: str) -> Dict[str, bytes]:
        """For which accounts, and which public key of theirs, the key is there."""
        with self._db() as db:
            return {r["user_id"]: r["public"] for r in db.execute(
                "SELECT user_id, public FROM document_keys WHERE document=?", (document,)
            )}

    def hand_over(self, d: Document, user_id: str, public: bytes) -> None:
        with self._db() as db:
            db.execute(
                "INSERT OR REPLACE INTO document_keys VALUES(?,?,?,?)", (d.id, user_id, public, sealing.seal_for(public, d.key, d.id))
            )

    def take_back(self, document: str, user_id: str) -> None:
        with self._db() as db:
            db.execute("DELETE FROM document_keys WHERE document=? AND user_id=?", (document, user_id))

    def link_key(self, d: Document, owner: User) -> Optional[bytes]:
        with self._db() as db:
            row = db.execute("SELECT for_owner FROM document_links WHERE document=?", (d.id,)).fetchone()
        return sealing.unseal_with(owner.key, row["for_owner"], f"{d.id}:link") if row else None

    def follow_link(self, document: str, secret: str, user: User) -> bool:
        """Turns the secret at the end of a link into a key of this person's own."""
        try:
            key = base64.urlsafe_b64decode(secret + "=" * (-len(secret) % 4))
        except ValueError:
            return False
        with self._db() as db:
            row = db.execute(
                "SELECT d.*, l.by_link FROM documents d JOIN document_links l ON l.document=d.id WHERE d.id=?", (document,)
            ).fetchone()
        opened = row and len(key) == 32 and self._open(row, sealing.unseal(key, row["by_link"], f"{document}:link"))
        if not opened or user.key is None:
            return False
        self.hand_over(opened, user.id, sealing.public_of(user.key))
        return True


def link_secret(key: bytes) -> str:
    return base64.urlsafe_b64encode(key).decode().rstrip("=")
