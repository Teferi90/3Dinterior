"""화면에 보이지 않는 입력. Windows 터미널에서도 Ctrl+V로 붙여 넣을 수 있다."""

from __future__ import annotations

import getpass
import subprocess
import sys
from collections.abc import Callable


def _windows_clipboard() -> str:
    """클립보드 글자. 읽지 못하면 빈 문자열."""
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command", "Get-Clipboard -Raw"],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return r.stdout or ""


def read_masked(
    prompt: str,
    getch: Callable[[], str],
    clipboard: Callable[[], str],
    write: Callable[[str], object],
) -> str:
    """한 글자씩 읽어 `*`로 보인다. Ctrl+V(\\x16)는 클립보드 내용을 넣는다."""
    write(prompt)
    buf = ""
    while True:
        c = getch()
        if c in "\r\n":
            write("\n")
            return buf
        if c == "\x03":
            write("\n")
            raise KeyboardInterrupt
        if c == "\b":
            if buf:
                buf = buf[:-1]
                write("\b \b")
        elif c in ("\x00", "\xe0"):
            getch()  # 방향키 등 두 글자짜리 키
        else:
            text = clipboard().strip() if c == "\x16" else c
            text = "".join(x for x in text if x.isprintable())
            buf += text
            write("*" * len(text))


def read_secret(prompt: str) -> str:
    """비밀 값을 입력받는다."""
    if sys.platform != "win32" or not sys.stdin.isatty():
        return getpass.getpass(prompt)
    import msvcrt

    def write(text: str) -> None:
        sys.stdout.write(text)
        sys.stdout.flush()

    return read_masked(prompt, msvcrt.getwch, _windows_clipboard, write)
