"""The owner of the computer cannot open what others add, and those others can, also after a restart or a reset."""

import logging

import pytest

from HedgeDoc.configs.app_config import config
from HedgeDoc.server import backup, main, sealing
from HedgeDoc.server.accounts import Accounts
from HedgeDoc.tests.test_access import GUEST, ID, OTHER, OWNER, give, one_page, server, signed_in  # noqa: F401
from HedgeDoc.tests.test_server import events

NAME, SECRET = "hop dong thue nha.pdf", "Rent is 17 million"
FILE = one_page(SECRET)
PATH = f"/api/documents/{NAME}"
TALK = {"title": "Gia thue bi mat", "updated": 5, "messages": [{"role": "user", "content": "Thue bao nhieu?"}]}
NEW = "con meo ngu trua"


@pytest.fixture
def lan(server):  # noqa: F811
    client = signed_in(GUEST)
    give(client, NAME, FILE)
    client.put(f"/api/conversations/{ID}", json=TALK)
    return client


def restart():
    main._spaces.clear()
    main._accounts = main._userdata = main._shares = main._vault = None


def share(client, people=(), access="restricted", role="viewer"):
    body = {"people": [{"name": n, "role": r} for n, r in people], "access": access, "role": role}
    reply = client.put(f"{PATH}/sharing", json=body)
    assert reply.status_code == 200, reply.text
    return reply.json()


def link_of(sharing):
    id, _, key = sharing["link"].split("?doc=")[1].partition("#")
    return id, key


def reads(client, id):
    return client.get(f"{PATH}/file", params={"share": id}).status_code == 200


def reset(server):  # noqa: F811
    """What scripts/manage_accounts.py does; then the person signs in with the temporary password."""
    server.set_password(server.check(*GUEST).id, "tam thoi 1234", must_change=True)
    return signed_in((GUEST[0], "tam thoi 1234"))


# ------------------------------------------------------------- on the disk
def test_nothing_readable_on_the_disk_or_in_a_backup(lan, tmp_path):
    share(lan, [(OTHER[0], "viewer")], "link")
    backup.make(tmp_path, tmp_path / "backups")
    import zipfile
    with zipfile.ZipFile(next((tmp_path / "backups").glob("*.zip"))) as z:
        stored = [(n, z.read(n)) for n in z.namelist()]
    stored += [(str(p.relative_to(tmp_path)), p.read_bytes()) for p in tmp_path.rglob("*") if p.is_file()]
    assert any(name.startswith("users") for name, _ in stored)
    for name, data in stored:
        assert "hop dong" not in name
        for text in (NAME.encode(), b"hop dong", FILE[:60], b"%PDF", b"passages of", b"bi mat", b"Thue bao nhieu"):
            assert text not in data, (name, text)


def test_the_keys_are_nowhere_on_the_disk(lan, server, tmp_path):  # noqa: F811
    user = server.check(*GUEST)
    document = main.get_vault().documents(user)[0]
    everything = b"".join(p.read_bytes() for p in tmp_path.rglob("*") if p.is_file())
    assert user.key not in everything and document.key not in everything
    assert user.key.hex() not in repr(user) and NAME not in repr(document)


def test_the_owner_gets_nothing_through_the_program(lan, server):  # noqa: F811
    owner = signed_in(OWNER)
    assert NAME not in owner.get("/api/documents").text and owner.get(f"{PATH}/file").status_code == 404
    assert owner.get(f"/api/conversations/{ID}").status_code == 404
    me = server.get(server.check(*GUEST).id)  # all that is known without the password
    assert me.key is None and main.get_vault().documents(me) == [] and main.get_userdata().conversations(me.id) == []
    assert main.get_userdata().messages(me.id, ID) is None
    people = owner.get("/api/usage").json()["people"]
    assert main.get_vault().size(me.id) == len(FILE) and {p["name"] for p in people} == {GUEST[0], OTHER[0]}


def test_errors_and_refused_files_of_guests_leave_no_names_in_the_log(lan, caplog, monkeypatch):
    def broken(*_, **__):
        raise ValueError(f"cannot read {NAME}: {SECRET}")
    with caplog.at_level(logging.DEBUG, logger="hedgedoc"):
        monkeypatch.setattr(main.probe, "problem", broken)
        assert events(lan.post("/api/documents", files={"file": (NAME, FILE)}))[-1]["type"] == "error"
        monkeypatch.setattr(main.probe, "problem", lambda _: "Hỏng.")
        assert events(lan.post("/api/documents", files={"file": (NAME, FILE)}))[-1]["type"] == "error"
        space = next(s for s in main._spaces.values() if s.user.name == GUEST[0])
        monkeypatch.setattr(space.pipeline, "stream_query", broken)
        assert events(lan.post("/api/chat", json={"question": SECRET}))[-1]["type"] == "error"
    assert "ValueError" in caplog.text and NAME not in caplog.text and SECRET not in caplog.text


def test_changed_files_are_not_accepted(lan, tmp_path):
    path = next((tmp_path / "users").rglob("*.file"))
    data = bytearray(path.read_bytes())
    data[100] ^= 1
    path.write_bytes(data)
    with pytest.raises(ValueError):
        lan.get(f"{PATH}/file")


# ------------------------------------------------- the person's own access
def test_everything_works_for_the_person_also_after_a_restart(lan):
    for _ in range(2):
        assert [d["name"] for d in lan.get("/api/documents").json()] == [NAME]
        assert lan.get(f"{PATH}/file").content == FILE and NAME.split()[0] in lan.get(f"{PATH}/file").headers["content-disposition"]
        assert lan.get(f"{PATH}/pages").json() == {"count": 1}
        assert lan.post(f"{PATH}/pages/1", json={"texts": [SECRET]}).headers["x-marked"] == "1"
        assert NAME in lan.get(f"{PATH}/text").json()[0]["text"]
        assert lan.get("/api/conversations").json()[0]["title"] == TALK["title"]
        assert lan.get(f"/api/conversations/{ID}").json() == TALK["messages"]
        restart()


def test_a_new_version_replaces_the_old_one(lan, tmp_path):
    new = one_page("Rent is 18 million")
    give(lan, NAME, new)
    assert lan.get(f"{PATH}/file").content == new and len(lan.get("/api/documents").json()) == 1
    assert len(list((tmp_path / "users").rglob("*.file"))) == 1


def test_signing_out_and_idling_lock_the_documents(lan, monkeypatch):
    lan.get(f"{PATH}/text")
    main.close_idle_spaces()
    assert any(s.user.name == GUEST[0] for s in main._spaces.values())
    monkeypatch.setattr(main, "IDLE", -1)
    main.close_idle_spaces()
    assert not any(s.user.name == GUEST[0] for s in main._spaces.values())
    lan.get(f"{PATH}/text")
    lan.post("/api/logout")
    assert not any(s.user.name == GUEST[0] for s in main._spaces.values())


# --------------------------------------------------- password and recovery
def test_the_recovery_code_is_shown_once(server):  # noqa: F811
    from fastapi.testclient import TestClient
    client = TestClient(main.app)
    body = {"name": GUEST[0], "password": GUEST[1]}
    first, second = (client.post("/api/login", json=body).json()["recovery"] for _ in range(2))
    assert len(first.split("-")) == 8 and second is None
    assert client.post("/api/login", json={"name": OWNER[0], "password": OWNER[1]}).json()["recovery"] is None


def test_a_new_password_keeps_everything(lan):
    assert lan.post("/api/password", json={"current": GUEST[1], "new": NEW}).json() == {"ok": True, "recovery": None}
    restart()
    for client in (lan, signed_in((GUEST[0], NEW))):
        assert client.get(f"{PATH}/file").content == FILE


def test_the_first_own_password_makes_the_key(server):  # noqa: F811
    server.add("moi", "tam thoi 1234", must_change=True)
    client = signed_in(("moi", "tam thoi 1234"))
    assert client.get("/api/me").json()["user"]["needs_recovery"] is False
    assert "moi" not in {server.get(i).name for i in server.public_keys()}
    assert client.post("/api/password", json={"current": "tam thoi 1234", "new": NEW}).json()["recovery"]
    give(client, NAME, FILE)
    assert client.get(f"{PATH}/file").content == FILE


def test_after_a_reset_only_the_recovery_code_opens_the_documents(lan, server):  # noqa: F811
    old = lan.post("/api/recovery", json={"password": GUEST[1]}).json()["recovery"]
    code = lan.post("/api/recovery", json={"password": GUEST[1]}).json()["recovery"]
    assert lan.post("/api/recovery", json={"password": "sai"}).status_code == 400
    client = reset(server)
    assert lan.get("/api/documents").status_code == 401 and client.get("/api/documents").status_code == 403
    assert client.get("/api/me").json()["user"]["needs_recovery"] is True
    body = {"current": "tam thoi 1234", "new": NEW}
    for wrong in ("", "abcd-efgh", old):
        assert client.post("/api/password", json={**body, "recovery": wrong}).status_code == 400
    assert client.post("/api/password", json={**body, "recovery": f" {code.upper().replace('-', ' ')}"}).status_code == 200
    assert client.get(f"{PATH}/file").content == FILE and client.get(f"/api/conversations/{ID}").status_code == 200
    assert signed_in((GUEST[0], NEW)).get(f"{PATH}/file").content == FILE


def test_starting_over_deletes_what_nobody_can_open(lan, server, tmp_path):  # noqa: F811
    minh = signed_in(OTHER)
    give(minh, "cua minh.pdf", FILE)
    minh.put("/api/documents/cua minh.pdf/sharing", json={"people": [{"name": GUEST[0], "role": "viewer"}], "access": "restricted", "role": "viewer"})
    assert len(lan.get("/api/documents").json()) == 2
    client = reset(server)
    body = {"current": "tam thoi 1234", "new": "ngan", "start_over": True}
    assert client.post("/api/password", json=body).status_code == 400
    assert main.get_vault().size(server.get(client.get("/api/me").json()["user"]["id"]).id)  # a refused password deletes nothing
    assert client.post("/api/password", json={**body, "new": NEW}).json()["recovery"]
    # Not even what others shared: it could be the owner who reset the password and signed in
    minh.get("/api/documents")
    assert client.get("/api/documents").json() == [] and client.get("/api/conversations").json() == []
    assert len(list((tmp_path / "users").rglob("*.file"))) == 1


def test_a_start_over_that_was_cut_short_can_be_repeated(lan, server, monkeypatch):  # noqa: F811
    client = reset(server)
    body = {"current": "tam thoi 1234", "new": NEW, "start_over": True}
    with monkeypatch.context() as patch, pytest.raises(OSError):
        def broken(*_):
            raise OSError
        patch.setattr(main, "start_over", broken)
        client.post("/api/password", json=body)
    again = signed_in((GUEST[0], NEW))
    assert again.get("/api/me").json()["user"]["needs_recovery"] and again.get("/api/documents").status_code == 403
    assert again.post("/api/password", json={**body, "current": NEW, "new": "ca chep hoa rong"}).status_code == 200
    assert again.get("/api/documents").json() == []


def test_sessions_from_before_there_were_keys_sign_in_again(lan, server):  # noqa: F811
    with server._db() as db:
        db.execute("UPDATE sessions SET key=NULL")
    assert lan.get("/api/documents").status_code == 401
    assert signed_in(GUEST).get(f"{PATH}/file").content == FILE


# ----------------------------------------------------------------- sharing
def test_sharing_with_one_person(lan):
    minh, owner = signed_in(OTHER), signed_in(OWNER)
    id, key = link_of(share(lan, [(OTHER[0], "viewer")]))
    assert not key and reads(minh, id) and not reads(owner, id)
    assert [(d["name"], d["host"]) for d in minh.get("/api/documents").json()] == [(NAME, GUEST[0])]
    assert minh.get(f"{PATH}/text", params={"share": id}).status_code == 200
    minh.post("/api/chat", json={"question": "?"})
    space = next(s for n, s in main._spaces.items() if s.user.name == OTHER[0])
    assert [(d.key, d.file_name) for d in space.pipeline.asked["shared"]] == [(id, NAME)]


def test_losing_access_changes_the_key(lan, server):  # noqa: F811
    minh, vault, user = signed_in(OTHER), main.get_vault(), server.check(*GUEST)
    id, _ = link_of(share(lan, [(OTHER[0], "viewer")]))
    before = vault.documents(user)[0]
    share(lan, [(OTHER[0], "editor")])
    assert vault.documents(user)[0].key == before.key
    share(lan)
    after = vault.documents(user)[0]
    assert not reads(minh, id) and after.key != before.key and server.check(*OTHER).id not in vault.holders(after.id)
    assert sealing.unseal(before.key, vault._path(after, "file").read_bytes(), f"{after.id}:{after.version}:file") is None
    assert lan.get(f"{PATH}/file").content == FILE


def test_a_link_opens_only_with_what_follows_the_hash(lan):
    minh, owner = signed_in(OTHER), signed_in(OWNER)
    id, key = link_of(share(lan, access="link"))
    assert owner.post(f"/api/shares/{id}").status_code == 404
    assert owner.post(f"/api/shares/{id}", json={"key": "A" * 43}).status_code == 404 and not reads(owner, id)
    assert minh.post(f"/api/shares/{id}", json={"key": key}).json()["name"] == NAME and reads(minh, id)
    assert link_of(share(lan, [(OWNER[0], "viewer")], "link")) == (id, key) and reads(minh, id)
    share(lan)
    assert not reads(minh, id)
    id, other = link_of(share(lan, access="link"))
    assert other != key and minh.post(f"/api/shares/{id}", json={"key": key}).status_code == 404
    assert lan.post(f"/api/shares/{id}").json()["name"] == NAME  # one's own


def test_with_everyone_includes_the_owner_of_the_computer(lan):
    id, _ = link_of(share(lan, access="everyone"))
    assert reads(signed_in(OTHER), id) and reads(signed_in(OWNER), id)
    share(lan)
    assert not reads(signed_in(OTHER), id)


def test_someone_new_gets_the_document_once_they_have_a_key(lan, server):  # noqa: F811
    server.add("moi", "tam thoi 1234", must_change=True)
    sharing = share(lan, [("moi", "viewer")])
    assert sharing["people"] == [{"name": "moi", "role": "viewer", "waiting": True}]
    moi = signed_in(("moi", "tam thoi 1234"))
    moi.post("/api/password", json={"current": "tam thoi 1234", "new": NEW})
    assert not reads(moi, link_of(sharing)[0])
    lan.get("/api/documents")
    assert reads(moi, link_of(sharing)[0])
    assert lan.get(f"{PATH}/sharing").json()["people"][0]["waiting"] is False


def test_an_editor_replaces_the_document_and_leaving_ends_it(lan):
    minh, new = signed_in(OTHER), one_page("Rent is 19 million")
    id, _ = link_of(share(lan, [(OTHER[0], "editor")]))
    got = events(minh.post("/api/documents", params={"share": id}, files={"file": (NAME, new)}))
    assert got[-1]["document"]["share"] == id and lan.get(f"{PATH}/file").content == new
    minh.delete(f"/api/shares/{id}")
    assert not reads(minh, id) and lan.get(f"{PATH}/file").content == new
    share(lan, [(OTHER[0], "viewer")])
    assert lan.delete(PATH).json() == {"ok": True}
    assert not reads(minh, id) and minh.get("/api/documents").json() == []


def test_the_owner_of_the_computer_can_be_shared_with_and_reset(lan, server):  # noqa: F811
    id, _ = link_of(share(lan, [(OWNER[0], "viewer")]))
    assert not reads(signed_in(OTHER), id)
    owner = signed_in(OWNER)
    lan.get("/api/documents")
    assert reads(owner, id)
    server.set_password(server.check(*OWNER).id, NEW)
    owner = signed_in((OWNER[0], NEW))
    lan.get("/api/documents")
    assert reads(owner, id)


def test_an_older_accounts_file_gains_the_new_columns(tmp_path):
    import sqlite3
    path = tmp_path / "a.db"
    Accounts(path)
    with sqlite3.connect(path) as db:
        db.execute("ALTER TABLE sessions DROP COLUMN key")
        db.execute("DROP TABLE keys")
    accounts = Accounts(path)
    user = accounts.add("mot", "song xanh nui cao")
    assert accounts.session_user(accounts.open_session(accounts.check("mot", "song xanh nui cao"))).id == user.id
    assert config.ACCOUNTS_DB != path
