"""Tests of sharing, usage, settings, saved conversations and backups."""

import sqlite3
import time
import zipfile

import pytest

from HedgeDoc.configs.app_config import config
from HedgeDoc.scripts.restore_backup import restore
from HedgeDoc.server import autostart, backup, main
from HedgeDoc.server.userdata import KEPT_CONVERSATIONS, UserData
from HedgeDoc.tests.test_access import GUEST, ID, OTHER, OWNER, remote, server, signed_in  # noqa: F401
from HedgeDoc.tests.test_server import docx, events

PDF = b"%PDF-1.4 cua chu may"


NAME = "quy che.pdf"
PATH = f"/api/documents/{NAME}"


@pytest.fixture
def share(server):  # noqa: F811
    """Shares the owner's document; nobody else has one of that name. Returns the id of the share."""
    for who in (GUEST, OTHER):
        main.get_space(server.check(*who)).pipeline.names.clear()
    (main.get_space(server.check(*OWNER)).files / NAME).write_bytes(PDF)

    def change(people=(), access="restricted", role="viewer", status=200):
        body = {"people": [{"name": n, "role": r} for n, r in people], "access": access, "role": role}
        reply = signed_in(OWNER).put(f"{PATH}/sharing", json=body)
        assert reply.status_code == status, reply.text
        return reply.json()["link"].split("?doc=")[1] if status == 200 else None
    return change


def status_of(client, id):
    return client.get(f"{PATH}/file?share={id}").status_code


def listed(client):
    return [(d["name"], d["role"], d["host"]) for d in client.get("/api/documents").json() if d["share"]]


def test_only_the_chosen_person_can_use_a_document(share):
    lan, minh = signed_in(GUEST), signed_in(OTHER)
    id = share([(GUEST[0], "viewer")])
    assert listed(lan) == [(NAME, "viewer", OWNER[0])] and listed(minh) == []
    assert lan.get(f"{PATH}/file?share={id}").content == PDF
    # Someone else cannot tell a share they may not use from one that does not exist
    refused, unknown = minh.get(f"{PATH}/file?share={id}"), minh.get(f"{PATH}/file?share=khong-co")
    assert refused.status_code == unknown.status_code == 404 and refused.json() == unknown.json()
    assert minh.post(f"/api/shares/{id}").status_code == 404
    assert lan.get(f"{PATH}/file").status_code == 404
    share()
    assert status_of(lan, id) == 404 and listed(lan) == []


def test_a_share_opens_one_document_and_no_other(share, server):  # noqa: F811
    id = share([(GUEST[0], "editor")])
    lan = signed_in(GUEST)
    for path in ("bang.xlsx/file", "bang.xlsx/text", "bang.xlsx/pages"):
        assert lan.get(f"/api/documents/{path}?share={id}").status_code == 404
    files = {"file": ("khac.docx", docx())}
    assert lan.post(f"/api/documents?share={id}", files=files).status_code == 404
    lan.post("/api/chat", json={"question": "?"})
    asked = main.get_space(server.check(*GUEST)).pipeline.asked
    assert [(d.key, d.file_name) for d in asked["shared"]] == [(id, NAME)]


def test_link_works_for_those_who_have_it_until_it_is_switched_off(share):
    lan, minh = signed_in(GUEST), signed_in(OTHER)
    id = share(access="link")
    assert listed(lan) == [] and status_of(lan, id) == 404  # nobody is told about it
    assert lan.post(f"/api/shares/{id}").json()["name"] == NAME
    assert status_of(lan, id) == 200 and listed(minh) == []
    assert remote().post(f"/api/shares/{id}").status_code == 401  # a link alone is not an account
    share()
    assert status_of(lan, id) == 404
    share(access="link")
    assert status_of(lan, id) == 404  # it has to be opened again


def test_everyone_and_the_greater_right_counts(share):
    share([(GUEST[0], "editor")], access="everyone")
    assert listed(signed_in(GUEST)) == [(NAME, "editor", OWNER[0])]
    assert listed(signed_in(OTHER)) == [(NAME, "viewer", OWNER[0])]


def test_editor_replaces_the_document_and_viewer_does_not(share, server):  # noqa: F811
    space = main.get_space(server.check(*OWNER))
    space.pipeline.names.append("noi quy.docx")
    (space.files / "noi quy.docx").write_bytes(docx("cu"))
    body = {"people": [{"name": GUEST[0], "role": "editor"}, {"name": OTHER[0], "role": "viewer"}], "access": "restricted", "role": "viewer"}
    reply = signed_in(OWNER).put("/api/documents/noi quy.docx/sharing", json=body).json()
    id, new = reply["link"].split("?doc=")[1], docx("moi")
    path, files = f"/api/documents?share={id}", {"file": ("noi quy.docx", new)}
    assert signed_in(OTHER).post(path, files=files).status_code == 403
    assert events(signed_in(GUEST).post(path, files=files))[-1]["document"]["share"] == id
    assert (space.files / "noi quy.docx").read_bytes() == new
    for path, method in ((f"/api/documents/noi quy.docx?share={id}", "DELETE"), (f"/api/documents/noi quy.docx/sharing?share={id}", "PUT")):
        assert signed_in(GUEST).request(method, path, json={**body, "people": []} if method == "PUT" else None).status_code == 404
    assert "noi quy.docx" in space.pipeline.names


def test_editor_who_lost_the_right_while_waiting_changes_nothing(share, server, monkeypatch):  # noqa: F811
    space = main.get_space(server.check(*OWNER))
    space.pipeline.names.append("noi quy.docx")
    (space.files / "noi quy.docx").write_bytes(b"cu")
    shares, owner, lan = main.get_shares(), server.check(*OWNER), server.check(*GUEST)
    id = shares.save(owner.id, "noi quy.docx", "restricted", "viewer", {lan.id: "editor"}).id

    def revoked_meanwhile(_):
        shares.save(owner.id, "noi quy.docx", "restricted", "viewer", {})
    monkeypatch.setattr(main.probe, "problem", revoked_meanwhile)
    got = events(signed_in(GUEST).post(f"/api/documents?share={id}", files={"file": ("noi quy.docx", docx())}))
    assert got[-1]["type"] == "error" and (space.files / "noi quy.docx").read_bytes() == b"cu"


def test_sharing_refuses_unknown_people_and_tells_guests_no_names(share, server):  # noqa: F811
    share([("ai-do", "viewer")], status=400)
    share([(OWNER[0], "viewer")], status=400)
    main.get_space(server.check(*GUEST)).pipeline.names.append("cua lan.pdf")
    (main.get_space(server.check(*GUEST)).files / "cua lan.pdf").write_bytes(PDF)
    assert signed_in(GUEST).get("/api/documents/cua lan.pdf/sharing").json()["known"] == []
    assert set(signed_in(OWNER).get(f"{PATH}/sharing").json()["known"]) == {GUEST[0], OTHER[0]}
    assert signed_in(GUEST).get(f"{PATH}/sharing").status_code == 404


def test_leaving_and_deleting_end_the_access(share, server):  # noqa: F811
    lan, id = signed_in(GUEST), share([(GUEST[0], "viewer")])
    lan.delete(f"/api/shares/{id}")
    assert status_of(lan, id) == 404
    id = share([(GUEST[0], "viewer")])
    signed_in(OWNER).delete(PATH)
    main.get_space(server.check(*OWNER)).pipeline.names.append(NAME)  # another document of that name later
    assert status_of(lan, id) == 404 and listed(lan) == []


def test_questions_about_a_shared_document(share, server):  # noqa: F811
    lan, minh, id = signed_in(GUEST), signed_in(OTHER), share([(GUEST[0], "viewer")])
    question = {"question": "Nghỉ mấy ngày?", "document": NAME}
    assert lan.post("/api/chat", json=question).status_code == 404
    assert minh.post("/api/chat", json={**question, "share": id}).status_code == 404
    pipeline = main.get_space(server.check(*GUEST)).pipeline
    pipeline.citations = [{"source": NAME, "page": 1, "location": "Trang 1", "text": "Nghỉ 12 ngày mỗi năm.", "share": id}]
    got = events(lan.post("/api/chat", json={**question, "share": id}))
    assert got[-1]["sources"][0]["share"] == id and pipeline.asked["share"] == id and pipeline.asked["doc_name"] == NAME


# ------------------------------------------------------ long conversations
def test_a_long_conversation_is_summarised_except_for_its_end(server):  # noqa: F811
    lan, pipeline = signed_in(GUEST), main.get_space(server.check(*GUEST)).pipeline
    turns = [{"role": r, "content": f"{i}{r} " + "x" * 1500} for i in range(3) for r in ("user", "assistant")]
    got = events(lan.post("/api/chat", json={"question": "?", "history": turns, "summary": "- Ý cũ."}))
    compacted = next(e for e in got if e["type"] == "compacted")
    assert compacted["kept"] == 2 and got[-1]["type"] == "done"
    assert pipeline.coordinator.research_agent.compacted == [{"role": "summary", "content": "- Ý cũ."}, *turns[:-2]]
    assert pipeline.asked["chat_history"] == [{"role": "summary", "content": compacted["summary"]}, *turns[-2:]]


def test_short_conversations_stay_word_for_word(server):  # noqa: F811
    lan, pipeline = signed_in(GUEST), main.get_space(server.check(*GUEST)).pipeline
    turns = [{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"}] * 4
    assert "compacted" not in [e["type"] for e in events(lan.post("/api/chat", json={"question": "?", "history": turns}))]
    assert pipeline.asked["chat_history"] == turns
    lan.put("/api/settings", json={**lan.get("/api/settings").json()["tuning"], "auto_compact": False})
    events(lan.post("/api/chat", json={"question": "?", "history": turns}))
    assert pipeline.asked["chat_history"] == turns[-6:]


def test_a_failed_summary_does_not_cost_the_answer(server):  # noqa: F811
    def broken(_):
        raise ConnectionError
    lan, pipeline = signed_in(GUEST), main.get_space(server.check(*GUEST)).pipeline
    pipeline.coordinator.research_agent.compact = broken
    turns = [{"role": "user", "content": "x" * 3000}, {"role": "assistant", "content": "y" * 3000}] * 4
    assert events(lan.post("/api/chat", json={"question": "?", "history": turns}))[-1]["type"] == "done"
    assert pipeline.asked["chat_history"] == turns[-6:]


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
    seen = lan.get("/api/usage").json()
    assert seen["limits"] == new and seen["used"]["questions"] == 1 and seen["people"] is None
    assert 0 < seen["resets"] - time.time() <= 25 * 3600
    assert time.localtime(seen["resets"])[3:6] == (0, 0, 0)
    assert lan.get("/api/settings").json()["computer"] is None
    owner.put("/api/limits", json={"questions": None, "uploads": None, "storage_mb": None})
    assert [lan.post("/api/chat", json={"question": "?"}).status_code for _ in range(3)] == [200] * 3
    lan.post("/api/documents", files={"file": ("a.docx", docx())})
    owner.post("/api/chat", json={"question": "?"})
    seen = owner.get("/api/usage").json()
    assert seen["used"]["questions"] == 1 and seen["limits"] == {"questions": None, "uploads": None, "storage_mb": None}
    assert {p["name"]: p["questions"] for p in seen["people"]} == {GUEST[0]: 4, OTHER[0]: 0}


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
