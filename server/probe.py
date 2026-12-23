"""
Opens an added file in a process of its own before HedgeDoc reads it. A file made to fill the memory,
to hang or to crash its reader then only ends that process, not the server.
Usage: python probe.py <file>; prints what is wrong, or nothing.
"""

import re
import subprocess
import sys
import time
import zipfile
from pathlib import Path
from typing import Optional

SECONDS = 180
MEMORY = 2 * 1024 ** 3
MAX_XML = 150 * 1024 ** 2
MAX_PIXELS = 120_000_000
MAX_PAGE_AREA = 20_000_000  # square points; an A0 poster has 8 million

TOO_BIG = "File này quá lớn hoặc quá phức tạp nên không đọc được. Bạn hãy chia nhỏ rồi thêm lại."
PICTURE = "Ảnh trong file này lớn quá mức. Bạn hãy giảm kích thước ảnh rồi thêm lại."
SUSPICIOUS = "File này có cấu trúc bất thường nên không nhận."


def look(path: Path) -> Optional[str]:
    suffix = path.suffix.lower()
    if suffix in (".png", ".jpg", ".jpeg"):
        from PIL import Image
        Image.MAX_IMAGE_PIXELS = None  # compared below
        with Image.open(path) as image:
            return PICTURE if image.width * image.height > MAX_PIXELS else None
    if suffix == ".pdf":
        import pymupdf
        with pymupdf.open(path) as pdf:
            if pdf.needs_pass:
                return None  # the pipeline says so in its own words
            for page in pdf:
                if page.rect.width * page.rect.height > MAX_PAGE_AREA:
                    return PICTURE
                if any(image[2] * image[3] > MAX_PIXELS for image in page.get_images()):
                    return PICTURE
                page.get_text("text")
        return None
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as z:
            parts = [e for e in z.infolist() if e.filename.lower().endswith((".xml", ".rels"))]
            if sum(e.file_size for e in parts) > MAX_XML:
                return TOO_BIG
            for entry in parts:
                # Zero bytes left out, a declaration in UTF-16 reads the same
                text = z.read(entry).replace(b"\0", b"")
                if b"<!DOCTYPE" in text or b"<!ENTITY" in text:
                    return SUSPICIOUS
                if re.search(rb"""gridSpan[^>]*val=["']\d{4,}""", text):
                    return SUSPICIOUS
        if suffix == ".xlsx":
            import openpyxl
            openpyxl.load_workbook(path, data_only=True).close()
        else:
            import docx
            docx.Document(str(path))
    elif suffix == ".xls":
        import xlrd
        xlrd.open_workbook(str(path))
    return None


def problem(path: Path, seconds: float = SECONDS, memory: int = MEMORY) -> Optional[str]:
    """What is wrong with the file, or None. A file that is merely broken is left to the pipeline to explain."""
    import psutil
    process = subprocess.Popen(
        [sys.executable, "-I", __file__, str(path)], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    try:
        # A virtual environment on Windows starts the real Python as a child
        watched, end = psutil.Process(process.pid), time.monotonic() + seconds
        while process.poll() is None:
            used = 0
            try:
                used = sum(p.memory_info().rss for p in [watched, *watched.children(recursive=True)])
            except psutil.NoSuchProcess:
                pass
            if used > memory or time.monotonic() > end:
                return TOO_BIG
            time.sleep(0.05)
        # 1 is an ordinary Python error; anything else means that the reader itself crashed
        return process.stdout.read().decode("utf-8").strip() or (SUSPICIOUS if process.returncode not in (0, 1) else None)
    finally:
        if process.poll() is None:
            for p in [*watched.children(recursive=True), watched]:
                try:
                    p.kill()
                except psutil.NoSuchProcess:
                    pass
        process.wait()
        process.stdout.close()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    print(look(Path(sys.argv[1])) or "", end="")
