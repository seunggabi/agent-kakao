"""The macOS pasteboard, used only by MacOS.send_file: KakaoTalk takes a file through its 편집 > 붙여넣기 menu item
with the file on the pasteboard. Everything runs as a subprocess with a list argv and a timeout; a path goes to
AppleScript as an argv item (`on run argv`), never into the script's source.

What is saved and restored is the plain-text flavour only. Anything else that was on the pasteboard (an image, rich
text, a copied file) would be lost, so kinds() lets the caller refuse when such a flavour is there with no text,
the same guard Windows applies (`clipboard_has_non_text`). Rich text that sits next to plain text loses its
formatting, as on Windows, where only the plain text is put back."""
import subprocess

TIMEOUT_S = 10
_PUT_FILE = "on run argv\nset the clipboard to (POSIX file (item 1 of argv))\nend run"
_GET_FILE = 'try\nreturn POSIX path of (the clipboard as «class furl»)\non error\nreturn ""\nend try'
_KINDS = 'set out to ""\nrepeat with k in (clipboard info)\nset out to out & ((item 1 of k) as text) & linefeed\n' \
         'end repeat\nreturn out'
TEXT_KINDS = frozenset({"string", "Unicode text", "«class utf8»", "«class ut16»", "text", "styled Clipboard text",
                        "«class RTF »", "«class HTML»"})


def _run(run, argv, data=None):
    try:
        out = (run or subprocess.run)(argv, input=data, capture_output=True, timeout=TIMEOUT_S)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    return out if out.returncode == 0 else None


def text(run=None):
    """The plain-text flavour as bytes (b"" when there is none), or None when the pasteboard could not be read."""
    out = _run(run, ["/usr/bin/pbpaste"])
    return None if out is None else out.stdout


def put_text(data, run=None):
    """Put plain text back. True when pbcopy took it."""
    return _run(run, ["/usr/bin/pbcopy"], data if isinstance(data, bytes) else b"") is not None


def put_file(path, run=None):
    """Put one file on the pasteboard, as Finder's copy does. True when osascript took it."""
    return _run(run, ["/usr/bin/osascript", "-e", _PUT_FILE, str(path)]) is not None


def file(run=None):
    """The POSIX path of the file on the pasteboard, or None."""
    out = _run(run, ["/usr/bin/osascript", "-e", _GET_FILE])
    path = out.stdout.decode("utf-8", "replace").rstrip("\n") if out is not None else ""
    return path or None


def kinds(run=None):
    """The flavour names on the pasteboard (AppleScript's `clipboard info`), [] when it is empty, None when it could
    not be read."""
    out = _run(run, ["/usr/bin/osascript", "-e", _KINDS])
    if out is None:
        return None
    return [k for k in out.stdout.decode("utf-8", "replace").splitlines() if k]


def only_non_text(found):
    """True when the pasteboard holds something but no text flavour: restoring the text alone would lose it."""
    return bool(found) and not any(k in TEXT_KINDS for k in found)
