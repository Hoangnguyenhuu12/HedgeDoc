"""Tests of the web API, with a stand-in for the document pipeline."""

import io
import json
import zipfile
from types import SimpleNamespace

import httpx
import pymupdf
import pytest
from fastapi.testclient import TestClient

from HedgeDoc.configs.app_config import config
from HedgeDoc.server import main


class FakeRag:
    """Stands in for the store."""
    def prepare(self, chunk_size, max_chunks, on_progress):
        FakeRag.prepared = chunk_size

    def export_document(self, name):
        return b"passages of " + name.encode()

    def import_document(self, name, data):
        self.imported = {**getattr(self, "imported", {}), name: data}
        return True

    def delete_document(self, name):
        del self.imported[name]
        return True

    def get_document_sections(self, name):
        return [{"location": "Trang 1", "text": self.imported[name].decode()}]


class FakeAgent:
    def compact(self, turns):
        self.compacted = turns
        return "- Đang tìm hiểu ngày nghỉ phép."


class FakePipeline:
    def __init__(self):
        self.rag_client, self.quality_client, self.ocr_client = FakeRag(), None, None
        self.coordinator = SimpleNamespace(research_agent=FakeAgent())
        self.names = ["quy che.pdf", "bang.xlsx"]
        self.outcome = {"status": "success"}
        self.answer = iter(["Nghỉ ", "12 ngày mỗi năm."])
        self.citations = []

    def list_indexed_documents(self):
        return [{"file_name": n} for n in self.names]

    def delete_document(self, name):
        self.names.remove(name)
        return True

    def process_document(self, path, progress_callback):
        progress_callback("Đang đọc nội dung…", 0.5)
        if self.outcome["status"] == "success":
            self.names.append(path.name)
        return self.outcome

    def stream_query(self, **kwargs):
        self.asked = kwargs
        return {"citations": self.citations, "stream": self.answer, "suggested_followups": ["Tiếp?"]}


@pytest.fixture
def pipeline(monkeypatch, tmp_path):
    fake = FakePipeline()
    monkeypatch.setattr(main, "_accounts", None)
    monkeypatch.setattr(config, "ACCOUNTS_DB", tmp_path / "db" / "accounts.db")
    monkeypatch.setattr(main, "_userdata", None)
    monkeypatch.setattr(config, "USER_DATA_DB", tmp_path / "db" / "userdata.db")
    monkeypatch.setattr(main, "_spaces", {
        "owner": main.Space(main.LOCAL_USER, tmp_path, fake),
    })
    monkeypatch.setattr(main, "models_problem", lambda: None)
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((72, 72), "Annual leave is 12 days per year")
        pdf.save(tmp_path / "quy che.pdf")
    return fake


client = TestClient(main.app)


def events(response):
    return [json.loads(line) for line in response.text.splitlines()]


def docx(text=b"data"):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("word/document.xml", text)
    return out.getvalue()


def test_add_document_reports_progress_and_keeps_the_original(pipeline, tmp_path):
    got = events(client.post("/api/documents", files={"file": ("../../moi.docx", docx())}))
    assert [e["type"] for e in got] == ["progress", "progress", "done"]
    assert (tmp_path / "moi.docx").is_file()


def test_failed_document_leaves_nothing_behind(pipeline, tmp_path):
    pipeline.outcome = {"status": "error", "message": "File hỏng."}
    got = events(client.post("/api/documents", files={"file": ("hong.pdf", b"%PDF-1.4")}))
    assert got[-1] == {"type": "error", "text": "File hỏng."}
    assert not (tmp_path / "hong.pdf").exists()


@pytest.mark.parametrize("name, data, code", [("a.exe", b"x", 415), ("a.doc", b"x", 415), ("a.pdf", b"", 400),
    ("a.pdf", b"MZ program", 400), ("a.docx", b"PK broken", 400), ("a.pdf:b.pdf", b"%PDF-1.4", 400),
    ("con.pdf", b"%PDF-1.4", 400),
])
def test_unusable_files_are_refused(pipeline, name, data, code):
    assert client.post("/api/documents", files={"file": (name, data)}).status_code == code


def test_chat_streams_answer_with_only_the_sources_it_uses(pipeline):
    pipeline.citations = [
        {"source": "quy che.pdf", "page": 1, "location": "Trang 1", "text": "# Tài liệu: x (Trang 1)\n\nNghỉ 12 ngày mỗi năm."},
        {"source": "bang.xlsx", "page": 2, "location": "Sheet 'KPI' (Dòng 1 - 9)", "text": "Doanh thu quý một"},
    ]
    got = events(client.post("/api/chat", json={"question": "Nghỉ mấy ngày?", "document": "quy che.pdf"}))
    assert "".join(e["text"] for e in got if e["type"] == "token") == "Nghỉ 12 ngày mỗi năm."
    assert [(s["name"], s["texts"]) for s in got[-1]["sources"]] == [("quy che.pdf", ["Nghỉ 12 ngày mỗi năm."])]
    assert pipeline.asked["doc_name"] == "quy che.pdf"


def test_answer_that_found_nothing_lists_no_sources():
    sources = [{"texts": ["Chính sách nghỉ phép của công ty áp dụng cho nhân viên chính thức"]}]
    assert main.relevant_sources(sources, "Tài liệu không có thông tin về giá vàng hôm nay.") == []
    assert main.relevant_sources(sources, "Chính sách nghỉ phép không có ngoại lệ cho nhân viên chính thức.") == sources
    assert main.relevant_sources(sources, "Leave policy for permanent staff") == sources


def test_source_sharing_only_common_words_is_left_out():
    contract = {"texts": ["Điều 2. Tiền đặt cọc thuê nhà là 17.000.000 đồng, trả lại trong 7 ngày."]}
    novel = {"texts": ["Anh ấy đi thuê nhà ở quận 3, mỗi tháng tốn 900.000 đồng tiền điện nước."]}
    assert main.relevant_sources([contract, novel], "Tiền đặt cọc thuê nhà là 17.000.000 đồng.") == [contract]


def test_chat_says_when_the_model_is_off(pipeline):
    def broken():
        raise httpx.ConnectError("refused")
        yield

    pipeline.answer = broken()
    got = events(client.post("/api/chat", json={"question": "Nghỉ mấy ngày?"}))
    assert got[-1] == {"type": "error", "text": main.OLLAMA_OFF}


def test_page_is_marked_only_when_the_passage_is_on_it(pipeline):
    page = "/api/documents/quy che.pdf/pages/1"
    assert client.get(page).headers["content-type"] == "image/jpeg"
    assert client.post(page, json={"texts": ["Annual leave is 12 days per year"]}).headers["x-marked"] == "1"
    assert client.post(page, json={"texts": ["Something else entirely"]}).headers["x-marked"] == "0"
    assert client.get("/api/documents/quy che.pdf/pages/9").status_code == 404


def test_only_known_documents_are_served(pipeline, tmp_path):
    (tmp_path / "secret.pdf").write_bytes(b"x")
    assert client.get("/api/documents/secret.pdf/file").status_code == 404
    assert client.delete("/api/documents/secret.pdf").status_code == 404


def test_delete_keeps_the_original_file(pipeline, tmp_path):
    assert client.delete("/api/documents/quy che.pdf").json() == {"ok": True}
    assert (tmp_path / "quy che.pdf").exists()


def test_other_sites_are_refused(pipeline):
    assert client.get("/api/documents", headers={"Origin": "https://evil.example"}).status_code == 403
    assert client.get("/api/documents", headers={"Host": "evil.example"}).status_code == 403


def test_locations_are_in_plain_words():
    assert main.readable_location("Sheet 'KPI' (Dòng 1 - 9)") == "Trang tính KPI, dòng 1–9"
    assert main.readable_location("Mục: 1.3 Nghỉ phép") == "1.3 Nghỉ phép"
