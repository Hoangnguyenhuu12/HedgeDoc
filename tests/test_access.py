"""Tests of accounts and of keeping strangers and other people out."""

import io
import threading
import zipfile

import pymupdf
import pytest
from fastapi.testclient import TestClient

from HedgeDoc.configs.app_config import config
from HedgeDoc.server import accounts as accounts_module
from HedgeDoc.server import main, spaces
from HedgeDoc.server.accounts import Accounts, RateLimit
from HedgeDoc.tests.test_server import FakePipeline, events


def one_page(text):
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((72, 72), text)
        return pdf.tobytes()


OWNER, GUEST, OTHER = ("chu", "song xanh nui cao"), ("lan", "may bay giay 42"), ("minh", "ca phe sua da 7")
HOST = "may-toi.example.ts.net"
PDF = one_page("Annual leave is 12 days per year")
TUNNEL = {"X-Forwarded-For": "203.0.113.9", "X-Forwarded-Proto": "https"}


@pytest.fixture
def server(monkeypatch, tmp_path):
    """Three accounts, each with a pipeline of its own."""
    monkeypatch.setitem(accounts_module.SCRYPT, "n", 2 ** 4)  # fast; the real cost is tested apart
    monkeypatch.setattr(main, "_accounts", None)
    monkeypatch.setattr(main, "_spaces", {})
    monkeypatch.setattr(main, "models_problem", lambda: None)
    for module in (main, spaces):
        monkeypatch.setattr(module, "DocumentPipelineOrchestrator", lambda **_: FakePipeline())
    monkeypatch.setattr(config, "ACCOUNTS_DB", tmp_path / "accounts.db")
    monkeypatch.setattr(config, "RAW_DOCS_DIR", tmp_path / "raw_docs")
    monkeypatch.setattr(config, "USERS_DIR", tmp_path / "users")
    monkeypatch.setattr(config, "USER_DATA_DB", tmp_path / "userdata.db")
    monkeypatch.setattr(config, "BACKUP_DIR", tmp_path / "backups")
    monkeypatch.setattr(main, "_userdata", None)
    monkeypatch.setattr(config, "PUBLIC_HOSTS", {HOST})
    (tmp_path / "raw_docs").mkdir()
    for name in ("login_by_ip", "login_by_name_and_ip", "login_by_name", "requests_by_ip", "requests_by_user"):
        old = getattr(main, name)
        monkeypatch.setattr(main, name, RateLimit(old.limit, old.seconds))
    accounts = main.get_accounts()
    for name, password in (OWNER, GUEST, OTHER):
        accounts.add(name, password)
    return accounts


def signed_in(who):
    client = TestClient(main.app)
    response = client.post("/api/login", json={"name": who[0], "password": who[1]})
    assert response.status_code == 200, response.text
    return client


def give(client, name, data):
    """Adds a document through the interface."""
    got = events(client.post("/api/documents", files={"file": (name, data)}))
    assert got[-1]["type"] == "done", got
    return got[-1]["document"]


def remote():
    """A browser on another computer. The proxy layer of uvicorn is what turns the headers into address and scheme."""
    from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware
    app = ProxyHeadersMiddleware(main.app, trusted_hosts="127.0.0.1")
    return TestClient(app, base_url=f"https://{HOST}", headers=TUNNEL, client=("127.0.0.1", 5))


ID = "0d1f8a52-0000-4000-8000-000000000001"
API = [
    ("GET", "/api/status"), ("GET", "/api/documents"), ("POST", "/api/documents"), ("DELETE", "/api/documents/a.pdf"),
    ("GET", "/api/documents/a.pdf/text"), ("GET", "/api/documents/a.pdf/pages"), ("GET", "/api/documents/a.pdf/pages/1"),
    ("POST", "/api/documents/a.pdf/pages/1"), ("GET", "/api/documents/a.pdf/file"), ("POST", "/api/chat"),
    ("POST", "/api/password"), ("POST", "/api/recovery"), ("POST", "/api/logout"), ("PUT", "/api/documents/a.pdf/sharing"),
    ("GET", "/api/documents/a.pdf/sharing"), ("POST", "/api/shares/x"), ("DELETE", "/api/shares/x"), ("GET", "/api/usage"),
    ("GET", "/api/conversations"), ("GET", f"/api/conversations/{ID}"), ("PUT", f"/api/conversations/{ID}"),
    ("DELETE", f"/api/conversations/{ID}"), ("GET", "/api/settings"), ("PUT", "/api/settings"),
    ("DELETE", "/api/settings"), ("PUT", "/api/limits"), ("POST", "/api/backup"), ("PUT", "/api/autostart"),
]


@pytest.mark.parametrize("method, path", API)
def test_strangers_get_nothing(server, method, path):
    assert TestClient(main.app).request(method, path).status_code == 401
    assert TestClient(main.app, cookies={"hedgedoc": "x" * 43}).request(method, path).status_code == 401


def test_every_api_route_is_in_the_list_above():
    routes = {(m, r.path) for r in main.app.routes if getattr(r, "methods", None) for m in r.methods if m != "HEAD"}
    tested = {(m, p.replace("a.pdf", "{name}").replace("/1", "/{number}").replace(ID, "{id}").replace("shares/x", "shares/{id}")) for m, p in API}
    assert routes == tested | {("GET", "/api/me"), ("POST", "/api/login")}


def test_sign_in_and_out(server):
    client = TestClient(main.app)
    assert client.get("/api/me").json() == {"user": None}
    response = client.post("/api/login", json={"name": " LAN ", "password": GUEST[1]})
    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie
    assert client.get("/api/me").json()["user"]["name"] == "lan"
    token = client.cookies["hedgedoc"]
    client.post("/api/logout")
    assert TestClient(main.app, cookies={"hedgedoc": token}).get("/api/documents").status_code == 401


def test_wrong_name_and_wrong_password_look_the_same(server):
    client = TestClient(main.app)
    replies = [client.post("/api/login", json={"name": n, "password": "sai mat khau"}) for n in ("lan", "khong-co")]
    assert [r.status_code for r in replies] == [401, 401] and replies[0].text == replies[1].text


def test_guessing_is_stopped_even_with_the_right_password_after_it(server):
    client = TestClient(main.app)
    codes = [client.post("/api/login", json={"name": "lan", "password": f"doan {i}"}).status_code for i in range(6)]
    assert codes == [401] * 5 + [429]
    assert client.post("/api/login", json={"name": "lan", "password": GUEST[1]}).status_code == 429


def test_a_faked_address_does_not_reset_the_guessing_limit(server):
    client = remote()
    codes = [
        client.post(
            "/api/login", json={"name": "lan", "password": "doan"}, headers={"X-Forwarded-For": f"10.0.0.{i}, 203.0.113.9"}
        ).status_code for i in range(6)
    ]
    assert codes[-1] == 429


def test_strangers_cannot_lock_the_owner_out_of_this_computer(server, monkeypatch):
    monkeypatch.setattr(main, "login_by_name", RateLimit(0, 60))
    assert remote().post("/api/login", json={"name": OWNER[0], "password": OWNER[1]}).status_code == 429
    signed_in(OWNER)


def test_people_never_see_each_others_documents(server, tmp_path):
    lan, minh, owner = signed_in(GUEST), signed_in(OTHER), signed_in(OWNER)
    pdf = PDF
    give(lan, "rieng.pdf", pdf)
    assert lan.get("/api/documents/rieng.pdf/file").content == pdf
    for other in (minh, owner):
        assert "rieng.pdf" not in [d["name"] for d in other.get("/api/documents").json()]
        for path in ("rieng.pdf/file", "rieng.pdf/text", "rieng.pdf/pages/1", "..%2F..%2Frieng.pdf/file"):
            assert other.get(f"/api/documents/{path}").status_code == 404
        assert other.delete("/api/documents/rieng.pdf").status_code == 404
        assert other.post("/api/chat", json={"question": "?", "document": "rieng.pdf"}).status_code == 404
    assert lan.delete("/api/documents/rieng.pdf").json() == {"ok": True}
    assert lan.get("/api/documents/rieng.pdf/file").status_code == 404
    assert not [p for p in (tmp_path / "users").rglob("*") if p.is_file()]


def test_each_person_has_a_real_store_of_their_own(server, monkeypatch, tmp_path):
    lan, minh = server.check(*GUEST), server.check(*OTHER)
    monkeypatch.undo()
    monkeypatch.setattr(config, "USERS_DIR", tmp_path / "u")
    monkeypatch.setattr(config, "USER_DATA_DB", tmp_path / "u.db")
    monkeypatch.setattr(main, "_userdata", None)
    monkeypatch.setattr(config, "RAG_ENGINE_API_URL", "http://shared.example")
    monkeypatch.setattr(main, "_spaces", {})
    a, b = (main.get_space(who).pipeline.rag_client for who in (lan, minh))
    assert a is not b and a.api_url is None and a.in_memory and b.in_memory


def test_locked_accounts_and_new_passwords_end_sessions(server):
    lan, second = signed_in(GUEST), signed_in(GUEST)
    changed = lan.post("/api/password", json={"current": GUEST[1], "new": "con meo ngu trua"})
    assert changed.status_code == 200
    assert lan.get("/api/documents").status_code == 200 and second.get("/api/documents").status_code == 401
    server.lock(server.check("lan", "con meo ngu trua").id, True)
    assert lan.get("/api/documents").status_code == 401
    assert lan.post("/api/login", json={"name": "lan", "password": "con meo ngu trua"}).status_code == 401


def test_a_temporary_password_only_allows_changing_it(server):
    server.add("moi", "tam thoi 1234", must_change=True)
    client = signed_in(("moi", "tam thoi 1234"))
    assert client.get("/api/documents").status_code == 403
    assert client.post("/api/password", json={"current": "sai", "new": "con meo ngu trua"}).status_code == 400
    assert client.post("/api/password", json={"current": "tam thoi 1234", "new": "ngan"}).status_code == 400
    assert client.post("/api/password", json={"current": "tam thoi 1234", "new": "con meo ngu trua"}).status_code == 200
    assert client.get("/api/documents").status_code == 200


def test_old_sessions_run_out(server, monkeypatch):
    client = signed_in(GUEST)
    now = accounts_module.time.time()
    monkeypatch.setattr(accounts_module.time, "time", lambda: now + accounts_module.SESSION_IDLE + 1)
    assert client.get("/api/documents").status_code == 401


def test_daily_limits_apply_to_guests_only(server, monkeypatch):
    monkeypatch.setattr(config, "DAILY_QUESTIONS", 2)
    lan, owner = signed_in(GUEST), signed_in(OWNER)
    ask = {"question": "Nghỉ mấy ngày?"}
    assert [lan.post("/api/chat", json=ask).status_code for _ in range(3)] == [200, 200, 429]
    assert [owner.post("/api/chat", json=ask).status_code for _ in range(3)] == [200] * 3


def test_parallel_requests_cannot_pass_a_limit(server):
    results = []
    threads = [threading.Thread(target=lambda: results.append(server.use("x", "questions", 5))) for _ in range(20)]
    [t.start() for t in threads], [t.join() for t in threads]
    assert results.count(True) == 5


def test_answers_at_the_same_time_are_limited_and_given_back(server, monkeypatch):
    lan = signed_in(GUEST)
    space = main.get_space(server.check(*GUEST))
    for _ in range(main.MAX_ANSWERS_EACH):
        assert main.answers.take(space.user)
    assert events(lan.post("/api/chat", json={"question": "?"}))[-1]["type"] == "error"
    for _ in range(main.MAX_ANSWERS_EACH):
        main.answers.free(space.user)
    abandoned = main.answer(space, space.user, main.Question(question="?"))
    next(abandoned)
    abandoned.close()
    assert not main.answers._busy[space.user.id]


def test_guests_have_limited_storage_and_no_zip_bombs(server, monkeypatch):
    lan = signed_in(GUEST)
    monkeypatch.setattr(config, "USER_STORAGE_MB", 0)
    assert lan.post("/api/documents", files={"file": ("a.pdf", b"%PDF-1.4")}).status_code == 413
    monkeypatch.setattr(config, "USER_STORAGE_MB", 500)
    monkeypatch.setattr(main, "MAX_UNPACKED_BYTES", 1000)
    bomb = io.BytesIO()
    with zipfile.ZipFile(bomb, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("word/document.xml", b"0" * 100_000)
    assert lan.post("/api/documents", files={"file": ("a.docx", bomb.getvalue())}).status_code == 400
    assert not main.uploads._busy[server.check(*GUEST).id]


def test_only_https_from_other_computers(server):
    client = remote()
    response = client.post("/api/login", json={"name": GUEST[0], "password": GUEST[1]})
    cookie = response.headers["set-cookie"]
    assert cookie.startswith("__Host-hedgedoc=") and "Secure" in cookie
    assert "strict-transport-security" in response.headers
    assert client.get("/api/documents").status_code == 200
    assert client.get("/api/status").json()["local"] is False
    assert client.get("/api/me", headers={"X-Forwarded-Proto": "http"}).status_code == 403


def test_other_sites_cannot_use_a_session(server):
    client = remote()
    client.post("/api/login", json={"name": GUEST[0], "password": GUEST[1]})
    for origin in ("https://evil.example", "null", f"http://{HOST}.evil.example"):
        assert client.post("/api/chat", json={"question": "?"}, headers={"Origin": origin}).status_code == 403
    assert client.get("/", headers={"Host": "evil.example"}).status_code == 403


def test_without_accounts_nobody_comes_in_from_outside(server, monkeypatch, tmp_path):
    monkeypatch.setattr(main, "_accounts", Accounts(tmp_path / "empty.db"))
    assert TestClient(main.app).get("/api/documents").status_code == 200
    assert remote().get("/api/documents").status_code == 403
    # A visitor who pretends to be this computer still comes through the tunnel
    assert remote().get("/api/documents", headers={"Host": "localhost"}).status_code == 403


def test_large_or_endless_bodies_are_refused_before_reading(server):
    client = TestClient(main.app)
    assert client.post("/api/login", content=b"x", headers={"Content-Length": "5000000"}).status_code == 413
    assert client.post("/api/login", content=iter([b"x"])).status_code == 411


def test_nothing_readable_is_stored(server, tmp_path):
    client = signed_in(GUEST)
    data = b"".join(p.read_bytes() for p in tmp_path.glob("accounts.db*"))
    assert GUEST[1].encode() not in data and client.cookies["hedgedoc"].encode() not in data


@pytest.mark.parametrize("password", ["ngan", "matkhau123", "aaaaaaaaaaaa", "lan dep trai qua", "Password1234", "x" * 200])
def test_weak_passwords_are_refused(password):
    assert accounts_module.password_problem(password, "lan")


def test_passwords_are_slow_to_check_and_the_first_account_is_the_owner(tmp_path):
    assert accounts_module.SCRYPT["n"] * accounts_module.SCRYPT["p"] >= 2 ** 15 * 3
    accounts = Accounts(tmp_path / "a.db")
    first, second = accounts.add("mot", "song xanh nui cao"), accounts.add("hai", "song xanh nui cao")
    assert first.owner and first.id == "owner" and not second.owner
    assert accounts.check("mot", "song xanh nui cao") and not accounts.check("mot", "song xanh nui caO")
    with pytest.raises(ValueError):
        accounts.add("MOT", "song xanh nui cao")
