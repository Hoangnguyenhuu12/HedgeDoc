"""
Adds and manages the accounts of people who may use HedgeDoc on this computer.
Usage: double-click "Manage Accounts.bat", or: python HedgeDoc/scripts/manage_accounts.py
"""

import getpass
import secrets
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT.parent))

from HedgeDoc.configs.app_config import config
from HedgeDoc.server.accounts import Accounts, User

MENU = """
1. Xem danh sách tài khoản
2. Thêm người dùng
3. Đặt lại mật khẩu
4. Khóa hoặc mở khóa
5. Xem nhật ký đăng nhập
0. Thoát"""

# No letters or digits that look alike
LETTERS = "abcdefghjkmnpqrstuvwxyz23456789"


def temporary_password() -> str:
    return "-".join("".join(secrets.choice(LETTERS) for _ in range(4)) for _ in range(4))


def show(accounts: Accounts) -> None:
    for i, u in enumerate(accounts.users(), 1):
        notes = [n for n, on in (("chủ máy", u.owner), ("đang khóa", u.locked), ("chưa đổi mật khẩu tạm", u.must_change)) if on]
        print(f"  {i}. {u.name}" + (f"  ({', '.join(notes)})" if notes else ""))


def choose(accounts: Accounts) -> User:
    show(accounts)
    users = accounts.users()
    answer = input("Số thứ tự (Enter để quay lại): ").strip()
    if not answer:
        raise ValueError("Đã quay lại.")
    if not answer.isdigit() or not 1 <= int(answer) <= len(users):
        raise ValueError("Không có số này.")
    return users[int(answer) - 1]


def own_password() -> str:
    password = getpass.getpass("Mật khẩu (không hiện khi gõ): ")
    if getpass.getpass("Gõ lại mật khẩu: ") != password:
        raise ValueError("Hai lần gõ không giống nhau.")
    return password


def give(name: str, password: str) -> None:
    print(f"\n  Tên đăng nhập: {name}\n  Mật khẩu tạm:  {password}")
    print("  Gửi riêng cho người đó. Họ phải đổi mật khẩu khi đăng nhập lần đầu.")


def add_owner(accounts: Accounts) -> None:
    print("Chưa có tài khoản nào. Hãy tạo tài khoản của bạn (chủ máy).")
    print("Tài khoản này giữ các tài liệu đang có. Từ lúc đó, ai mở HedgeDoc cũng phải đăng nhập.\n")
    name = input("Tên đăng nhập: ")
    user = accounts.add(name, own_password())
    print(f"Đã tạo tài khoản chủ máy: {user.name}")


def run(accounts: Accounts, choice: str) -> None:
    if choice == "1":
        show(accounts)
    elif choice == "2":
        password = temporary_password()
        user = accounts.add(input("Tên đăng nhập của người mới: "), password, must_change=True)
        give(user.name, password)
    elif choice == "3":
        user = choose(accounts)
        if user.owner:
            accounts.set_password(user.id, own_password())
            print("Đã đổi mật khẩu.")
        else:
            password = temporary_password()
            accounts.set_password(user.id, password, must_change=True)
            give(user.name, password)
    elif choice == "4":
        user = choose(accounts)
        if user.owner:
            raise ValueError("Không khóa được tài khoản chủ máy.")
        accounts.lock(user.id, not user.locked)
        print(f"Đã {'mở khóa' if user.locked else 'khóa và đăng xuất'} {user.name}.")
    elif choice == "5":
        for e in reversed(accounts.recent()):
            print(f"  {time.strftime('%d/%m %H:%M:%S', time.localtime(e['time']))}  {e['event']:<22} {e['name'] or '':<16} {e['ip'] or ''}")


def main() -> None:
    accounts = Accounts(config.ACCOUNTS_DB)
    while not accounts.exist():
        try:
            add_owner(accounts)
        except ValueError as problem:
            print(f"\n{problem}\n")
    while (choice := input(f"{MENU}\nChọn: ").strip()) != "0":
        print()
        try:
            run(accounts, choice)
        except ValueError as problem:
            print(problem)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        print()
