"""Word/Excel files must show real figures, never made-up ones."""

import docx
import openpyxl

from HedgeDoc.workflows.document_pipeline import DocumentPipelineOrchestrator


class FakeGate:
    def assess_document(self, path):
        raise ValueError("boom")


class FakeRag:
    def index_document(self, path):
        return {"status": "success", "chunk_count": 3, "section_count": 2}


def run(path):
    return DocumentPipelineOrchestrator(FakeGate(), object(), FakeRag(), object()).process_document(path)


def test_word_figures_are_real(tmp_path):
    d = docx.Document()
    d.add_paragraph("abcde")
    t = d.add_table(rows=1, cols=2)
    t.cell(0, 0).text, t.cell(0, 1).text = "xy", "z"
    d.save(str(tmp_path / "a.docx"))
    r = run(tmp_path / "a.docx")
    assert r["quality_assessment"]["status"] == "not_applicable"
    assert r["quality_assessment"]["overall_quality"] is None
    s = r["ocr_summary"]
    assert (s["char_count"], s["total_tables"], s["total_pages"], s["pages_label"]) == (8, 1, 2, "Số mục")


def test_excel_figures_are_real(tmp_path):
    wb = openpyxl.Workbook()
    wb.active["A1"], wb.active["B1"] = "abc", 12
    wb.create_sheet("Hai")
    wb.save(tmp_path / "a.xlsx")
    s = run(tmp_path / "a.xlsx")["ocr_summary"]
    assert (s["char_count"], s["total_pages"], s["pages_label"]) == (5, 2, "Số trang tính")


def test_failed_gate_gives_no_score(tmp_path):
    import pymupdf
    pdf = pymupdf.open()
    pdf.new_page().insert_text((50, 70), "Digital text that is long enough to be indexed directly, no OCR.")
    pdf.save(tmp_path / "a.pdf")
    a = run(tmp_path / "a.pdf")["quality_assessment"]
    assert a["status"] == "failed" and a["overall_quality"] is None


def test_unreadable_scan_is_not_reported_as_indexed(tmp_path):
    import pymupdf

    class EmptyOcr:
        def process_document(self, path, progress_callback=None):
            return {"pages": [{"text": " ", "metadata": {}}], "full_text": "# Trang 1\n\n"}

    pdf = pymupdf.open()
    pdf.new_page()
    pdf.save(tmp_path / "scan.pdf")
    r = DocumentPipelineOrchestrator(FakeGate(), EmptyOcr(), FakeRag(), object()).process_document(tmp_path / "scan.pdf")
    assert r["status"] == "error" and "Không đọc được chữ" in r["message"]
