"""The platform seam: one backend per OS drives the KakaoTalk app, all behind the protocol in docs/BACKEND.md.
Backends are imported on first use, so importing this package loads nothing platform-specific."""
import subprocess
import sys
from ..errors import KakaoError

APPROVE_TIMEOUT_S = 120

# Untrusted chat-derived text arrives as argv items and is never part of the script source.
_DIALOG = """on run argv
    set answer to display dialog (item 1 of argv) with title (item 2 of argv) buttons {"No", "Yes"} default button "No" with icon caution giving up after (item 3 of argv as integer)
    if gave up of answer then return "gave up"
    return button returned of answer
end run"""


def pick():
    """The backend for this OS. Raises unsupported_platform where there is none."""
    if sys.platform == "win32":
        from .windows import Win32
        return Win32()
    if sys.platform == "darwin":
        from .macos import MacOS
        return MacOS()
    raise KakaoError("unsupported_platform", "KakaoTalk for Windows or macOS only")


def health(tested=()):
    """Backend checks for doctor as (check, ok, detail), for platforms whose checks live in the backend; they work
    even when the backend cannot be created (KakaoTalk not running, no Accessibility grant). Windows checks stay in
    cli.doctor."""
    if sys.platform == "darwin":
        from .macos import health as macos_health
        return macos_health(tested)
    return []


def own_sender():
    """The fixed name a backend gives our own messages, or None where the name is the account's display name and
    has to be learned from a first send. Known without creating the backend, so it holds in a fresh process."""
    if sys.platform == "darwin":
        from .macos import OWN_SENDER
        return OWN_SENDER
    return None


def approve_dialog(title, text):
    """Ask the person at this computer when a room sets approve. Only a click on Yes approves."""
    if sys.platform == "win32":
        from .windows import approve_dialog as windows_dialog
        return windows_dialog(title, text)
    if sys.platform != "darwin":
        return False
    question = "Do this?" if text.startswith("[") else "Send this message?"  # [edit], [leave ...], [auto-reply]
    body = f"To: {title}\n\n{text}\n\n{question}"
    try:
        out = subprocess.run(["osascript", "-e", _DIALOG, body, "agent-kakao: approve", str(APPROVE_TIMEOUT_S)],
                             capture_output=True, timeout=APPROVE_TIMEOUT_S + 15)
    except (OSError, ValueError, subprocess.SubprocessError):  # ValueError: a NUL or a lone surrogate in the text
        return False
    return out.returncode == 0 and out.stdout.decode("utf-8", "replace").strip() == "Yes"
