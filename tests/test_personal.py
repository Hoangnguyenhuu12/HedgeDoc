"""Tests of the shared library, settings, saved conversations and backups."""

import sqlite3
import zipfile

import pytest

from HedgeDoc.configs.app_config import config
from HedgeDoc.scripts.restore_backup import restore
from HedgeDoc.server import autostart, backup, main
from HedgeDoc.server.userdata import KEPT_CONVERSATIONS, UserData
from HedgeDoc.tests.test_access import GUEST, ID, OTHER, OWNER, remote, server, signed_in  # noqa: F401
from HedgeDoc.tests.test_server import docx, events

PDF = b"%PDF-1.4 cua chu may"


@pytest.fixture
def shared(server):  # noqa: F811
    """The owner's "quy che.pdf" is in the shared library; nobody else has a document of that name."""
    for who in (GUEST, OTHER):
        main.get_space(server.check(*who)).pipeline.names.clear()
    main.get_shared().pipeline.names.clear()
    space = main.get_space(server.check(*OWNER))
    (space.files / "quy che.pdf").write_bytes(PDF)
    reply = signed_in(OWNER).put("/api/documents/quy che.pdf/sharing", json={"shared": True})
    assert reply.status_code == 200 and reply.json()["shared"] is True
    return space


def test_everyone_reads_a_shared_document_and_only_the_owner_changes_it(shared):
    lan, owner = signed_in(GUEST), signed_in(OWNER)
    path = "/api/documents/quy che.pdf"
    assert [(d["name"], d["shared"]) for d in lan.get("/api/documents").json()] == [("quy che.pdf", True)]
    assert lan.get(f"{path}/file?shared=true").content == PDF
    assert lan.get(f"{path}/file").status_code == 404
    assert lan.delete(f"{path}?shared=true").status_code == 403
    assert lan.put(f"{path}/sharing", json={"shared": False}).status_code == 403
    assert owner.put(f"{path}/sharing", json={"shared": False}).json()["shared"] is False
    assert (shared.files / "quy che.pdf").read_bytes() == PDF
    assert lan.get(f"{path}/file?shared=true").status_code == 404


def test_sharing_never_replaces_another_document(shared):
    shared.pipeline.names.append("quy che.pdf")
    assert signed_in(OWNER).put("/api/documents/quy che.pdf/sharing", json={"shared": True}).status_code == 409


def test_failed_sharing_leaves_the_document_where_it_was(shared, monkeypatch):
    def broken(*_):
        raise OSError("disk full")
    owner, library = signed_in(OWNER), main.get_shared()
    monkeypatch.setattr(library.pipeline.rag_client, "copy_document", broken)
    shared.pipeline.names.clear()
    library.pipeline.delete_document = lambda name: library.pipeline.names.remove(name)
    shared.pipeline.delete_document = lambda name: True
    assert owner.put("/api/documents/quy che.pdf/sharing", json={"shared": False}).status_code == 500
    assert "quy che.pdf" in library.pipeline.names and (library.files / "quy che.pdf").exists()


def test_new_version_of_a_shared_document_stays_shared(shared):
    main.get_shared().pipeline.names.append("noi quy.docx")
    files = {"file": ("noi quy.docx", docx())}
    assert events(signed_in(OWNER).post("/api/documents", files=files))[-1]["document"]["shared"] is True
    assert events(signed_in(GUEST).post("/api/documents", files=files))[-1]["document"]["shared"] is False


def test_questions_about_a_shared_document_go_to_the_library(shared):
    lan = signed_in(GUEST)
    question = {"question": "Nghỉ mấy ngày?", "document": "quy che.pdf"}
    assert lan.post("/api/chat", json=question).status_code == 404
    library = main.get_shared().pipeline
    library.citations = [{"source": "quy che.pdf", "page": 1, "location": "Trang 1", "text": "Nghỉ 12 ngày mỗi năm."}]
    got = events(lan.post("/api/chat", json={**question, "shared": True}))
    assert got[-1]["sources"][0]["shared"] is True and library.asked["doc_name"] == "quy che.pdf"


def test_passages_of_both_places_are_told_apart(shared, server):  # noqa: F811
    space = main.get_space(server.check(*GUEST))
    citation = {"source": "a.pdf", "page": 1, "location": "Trang 1", "text": "x"}
    sources = main.to_sources(space, [citation, {**citation, "shared": True}])
    assert [s["shared"] for s in sources] == [False, True]


# ---------------------------------------------------------------- settings
def test_everyone_tunes_only_their_own_answers(server):  # noqa: F811
    lan, minh = signed_in(GUEST), signed_in(OTHER)
    tuning = lan.get("/api/settings").json()["tuning"]
    assert lan.put("/api/settings", json={**tuning, "temperature": 0.8, "top_k": 7, "chunk_size": 800}).status_code == 200
    for client, who, expected in ((lan, GUEST, (0.8, 7)), (minh, OTHER, (tuning["temperature"], tuning["top_k"]))):
        client.post("/api/chat", json={"question": "?"})
        asked = main.get_space(server.check(*who)).pipeline.asked
        assert (asked["tuning"]["temperature"], asked["top_k"]) == expected
        assert set(asked["tuning"]) == {"temperature", "top_p", "max_tokens", "coarse_k", "semantic_share"}
    lan.post("/api/documents", files={"file": ("a.docx", docx())}).text
    assert main.get_space(server.check(*GUEST)).pipeline.rag_client.chunk_size == 800
    assert lan.delete("/api/settings").json() == tuning == lan.get("/api/settings").json()["tuning"]


@pytest.mark.parametrize("change", [{"temperature": 3}, {"top_k": 0}, {"top_k": 500}, {"max_tokens": 10 ** 6}, {"chunk_size": 1}])
def test_settings_out_of_range_are_refused(server, change):  # noqa: F811
    lan = signed_in(GUEST)
    assert lan.put("/api/settings", json={**lan.get("/api/settings").json()["tuning"], **change}).status_code == 422


def test_owner_sets_the_limits_and_guests_see_their_use(server):  # noqa: F811
    lan, owner = signed_in(GUEST), signed_in(OWNER)
    new = {"questions": 1, "uploads": 5, "storage_mb": 100}
    assert lan.put("/api/limits", json=new).status_code == 403
    assert owner.put("/api/limits", json=new).json() == new
    assert [lan.post("/api/chat", json={"question": "?"}).status_code for _ in range(2)] == [200, 429]
    seen = lan.get("/api/settings").json()
    assert seen["limits"] == new and seen["usage"]["questions"] == 1 and seen["computer"] is None
    owner.put("/api/limits", json={"questions": None, "uploads": None, "storage_mb": None})
    assert [lan.post("/api/chat", json={"question": "?"}).status_code for _ in range(3)] == [200] * 3
    lan.post("/api/documents", files={"file": ("a.docx", docx())})
    assert owner.get("/api/settings").json()["usage"] is None


def test_startup_is_switched_only_by_the_owner_at_the_computer(server, monkeypatch):  # noqa: F811
    switched = []
    monkeypatch.setattr(autostart, "AVAILABLE", True)
    monkeypatch.setattr(autostart, "switch", switched.append)
    monkeypatch.setattr(autostart, "is_on", lambda: bool(switched))
    far = remote()
    far.post("/api/login", json={"name": OWNER[0], "password": OWNER[1]})
    assert far.get("/api/settings").json()["computer"]["autostart"] is None
    assert far.put("/api/autostart", json={"on": True}).status_code == 403
    assert signed_in(GUEST).put("/api/autostart", json={"on": True}).status_code == 403
    assert not switched
    assert signed_in(OWNER).put("/api/autostart", json={"on": True}).json() == {"on": True}


# ----------------------------------------------------------- conversations
def test_conversations_follow_the_account_and_stay_private(server):  # noqa: F811
    path = f"/api/conversations/{ID}"
    body = {"title": "Nghỉ phép", "updated": 5, "messages": [{"role": "user", "content": "Nghỉ mấy ngày?"}]}
    assert signed_in(GUEST).put(path, json=body).status_code == 200
    elsewhere, minh = signed_in(GUEST), signed_in(OTHER)
    assert elsewhere.get("/api/conversations").json() == [{"id": ID, "title": "Nghỉ phép", "updated": 5}]
    assert elsewhere.get(path).json() == body["messages"]
    assert minh.get("/api/conversations").json() == [] and minh.get(path).status_code == 404
    minh.put(path, json={**body, "title": "Của Minh"})
    minh.delete(path)
    assert elsewhere.get(path).status_code == 200
    elsewhere.delete(path)
    assert elsewhere.get(path).status_code == 404
    assert elsewhere.put("/api/conversations/khong-hop-le", json=body).status_code == 422
    assert elsewhere.put(path, content=b"x", headers={"Content-Length": "9000000"}).status_code == 413


def test_oldest_conversations_go_first(tmp_path):
    data = UserData(tmp_path / "u.db")
    for i in range(KEPT_CONVERSATIONS + 5):
        data.save_conversation("a", str(i), "t", i, [])
    kept = [c["id"] for c in data.conversations("a")]
    assert len(kept) == KEPT_CONVERSATIONS and kept[0] == str(KEPT_CONVERSATIONS + 4) and "0" not in kept


# ----------------------------------------------------------------- backups
@pytest.fixture
def data(tmp_path):
    folder = tmp_path / "data"
    (folder / "raw_docs").mkdir(parents=True)
    (folder / "raw_docs" / "sách.pdf").write_bytes(PDF)
    UserData(folder / "userdata.db").save_conversation("a", "1", "t", 1, [])
    return folder


def test_backup_and_restore(data, tmp_path):
    # Changes that are still in the database's journal must be in the backup too
    open_db = sqlite3.connect(data / "userdata.db")
    open_db.execute("INSERT INTO conversations VALUES('a','2','t',2,'[]')")
    open_db.commit()
    archive = backup.make(data, tmp_path / "backups")
    open_db.close()
    (data / "raw_docs" / "sách.pdf").unlink()
    aside = restore(archive, data)
    assert (data / "raw_docs" / "sách.pdf").read_bytes() == PDF
    assert len(UserData(data / "userdata.db").conversations("a")) == 2
    assert aside.is_dir() and not (aside / "raw_docs" / "sách.pdf").exists()


def test_only_the_newest_backups_are_kept(data, tmp_path):
    folder = tmp_path / "backups"
    folder.mkdir()
    (folder / "cua toi.zip").write_bytes(b"x")
    for i in range(1, 5):
        (folder / f"hedgedoc-2020-01-0{i}-000000.zip").write_bytes(b"x")
    newest = backup.make(data, folder, keep=2)
    assert [p.name for p in backup.existing(folder)] == ["hedgedoc-2020-01-04-000000.zip", newest.name]
    assert (folder / "cua toi.zip").exists()


def test_a_backup_does_not_contain_the_backups(data):
    backup.make(data, data / "backups")
    with zipfile.ZipFile(backup.make(data, data / "backups")) as z:
        assert sorted(z.namelist()) == ["raw_docs/sách.pdf", "userdata.db"]


def test_failed_backup_is_shown_to_the_owner(server, monkeypatch):  # noqa: F811
    def broken(*_):
        raise OSError("disk full")
    monkeypatch.setattr(backup, "last_error", None)
    owner = signed_in(OWNER)
    monkeypatch.setattr(backup, "make", broken)
    assert owner.post("/api/backup").status_code == 500
    assert owner.get("/api/settings").json()["computer"]["backup"]["error"] == "disk full"
    assert signed_in(GUEST).post("/api/backup").status_code == 403


def test_a_harmful_archive_is_not_unpacked(data, tmp_path):
    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(bad, "w") as z:
        z.writestr("../../outside.txt", "x")
    with pytest.raises(ValueError):
        restore(bad, data)
    assert (data / "raw_docs" / "sách.pdf").exists()
