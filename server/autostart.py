"""Opens HedgeDoc when its owner signs in to Windows, in a minimised window that can be closed to stop it."""

import sys
from pathlib import Path

KEY, NAME = r"Software\Microsoft\Windows\CurrentVersion\Run", "HedgeDoc"
AVAILABLE = sys.platform == "win32"
RUN_APP = Path(__file__).resolve().parent.parent / "run_app.py"


def command() -> str:
    python = Path(sys.executable).with_name("python.exe")
    return f'cmd.exe /c start "HedgeDoc" /min "{python}" "{RUN_APP}" --no-browser'


def is_on() -> bool:
    if not AVAILABLE:
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, KEY) as key:
            return winreg.QueryValueEx(key, NAME)[0] == command()
    except FileNotFoundError:
        return False


def switch(on: bool) -> None:
    import winreg
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, KEY) as key:
        if on:
            winreg.SetValueEx(key, NAME, 0, winreg.REG_SZ, command())
        else:
            try:
                winreg.DeleteValue(key, NAME)
            except FileNotFoundError:
                pass
