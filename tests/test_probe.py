"""Files made to do harm: they are refused quickly, and ordinary ones are not."""

import io
import struct
import time
import zipfile
import zlib

import openpyxl
import pymupdf
import pytest

from HedgeDoc.server import probe
from HedgeDoc.tests.test_server import docx


def png(width, height):
    """A picture that claims a size; its data is not there."""
    def part(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return b"\x89PNG\r\n\x1a\n" + part(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)) + part(b"IDAT", zlib.compress(b"")) + part(b"IEND", b"")


def with_part(data, name, text):
    """The office file with one part replaced."""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as old, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as new:
        for entry in old.infolist():
            new.writestr(entry.filename, text if entry.filename == name else old.read(entry))
    return out.getvalue()


def xlsx():
    out = io.BytesIO()
    book = openpyxl.Workbook()
    book.active.append(["Quý", "Doanh thu"])
    book.save(out)
    return out.getvalue()


def pdf(width=595, height=842):
    with pymupdf.open() as doc:
        doc.new_page(width=width, height=height).insert_text((72, 72), "Xin chao")
        return doc.tobytes()


LAUGHS = b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "ha"><!ENTITY b "&a;&a;&a;">]><x>&b;</x>'

HARMFUL = {
    "pixels.png": (png(60000, 60000), probe.PICTURE),
    "canvas.pdf": (pdf(14000, 14000), probe.PICTURE),
    "entities.docx": (with_part(docx(), "word/document.xml", LAUGHS), probe.SUSPICIOUS),
    "entities16.docx": (with_part(docx(), "word/document.xml", LAUGHS.decode().encode("utf-16")), probe.SUSPICIOUS),
    "entities.xlsx": (with_part(xlsx(), "xl/worksheets/sheet1.xml", LAUGHS), probe.SUSPICIOUS),
    "bomb.docx": (with_part(docx(), "word/document.xml", b"<a>" + b" " * (probe.MAX_XML + 1) + b"</a>"), probe.TOO_BIG),
}


@pytest.mark.parametrize("name", HARMFUL)
def test_harmful_files_are_refused(tmp_path, name):
    data, expected = HARMFUL[name]
    (tmp_path / name).write_bytes(data)
    assert probe.problem(tmp_path / name) == expected


@pytest.mark.parametrize("name, data", [("a.docx", docx()), ("a.xlsx", xlsx()), ("a.pdf", pdf()), ("hong.pdf", b"%PDF-1.4 hong")])
def test_ordinary_and_merely_broken_files_pass(tmp_path, name, data):
    (tmp_path / name).write_bytes(data)
    assert probe.problem(tmp_path / name) is None


def test_a_file_that_takes_too_long_or_too_much_is_stopped(tmp_path):
    (tmp_path / "a.docx").write_bytes(docx())
    start = time.monotonic()
    assert probe.problem(tmp_path / "a.docx", seconds=0.01) == probe.TOO_BIG
    assert probe.problem(tmp_path / "a.docx", memory=1) == probe.TOO_BIG
    assert time.monotonic() - start < 10
