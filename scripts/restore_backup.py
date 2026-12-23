"""
Brings back a backup of the data folder. The data in use now is kept beside it, under another name.
Usage: double-click "Restore Backup.bat", or: python HedgeDoc/scripts/restore_backup.py
"""

import shutil
import socket
import sys
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT.parent))

from HedgeDoc.configs.app_config import config
from HedgeDoc.server.backup import existing


def restore(archive: Path, data: Path) -> Path:
    """Returns the folder that now holds the data in use before."""
    data = Path(data).resolve()
    fresh = data.with_name(f"{data.name}_restoring")
    shutil.rmtree(fresh, ignore_errors=True)  # left by an attempt that was interrupted
    with zipfile.ZipFile(archive) as z:
        if z.testzip():
            raise ValueError("Bản sao lưu này đã hỏng.")
        if any(not (fresh / name).resolve().is_relative_to(fresh) for name in z.namelist()):
            raise ValueError("Bản sao lưu này không hợp lệ.")
        z.extractall(fresh)
    aside = data.with_name(f"{data.name}_before_restore_{time.strftime('%Y-%m-%d-%H%M%S')}")
    if data.exists():
        data.rename(aside)
    fresh.rename(data)
    return aside


def main() -> None:
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", 8501)) == 0:
            return print("HedgeDoc đang chạy. Hãy đóng cửa sổ HedgeDoc rồi mở lại chương trình này.")
    backups = existing(config.BACKUP_DIR)[::-1]
    if not backups:
        return print(f"Chưa có bản sao lưu nào trong {config.BACKUP_DIR}")
    for i, path in enumerate(backups, 1):
        info = path.stat()
        print(f"  {i}. {time.strftime('%d/%m/%Y %H:%M', time.localtime(info.st_mtime))}  ({info.st_size / 1024 ** 2:.0f} MB)")
    answer = input("Khôi phục bản số mấy? (Enter để thoát): ").strip()
    if not answer.isdigit() or not 1 <= int(answer) <= len(backups):
        return print("Không thay đổi gì.")
    print("Đang khôi phục...")
    aside = restore(backups[int(answer) - 1], config.DATA_DIR)
    print(f"Xong. Dữ liệu trước đó vẫn còn trong: {aside}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        main()
    except (ValueError, OSError, zipfile.BadZipFile) as problem:
        print(f"Chưa khôi phục được: {problem}")
    except (KeyboardInterrupt, EOFError):
        print()
