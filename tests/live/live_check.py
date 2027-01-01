"""Manual real-device regression suite for agent-kakao on macOS and Windows. NOT run in CI.

It drives the installed CLI (and its MCP server over stdio) against the real KakaoTalk app, sending only to your own
chat (나와의 채팅). Where a feature needs a message from someone else, the suite sends one itself and runs the CLI through
stand_in.py, which reads that message as someone else's. See docs/LIVE_TESTS.md.

    AGENT_KAKAO_LIVE=1 python3 tests/live/live_check.py --cli PATH --self-title "<your own chat's window title>"
    python3 tests/live/live_check.py --self-check     # static checks only: starts no CLI, touches nothing

Safety rules this file keeps:
- Refuses to run without AGENT_KAKAO_LIVE=1, and only on macOS or Windows. On Windows the chat list cannot be read,
  so --self-title is required. The stand_in_* steps are skipped there.
- A scratch AGENT_KAKAO_HOME (a new temp dir, or --home with the suite's marker file); never ~/.agent-kakao.
- Commands run one after another. Before the first step and after every step (but not between two that only read) the
  composer of each target room is probed with `send --dry-run`; an edit in progress or a draft stops the run.
- A command that sends or changes a chat runs only on your own chat; the runner refuses any other room.
- --no-send refuses every command that sends or changes a chat, in the runner itself, not only by step selection.
- Cleanup always runs: watch/autoreply processes stopped, queued items cancelled, safe mode off, the suite's own
  messages that are last in the chat unsent, mute restored, composer probed. Leftovers are reported.
- The JSON report holds no message text but the suite's own strings; room titles are redacted.
"""
import argparse
import contextlib
import ctypes
import datetime
import difflib
import hashlib
import hmac
import http.server
import io
import json
import functools
import importlib
import os
import pathlib
import queue
import re
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import uuid
import zlib

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import stand_in  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "tests" / "fixtures" / "ocr_ko.png"
FIXTURE_LINES = ["안녕하세요 반갑습니다", "오늘 회의는 3시입니다", "Hello OCR test 2026"]  # as in tests/ocr_check.py
PREFIX = "[agent-kakao test] "
MARKER = ".agent-kakao-live-suite"
# The scratch config's send limits for your own chat. Low, so the run is quick. The runner waits per room
# for min_interval_s (plus a margin) and stays under max_per_minute.
SELF_LIMITS = {"min_interval_s": 1, "max_per_minute": 20, "autoreply_max_per_hour": 1}
GAP_MARGIN_S = 0.5
SELF = "me"
OWN_SENDER = "(나)"  # how the macOS backend names your own messages (backends/macos.py)
# Commands that send, or change a chat or the chat list. --no-send refuses them (send --dry-run stays allowed).
MUTATING = {"send", "send-file", "ask", "edit", "unsend", "schedule", "flush", "run", "autoreply", "selftest", "room",
            "leave", "leave-channels", "channels", "reply", "react"}
# Codes of a failed composer probe whose message goes into the report: it says which of several causes it was, and the
# product puts only fixed words, AX names and a command name into it. Others can hold a title (Windows room_not_found
# lists the rooms it opened) or any text (internal).
PROBE_SAYS = {"control_not_found", "room_ambiguous", "busy", "focus_failed"}
# What the product knows its last sent message by (state.json). unsend changes only that one.
LAST_SENT = ("last_sent_msg", "last_sent_from", "last_sent_copies")
NEEDS = {  # capability preflight: `<command> --help` must mention each of these (an old install lacks them)
    "read": ["--snapshot", "--offset", "--with-quotes"],
    "watch": ["--ndjson", "--webhook-secret", "--cursor"], "mcp": ["--tools"],
    "safe-mode": ["strict"], "rooms": ["--folder"], "members": ["alias"], "folders": ["folders"],
    "screenshot": ["--ocr"], "photo": ["--ocr"], "reply": ["--to-text"], "react": ["--remove"],
}
# Everything the CLI offers that this suite does not run, and why. --self-check fails when a command or option of
# agent_kakao/cli.py is neither covered by a step nor listed here.
SKIPS = {
    **{f"listen{flag}": "separate passive popup test with an isolated Wine desktop (docs/WINE.md)"
       for flag in ("", " --source", " --duration", " --webhook")},
    "login": "needs a private terminal and the user's OS credential store outside the scratch home",
    "login --submit": "a real login could sign another computer out",
    "login --stdin": "would replace the account saved in the user's OS credential store",
    **{f"{cmd} --background-only": "needs a second macOS Space, or on Windows another app in front, and an observer for focus changes (docs/LIVE_TESTS.md)"
       for cmd in ("send", "reply", "react")},
    "watch --on-signal": "needs a message from someone else into an open chat window behind another app, on Windows (docs/LIVE_TESTS.md)",
    "leave": "destructive: leaves a room for good",
    "leave --channel": "destructive", "leave --yes": "destructive", "leave --full-backup": "destructive",
    "leave-channels": "destructive: leaves channel rooms for good",
    "leave-channels --only": "destructive", "leave-channels --keep": "destructive", "leave-channels --max": "destructive",
    "leave-channels --older-than": "destructive", "leave-channels --unknown": "destructive",
    "leave-channels --preview": "destructive command; even preview clicks the channel filter",
    "leave-channels --full-backup": "destructive",
    "channels": "opens channel rooms (marks them read) and needs experimental filter-chip clicks",
    "channels -n": "see channels",
    "room hide": "hides the room behind a GUI approval dialog; not reversible from the CLI",
    "room pin": "unpinning is not available on macOS; pressed only when the room is already pinned (not_supported)",
    "autoreply --mention": "one keyword rule is enough",
    "autoreply --all": "would answer every message; one keyword rule is enough",
    **{f"react{opt}": "your own chat has no reactions (no 리액션 in the message menu); the reply step checks that it is refused"
       for opt in ("", " --to-text", " --type", " --remove", " --sender", " --date", " --time")},
    "unsend --everyone": "your own chat has no 모두에게서 삭제 (delete for everyone)",
}
# Not options of their own, but real behaviour your own chat cannot show: listed in the coverage matrix as not run.
NOT_RUN = {
    "unread: the badge of a new message": "your own messages never count as unread",
    "photo, files: sent by someone else": "only the suite's own photos and files are in your own chat",
    "recent, digest: several rooms": "the suite uses one room, your own chat",
}


class Skip(Exception):
    """The step cannot run here; the reason is reported."""


class Abort(Exception):
    """Stop the whole run (composer not empty, edit mode, circuit open): go straight to cleanup."""


class Refused(Exception):
    """The runner refused a command (no-send mode, another room). A bug in a step, never sent."""


# --- runtime test files (stdlib only) ---

def png_chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)


def png_gray(width, height, rows):
    """An 8-bit grayscale PNG from rows of bytes."""
    raw = b"".join(b"\x00" + bytes(r) for r in rows)
    return (b"\x89PNG\r\n\x1a\n" + png_chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0))
            + png_chunk(b"IDAT", zlib.compress(raw, 9)) + png_chunk(b"IEND", b""))


def png_with_text(data, key, value):
    """The PNG with a tEXt chunk after IHDR, so each run's copy is a different file."""
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG")
    ihdr_end = 8 + 12 + struct.unpack(">I", data[8:12])[0]
    return data[:ihdr_end] + png_chunk(b"tEXt", key.encode("latin-1") + b"\x00" + value.encode("latin-1")) + data[ihdr_end:]


GLYPHS = {
    "0": "01110 10001 10011 10101 11001 10001 01110", "1": "00100 01100 00100 00100 00100 00100 01110",
    "2": "01110 10001 00001 00010 00100 01000 11111", "3": "11110 00001 00001 01110 00001 00001 11110",
    "4": "00010 00110 01010 10010 11111 00010 00010", "5": "11111 10000 11110 00001 00001 10001 01110",
    "6": "00110 01000 10000 11110 10001 10001 01110", "7": "11111 00001 00010 00100 01000 01000 01000",
    "8": "01110 10001 10001 01110 10001 10001 01110", "9": "01110 10001 10001 01111 00001 00010 01100",
    "L": "10000 10000 10000 10000 10000 10000 11111", "I": "01110 00100 00100 00100 00100 00100 01110",
    "V": "10001 10001 10001 10001 10001 01010 00100", "E": "11111 10000 10000 11110 10000 10000 11111",
    " ": "00000 00000 00000 00000 00000 00000 00000",
}


def token_png(text, scale=10, margin=40):
    """Black text on white from the 5x7 GLYPHS, for an OCR check whose answer only this run knows."""
    cols = len(text) * 6 - 1
    width, height = cols * scale + 2 * margin, 7 * scale + 2 * margin
    rows = [[255] * width for _ in range(height)]
    for i, ch in enumerate(text):
        for y, bits in enumerate(GLYPHS[ch].split()):
            for x, bit in enumerate(bits):
                if bit == "1":
                    for dy in range(scale):
                        for dx in range(scale):
                            rows[margin + y * scale + dy][margin + (i * 6 + x) * scale + dx] = 0
    return png_gray(width, height, rows)


def tiny_pdf(text):
    """A one-page PDF showing an ASCII line, with a correct xref table."""
    safe = re.sub(r"[^A-Za-z0-9 .:_-]", "", text)
    stream = f"BT /F1 18 Tf 40 760 Td ({safe}) Tj ET".encode("ascii")
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
               b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
               b"/Resources << /Font << /F1 5 0 R >> >> >>",
               b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for i, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def korean_png(folder, fixture=True):
    """A PNG showing FIXTURE_LINES: the repo's fixture next to this file, else rendered now with macOS tools
    (cupsfilter text -> PDF, sips PDF -> JPEG, which flattens the transparent background OCR cannot read, -> PNG)."""
    if fixture and FIXTURE.is_file():
        return FIXTURE.read_bytes()
    if sys.platform != "darwin":
        raise Skip(f"{FIXTURE.name} is missing, and only macOS can render it (cupsfilter, sips)")
    return rendered_png(folder, FIXTURE_LINES)


def rendered_png(folder, lines, stem="render"):
    """A PNG of these text lines in a real font, made with macOS tools (see korean_png)."""
    src, pdf, jpg, png = (folder / f"{stem}.{e}" for e in ("txt", "pdf", "jpg", "png"))
    src.write_text("\n".join(lines) + "\n", "utf-8")
    with pdf.open("wb") as f:
        subprocess.run(["cupsfilter", "-i", "text/plain", "-m", "application/pdf", str(src)], stdout=f,
                       stderr=subprocess.DEVNULL, timeout=60, check=True)
    subprocess.run(["sips", "-s", "format", "jpeg", "-Z", "2400", str(pdf), "--out", str(jpg)], capture_output=True,
                   timeout=60, check=True)
    subprocess.run(["sips", "-s", "format", "png", str(jpg), "--out", str(png)], capture_output=True, timeout=60,
                   check=True)
    return png.read_bytes()


def token_image(folder, text, platform=None):
    """The run token for the ocr step, in a real font. Vision misreads the blocky 5x7 GLYPHS now and then (6 as 5,
    a 0 or 8 dropped: about 6 tokens in 14 measured), so token_png is only the fallback when the macOS tools fail,
    and what Windows (no cupsfilter or sips) always gets."""
    if (platform or sys.platform) != "darwin":
        return token_png(text)
    try:
        return rendered_png(folder, [text], stem="token")
    except (OSError, subprocess.SubprocessError):
        return token_png(text)


def repo_module(name):
    """A module of this checkout's agent_kakao, imported by path from next to this file, never from the current
    folder: the Windows session checks and the product's default download folder."""
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    return importlib.import_module(name)


@functools.lru_cache(maxsize=1)
def windows_backend():
    """The product's Win32 helper (backends/windows.py); building it only loads user32 and kernel32."""
    return repo_module("agent_kakao.backends.windows").Win32()


LOCKED_MESSAGE = "the screen is locked: unlock it and keep it unlocked during the run"
NOT_RUNNING_MESSAGE = "KakaoTalk is not running: start it and log in"
NO_MAIN_WINDOW_MESSAGE = ("KakaoTalk's main window (the chat list) cannot be reached: open KakaoTalk, log in and leave "
                          "its main window open")
WINDOWS_NO_LIST = "Windows: the chat list's rows and folders cannot be read (owner-drawn, no text)"
# Nothing on Windows tells a chat window apart as your own chat: not the chat list, not the window, not the sender
# names (your own messages carry your display name in any room). So the suite cannot stop on its own here.
WINDOWS_TITLE_WARNING = ("WARNING (Windows): the suite cannot check that --self-title names only your own chat. If a "
                         "friend or a group has the same title, every self-chat test message (and the test files) "
                         "goes to them. Search the title in KakaoTalk's chat list now: exactly one room, your own "
                         "chat, must come up; otherwise press Ctrl+C.")


def session_locked(platform=None, win=None):
    """The lock check before the run and before every step: ioreg on macOS, the Windows backend's locked() (the
    input desktop cannot be opened while the session is locked or on the secure desktop) on Windows."""
    if (platform or sys.platform) == "win32":
        return bool((win or windows_backend()).locked())
    return screen_is_locked()


def kakao_process_running(tasklist_text=None):
    """Whether KakaoTalk.exe is running, from `tasklist` (touches no app). When tasklist itself fails the answer is
    True, and the main-window check after it decides."""
    if tasklist_text is None:
        try:
            tasklist_text = subprocess.run(["tasklist", "/FI", "IMAGENAME eq KakaoTalk.exe", "/NH", "/FO", "CSV"],
                                           capture_output=True, timeout=30).stdout.decode("utf-8", "replace")
        except (OSError, subprocess.TimeoutExpired):
            return True
    return '"kakaotalk.exe"' in tasklist_text.lower()


def windows_preflight(win=None, running=None):
    """None when this Windows session is ready for the run; otherwise why not, in the order a person fixes it: the
    session is locked, KakaoTalk is not running, or its main window (which every chat-list action starts from) is
    not there. Starts no CLI and clicks nothing."""
    win = win or windows_backend()
    if win.locked():
        return LOCKED_MESSAGE
    if not (kakao_process_running() if running is None else running):
        return NOT_RUNNING_MESSAGE
    if not win.kakao_exe():  # found through the main window's title, as the product finds it
        return NO_MAIN_WINDOW_MESSAGE
    return None


def interrupt(proc, platform=None):
    """Ctrl+C for a watch or autoreply the suite started: SIGINT on macOS. On Windows a child cannot get SIGINT, so it
    runs in its own process group (popen_flags) and gets CTRL_BREAK_EVENT, which the CLI handles as SIGBREAK, the same
    way as Ctrl+C."""
    if (platform or sys.platform) == "win32":
        proc.send_signal(getattr(signal, "CTRL_BREAK_EVENT", 1))
    else:
        proc.send_signal(signal.SIGINT)


def kill_tree(proc, platform=None, run=subprocess.run):
    """The last resort when a watch or autoreply ignores the interrupt. On Windows the whole tree goes (taskkill /T
    /F): a pip launcher or a PyInstaller one-file exe runs the real CLI as its child, which proc.kill() would leave
    running after the suite. Never raises."""
    if (platform or sys.platform) == "win32":
        try:
            run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True, timeout=30)
        except (OSError, subprocess.SubprocessError):
            pass
    try:
        proc.kill()
        proc.wait(10)
    except (OSError, subprocess.SubprocessError):
        pass


def popen_flags(platform=None):
    """creationflags for a child that interrupt() may stop: its own process group on Windows."""
    return getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200) if (platform or sys.platform) == "win32" else 0


def screen_is_locked(ioreg_text=None):
    """The Mac's lock state from `ioreg -n Root -d1` (touches no app): the key CGSSessionScreenIsLocked is there,
    = Yes, only while the screen is locked."""
    if ioreg_text is None:
        try:
            ioreg_text = subprocess.run(["ioreg", "-n", "Root", "-d1"], capture_output=True, timeout=20).stdout.decode(
                "utf-8", "replace")
        except (OSError, subprocess.TimeoutExpired):
            return False
    return re.search(r'"CGSSessionScreenIsLocked"\s*=\s*Yes', ioreg_text) is not None


def key_note(elapsed, since_key=None, span="during this step"):
    """macOS: whether a key went down in the last `elapsed` seconds, for a failed step. The product posts clicks but no
    keys, so a key is someone at the Mac; a person's click cannot be told from the product's. Only the time is read,
    never which key. "" where it cannot be read."""
    if since_key is None:
        if sys.platform != "darwin":
            return ""
        try:
            since = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics"
                                ).CGEventSourceSecondsSinceLastEventType
            since.restype, since.argtypes = ctypes.c_double, [ctypes.c_int32, ctypes.c_uint32]
            since_key = since(1, 10)  # kCGEventSourceStateHIDSystemState, kCGEventKeyDown
        except (OSError, AttributeError):
            return ""
    return (f"; a key was pressed {since_key:.0f}s ago, {span}" if since_key <= elapsed
            else f"; no key was pressed {span} (mouse clicks are not told apart)")


def watch_diagnostics(err_path):
    """The JSON lines a watch --ndjson wrote to stderr (errors per room, webhook trouble, the final envelope)."""
    out = []
    for line in err_path.read_text("utf-8", "replace").splitlines() if err_path.exists() else []:
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict):
            out.append(item)
    return out


def norm(text):
    return re.sub(r"\s+", "", text or "")


def ocr_text(result):
    """All recognized text of an ocr result (lines may be strings or objects)."""
    lines = (result or {}).get("lines") or []
    return "\n".join(x if isinstance(x, str) else str(x.get("text", "")) for x in lines) or str((result or {}).get("text", ""))


def fixture_hits(text, share=0.7):
    """FIXTURE_LINES found in recognized text. A line counts when a run of at least `share` of its characters (spaces
    ignored) appears unbroken: OCR of a capture drops an edge character or reads ] for 다 now and then."""
    flat = norm(text)
    hits = []
    for line in FIXTURE_LINES:
        want = norm(line)
        match = difflib.SequenceMatcher(None, want, flat, autojunk=False).find_longest_match(0, len(want), 0, len(flat))
        if match.size >= share * len(want):
            hits.append(line)
    return hits




def envelope_of(stdout):
    """The JSON envelope at the end of a command's stdout. autoreply and run print event lines before it, and init
    prints its input() prompts (without a newline) right before it."""
    text = stdout.strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except ValueError:
        pass
    for marker in ('{\n  "version"', '{"version"'):
        i = text.rfind(marker)
        if i >= 0:
            try:
                return json.loads(text[i:])
            except ValueError:
                continue
    return None




def verify_signature(secret, headers, body):
    """X-Agent-Kakao-Signature must be sha256=HMAC-SHA256(secret, "<timestamp>.<body>")."""
    ts, sig = headers.get("X-Agent-Kakao-Timestamp", ""), headers.get("X-Agent-Kakao-Signature", "")
    want = "sha256=" + hmac.new(secret.encode("utf-8"), ts.encode("ascii") + b"." + body, hashlib.sha256).hexdigest()
    return bool(ts) and hmac.compare_digest(want, sig)


class Sink:
    """A local http.server that keeps every POST (headers, body)."""

    def __init__(self):
        posts = self.posts = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                posts.append((dict(self.headers), body))
                self.send_response(204)
                self.end_headers()

            def log_message(self, *args):
                pass
        self.server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/hook"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


# --- steps ---

STEPS = []


def step(kind, covers=()):
    """kind: read (no send, no chat change), send (self chat)."""
    def wrap(fn):
        STEPS.append({"name": fn.__name__.removeprefix("step_"), "kind": kind, "covers": list(covers), "fn": fn})
        return fn
    return wrap


class Suite:
    def __init__(self, args):
        self.args = args
        self.run_id = datetime.datetime.now().strftime("%m%d%H%M%S") + uuid.uuid4().hex[:4]
        self.digits = str(int(hashlib.sha1(self.run_id.encode()).hexdigest(), 16))[-6:]
        self.used = set()  # "cmd" and "cmd --opt" actually run
        self.mcp_called = set()
        self.results, self.leftovers, self.notes = [], [], []
        self.send_times = []
        self.pending = {SELF: None}  # the suite's last own text per room that unsend may still remove
        self.covered = []  # (text, LAST_SENT values) of the suite's own texts right above it, oldest first
        self.left_files = 0
        self.left_replies = 0  # messages of the reply step: a reply is never unsent, and what it quotes is not the last
        self.previous, self.previous_run = load_previous(args.rerun) if args.rerun else ({}, None)
        self.procs = []
        self.mute_original = None  # the self chat's muted state before room_actions toggled it
        self.queued = set()
        self.safe_touched = False
        self.self_title = args.self_title
        self.home = self.env = self.cli_path = None
        self.cli_digest = None  # installed_digest of the CLI under test
        self.cli_version = None  # what `<cli> --version` printed
        self.ready = False  # preflight done: only then may cleanup touch KakaoTalk
        self.home_created = False  # made by new_home in this run: deleted at the end unless --keep-home

    # ---- running the CLI ----

    def record(self, argv):
        cmd = argv[0]
        self.used.add(cmd)
        for tok in argv[1:]:
            if tok.startswith("-"):
                self.used.add(f"{cmd} {tok.split('=', 1)[0]}")
        if cmd == "room" and len(argv) > 2:
            self.used.add(f"room {argv[2]}")

    def guard(self, argv):
        cmd = argv[0]
        dry = "--dry-run" in argv
        if self.args.no_send and cmd in MUTATING and not dry:
            raise Refused(f"--no-send refuses {cmd}")
        if cmd == "safe-mode" and self.args.no_send and len(argv) > 1 and argv[1] != "status":
            raise Refused("--no-send refuses changing safe mode")
        if cmd in MUTATING - {"flush", "run"}:  # these two send only what `schedule`, looked at here, put in the queue
            rooms = [v for opt, v in zip(argv, argv[1:]) if opt == "--rooms"] if cmd == "autoreply" else argv[1:2]
            if rooms != [SELF]:
                raise Refused(f"{cmd}: the suite sends to and changes your own chat only")

    def run(self, *argv, stdin=None, timeout=240, env=None, refused=False, stand_in=False):
        """refused: the call is expected to be refused before anything is typed, so it waits for no send gap.
        stand_in: through stand_in.py, so the suite's stand-in messages read as someone else's."""
        argv = [str(a) for a in argv]
        self.guard(argv)
        self.record(argv)
        sends = argv[0] in MUTATING and "--dry-run" not in argv and argv[0] != "room" and not refused
        if sends:
            self.pace(argv[1] if len(argv) > 1 and not argv[1].startswith("-") else SELF)
        try:
            out = subprocess.run([*self.command(stand_in), *argv], input=(stdin or "").encode("utf-8"), capture_output=True,
                                 timeout=timeout, env=env or self.env, cwd=self.home)
        except subprocess.TimeoutExpired:
            raise AssertionError(f"{argv[0]}: no answer within {timeout}s") from None
        finally:
            if sends:
                self.count_send()
        stdout = out.stdout.decode("utf-8", "replace")
        env_ = envelope_of(stdout)
        if env_ is None:
            raise AssertionError(f"{argv[0]}: no JSON envelope (exit {out.returncode}, {len(stdout)} bytes of stdout)")
        return env_

    def command(self, stand_in=False):
        return stand_in_command(self.cli_path) if stand_in else [self.cli_path]

    def count_send(self):
        now = time.monotonic()
        self.send_times = [x for x in self.send_times if now - x < 60] + [now]

    def ok(self, *argv, **kw):
        out = self.run(*argv, **kw)
        if not out.get("ok"):
            err = out.get("error") or {}
            raise AssertionError(f"{argv[0]}: expected ok, got {err.get('code')}{self.said(err, {'focus_failed'})}")
        return out["data"]

    def said(self, err, codes=PROBE_SAYS):
        """The product's message for the report, only for these codes and never with your own chat's title."""
        message = err.get("message") or ""
        ok = err.get("code") in codes and message and str(self.self_title) not in message
        return f" ({message})" if ok else ""

    def err(self, code, *argv, **kw):
        out = self.run(*argv, refused=True, **kw)
        got = None if out.get("ok") else (out.get("error") or {}).get("code")
        if got != code:
            raise AssertionError(f"{argv[0]}: expected error {code}, got {'ok' if out.get('ok') else got}")
        return out["error"]

    def limit(self, alias, key):
        """A send limit as the CLI applies it: the room's own setting, then config defaults, then the product's."""
        cfg = self.config()
        room = cfg.get("rooms", {}).get(alias, {})
        for source in (room, cfg.get("defaults", {})):
            if source.get(key) is not None:
                return source[key]
        return {"min_interval_s": 3, "max_per_minute": 10}[key]

    def pace(self, alias=SELF):
        """Wait only as long as the room's min_interval_s and the per-minute cap need. The gap counts from when the
        last message really went out, as the product counts it (state.json), not from when its command ended."""
        now = time.monotonic()
        last_sent = self.state().get("rooms", {}).get(alias, {}).get("last_sent", 0)
        wait = last_sent + self.limit(alias, "min_interval_s") + GAP_MARGIN_S - time.time()
        recent = [x for x in self.send_times if now - x < 60]
        cap = self.limit(alias, "max_per_minute")
        if len(recent) >= cap - 1:
            wait = max(wait, recent[-(cap - 1)] + 60 + GAP_MARGIN_S - now)
        if wait > 0:
            time.sleep(wait)

    def text(self, label):
        return f"{PREFIX}{label} {self.run_id}"

    # ---- config in the scratch home ----

    @property
    def config_path(self):
        return self.home / "config.json"

    def config(self):
        return json.loads(self.config_path.read_text("utf-8")) if self.config_path.exists() else {}

    def write_config(self, cfg):
        self.write_json(self.config_path, cfg)

    @staticmethod
    def write_json(path, value):
        tmp = path.with_name(path.name + ".tmp")  # a CLI reading it never sees half a file
        tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2), "utf-8")
        os.replace(tmp, path)

    # ---- the composer guard ----

    def probe(self, alias=SELF):
        """send --dry-run: refused with input_not_empty when a draft or an edit is open in the room."""
        for _ in range(4):
            self.pace(alias)  # a dry run still passes the room's min_interval_s gate
            out = self.run("send", alias, "--dry-run", "--stdin", stdin=self.text("composer probe"))
            if out.get("ok"):
                return
            code = (out.get("error") or {}).get("code")
            message = (out.get("error") or {}).get("message", "")
            if code == "rate_limited":
                time.sleep(self.limit(alias, "min_interval_s") + GAP_MARGIN_S)
                continue
            if code == "input_not_empty":
                what = "is editing a message (edit mode)" if "editing" in message else "holds a draft"
                raise Abort(f"the {alias} composer {what}; fix it in KakaoTalk by hand before running again")
            raise Abort(f"composer probe in {alias} failed: {code}{self.said(out.get('error') or {})}")
        raise Abort(f"composer probe in {alias} kept hitting rate_limited")

    def probes(self):
        if not self.config().get("send_enabled"):
            return
        self.probe(SELF)

    # ---- helpers shared by steps ----

    def send_text(self, alias, label, *extra, via_stdin=True):
        text = self.text(label)
        self.expect(text)
        argv = ["send", alias, "--stdin", *extra] if via_stdin else ["send", alias, text, *extra]
        data = self.ok(*argv, stdin=text if via_stdin else None)
        if data.get("sent") is not True:
            raise AssertionError(f"send: sent={data.get('sent')!r}")
        return text, data

    def unsend(self, alias, everyone=False):
        data = self.ok("unsend", alias, *(["--everyone"] if everyone else []))
        if data.get("deleted") is not True:
            raise AssertionError(f"unsend: deleted={data.get('deleted')!r}")
        self.pending[alias] = None
        return data

    def restore_mute(self, settle=1.0, confirm=5.0):
        """Toggle mute until the self chat's row reads as it did before (at most twice). The row can still show the
        old state right after a toggle, so a row that differs is read again after a short settle before toggling, and
        a toggle counts only once the row itself shows the original state within `confirm` seconds: `room mute`'s
        own answer is read from the same, possibly lagging, row. mute_original stays set until then, so cleanup
        tries again."""
        if self.mute_original is None:
            return
        for _ in range(2):
            row = self.self_row()
            if row is not None and row.get("muted") is not None and row["muted"] != self.mute_original:
                time.sleep(settle)
                row = self.self_row()
            if row is None or row.get("muted") is None:
                raise AssertionError("mute state unreadable; check the own chat's notifications by hand")
            if row["muted"] == self.mute_original:
                self.mute_original = None
                return
            self.ok("room", SELF, "mute")
            if self.wait_for(lambda: (self.self_row() or {}).get("muted") == self.mute_original, confirm):
                self.mute_original = None
                return
        raise AssertionError("mute could not be restored; check the own chat's notifications by hand")

    def state(self):
        path = self.home / "data" / "state.json"
        return json.loads(path.read_text("utf-8")) if path.exists() else {}

    def last_sent(self):
        """What the product knows its last sent message by: {"last_sent_msg": [date, time, text], ...}."""
        room = self.state().get("rooms", {}).get(SELF, {})
        return {key: room.get(key) for key in LAST_SENT}

    def expect(self, text):
        """text is about to go out below the suite's pending one. Called before the send, so a command that stops
        halfway leaves it on the list: tidy looks whether it is in the room."""
        if self.pending[SELF]:
            self.covered.append((self.pending[SELF], self.last_sent()))
        self.pending[SELF] = text

    def uncover(self):
        """The messages below are gone: give the product back what it knew this text by. It still checks by itself
        that the last message in the room is that very one before it deletes anything."""
        text, known = self.covered.pop()
        state = self.state()
        state.setdefault("rooms", {}).setdefault(SELF, {}).update(known)
        self.write_json(self.home / "data" / "state.json", state)
        self.pending[SELF] = text

    def tidy(self, alias):
        """Unsend the suite's pending last message in a room, if any, then the ones above it; used in each sending
        step's finally. Never raises for a refusal: then the room is read, a text that is not there (it never went
        out, or is gone already) is dropped, and what stays is reported by cleanup."""
        while self.pending[alias] or self.covered:
            if not self.pending[alias]:
                self.uncover()
            out = self.run("unsend", alias)
            if out.get("ok") and out["data"].get("deleted") is True:
                self.pending[alias] = None
                continue
            room = self.run("read", alias, "-n", 30)
            if not room.get("ok"):
                return
            # The start is enough, each text holds its label and the run's id there: a long one is cut in the chat.
            there = [text for text in (self.pending[alias], *(text for text, _ in self.covered))
                     if any(text[:100] in m["text"] for m in room["data"]["messages"])]
            self.covered = [(text, known) for text, known in self.covered if text in there]
            if self.pending[alias] in there:
                return
            self.pending[alias] = None

    def empty_queue(self):
        for item in self.ok("queue")["items"]:
            self.ok("cancel", item["id"])

    def download_dir(self):
        """The folder `files` must list: --download-dir when given, else the product's own default
        (bridge.default_download_dir: Documents\\카카오톡 받은 파일 on Windows, ~/Downloads on macOS)."""
        if self.args.download_dir:
            return pathlib.Path(self.args.download_dir).expanduser()
        try:
            return repo_module("agent_kakao.bridge").default_download_dir()
        except ImportError:  # run from outside a checkout: the folder `files` reports is not checked
            return None

    def files_switch(self, on):
        """files on or off. On, download_dir is written only for --download-dir: without it the product picks its
        default folder itself, exactly as for a user (an explicit download_dir would also list subfolders)."""
        cfg = self.config()
        cfg.pop("download_dir", None)
        if on:
            cfg["files"] = True
            if self.args.download_dir:
                cfg["download_dir"] = str(self.download_dir())
        else:  # files is on unless the config says false (1.2.0), so off is written out
            cfg["files"] = False
        self.write_config(cfg)

    def list_files(self, *extra):
        """`files` with the switch on, and off again after; its data. Skip when the folder does not exist."""
        self.files_switch(True)
        try:
            out = self.run("files", *extra)
        finally:
            self.files_switch(False)
        if not out.get("ok"):
            code = (out.get("error") or {}).get("code")
            if code == "download_dir_missing":
                raise Skip("KakaoTalk's download folder does not exist yet (nothing received?); pass --download-dir")
            raise AssertionError(f"files: expected ok, got {code}")
        return out["data"]

    def last_messages(self, alias, n=5):
        return self.ok("read", alias, "-n", n)["messages"]

    def self_row(self):
        rows = self.ok("rooms", "--folder", "전체")["rooms"]
        found = [r for r in rows if r.get("kind") == "self" and r.get("title") == self.self_title]
        return found[0] if len(found) == 1 else None

    def start(self, *argv, name, stdin="", stand_in=False):
        """Start a command that waits, in the background; stdout and stderr go to files in the scratch home."""
        argv = [str(a) for a in argv]
        command = self.command(stand_in)
        self.guard(argv)
        self.record(argv)
        if argv[0] in MUTATING:
            self.pace()
            self.count_send()
        folder = self.home / "live"
        folder.mkdir(exist_ok=True)
        out, err = folder / f"{name}.out", folder / f"{name}.err"
        with out.open("wb") as stdout, err.open("wb") as stderr:  # the child keeps its own handles
            proc = subprocess.Popen([*command, *argv], stdout=stdout, stderr=stderr, stdin=subprocess.PIPE,
                                    env=self.env, cwd=self.home, creationflags=popen_flags())
        self.procs.append(proc)
        with proc.stdin:
            proc.stdin.write(stdin.encode("utf-8"))
        return proc, out, err

    def finish(self, proc, out, timeout):
        """Wait for a started command that ends by itself; its data."""
        try:
            proc.wait(timeout)
        except subprocess.TimeoutExpired:
            raise AssertionError(f"{out.stem}: no answer within {timeout}s") from None
        self.procs.remove(proc)
        env = envelope_of(out.read_text("utf-8", "replace")) or {}
        assert env.get("ok"), f"{out.stem}: expected ok, got {(env.get('error') or {}).get('code')}"
        return env["data"]

    def halt(self):
        """Stop every started command that still runs."""
        for proc in list(self.procs):
            try:
                interrupt(proc)
                proc.wait(20)
            except (OSError, ValueError, subprocess.TimeoutExpired):
                kill_tree(proc)
                self.leftovers.append("a watch/autoreply process had to be killed")
        self.procs.clear()

    def stop(self, proc, err_path, timeout=30):
        """Ctrl+C (interrupt: SIGINT, or CTRL_BREAK_EVENT on Windows), then the final envelope from the last stderr
        line."""
        if proc.poll() is None:
            interrupt(proc)
        try:
            proc.wait(timeout)
        except subprocess.TimeoutExpired:
            kill_tree(proc)
            raise AssertionError("watch did not stop within 30s of the interrupt") from None
        finally:
            if proc in self.procs:
                self.procs.remove(proc)
        lines = [x for x in err_path.read_text("utf-8", "replace").splitlines() if x.strip()]
        envelope = json.loads(lines[-1]) if lines else None
        return proc.returncode, envelope

    def cursor_file(self, cursor, alias):
        return self.home / "data" / "watch_cursor" / cursor / f"{alias}.json"

    def wait_for(self, check, timeout, every=1.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if check():
                return True
            time.sleep(every)
        return check()

    def images(self):
        """Test images in the data folder (ocr only reads there): fixture PNG with a run tag, JPEG, HEIC (made with
        sips, so macOS only), token PNG."""
        folder = self.home / "data" / "live"
        folder.mkdir(parents=True, exist_ok=True)
        out = {}
        png = folder / f"live_ko_{self.run_id}.png"
        if not png.exists():
            png.write_bytes(png_with_text(korean_png(folder), "agent-kakao-live", self.run_id))
        out["png"] = png
        token = folder / f"live_token_{self.run_id}.png"
        if not token.exists():
            token.write_bytes(token_image(folder, f"LIVE {self.digits}"))
        out["token"] = token
        for fmt, ext in (("jpeg", "jpg"), ("heic", "heic")):
            path = folder / f"live_ko_{self.run_id}.{ext}"
            if not path.exists() and shutil.which("sips"):
                subprocess.run(["sips", "-s", "format", fmt, str(png), "--out", str(path)], capture_output=True, timeout=60)
            if path.exists() and path.stat().st_size:
                out[ext] = path
        return out


# ---- read side (no send, no chat change) ----

@step("read", ["status"])
def step_status(s):
    data = s.ok("status")
    assert data["config_exists"] is True, "status: config_exists is false"
    assert data["safe_mode"] is False and data.get("safe_mode_level") == "off", "status: safe mode is not off at start"
    assert data["platform"] == sys.platform, f"status: platform {data['platform']!r}, not {sys.platform!r}"
    if data.get("unconfirmed_sends"):
        raise AssertionError("status: unconfirmed_sends is not 0 in a fresh scratch home")


@step("read", ["doctor"])
def step_doctor(s):
    data = s.ok("doctor")
    failed = [c["check"] for c in data.get("checks", []) if not c.get("ok")]
    assert data.get("checks"), "doctor: no checks"
    hard = [c for c in failed if c in ("macos", "windows", "python", "config", "accessibility", "kakaotalk_running")]
    assert not hard, f"doctor: failing checks {hard}"
    return {"failing_checks": failed}


@step("read", ["skills"])
def step_skills(s):
    names = s.ok("skills", "list")
    assert "kakao" in names, "skills list has no kakao"
    guide = s.ok("skills", "get", "kakao")
    assert "agent-kakao" in guide["content"], "skills get kakao: empty guide"
    s.err("unknown_skill", "skills", "get", f"nope-{s.run_id}")


@step("read", ["add", "add --send", "add --read-only", "add --renamed", "remove", "allow-any", "allow-any --send", "allow-any --off", "reset",
               "open-windows", "rooms", "rooms --offline"])
def step_config_commands(s):
    dummy = f"live-dummy-{s.run_id}"
    title = f"no such room {s.run_id}"
    assert s.ok("add", dummy, title) == {"title": title, "send": True}, "add: sending is the default since 1.2.0"
    assert s.ok("add", dummy, title, "--read-only")["send"] is False, "add --read-only still allows sending"
    assert s.config()["rooms"][dummy]["send"] is False, "add --read-only: the room still has send true"
    s.ok("add", dummy, title, "--send")
    assert s.config()["rooms"][dummy]["send"] is True, "add --send did not set send"
    s.err("invalid_args", "add", dummy, title, "--send", "--read-only")
    s.err("invalid_args", "add", dummy, f"{title} 2")
    assert s.ok("add", dummy, f"{title} 2", "--renamed")["title"] == f"{title} 2", "add --renamed: the title did not change"
    assert s.ok("remove", dummy) == {"removed": dummy}, "remove: wrong answer"
    s.err("room_not_allowed", "remove", dummy)
    try:
        assert s.ok("allow-any") == {"read_any": True, "send_any": False, "send_enabled": True}, "allow-any: wrong answer"
        assert s.ok("allow-any", "--send")["send_any"] is True, "allow-any --send: send_any is not true"
    finally:
        off = s.ok("allow-any", "--off")
    assert off == {"read_any": False, "send_any": False, "send_enabled": True}, f"allow-any --off: {off}"
    assert "unconfirmed_before" in s.ok("reset"), "reset: no unconfirmed_before"
    windows = s.ok("open-windows")
    assert isinstance(windows, list), "open-windows: not a list"
    offline = s.ok("rooms", "--offline")
    assert offline and all(r["open"] is None for r in offline)
    rooms = s.ok("rooms")
    assert any(r.get("alias") == SELF or r.get("title") == s.self_title for r in rooms), "rooms: the self chat is missing"


@step("read", ["init"])
def step_init(s):
    """init is interactive: its questions are answered on stdin."""
    sub = s.home / "live" / "init-home"
    sub.mkdir(parents=True, exist_ok=True)
    env = {**s.env, "AGENT_KAKAO_HOME": str(sub)}
    try:
        s.err("not_approved", "init", stdin="n\n", env=env)
        # continue, own chat, then no to every switch (sending, files, rooms send by default, allow-any, safe mode);
        # extra answers are never read
        data = s.ok("init", stdin=f"y\n{s.self_title}\n" + "n\n" * 8, env=env)
    except AssertionError as e:
        if "no JSON envelope" in str(e):
            raise Skip("init printed no JSON envelope after its prompts") from None
        raise
    assert data["rooms"] == [SELF] and data["send_enabled"] is False and data["safe_mode"] is False, "init: wrong answers"
    cfg = json.loads((sub / "config.json").read_text("utf-8"))
    assert cfg["rooms"][SELF]["title"] == s.self_title, "init: own chat not saved"




@step("read", ["folders", "rooms --folder"])
def step_folders(s):
    if sys.platform == "win32":
        s.err("folder_unsupported", "folders")
        s.err("folder_unsupported", "rooms", "--folder", "안읽음")
        raise Skip(WINDOWS_NO_LIST + "; folders and rooms --folder answer folder_unsupported, as expected")
    before = s.ok("folders")
    names = [f["name"] for f in before["folders"]]
    assert sum(1 for f in before["folders"] if f["selected"]) == 1, "folders: not exactly one selected"
    assert "안읽음" in names, "folders: no 안읽음 folder"
    data = s.ok("rooms", "--folder", "안읽음")
    assert data["folder"]["name"] == "안읽음", "rooms --folder: wrong folder"
    assert data.get("folderRestored") is not False, "rooms --folder: folder not restored"
    after = s.ok("folders")
    assert after["selected"] == before["selected"], "the selected folder changed"
    assert s.self_row() is not None, "rooms --folder 전체: the self chat row is not there exactly once"
    return {"folders": len(names)}


@step("read", ["unread", "unread -n", "unread --folder"])
def step_unread(s):
    data = s.ok("unread", "-n", 5)
    assert isinstance(data["rooms"], list) and len(data["rooms"]) <= 5, "unread -n 5: not a list of at most 5 rooms"
    if sys.platform == "win32":
        s.err("folder_unsupported", "unread", "--folder", "안읽음", "-n", 20)
        return {"unread_rooms": len(data["rooms"]), "unread --folder": "folder_unsupported (Windows)"}
    data = s.ok("unread", "--folder", "안읽음", "-n", 20)
    assert all(r.get("unread") for r in data["rooms"]), "unread --folder: a room without unread"
    return {"unread_rooms": len(data["rooms"])}


def check_read(data, n):
    assert data["untrusted"] is True, "read: untrusted is not true"
    msgs = data["messages"]
    assert len(msgs) <= n, f"read -n {n}: {len(msgs)} messages"
    for m in msgs:
        assert "sender_source" in m, "read: a message without sender_source"
        assert m.get("text_exact") is True, "read: text_exact is not true"
    cov = data["coverage"]
    for key in ("rows", "oldest", "newest", "truncated_before", "complete", "stop_reason"):
        assert key in cov, f"read: coverage has no {key}"
    assert cov["rows"] == len(msgs), "read: coverage.rows differs from messages"
    assert cov["complete"] is False, "read: coverage claims the whole history"
    if data["has_more"]:
        assert cov["truncated_before"] is not None, "read: has_more but coverage.truncated_before is null"
        want = data.get("offset", 0) + len(msgs)  # a later page goes on from its own offset
        assert data["next_offset"] == want, f"read: next_offset {data['next_offset']}, expected {want}"


@step("read", ["read", "read -n"])
def step_read(s):
    for n in (5, 30):
        check_read(s.ok("read", SELF, "-n", n), n)


@step("read", ["read --offset", "read --snapshot"])
def step_paging(s):
    first = s.ok("read", SELF, "-n", 5)
    if not first["has_more"]:
        raise Skip("the self chat has 5 or fewer loaded messages; no second page")
    s.err("invalid_args", "read", SELF, "-n", 5, "--offset", 5)
    second = s.ok("read", SELF, "-n", 5, "--offset", first["next_offset"], "--snapshot", first["snapshot"])
    check_read(second, 5)
    assert second["offset"] == 5, f"read --offset 5: offset {second['offset']}"
    assert second["snapshot"] == first["snapshot"], "read --snapshot: the second page has another snapshot"
    ten = s.ok("read", SELF, "-n", 10)["messages"]
    key = [[m["date"], m["time"], m["text"]] for m in second["messages"] + first["messages"]]
    assert key == [[m["date"], m["time"], m["text"]] for m in ten][-len(key):], "pages do not join up"
    s.err("snapshot_changed", "read", SELF, "-n", 5, "--offset", 5, "--snapshot", "0000000000000000")


@step("read", ["read --with-quotes"])
def step_with_quotes(s):
    # A reply in the self chat is not guaranteed; check the shape of whatever replies there are, and that the read
    # never fails for the quotes (a capture or OCR problem is quote_error on the message).
    data = s.ok("read", SELF, "-n", 30, "--with-quotes")
    check_read(data, 30)
    for m in data["messages"]:
        if not m.get("is_reply"):
            assert not {"quote", "quote_error", "reply_to"} & set(m), f"read --with-quotes: quote keys on {m}"
        elif "quote" not in m:
            assert m.get("quote_error"), f"read --with-quotes: a reply has neither quote nor quote_error: {m}"


@step("read", ["history"])
def step_history(s):
    if s.args.quick:
        raise Skip("--quick: history scrolls the whole room")
    data = s.ok("history", SELF, timeout=900)
    assert data["coverage"]["complete"] is False, "history claims complete"
    assert data["messages"] >= data["coverage"]["rows"] >= 0, "history: messages fewer than coverage.rows"
    return {"messages": data["messages"], "stop_reason": data["coverage"]["stop_reason"]}


@step("read", ["full"])
def step_full_last(s):
    data = s.ok("full", SELF)
    assert data["message"]["text_exact"] is True and "coverage" in data, "full: text_exact is not true or no coverage"


@step("read", ["recent", "recent --minutes", "recent --rooms", "recent --open"])
def step_recent(s):
    data = s.ok("recent", "--minutes", 600, "--rooms", SELF, "--open")
    assert data.get("untrusted") is True, "recent: untrusted is not true"
    s.ok("recent")


@step("read", ["missed", "missed --room", "missed --peek", "missed --all"])
def step_missed(s):
    data = s.ok("missed", "--room", SELF, "--peek")
    assert SELF not in data["rooms"] or data["rooms"][SELF]["count"] >= 0, "missed --peek: a negative count"
    s.ok("missed", "--peek", "--all")
    s.ok("missed", "--room", SELF)


@step("read", ["search", "search --room", "search --context", "search --rank"])
def step_search_none(s):
    data = s.ok("search", f"zz-no-hit-{s.run_id}", "--room", SELF, "--context", 1)
    assert data["total"] == 0, "search: hits for a text never sent"
    assert s.ok("search", f"zz-no-hit-{s.run_id}", "--rank")["total"] == 0, "search --rank: hits for a text never sent"


@step("read", ["stats", "stats --room"])
def step_stats(s):
    s.ok("stats")
    data = s.ok("stats", "--room", SELF)
    assert SELF in data["rooms"], "stats --room: the self chat log is missing"


@step("read", ["export", "export --from", "export --to", "export --format"])
def step_export(s):
    md = s.ok("export", SELF, "--format", "md")
    assert pathlib.Path(md["path"]).is_file() and md["path"].endswith(".md"), "export --format md: no .md file"
    today = datetime.date.today()
    js = s.ok("export", SELF, "--from", (today - datetime.timedelta(days=30)).isoformat(), "--to", today.isoformat(),
              "--format", "jsonl")
    lines = pathlib.Path(js["path"]).read_text("utf-8").splitlines()
    assert len(lines) == js["messages"] and all(json.loads(x) for x in lines), "export --format jsonl: line count differs from messages"
    s.err("invalid_args", "export", SELF, "--from", "2026/01/01")


@step("read", ["digest", "digest --minutes"])
def step_digest(s):
    assert SELF in s.ok("digest")["rooms"], "digest: no self chat"
    s.ok("digest", "--minutes", 60)


@step("read", ["todos", "todos --room", "todos --days", "todos --ics"])
def step_todos(s):
    s.ok("todos", "--days", 3)
    data = s.ok("todos", "--room", SELF, "--ics")
    assert pathlib.Path(data["ics"]["path"]).is_file(), "todos --ics: no .ics file"


@step("read", ["style"])
def step_style(s):
    out = s.run("style", SELF)
    if not out["ok"]:
        if out["error"]["code"] == "not_own_message":
            raise Skip("no own message in the self chat log yet")
        raise AssertionError(f"style: {out['error']['code']}")


@step("read", ["screenshot", "screenshot --ocr"])
def step_screenshot(s):
    data = s.ok("screenshot", SELF)
    path = pathlib.Path(data["path"])
    assert path.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n", "screenshot: not a PNG"
    data = s.ok("screenshot", SELF, "--ocr")
    assert "ocr" in data or "ocr_error" in data, "screenshot --ocr: no ocr result"
    if "ocr" in data:
        assert data["ocr"]["text_exact"] is False, "screenshot --ocr: text_exact is not false"
    return {"ocr": "ok" if "ocr" in data else data["ocr_error"]["code"]}


@step("read", ["ocr"])
def step_ocr(s):
    imgs = s.images()
    notes = {}
    for ext in ("png", "jpg", "heic"):
        if ext not in imgs:
            notes[ext] = "skipped: sips could not make it" if sys.platform == "darwin" else "skipped: made with sips, macOS only"
            continue
        data = s.ok("ocr", imgs[ext])
        hits = fixture_hits(ocr_text(data))
        assert data["text_exact"] is False and len(hits) >= 2, f"ocr {ext}: found {len(hits)} of 3 fixture lines"
        notes[ext] = f"{len(hits)}/3 lines"
    token = s.ok("ocr", imgs["token"])
    assert s.digits in norm(ocr_text(token)).replace("O", "0"), "ocr: the run token was not read"
    outside = pathlib.Path(tempfile.gettempdir()) / f"agent-kakao-live-{s.run_id}.png"
    outside.write_bytes(imgs["png"].read_bytes())
    try:
        s.err("path_not_allowed", "ocr", outside)
    finally:
        outside.unlink(missing_ok=True)
    txt = s.home / "data" / "live" / f"not_image_{s.run_id}.txt"
    txt.write_text("not an image", "utf-8")
    s.err("not_an_image", "ocr", txt)
    return notes


def package_digest(package):
    """One hash over the shipped files of an agent_kakao folder: equal for equal code, whatever the version says."""
    h = hashlib.sha256()
    for p in sorted(p for p in package.rglob("*") if p.suffix in (".py", ".md")):
        h.update(p.relative_to(package).as_posix().encode() + b"\0" + p.read_bytes().replace(b"\r\n", b"\n") + b"\0")
    return h.hexdigest()


def stand_in_command(cli_path, platform=None):
    """How to run stand_in.py with the Python of the CLI under test, named on the first line of its script."""
    if (platform or sys.platform) != "darwin":
        raise Skip("the stand-in messages are marked in the macOS reader only")
    with open(cli_path, "rb") as f:
        first = f.readline(1000)
    found = re.fullmatch(rb"#!\s*(/.*/python[\d.]*)\s*", first)
    if not found or not os.access(found[1], os.X_OK):
        raise Skip("the CLI under test does not name its Python (a single-file build?), so stand_in.py cannot run it")
    return [os.fsdecode(found[1]), stand_in.__file__]


def installed_digest(cli_path):
    """package_digest of the package in the venv of this CLI, or None when it is not in one (editable, exe)."""
    env = pathlib.Path(cli_path).resolve().parent.parent
    found = [*env.glob("lib/python*/site-packages/agent_kakao"), *env.glob("Lib/site-packages/agent_kakao")]
    return package_digest(found[0]) if found else None


def checkout_version():
    try:
        return repo_module("agent_kakao").__version__
    except (ImportError, AttributeError):
        return None


def files_folder_expected(s):
    """(folder, None) that `files` must report, or (None, why it cannot be told). --download-dir is always checked.
    The default comes from this checkout's bridge.default_download_dir, so it is compared only when the CLI under
    test is the same version as the checkout: another version may pick another default."""
    if s.args.download_dir:
        return s.download_dir(), None
    mine = checkout_version()
    if mine is None:
        return None, "no agent_kakao next to the suite"
    if mine not in re.findall(r"\d+(?:\.\d+)+[0-9A-Za-z.+-]*", s.cli_version or ""):
        return None, f"the CLI under test ({s.cli_version or 'unknown version'}) is not this checkout's {mine}"
    return s.download_dir(), None


@step("read", ["files", "files -n", "files --kind"])
def step_files(s):
    """Lists the folder the product picks itself (bridge.default_download_dir), or --download-dir when given."""
    s.files_switch(False)
    s.err("files_disabled", "files")
    data = s.list_files("-n", 5)
    want, why_not = files_folder_expected(s)
    if want is None:
        s.notes.append(f"files: the listed folder was not checked ({why_not})")
    else:
        assert data["folder"] == str(want), "files: listed another folder than the product's default (or --download-dir)"
    assert len(data["files"]) <= 5, "files -n 5: more than 5 files"
    s.list_files("--kind", "image")
    return {"files": data["total"], "folder": "--download-dir" if s.args.download_dir else "product default"}




@step("read", ["members"])
def step_members_self(s):
    # Windows reads no member list at all, and says so before it opens the room
    s.err("member_list_unsupported" if sys.platform == "win32" else "member_list_unavailable", "members", SELF)


@step("read", ["self-update"])
def step_self_update(s):
    real = os.path.realpath(s.cli_path)
    if "/Cellar/agent-kakao/" not in real:
        raise Skip("not a Homebrew install: self-update would really upgrade; not run")
    s.err("managed_by_homebrew", "self-update")


class Mcp:
    def __init__(self, suite, *extra, command=None):
        """command: the server's argv instead of `<cli> mcp ...` (the self-check's stand-in server)."""
        if command is None:
            suite.record(["mcp", *extra])
            command = [suite.cli_path, "mcp", *extra]
        self.proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, env=suite.env, cwd=suite.home)
        self.next = 0
        # A thread reads the answers: select() works on pipes on macOS only, never on Windows.
        self.lines = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in iter(self.proc.stdout.readline, b""):
            self.lines.put(line)
        self.lines.put(b"")  # the server exited

    def call(self, method, params=None, timeout=300):
        self.next += 1
        rid = self.next
        try:
            self.proc.stdin.write((json.dumps({"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}},
                                              ensure_ascii=False) + "\n").encode("utf-8"))
            self.proc.stdin.flush()
        except OSError:  # the pipe broke: the server is gone
            raise AssertionError("mcp: the server exited") from None
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                line = self.lines.get(timeout=min(1.0, max(0.01, deadline - time.monotonic())))
            except queue.Empty:
                continue
            if not line:
                self.lines.put(b"")  # stays exited for the next call
                raise AssertionError("mcp: the server exited")
            msg = json.loads(line)
            if msg.get("id") == rid:
                return msg
        raise AssertionError(f"mcp: no answer to {method} within {timeout}s")

    def tool(self, name, arguments=None):
        msg = self.call("tools/call", {"name": name, "arguments": arguments or {}})
        if "error" in msg:
            return None, msg["error"]
        return json.loads(msg["result"]["content"][0]["text"]), msg["result"].get("isError")

    def close(self):
        try:
            self.proc.stdin.close()
            self.proc.wait(15)
        except (OSError, subprocess.TimeoutExpired):
            kill_tree(self.proc)


# What each MCP tool is called with: (arguments, expected) where expected is "ok", "any" or an error code.
# Tools that send or change a chat are left to their CLI steps.
MCP_CALLS = {
    "kakao_status": ({}, "ok"), "kakao_doctor": ({}, "ok"), "kakao_skills": ({"name": "kakao"}, "ok"),
    "kakao_rooms": ({}, "ok"), "kakao_folders": ({}, "ok"), "kakao_read": ({"alias": SELF, "n": 3}, "ok"),
    "kakao_history": ({"alias": SELF}, "ok"), "kakao_full": ({"alias": SELF}, "ok"),
    "kakao_recent": ({"minutes": 60, "rooms": SELF}, "ok"), "kakao_missed": ({"room": SELF, "peek": True}, "ok"),
    "kakao_unread": ({"n": 3}, "ok"), "kakao_search": ({"query": "zz-no-hit"}, "ok"), "kakao_digest": ({"minutes": 60}, "ok"),
    "kakao_todos": ({"days": 1}, "ok"), "kakao_stats": ({}, "ok"), "kakao_export": ({"alias": SELF, "format": "jsonl"}, "ok"),
    "kakao_style": ({"alias": SELF}, "any"), "kakao_screenshot": ({"alias": SELF}, "ok"), "kakao_ocr": (None, "ok"),
    "kakao_files": ({}, "any"), "kakao_members": ({"alias": SELF}, "member_list_unavailable"),
    "kakao_safe_mode": ({"action": "status"}, "ok"), "kakao_queue": ({}, "ok"),
    "kakao_cancel": ({"id": "no-such-id"}, "not_found"), "kakao_send_result": ({"op_id": "no-such-op"}, "not_found"),
    "kakao_send": ({"alias": SELF, "text": PREFIX + "mcp dry run", "dry_run": True}, "ok"),
    "kakao_photo": ({"alias": SELF}, "any"), "kakao_watch": ({"rooms": SELF, "duration": 6, "interval": 5}, "ok"),
}
# What Windows answers instead: it reads no chat-list folders and no member list (backends/windows.py).
MCP_WINDOWS = {"kakao_folders": "folder_unsupported", "kakao_members": "member_list_unsupported"}


def mcp_expected(name, expected, platform=None):
    return MCP_WINDOWS.get(name, expected) if (platform or sys.platform) == "win32" else expected
MCP_SKIPPED = {
    "kakao_send_file": "sends a file: covered by the send_files step", "kakao_schedule": "covered by the schedule step",
    "kakao_edit": "covered by edit_unsend", "kakao_unsend": "covered by edit_unsend", "kakao_room": "toggles the room",
    "kakao_ask": "covered by stand_in_ask", "kakao_wait": "covered by stand_in_watch",
    "kakao_reply": "sends a reply: covered by the reply step",
    "kakao_react": "your own chat has no reactions",
}


@step("read", ["mcp", "mcp --tools"])
def step_mcp(s):
    imgs = s.images()
    server = Mcp(s)
    try:
        init = server.call("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                          "clientInfo": {"name": "live-check", "version": "1"}})["result"]
        assert init["serverInfo"]["name"] == "agent-kakao" and init["protocolVersion"] == "2025-06-18", \
            "mcp initialize: wrong server name or protocol version"
        tools = [t["name"] for t in server.call("tools/list")["result"]["tools"]]
        assert len(tools) >= 35, f"mcp: {len(tools)} tools, expected 35 or more"
        assert "kakao_selftest" not in tools and "kakao_channels" not in tools, "mcp lists a CLI-only command"
        unplanned = sorted(set(tools) - set(MCP_CALLS) - set(MCP_SKIPPED))
        assert not unplanned, f"mcp tools with no plan here: {unplanned}"
        for name, (arguments, expected) in MCP_CALLS.items():
            expected = mcp_expected(name, expected)
            if s.args.quick and name == "kakao_history":
                continue  # --quick: no whole-history scroll
            if name not in tools:
                raise AssertionError(f"mcp: {name} is not listed")
            out, is_error = server.tool(name, {"path": str(imgs["png"])} if arguments is None else arguments)
            s.mcp_called.add(name)
            assert out is not None and out.get("command"), f"{name}: no envelope"
            if expected == "ok":
                assert out["ok"] and not is_error, f"{name}: {(out.get('error') or {}).get('code')}"
            elif expected != "any":
                assert not out["ok"] and out["error"]["code"] == expected, f"{name}: expected {expected}"
        out, is_error = server.tool("kakao_read", {})
        assert is_error and out["error"]["code"] == "invalid_args", "mcp kakao_read without arguments: not invalid_args"
        out, err = server.tool("kakao_nope", {})
        assert out is None and err["code"] == -32602, "mcp: an unknown tool is not JSON-RPC error -32602"
        out, is_error = server.tool("kakao_safe_mode", {"action": "off"})
        assert is_error and out["error"]["code"] == "safe_mode", "an agent lowered safe mode over MCP"
    finally:
        server.close()
    for profile, has, lacks in (("read", "kakao_read", "kakao_send"), ("send", "kakao_send", "kakao_edit")):
        server = Mcp(s, "--tools", profile)
        try:
            server.call("initialize", {"protocolVersion": "2025-06-18"})
            names = [t["name"] for t in server.call("tools/list")["result"]["tools"]]
            assert has in names and lacks not in names, f"mcp --tools {profile}: wrong tool list"
            if profile == "read":
                assert len(names) == 17, f"mcp --tools read: {len(names)} tools"
                out, is_error = server.tool("kakao_read", {"alias": SELF, "n": 2})
                assert out["ok"], "mcp --tools read: kakao_read failed"
            out, is_error = server.tool(lacks, {"alias": SELF, "text": "x"})
            assert is_error and out["error"]["code"] == "tool_not_in_profile", f"{lacks} not refused in {profile}"
        finally:
            server.close()
    cfg = s.config()
    cfg["mcp_tools"] = "read"
    s.write_config(cfg)
    try:
        server = Mcp(s)
        try:
            server.call("initialize", {"protocolVersion": "2025-06-18"})
            assert len(server.call("tools/list")["result"]["tools"]) == 17, "config mcp_tools read not applied"
        finally:
            server.close()
    finally:
        cfg = s.config()
        cfg.pop("mcp_tools", None)
        s.write_config(cfg)
    return {"tools_listed": len(tools), "tools_called": len(s.mcp_called)}


# ---- send side, self chat. Each text step unsends its own message before it ends. ----

@step("send", ["send --dry-run"])
def step_send_dry_run(s):
    text = s.text("dry run")
    data = s.ok("send", SELF, text, "--dry-run")
    assert data["dry_run"] is True and data["sent"] is False and data["would_send"] == text, "send --dry-run: sent, or would_send differs"


@step("send", ["send", "send --op-id", "send --stdin", "send-result", "search", "unsend"])
def step_send_op(s):
    op = f"live-{s.run_id}"
    text, data = s.send_text(SELF, "op send", "--op-id", op)
    assert data.get("op_id") == op and data.get("verified") is True, "send --op-id: not verified"
    assert s.ok("send-result", op)["sent"] is True, "send-result: the op is not sent"
    again = s.ok("send", SELF, "--stdin", "--op-id", op, stdin=text)
    assert again.get("duplicate_op") is True, "same op-id and text sent again"
    s.err("op_id_conflict", "send", SELF, "--stdin", "--op-id", op, stdin=text + " other")
    s.err("duplicate_send", "send", SELF, "--stdin", stdin=text)
    s.err("not_found", "send-result", f"no-op-{s.run_id}")
    hits = s.ok("search", s.run_id, "--room", SELF)["hits"]
    assert any(s.run_id in json.dumps(h, ensure_ascii=False) for h in hits), "search did not find the sent text"
    msgs = s.last_messages(SELF, 3)
    assert msgs[-1]["text"] == text, "read: the sent text is not the last message"
    s.unsend(SELF)
    assert all(m["text"] != text for m in s.last_messages(SELF, 3)), "unsend: the text is still there"


@step("send", ["edit", "edit --stdin"])
def step_edit_unsend(s):
    """Your own chat has no 모두에게서 삭제 (delete for everyone), so unsend here is 나에게서만 삭제."""
    try:
        text, _ = s.send_text(SELF, "edit me", via_stdin=False)
        edited = text + " edited"
        time.sleep(1)
        data = s.ok("edit", SELF, "--stdin", stdin=edited)
        assert data["edited"] is True and data["before"] == text, f"edit: {data.get('edited')!r}"
        s.pending[SELF] = edited
        assert s.last_messages(SELF, 2)[-1]["text"] == edited, "edit: the room does not show the new text"
        s.unsend(SELF)
    finally:
        s.tidy(SELF)




@step("send", ["reply", "reply --to-text", "reply --sender", "reply --date", "reply --time", "reply --dry-run",
               "reply --stdin"])
def step_reply(s):
    """A reply to the suite's own message, after a dry run. agent-kakao never edits or unsends a reply
    (bubble_is_reply), and the message it quotes is no longer the last one, so both stay in your own chat: counted in
    left_replies and reported by cleanup. The later steps send and unsend their own last message, so a reply above
    it is no obstacle. react: your own chat's message menu has no 리액션, so it answers react_unavailable here. On Windows a reply does not read back as one (is_reply
    is None: the quote is drawn), and the target's text must be unique in the chat, which the suite's texts are."""
    try:
        text, _ = s.send_text(SELF, "reply target")
        msg = s.last_messages(SELF, 3)[-1]
        assert msg["text"] == text, "read: the reply target is not the last message"
        s.pace(SELF)  # a dry run passes the same send gates (min_interval_s)
        dry = s.ok("reply", SELF, s.text("reply dry run"), "--to-text", text, "--dry-run")
        assert dry["sent"] is False and dry["reply_to"]["text"] == text, "reply --dry-run: sent, or the wrong message"
        reply = s.text("reply")
        s.err("react_unavailable", "react", SELF, "--to-text", text, "--type", "check")
        narrow = [x for k in ("sender", "date", "time") if msg.get(k) for x in (f"--{k}", msg[k])]
        s.expect(reply)
        data = s.ok("reply", SELF, "--stdin", "--to-text", text, *narrow, stdin=reply)
        if data.get("sent") is not False:  # from here on nothing of this step can be unsent
            s.pending[SELF] = None
            s.covered.pop()
            s.left_replies += 2
        assert data["sent"] is True and data["verified"] is True, f"reply: sent={data.get('sent')!r}"
        assert data["is_reply"] is (None if sys.platform == "win32" else True), "reply: is_reply"
        assert data["reply_to"]["text"] == text, "reply: it quotes another message"
        assert s.last_messages(SELF, 2)[-1]["text"] == reply, "read: the reply is not the last message"
        return {"narrowed_by": narrow[::2]}
    finally:
        s.tidy(SELF)


@step("send", ["full"])
def step_full_long(s):
    body = ("긴 메시지 확인용 문장입니다. " * 60)[:700]
    text = f"{PREFIX}full {s.run_id} {body}"
    try:
        s.expect(text.strip())
        data = s.ok("send", SELF, "--stdin", stdin=text)
        assert data["sent"] is True, "send (long): not sent"
        data = s.ok("full", SELF)
        if not data["full"]:
            raise Skip("KakaoTalk did not cut this 700-character message; full had nothing to open")
        assert norm(data["message"]["text"]) == norm(text), "full: the text differs from what was sent"
        s.unsend(SELF)
    finally:
        s.tidy(SELF)
    return {"chars": data["chars"]}




@step("send", ["todos", "style", "stats", "digest"])
def step_todos_dated(s):
    text = s.text(f"내일 오후 3시에 회의 {s.digits}")
    try:
        s.expect(text)
        s.ok("send", SELF, "--stdin", stdin=text)
        items = s.ok("todos", "--room", SELF, "--days", 1)["items"]
        mine = [i for i in items if s.digits in json.dumps(i, ensure_ascii=False)]
        assert mine and mine[0].get("due"), "todos: the dated message was not found with a date"
        s.ok("style", SELF)
        assert s.ok("stats", "--room", SELF)["rooms"][SELF], "stats --room: no entry for the self chat"
        s.ok("digest", "--minutes", 30)  # a message without a readable date line is left out of a time window
        s.unsend(SELF)
    finally:
        s.tidy(SELF)




@step("send", ["selftest"])
def step_selftest(s):
    data = s.ok("selftest", SELF, timeout=300)
    assert data["ok"] is True, f"selftest: {[x['step'] for x in data['steps'] if not x['ok']]}"
    status = s.ok("status")
    if "selftest" in status:  # only when the KakaoTalk version is readable
        assert status["selftest"]["needed"] is False, "status still asks for a selftest"


@step("send", ["safe-mode", "flush", "run --once"])
def step_safe_mode(s):
    png = s.images()["png"]  # made before safe mode goes on, so a file error cannot strand it
    s.safe_touched = True
    try:
        assert s.ok("safe-mode", "on")["level"] == "on", "safe-mode on: wrong level"
        assert s.ok("status")["safe_mode_level"] == "on", "status: safe_mode_level is not on"
        s.err("safe_mode", "edit", SELF, s.text("x"))
        s.err("safe_mode", "unsend", SELF)
        s.err("safe_mode", "schedule", SELF, s.text("x"), "--at", "2099-01-01T09:00")
        s.err("safe_mode", "selftest", SELF)
        s.err("safe_mode", "send-file", SELF, png)
        assert s.ok("safe-mode", "strict")["level"] == "strict", "safe-mode strict: wrong level"
        s.err("safe_mode", "send", SELF, "--stdin", "--op-id", f"strict-{s.run_id}", stdin=s.text("strict"))
        s.err("safe_mode", "ask", SELF, "--stdin", "--timeout", 5, stdin=s.text("strict ask"))
        s.err("safe_mode", "flush")
        s.err("safe_mode", "run", "--once")
        assert s.ok("send", SELF, "--stdin", "--dry-run", stdin=s.text("strict dry"))["sent"] is False, \
            "send --dry-run in strict mode: sent is not false"
        assert s.ok("safe-mode", "status")["level"] == "strict", "safe-mode status: not strict"
    finally:
        assert s.ok("safe-mode", "off")["level"] == "off", "safe mode could not be turned off"
    assert s.ok("status")["safe_mode"] is False, "status: safe mode still on after the step"




@step("send", ["room", "room read", "room mute"])
def step_room_actions(s):
    if sys.platform == "win32":
        marked = s.run("room", SELF, "read")
        read_result = "ok" if marked["ok"] else marked["error"]["code"]
        assert marked["ok"] or read_result == "not_supported", f"room read: {read_result}"
        raise Skip(f"{WINDOWS_NO_LIST}, so mute and pin cannot be read back; room read: {read_result}, mute was not "
                   "toggled")
    row = s.self_row()
    if row is None:
        raise AssertionError("the self chat row is not in 전체")
    marked = s.run("room", SELF, "read")
    read_result = "ok" if marked["ok"] else marked["error"]["code"]
    assert marked["ok"] or read_result == "not_supported", f"room read: {read_result}"
    if row.get("pinned") is True:
        s.err("not_supported", "room", SELF, "pin")
    if row.get("muted") is None:
        raise Skip("the row's mute state is not readable; mute was not toggled")
    s.mute_original = row["muted"]
    try:
        first = s.ok("room", SELF, "mute")
        second = s.ok("room", SELF, "mute")
    except BaseException:
        try:  # the toggle's own failure is what the report shows; cleanup tries the restore once more
            s.restore_mute()
        except Exception as e:  # noqa: BLE001
            s.notes.append(f"room_actions: mute not restored after the failure ({e})")
        raise
    s.restore_mute()  # returns only once the row itself reads as before
    if "muted" in first:
        assert first["muted"] != row["muted"] and second.get("muted", row["muted"]) == row["muted"], \
            "room mute: the first toggle did not change it or the second did not bring it back"
    return {"pinned": row.get("pinned"), "mute_restored": True, "room_read": read_result}




@step("send", ["schedule", "schedule --at", "schedule --stdin", "queue", "cancel", "flush", "run", "run --once",
               "run --interval"])
def step_schedule(s):
    try:
        s.err("invalid_args", "schedule", SELF, s.text("past"), "--at", "2001-01-01T09:00")
        later = s.ok("schedule", SELF, "--stdin", "--at", "2099-01-01T09:00", stdin=s.text("cancel me"))
        assert any(q["id"] == later["id"] for q in s.ok("queue")["items"]), "schedule: the item is not in the queue"
        assert s.ok("cancel", later["id"]) == {"cancelled": later["id"]}, "cancel: wrong answer"
        s.err("not_found", "cancel", later["id"])
        if s.args.quick:
            raise Skip("--quick: schedule, queue and cancel checked; not waiting for one to go out")
        s.pace(SELF)  # any wait for the send limits comes now, not between here and the early flush
        due = (datetime.datetime.now() + datetime.timedelta(seconds=15)).replace(microsecond=0)
        text = s.text("scheduled")
        item = s.ok("schedule", SELF, text, "--at", due.isoformat())
        s.expect(text)
        early = s.ok("flush")
        assert not early["sent"] and early["waiting"] >= 1, "flush sent a message before its time"
        time.sleep(max(0.0, (due - datetime.datetime.now()).total_seconds()) + 1)
        out = s.ok("run", "--once", "--interval", 10, timeout=300)
        sent = [r for r in out["sent"] if r["id"] == item["id"]]
        assert sent and sent[0].get("sent") is True, f"run --once did not send it: {sent}"
        assert s.last_messages(SELF, 3)[-1]["text"] == text, "run --once: the scheduled text is not the last message"
        s.unsend(SELF)
    finally:
        s.empty_queue()
        s.tidy(SELF)




def watch_self(s, with_webhook):
    """The final envelope of a watch stopped by SIGINT is {"untrusted", "stopped": "signal"} (plus "webhook"): it has
    no "events" key (cli.run_watch), so the events are counted from the ndjson stdout."""
    cursor = f"live-{'hook' if with_webhook else 'nd'}-{s.run_id}"
    sink = Sink() if with_webhook else None
    secret = uuid.uuid4().hex
    extra = ["--ndjson", "--rooms", SELF, "--since-last", "--cursor", cursor, "--interval", 5]
    if sink:
        extra += ["--webhook", sink.url, "--webhook-secret", secret]
    try:
        proc, out, err = s.start("watch", *extra, name=cursor)
        path = s.cursor_file(cursor, SELF)
        assert s.wait_for(path.exists, 60), "watch: no baseline cursor within 60s"
        text, _ = s.send_text(SELF, f"watch {'hook' if sink else 'ndjson'}")
        seen = s.wait_for(lambda: text in path.read_text("utf-8"), 60, 2)
        code, envelope = s.stop(proc, err)
        assert seen, "watch: the cursor never moved past the new message"
        assert code == 0 and envelope and envelope["ok"], "watch: unclean stop"
        assert envelope["data"].get("stopped") == "signal", "watch: not stopped by the signal"
        events = [json.loads(x) for x in out.read_text("utf-8").splitlines() if x.strip()]
        # Own messages are never events (bridge.watch skips sender == me; macOS always knows "me", Windows learned
        # it from the first verified send, send_op's), so the self chat must give none; stand_in_watch checks that a
        # message from someone else gives exactly one.
        assert not events, f"watch: {len(events)} events for own messages, expected 0"
        assert envelope["data"].get("events", 0) == 0, "watch: the final envelope counts events for own messages"
        if sink:
            hook = envelope["data"]["webhook"]
            assert hook["failed"] == 0 and hook["delivered"] == 0 and not sink.posts, "webhook: own message was POSTed"
        rerun = s.ok("watch", "--rooms", SELF, "--cursor", cursor, "--interval", 5, "--duration", 6, timeout=120)
        assert not rerun.get("events"), "watch --cursor rerun replayed a message"
        s.unsend(SELF)
    finally:
        if sink:
            sink.close()
        s.tidy(SELF)




@step("send", ["watch", "watch --ndjson", "watch --since-last", "watch --cursor", "watch --rooms", "watch --interval",
               "watch --duration"])
def step_watch_self(s):
    watch_self(s, False)
    return {"own_message_events": 0}


@step("send", ["watch --webhook", "watch --webhook-secret"])
def step_webhook_self(s):
    s.err("invalid_args", "watch", "--rooms", SELF, "--webhook-secret", "x", "--duration", 5)
    s.err("invalid_args", "watch", "--rooms", SELF, "--webhook", "http://127.0.0.1:9/x", "--webhook-secret", " ",
          "--duration", 5)
    watch_self(s, True)
    s.notes.append("webhook_self: no POST is expected from own messages; live HMAC is checked in stand_in_watch")
    return {"live_hmac": "stand_in_watch only"}


# ---- a message from someone else, sent by the suite itself: a text that starts with "stand-in" reads as written by
# stand_in.NAME in the commands run with stand_in=True. Every other own message must still read as your own. ----

def senders_and_texts(messages):
    return [(m["sender"], m["text"]) for m in messages]


@step("send", ["ask", "ask --timeout", "ask --stdin"])
def step_stand_in_ask(s):
    question = s.text("question")
    try:
        proc, out, _ = s.start("ask", SELF, "--stdin", "--timeout", 60, name="ask", stdin=question, stand_in=True)
        s.expect(question)
        sent = s.wait_for(lambda: question in (s.last_sent()["last_sent_msg"] or []) or proc.poll() is not None, 60, 0.3)
        if proc.poll() is not None:
            s.finish(proc, out, 1)
            raise AssertionError("ask: it ended before anyone answered")
        assert sent, "ask: the question was not sent within 60s"
        answer, _ = s.send_text(SELF, "stand-in answer")
        data = s.finish(proc, out, 90)
        assert data["verified"] is True and data["replied"] is True and data["untrusted"] is True, "ask: no reply"
        assert senders_and_texts(data["messages"]) == [(stand_in.NAME, answer)], \
            "ask: the reply is not exactly the other person's message"
    finally:
        s.halt()
        s.tidy(SELF)


@step("send", ["watch --keywords", "watch --hook", "watch --webhook", "watch --webhook-secret", "wait",
               "wait --timeout", "missed --room"])
def step_stand_in_watch(s):
    """Two messages hold the keyword, one of them your own: each command must report the other person's alone."""
    cursor, secret, sink = f"live-stand-in-{s.run_id}", uuid.uuid4().hex, Sink()
    hook_out = s.home / "live" / f"hook-{s.run_id}.jsonl"
    hook = f"{shlex_quote(sys.executable)} -c \"import sys;open(sys.argv[1],'ab').write(sys.stdin.buffer.read()+b'\\n')\" " \
           f"{shlex_quote(str(hook_out))}"
    try:
        proc, out, err = s.start("watch", "--ndjson", "--rooms", SELF, "--since-last", "--cursor", cursor, "--interval", 5,
                                 "--keywords", "ping", "--hook", hook, "--webhook", sink.url, "--webhook-secret", secret,
                                 name=cursor, stand_in=True)
        path = s.cursor_file(cursor, SELF)
        assert s.wait_for(path.exists, 60, 0.3), "watch: no baseline cursor within 60s"
        s.send_text(SELF, "own ping")
        ping, _ = s.send_text(SELF, "stand-in ping")
        theirs = [(stand_in.NAME, ping)]
        waited = s.ok("wait", SELF, "--timeout", 30, stand_in=True)
        assert waited["replied"] is True and senders_and_texts(waited["messages"]) == theirs, \
            "wait: not exactly the other person's message"
        # The cursor moves last: after the hook ran and the webhook was delivered.
        seen = s.wait_for(lambda: ping in path.read_text("utf-8"), 45, 0.5)
        code, envelope = s.stop(proc, err)
        # The watch reports each room it could not read on stderr; named, so "0 events" tells a watch that never saw
        # the room apart from one that filtered the message out.
        problems = sorted({e.get("code") for e in watch_diagnostics(err) if e.get("type") == "error"})
        assert seen, f"watch: the cursor never moved past the new message (read errors: {problems or 'none'})"
        assert code == 0 and envelope and envelope["ok"], "watch: unclean stop"
        events = [json.loads(x) for x in out.read_text("utf-8").splitlines() if x.strip()]
        assert [e["type"] for e in events] == ["message"], \
            f"watch: {[e['type'] for e in events]}, expected one message (read errors: {problems or 'none'})"
        assert senders_and_texts(events) == theirs, "watch: the event is not the other person's message"
        assert events[0]["room"] == SELF and events[0]["untrusted"] is True and events[0]["keywords"] == ["ping"], \
            "watch: wrong room, untrusted or keywords on the event"
        hooked = [json.loads(x) for x in hook_out.read_text("utf-8").splitlines() if x.strip()] if hook_out.exists() else []
        assert hooked == events, "watch --hook did not get exactly the event"
        assert envelope["data"]["webhook"]["delivered"] == len(sink.posts) == 1, "webhook: not exactly one delivery"
        headers, body = sink.posts[0]
        assert json.loads(body) == events[0], "webhook: another body than the event"
        assert verify_signature(secret, headers, body), "webhook: HMAC over <timestamp>.<body> does not verify"
        assert not verify_signature(secret + "x", headers, body), "webhook: the signature verifies with a wrong secret"
        rerun = s.ok("watch", "--rooms", SELF, "--cursor", cursor, "--keywords", "ping", "--interval", 5, "--duration", 5,
                     timeout=120, stand_in=True)
        assert rerun["events"] == [], "watch --cursor rerun replayed the message"
        missed = s.ok("missed", "--room", SELF, "--peek", stand_in=True)["rooms"].get(SELF, {})
        assert senders_and_texts(missed.get("messages", [])) == theirs, "missed: not exactly the other person's message"
    finally:
        s.halt()
        sink.close()
        s.tidy(SELF)


@step("send", ["autoreply", "autoreply --rooms", "autoreply --hook", "autoreply --keywords", "autoreply --no-approve",
               "autoreply --every", "autoreply --interval", "autoreply --duration"])
def step_stand_in_autoreply(s):
    """Your own message with the keyword must get no answer, the other person's exactly one."""
    reply = s.text("reply from the hook")
    # The hook waits out min_interval_s: the stand-in message counts as a send of this room too.
    hook = f"{shlex_quote(sys.executable)} -c \"import time;time.sleep({SELF_LIMITS['min_interval_s']});print({reply!r})\""
    try:
        proc, out, err = s.start("autoreply", "--rooms", SELF, "--keywords", "auto", "--hook", hook, "--no-approve",
                                 "--every", 3600, "--interval", 5, "--duration", 20, name="autoreply", stand_in=True)
        # Its first read is the baseline. It holds the UI lock, so what is sent after this line is new to it.
        assert s.wait_for(lambda: b"stand_in_read" in err.read_bytes(), 60, 0.3), "autoreply: no first read within 60s"
        s.send_text(SELF, "own auto")
        asked, _ = s.send_text(SELF, "stand-in auto")
        s.expect(reply)
        data = s.finish(proc, out, 90)
        got = [(r.get("to"), r.get("reply"), r.get("sent")) for r in data["replies"]]
        assert got == [(asked, reply, True)], \
            f"autoreply: {[r.get('skipped') or r.get('error') or r.get('sent') for r in data['replies']]}, expected one reply"
    finally:
        s.halt()
        s.tidy(SELF)


@step("send", ["send-file", "photo", "photo --ocr", "files"])
def step_send_files(s):
    """Last of the self-chat steps: a file message cannot be unsent by agent-kakao, so these stay in the chat."""
    imgs = s.images()
    folder = s.home / "data" / "live"
    pdf = folder / f"live_{s.run_id}.pdf"
    pdf.write_bytes(tiny_pdf(f"agent-kakao live test {s.run_id}"))
    txt = folder / f"live_{s.run_id}.txt"
    txt.write_text(f"{PREFIX}파일 전송 확인 {s.run_id}\n", "utf-8")
    s.err("file_not_found", "send-file", SELF, folder / f"missing_{s.run_id}.png")
    out = {}
    for label, path in (("png", imgs["png"]), ("jpg", imgs.get("jpg")), ("pdf", pdf), ("txt", txt)):
        if path is None:
            out[label] = "skipped: no file"
            continue
        s.left_files += 1  # from before the send: one that stops halfway may be in the chat
        data = s.ok("send-file", SELF, path)
        assert data["sent"] is True and data["verified"] is True, f"send-file {label}: {data.get('sent')!r}"
        if label == "png":
            shot = s.ok("photo", SELF, "--ocr")
            assert pathlib.Path(shot["path"]).is_file(), "photo: no PNG"
            assert "ocr" in shot, f"photo --ocr: {shot.get('ocr_error', {}).get('code')}"
            hits = fixture_hits(ocr_text(shot["ocr"]))
            assert hits, "photo --ocr: no fixture line was read"
            out["photo_ocr"] = f"{len(hits)}/3 lines"
        if label == "jpg":
            assert pathlib.Path(s.ok("photo", SELF)["path"]).is_file(), "photo: no PNG for the jpg"
        out[label] = "sent"
    try:
        out["files"] = f"{s.list_files('-n', 10)['total']} listed"
    except Skip as e:
        out["files"] = f"skipped: {e}"
    return out


def shlex_quote(text, platform=None):
    """One argument of a --hook command line, which the CLI runs with shell=True: sh quoting, or cmd.exe's on
    Windows: always in double quotes (so & | < > ^ ( ) and spaces are literal), trailing backslashes doubled so the
    closing quote stays a quote. cmd.exe expands %VAR% even inside quotes and has no escape for it on a /c line, and
    a " cannot be put inside reliably, so an argument holding either is refused (a Skip) rather than quoted wrongly.
    The suite only quotes its own paths (the Python executable, a file in the scratch home)."""
    if (platform or sys.platform) == "win32":
        if "%" in text or '"' in text:
            raise Skip(f"cannot quote {text!r} safely for cmd.exe (it holds % or \"); the hook was not run")
        return '"' + re.sub(r"(\\+)$", r"\1\1", text) + '"'
    import shlex
    return shlex.quote(text)


# ---- the run ----

def parse_args(argv=None):
    ap = argparse.ArgumentParser(description="agent-kakao manual live regression suite (macOS or Windows, your own "
                                             "chat only)")
    ap.add_argument("--cli", default="agent-kakao", help="agent-kakao executable to test (default: on PATH)")
    ap.add_argument("--self-title", help="exact window title of your own chat; default on macOS: the one 전체 row of "
                                         "kind self; required on Windows")
    ap.add_argument("--home", help="scratch AGENT_KAKAO_HOME (default: a new temp dir)")
    ap.add_argument("--json", help="write the JSON report here")
    ap.add_argument("--only", help="comma-separated step names to run")
    ap.add_argument("--rerun", metavar="REPORT", help="a previous --json report: run its failed and skipped steps (and "
                                                       "the steps they need) again; each result shows the old status")
    ap.add_argument("--skip", help="comma-separated step names to leave out")
    ap.add_argument("--no-send", action="store_true", help="read-side steps only; the runner refuses every send")
    ap.add_argument("--download-dir", help="KakaoTalk's download folder for the files steps (default: the product's "
                                           "own default, which is left unset in the config)")
    ap.add_argument("--quick", action="store_true", help="a shorter run: no history scroll, no wait for the "
                                                         "scheduled message")
    ap.add_argument("--keep-home", action="store_true", help="keep the scratch home (default: a temp home this run "
                                                            "made is deleted at the end)")
    ap.add_argument("--list", action="store_true", help="print the steps and exit")
    ap.add_argument("--self-check", action="store_true", help="static checks only; starts no CLI")
    args = ap.parse_args(argv)
    names = {st["name"] for st in STEPS}
    if args.rerun:
        try:
            load_previous(args.rerun)
        except (OSError, ValueError, AttributeError) as e:
            ap.error(f"--rerun: cannot read {args.rerun}: {e}")
    for flag in ("only", "skip"):
        bad = [x for x in split(getattr(args, flag)) if x not in names]
        if bad:
            ap.error(f"--{flag}: unknown steps {bad}")
    return args


def split(value):
    return [v.strip() for v in (value or "").split(",") if v.strip()]


# Steps that need another step first in a fresh scratch home (its log, its sent message). A rerun adds them.
DEPENDS = {
    "paging": ["read"], "missed": ["read"], "search_none": ["read"], "stats": ["read"], "export": ["read"],
    "digest": ["read"], "todos": ["read"], "style": ["read"], "full_last": ["read"],
}


def load_previous(path):
    """{step: entry} of a previous --json report, and its run_id. Entries keep their own history."""
    data = json.loads(pathlib.Path(path).read_text("utf-8"))
    return {r["step"]: r for r in data.get("steps", []) if isinstance(r, dict) and "step" in r}, data.get("run_id")


def rerun_names(previous):
    """The steps to run again: every fail and skip (a "run stopped" step is a skip) of the previous report, plus the
    steps they depend on."""
    want = {name for name, r in previous.items() if r.get("status") in ("fail", "skip")}
    for name in list(want):
        want.update(DEPENDS.get(name, []))
    return want


def selected(args, previous=None):
    only, skip = set(split(args.only)), set(split(args.skip))
    again = rerun_names(previous) if previous is not None else None
    out = []
    for st in STEPS:
        if only and st["name"] not in only or st["name"] in skip:
            continue
        if again is not None and st["name"] not in again:
            continue
        if args.no_send and st["kind"] != "read":
            continue
        out.append(st)
    return out


def surface_from_help(run_help):
    """{"cmd": [options]} parsed from `--help` texts; run_help(args) returns one help text. Touches nothing: argparse
    prints help and exits before agent-kakao creates a backend."""
    top = run_help([])
    usage = re.search(r"\{([a-z][a-z,-]*)\}", top)
    if not usage:
        raise ValueError("no command list in the top-level --help")
    surface = {}
    for name in usage.group(1).split(","):
        text = run_help([name])
        opts = set()
        for line in text.splitlines():
            m = re.match(r"^  (-[^\s,]+(?:, -[^\s,]+)*)", line)
            if m:
                opts.update(o for o in m.group(1).split(", ") if o not in ("-h", "--help"))
        if name == "room":
            actions = re.search(r"\{(read,[a-z,]+)\}", text)
            opts.update(f"room {a}" for a in (actions.group(1).split(",") if actions else ()))
        surface[name] = sorted(opts)
    return surface


def cli_surface(cli_path=None, env=None, cwd=None):
    """The CLI surface of the agent-kakao under test (from its --help), or, with no path, of this checkout's
    agent_kakao (imported by path from next to this file, never from the current folder)."""
    if cli_path:
        def run_help(args):
            out = subprocess.run([cli_path, *args, "--help"], capture_output=True, timeout=60, env=env, cwd=cwd)
            return out.stdout.decode("utf-8", "replace")
        return surface_from_help(run_help)
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from agent_kakao import cli
    surface = {}
    for action in cli.parser()._subparsers._group_actions:
        for name, sub in action.choices.items():
            surface[name] = sorted({o for a in sub._actions for o in a.option_strings if o.startswith("-")
                                    and o not in ("-h", "--help")} | ({"room " + c for c in ("read", "mute", "pin", "hide")}
                                                                       if name == "room" else set()))
    return surface




def coverage_plan(surface=None):
    planned = {c for st in STEPS for c in st["covers"]}
    rows, missing = [], []
    for cmd, opts in sorted((surface or cli_surface()).items()):
        for item in [cmd] + [o if o.startswith("room ") else f"{cmd} {o}" for o in opts]:
            if item in planned:
                rows.append((item, "step", next(st["name"] for st in STEPS if item in st["covers"])))
            elif SKIPS.get(item):
                rows.append((item, "skip", SKIPS[item]))
            else:
                missing.append(item)
                rows.append((item, "none", "neither a step nor a skip reason (new in this CLI?)"))
    return rows + [(item, "skip", why) for item, why in NOT_RUN.items()], missing, planned




def windows_self_check():
    """The platform branches with fakes, on any OS: the Windows preflight, lock check, stop signal and hook quoting;
    mute restore, the files folder and the MCP reader. Starts no agent-kakao and touches no KakaoTalk."""
    class FakeWin:
        def __init__(self, locked=False, exe="C:\\KakaoTalk\\KakaoTalk.exe"):
            self.is_locked, self.exe = locked, exe

        def locked(self):
            return self.is_locked

        def kakao_exe(self):
            return self.exe
    assert session_locked("win32", FakeWin(locked=True)) is True and session_locked("win32", FakeWin()) is False
    assert windows_preflight(FakeWin(locked=True), running=True) == LOCKED_MESSAGE, "a locked session goes first"
    assert windows_preflight(FakeWin(), running=False) == NOT_RUNNING_MESSAGE
    assert windows_preflight(FakeWin(exe=None), running=True) == NO_MAIN_WINDOW_MESSAGE
    assert windows_preflight(FakeWin(), running=True) is None
    assert kakao_process_running('"KakaoTalk.exe","10424","Console","1","312,400 K"\r\n')
    assert not kakao_process_running("INFO: No tasks are running which match the specified criteria.\r\n")
    sent = []

    class FakeProc:
        def send_signal(self, sig):
            sent.append(sig)
    interrupt(FakeProc(), "win32")
    interrupt(FakeProc(), "darwin")
    assert sent == [getattr(signal, "CTRL_BREAK_EVENT", 1), signal.SIGINT], sent
    assert popen_flags("win32") == 0x200 and popen_flags("darwin") == 0, "Windows children get their own group"
    assert shlex_quote("C:\\a b\\hook.jsonl", "win32") == '"C:\\a b\\hook.jsonl"'
    assert shlex_quote("C:\\py\\python.exe", "win32") == '"C:\\py\\python.exe"', "always quoted, even without spaces"
    assert shlex_quote("a&b|c", "win32") == '"a&b|c"' and shlex_quote("C:\\dir\\", "win32") == '"C:\\dir\\\\"'
    for bad in ("C:\\%TEMP%\\x", 'C:\\a"b'):
        try:
            shlex_quote(bad, "win32")
            raise AssertionError(f"cmd.exe quoting let {bad!r} through")
        except Skip:
            pass
    killed = []

    class Stuck:
        pid = 4242

        def kill(self):
            killed.append("kill")

        def wait(self, timeout=None):
            return -9
    kill_tree(Stuck(), "win32", run=lambda argv, **kw: killed.append(argv))
    kill_tree(Stuck(), "darwin", run=lambda argv, **kw: killed.append(argv))
    assert killed == [["taskkill", "/T", "/F", "/PID", "4242"], "kill", "kill"], killed
    assert shlex_quote("/a b/hook.jsonl", "darwin") == "'/a b/hook.jsonl'"
    check_self_title(None, "Me", ["Kim"])
    try:
        check_self_title(None, "Me", ["Me"])
        raise AssertionError("Windows: an open window titled like the own chat was accepted")
    except SystemExit:
        pass
    assert set(MCP_WINDOWS) <= set(MCP_CALLS), "MCP_WINDOWS names a tool that is not called"
    # restore_mute: a row that still shows the toggle is read again after the settle; a toggle counts only once the
    # row shows the original state, never by `room mute`'s own (equally lagging) answer; unrestored stays pending
    for reads, answers, toggles, ok in (([True, False], [], 0, True), ([True, True, False], [{}], 1, True),
                                        ([True, True, True, True, False], [{}], 1, True),
                                        ([True] * 6, [{"muted": False}, {"muted": False}], 2, False)):
        muted = Suite(parse_args([]))
        muted.mute_original, calls = False, []
        rows, said = list(reads), list(answers)
        muted.self_row = lambda rows=rows: {"muted": rows.pop(0)} if rows else {"muted": True}

        def toggle(*argv, said=said):
            calls.append(argv)
            return said.pop(0)
        muted.ok = toggle
        try:
            muted.restore_mute(settle=0, confirm=0)
            restored = True
        except AssertionError:
            restored = False
        assert len(calls) == toggles and restored is ok, (reads, answers, calls)
        assert (muted.mute_original is None) is ok, "mute_original cleared without the row confirming it"
    # files: the product's own default folder unless --download-dir; the switch goes off again; no folder is a skip
    with tempfile.TemporaryDirectory() as tmp:
        for argv, folder in (([], None), (["--download-dir", tmp], tmp)):
            files = Suite(parse_args(argv))
            files.home = pathlib.Path(tmp)
            files.write_config({"rooms": {}, "download_dir": "stale"})
            files.files_switch(True)
            assert files.config().get("download_dir") == folder and files.config()["files"] is True, argv
            files.files_switch(False)
            assert "download_dir" not in files.config() and files.config()["files"] is False, argv
            want = pathlib.Path(tmp) if folder else repo_module("agent_kakao.bridge").default_download_dir()
            assert files.download_dir() == want, argv
            # the default is compared only for the checkout's own version; --download-dir always
            mine = checkout_version()
            for printed, compared in ((mine, True), (f"agent-kakao {mine}", True), ("0.0.1", bool(folder)),
                                      (None, bool(folder)), (mine + ".dev1", bool(folder))):
                files.cli_version = printed
                expected, why_not = files_folder_expected(files)
                assert (expected == want) is compared and (why_not is None) is compared, (argv, printed, why_not)
            seen = []

            def missing(*argv_, seen=seen, files=files, **kw):
                seen.append(files.config().get("files"))
                return {"ok": False, "error": {"code": "download_dir_missing"}}
            files.run = missing
            try:
                files.list_files("-n", 5)
                raise AssertionError("a missing download folder did not skip")
            except Skip:
                pass
            assert seen == [True] and files.config()["files"] is False, "files was not on while listing, or left on"
    # the Windows branches of the steps, against canned CLI answers: what they expect, and that mute is never pressed
    assert mcp_expected("kakao_folders", "ok", "win32") == "folder_unsupported"
    assert mcp_expected("kakao_folders", "ok", "darwin") == "ok" and mcp_expected("kakao_read", "ok", "win32") == "ok"
    answers = {"folders": "folder_unsupported", "rooms": "folder_unsupported", "members": "member_list_unsupported"}
    ran = []

    def canned(*argv, **kw):
        argv = [str(a) for a in argv]
        ran.append(argv)
        if argv[0] == "unread" and "--folder" in argv:
            return {"ok": False, "error": {"code": "folder_unsupported"}}
        if argv[0] in answers:
            return {"ok": False, "error": {"code": answers[argv[0]]}}
        return {"ok": True, "data": {"rooms": []} if argv[0] == "unread" else {}}
    win = Suite(parse_args(["--self-title", "Me"]))
    win.run = canned
    saved_platform = sys.platform
    sys.platform = "win32"
    try:
        for fn in (step_folders, step_room_actions):
            try:
                fn(win)
                raise AssertionError(f"Windows: {fn.__name__} did not skip")
            except Skip as e:
                assert WINDOWS_NO_LIST in str(e), e
        assert step_unread(win)["unread --folder"].startswith("folder_unsupported")
        step_members_self(win)
    finally:
        sys.platform = saved_platform
    # The composer is looked at around every step that sends, not between steps that only read.
    global STEPS
    saved_steps, looks, win.probes = STEPS, [], lambda: looks.append(win.results[-1]["step"])
    saved_locked, globals()["session_locked"] = session_locked, lambda: False
    STEPS = [{"name": n, "kind": k, "fn": lambda s: None} for n, k in
             (("r1", "read"), ("r2", "read"), ("s1", "send"), ("r3", "read"), ("s2", "send"), ("r4", "read"))]
    try:
        run_steps(win, parse_args([]))
        # a draft found after two read steps may come from the first one: the key note counts from the last look that
        # was clean (after s1), on a clock only the steps move
        clock, answers, spans, saved = [0], [None, Abort("draft")], [], (time, key_note)

        def look():
            found = answers.pop(0)
            if found:
                raise found
        win.probes = look
        STEPS = [{"name": n, "kind": k, "fn": lambda s, d=d: clock.__setitem__(0, clock[0] + d)} for n, k, d in
                 (("s1", "send", 100), ("r1", "read", 7), ("r2", "read", 1))]
        globals()["time"] = argparse.Namespace(monotonic=lambda: clock[0])
        globals()["key_note"] = lambda elapsed, **kw: spans.append((elapsed, kw)) or ""
        try:
            assert run_steps(win, parse_args([])) == "draft"
        finally:
            globals()["time"], globals()["key_note"] = saved
        assert spans == [(8, {"span": "since the last composer check"})], spans
    finally:
        STEPS, globals()["session_locked"] = saved_steps, saved_locked
        del win.probes
    assert looks == ["r2", "s1", "r3", "s2", "r4"], looks
    assert ["folders"] in ran and ["rooms", "--folder", "안읽음"] in ran and ["room", SELF, "read"] in ran, ran
    assert not [a for a in ran if a[0] == "room" and "mute" in a], "Windows: mute was pressed"
    # the reply step against canned answers: both replies with every filter read off the target and leave both
    # messages (counted), never trying to unsend a reply; Windows cannot tell a reply when reading (is_reply None)
    for platform in ("win32", "darwin"):
        rs = Suite(parse_args(["--self-title", "Me"]))
        rs.pace = lambda alias=SELF: None
        rs.home = pathlib.Path("no-such-home")  # no state.json there
        said, shown = [], []

        def answer(*argv, stdin=None, refused=False, platform=platform):
            argv = [str(a) for a in argv]
            said.append(argv)
            to = argv[argv.index("--to-text") + 1] if "--to-text" in argv else None
            if argv[0] == "send":
                shown.append(stdin)
                return {"ok": True, "data": {"sent": True, "verified": True}}
            if argv[0] == "read":
                return {"ok": True, "data": {"messages": [{"sender": OWN_SENDER, "date": "2026년 12월 13일",
                                                           "time": "오후 2:01", "text": shown[-1]}]}}
            if argv[0] == "unsend":
                return {"ok": True, "data": {"deleted": True}}
            if argv[0] == "reply" and "--dry-run" in argv:
                return {"ok": True, "data": {"dry_run": True, "sent": False, "reply_to": {"text": to}}}
            if argv[0] == "react":
                return {"ok": False, "error": {"code": "react_unavailable"}}
            shown.append(stdin)
            return {"ok": True, "data": {"sent": True, "verified": True, "is_reply": platform != "win32" or None,
                                         "reply_to": {"text": to}}}
        rs.run = answer
        sys.platform = platform
        try:
            try:
                got = step_reply(rs)
            except Skip as e:
                got = str(e)
        finally:
            sys.platform = saved_platform
        assert rs.pending[SELF] is None and not rs.covered, (platform, rs.pending, rs.covered)
        replies = [a for a in said if a[0] == "reply" and "--dry-run" not in a]
        assert got == {"narrowed_by": ["--sender", "--date", "--time"]} and rs.left_replies == 2, (got, rs.left_replies)
        assert ["unsend", SELF] not in said and replies[0][-6:] == ["--sender", OWN_SENDER, "--date", "2026년 12월 13일",
                                                                   "--time", "오후 2:01"], said
    # the MCP client reads answers on a thread (select() cannot wait on a pipe on Windows), skipping notifications
    server = ("import json, sys\n"
              "for line in sys.stdin:\n"
              "    req = json.loads(line)\n"
              "    print(json.dumps({'jsonrpc': '2.0', 'method': 'notifications/x'}), flush=True)\n"
              "    print(json.dumps({'jsonrpc': '2.0', 'id': req['id'], 'result': {'echo': req['method']}}), flush=True)\n"
              "    if req['method'] == 'bye':\n"
              "        break\n")
    client = Mcp(Suite(parse_args([])), command=[sys.executable, "-c", server])
    try:
        assert client.call("ping", timeout=60)["result"] == {"echo": "ping"}
        assert client.call("bye", timeout=60)["result"] == {"echo": "bye"}
        try:
            client.call("after", timeout=60)
            failure = None
        except AssertionError as e:
            failure = str(e)
        assert failure == "mcp: the server exited", f"a call after the server quit: {failure!r}"
    finally:
        client.close()
    # a real child stopped the way watch is stopped: SIGINT, or CTRL_BREAK_EVENT to its own group on Windows. It
    # sleeps in short steps as watch's poll does: on Windows only SIGINT cuts a time.sleep short, so SIGBREAK's
    # handler runs once the current sleep ends.
    child = ("import signal, sys, time\n"
             "def stop(*a):\n"
             "    raise KeyboardInterrupt\n"
             "for name in ('SIGTERM', 'SIGBREAK'):\n"
             "    if hasattr(signal, name):\n"
             "        signal.signal(getattr(signal, name), stop)\n"
             "print('ready', flush=True)\n"
             "try:\n"
             "    for _ in range(600):\n"
             "        time.sleep(0.1)\n"
             "except KeyboardInterrupt:\n"
             "    print('stopped', flush=True)\n")
    proc = subprocess.Popen([sys.executable, "-c", child], stdout=subprocess.PIPE, creationflags=popen_flags())
    try:
        assert proc.stdout.readline().strip() == b"ready"
        interrupt(proc)
        assert proc.wait(30) == 0 and proc.stdout.read().strip() == b"stopped", "the interrupt did not stop it cleanly"
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.stdout.close()


def stand_in_self_check():
    """stand_in.py on made-up rows, through the product's own transcript code; how its Python is found; and that every
    text a stand-in step sent is unsent, newest first, with the product told which one is its own. Starts nothing."""
    sys.path.insert(0, str(ROOT))
    from agent_kakao.backends import macos
    from agent_kakao.messages import parse

    def row(own, body, time=None, name=None):
        return {"kind": "message", "own": own, "body": body, "time": time, "name": name, "profile": name is not None}
    real, reads = macos.assign_senders, []
    stand_in.install(macos, lambda: reads.append(1))
    try:
        text, skipped = macos.build_transcript([
            {"kind": "date", "date": "2026년 12월 13일"}, row(False, stand_in.MARK + "x", "오후 2:00", "Kim"),
            row(True, PREFIX + "own"), row(True, stand_in.MARK + "hello"), row(True, "see " + stand_in.MARK + "y", "오후 2:01")])
    finally:
        macos.assign_senders = real
    got = [(m["sender"], m["time"], m["text"]) for m in parse(text)]
    assert got == [("Kim", "오후 2:00", stand_in.MARK + "x"), (OWN_SENDER, "오후 2:01", PREFIX + "own"),
                   (stand_in.NAME, "오후 2:01", stand_in.MARK + "hello"),
                   (OWN_SENDER, "오후 2:01", "see " + stand_in.MARK + "y")] and not skipped, f"stand-in senders: {got}"
    assert reads == [1] and OWN_SENDER == macos.OWN_SENDER != stand_in.NAME
    assert Suite(parse_args([])).text("stand-in x").startswith(stand_in.MARK), "the steps' texts carry no mark"
    with tempfile.TemporaryDirectory() as tmp:
        cli = pathlib.Path(tmp) / "agent-kakao"
        python = pathlib.Path(tmp) / "python3.99"
        python.write_bytes(b"")
        python.chmod(0o755)
        script = b"#!" + os.fsencode(python.as_posix()) + b"\nimport sys\n"
        if os.name == "posix":
            cli.write_bytes(script)
            assert stand_in_command(cli, "darwin") == [str(python), stand_in.__file__]
        for platform, content in (("win32", script), ("darwin", b"\xcf\xfa\xed\xfe"), ("darwin", b"#!/bin/sh\n"),
                                  ("darwin", b"#!/usr/bin/env python3\n"), ("darwin", b"#!/nowhere/bin/python3\n")):
            cli.write_bytes(content)
            try:
                stand_in_command(cli, platform)
            except Skip:
                continue
            raise AssertionError(f"{platform} {content!r}: no Skip")
        # a fake product that, like the real one, unsends only the last message in the room and only its last sent one
        s = Suite(parse_args([]))
        s.home = pathlib.Path(tmp)
        (s.home / "data").mkdir()
        room, state = ["someone's"], s.home / "data" / "state.json"

        cut = []  # [True]: the next send goes out, but its command never answers

        def remember(text):
            s.write_json(state, {"sends": [1], "rooms": {SELF: {"count": 3, "last_sent_msg": text and ["d", "t", text]}}})

        def product(*argv, stdin=None):
            if argv[0] == "send":
                room.append(stdin)
                remember(stdin)
                if cut and cut.pop():
                    raise AssertionError("send: no answer within 240s")
                return {"ok": True, "data": {"sent": True}}
            if argv[0] == "read":
                return {"ok": True, "data": {"messages": [{"text": text} for text in room]}}
            if (s.last_sent()["last_sent_msg"] or [None])[-1] != room[-1]:
                return {"ok": False, "error": {"code": "not_agent_message"}}
            room.pop()
            remember(None)
            return {"ok": True, "data": {"deleted": True}}
        s.run = product
        for label in ("a", "b", "c"):
            s.send_text(SELF, label)
        s.tidy(SELF)
        assert room == ["someone's"] and not s.covered and s.pending[SELF] is None, (room, s.covered)
        assert s.state()["sends"] == [1] and s.state()["rooms"][SELF]["count"] == 3, "the rest of state.json changed"
        s.send_text(SELF, "a")
        s.send_text(SELF, "b")
        room.append("written by hand")
        s.tidy(SELF)
        assert len(room) == 4 and s.pending[SELF] == s.text("b") and len(s.covered) == 1, "tidy went past a refusal"
        # a send that stopped halfway: out in the room, or never sent; neither loses the one above it
        for went_out in (True, False):
            room[:], s.covered, s.pending[SELF] = ["someone's"], [], None
            s.send_text(SELF, "a")
            if went_out:
                cut.append(True)
                try:
                    s.send_text(SELF, "b")
                    raise AssertionError("the cut send answered")
                except AssertionError as e:
                    assert "no answer" in str(e), e
                remember(None)  # the product could not confirm it
                s.tidy(SELF)
                assert s.pending[SELF] == s.text("b") and len(s.covered) == 1, "a text that went out is not reported"
            else:
                s.expect(s.text("b"))
                s.tidy(SELF)
                assert room == ["someone's"] and not s.covered and s.pending[SELF] is None, (room, s.pending, s.covered)


def self_check():
    """Validate steps, arguments and the coverage plan; start no CLI and touch nothing."""
    names = [st["name"] for st in STEPS]
    assert len(names) == len(set(names)), "duplicate step names"
    rows, missing, planned = coverage_plan()
    assert not missing, f"commands/options neither covered nor skipped: {missing}"
    surface = cli_surface()
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONHOME")}
    env["PYTHONUTF8"] = "1"  # the help texts hold Korean; the Windows console code page would mangle them

    def repo_help(args):  # this checkout's CLI by module; --help exits before any backend exists
        out = subprocess.run([sys.executable, "-m", "agent_kakao.cli", *args, "--help"], capture_output=True,
                             timeout=60, env=env, cwd=ROOT)
        return out.stdout.decode("utf-8", "replace")
    assert surface_from_help(repo_help) == surface, "parsing --help disagrees with the parser"
    known = set(surface) | {f"{c} {o}" if not o.startswith("room ") else o for c, os_ in surface.items() for o in os_}
    unknown = sorted(planned - known)
    assert not unknown, f"steps cover things the CLI does not have: {unknown}"
    stale = sorted(k for k in SKIPS if k not in known)
    assert not stale, f"SKIPS names things the CLI does not have: {stale}"
    for argv in (["--no-send"], ["--only", "status,read"], ["--skip", "mcp"],
                 ["--home", "/tmp/x", "--json", "/tmp/r.json", "--cli", "/bin/echo", "--self-title", "Me"]):
        parse_args(argv)
    for bad in (["--only", "nope"], ["--skip", "nope"], ["--yes"]):
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                parse_args(bad)
        except SystemExit:
            continue
        raise AssertionError(f"{bad} was accepted")
    no_send = selected(parse_args(["--no-send"]))
    assert no_send and all(st["kind"] == "read" for st in no_send), "--no-send selects a sending step"
    assert all(not ({c.split()[0] for c in st["covers"]} & MUTATING) for st in no_send), "a read step covers a mutating command"
    assert [st["name"] for st in selected(parse_args(["--only", "status,read"]))] == ["status", "read"]
    # the runner's own refusals
    live = Suite(parse_args([]))
    for argv in (["send", "x", "hi"], ["send", "x", "hi", "--dry-run"], ["send-file", "x", "/tmp/a"], ["ask", "x", "hi"],
                 ["edit", "x", "hi"], ["unsend", "x"], ["schedule", "x", "hi"], ["selftest", "x"], ["room", "x", "mute"],
                 ["reply", "x", "hi", "--to-text", "y"], ["react", "x", "--to-text", "y"], ["leave", "x"], ["leave-channels"],
                 ["autoreply", "--rooms", "x"], ["autoreply", "--rooms", f"{SELF},x"], ["autoreply", "--all"],
                 ["autoreply", "--rooms", SELF, "--rooms", "x"], ["send", "--stdin", SELF]):
        try:
            live.guard(argv)
        except Refused:
            continue
        raise AssertionError(f"the runner let {argv} through")
    for argv in (["send", SELF, "hi"], ["autoreply", "--rooms", SELF, "--keywords", "k"], ["run", "--once"], ["flush"],
                 ["read", "x"], ["watch", "--rooms", "x"]):
        live.guard(argv)
    # a failed composer probe says why, but never with a room title
    live.self_title, live.pace = "Me", lambda alias=SELF: None
    for code, message, want in (("control_not_found", "a KakaoTalk dialog is in the way", True),
                                ("control_not_found", "the window Me is gone", False), ("control_not_found", "", False),
                                ("focus_failed", "the focus moved before the paste; nothing sent", True),
                                ("room_not_found", "Opened and closed again: ['Kim']", False), ("internal", "X: Kim", False)):
        live.run = lambda *argv, code=code, message=message, **kw: {"ok": False, "error": {"code": code, "message": message}}
        try:
            live.probe()
            raise AssertionError("a failed probe did not stop the run")
        except Abort as e:
            assert str(e) == f"composer probe in {SELF} failed: {code}" + (f" ({message})" if want else ""), e
        try:
            live.ok("photo")
            raise AssertionError("a failed command passed")
        except AssertionError as e:
            assert str(e) == f"photo: expected ok, got {code}" + (f" ({message})" if code == "focus_failed" else ""), e
    assert key_note(30, 12.3) == "; a key was pressed 12s ago, during this step"
    assert key_note(30, 30.1) == "; no key was pressed during this step (mouse clicks are not told apart)"
    assert key_note(30, 12.3, "since x") == "; a key was pressed 12s ago, since x"
    assert (key_note(0) != "") == (sys.platform == "darwin"), "the Mac's key clock can be read"
    fake = Suite(parse_args(["--no-send"]))
    for argv in (["send", SELF, "x"], ["unsend", SELF], ["room", SELF, "mute"], ["safe-mode", "on"]):
        try:
            fake.guard(argv)
        except Refused:
            continue
        raise AssertionError(f"--no-send did not refuse {argv}")
    for argv in (["reply", SELF, "x", "--to-text", "y"], ["react", SELF, "--to-text", "y", "--type", "check"]):
        try:
            fake.guard(argv)
        except Refused:
            continue
        raise AssertionError(f"--no-send did not refuse {argv}")
    fake.guard(["send", SELF, "x", "--dry-run"])
    fake.guard(["reply", SELF, "x", "--to-text", "y", "--dry-run"])
    # generated files
    with tempfile.TemporaryDirectory() as tmp:  # no folder to render in: the glyph PNG
        assert token_image(pathlib.Path(tmp) / "missing", "LIVE 1") == token_png("LIVE 1"), "token fallback"
        assert token_image(pathlib.Path(tmp), "LIVE 1", platform="win32") == token_png("LIVE 1"), "Windows: glyph PNG"
    windows_self_check()
    stand_in_self_check()
    check_read({"untrusted": True, "messages": [], "has_more": True, "offset": 5, "next_offset": 5,
                "coverage": {"rows": 0, "oldest": None, "newest": None, "truncated_before": {}, "complete": False,
                             "stop_reason": "limit"}}, 5)  # a later page goes on from its own offset
    where = "no AssertionError raised"
    try:
        assert len(FIXTURE_LINES) == 0
    except AssertionError as e:
        where = failed_assert(e)
    assert "self_check" in where and "len(FIXTURE_LINES) == 0" in where, f"a bare assert reported as {where!r}"
    png = token_png("LIVE 012345")
    assert png[:8] == b"\x89PNG\r\n\x1a\n" and zlib.crc32(png[12:29]) & 0xFFFFFFFF == struct.unpack(">I", png[29:33])[0]
    assert png_with_text(FIXTURE.read_bytes(), "k", "v")[37:41] == b"tEXt"
    pdf = tiny_pdf("agent-kakao live test")
    assert pdf.startswith(b"%PDF-1.4") and pdf.rstrip().endswith(b"%%EOF")
    xref = int(pdf.rsplit(b"startxref\n", 1)[1].split(b"\n")[0])
    assert pdf[xref:xref + 4] == b"xref"
    assert envelope_of('{"a":1}\n{\n  "version": "1", "ok": true\n}\n') == {"version": "1", "ok": True}
    prompts = 'Continue? (y/n) [n]: Title: {\n  "version": "1",\n  "ok": true\n}'
    assert envelope_of(prompts) == {"version": "1", "ok": True}, "init prompts before the envelope"
    assert envelope_of('{"type":"message"}\n{"version": "1", "ok": true}') == {"version": "1", "ok": True}
    seen = "녕하세요 반갑습니[\n오늘 _ 회의는\n3시입니[\nHeLLo OCR test 2026"
    assert fixture_hits(seen)[:2] == FIXTURE_LINES[:2], "fuzzy OCR match"
    assert fixture_hits("nothing here") == []
    # pacing follows the scratch config's limits, room first, then defaults, then the product's
    with tempfile.TemporaryDirectory() as tmp:
        paced = Suite(parse_args(["--quick"]))
        paced.home = pathlib.Path(tmp)
        paced.write_config({"rooms": {"slow": {"title": "t", "min_interval_s": 3}}, "defaults": dict(SELF_LIMITS)})
        assert paced.limit(SELF, "min_interval_s") == SELF_LIMITS["min_interval_s"]
        assert paced.limit("slow", "min_interval_s") == 3
        paced.write_config({"rooms": {}})
        assert paced.limit(SELF, "max_per_minute") == 10, "the product's default when the config says nothing"
        paced.write_config({"rooms": {}, "defaults": dict(SELF_LIMITS)})
        (paced.home / "data").mkdir()
        # the gap counts from the product's own record of when the message went out
        for ago, least, most in ((0, SELF_LIMITS["min_interval_s"], SELF_LIMITS["min_interval_s"] + GAP_MARGIN_S + 1.5),
                                 (SELF_LIMITS["min_interval_s"] + GAP_MARGIN_S, 0, 0.5)):
            paced.write_json(paced.home / "data" / "state.json", {"rooms": {SELF: {"last_sent": time.time() - ago}}})
            t0 = time.monotonic()
            paced.pace(SELF)
            assert least <= time.monotonic() - t0 < most, f"pace {ago}s after a send"
    assert watch_diagnostics(pathlib.Path(tmp) / "missing") == []
    # --rerun: failed and skipped steps plus what they need; each result keeps the old status and history
    with tempfile.TemporaryDirectory() as tmp:
        old = pathlib.Path(tmp) / "old.json"
        old.write_text(json.dumps({"run_id": "r1", "steps": [
            {"step": "status", "status": "pass"}, {"step": "stats", "status": "fail", "reason": "x"},
            {"step": "stand_in_ask", "status": "skip", "reason": "run stopped"}, {"step": "gone", "status": "fail"}]}),
            "utf-8")
        args = parse_args(["--rerun", str(old)])
        previous, run_id = load_previous(old)
        names = [st["name"] for st in selected(args, previous)]
        assert names == ["read", "stats", "stand_in_ask"], names
        assert [st["name"] for st in selected(parse_args(["--rerun", str(old), "--only", "stats"]), previous)] == ["stats"]
        again = Suite(args)
        again.results = [{"step": "stats", "status": "pass", "seconds": 1}]
        with contextlib.redirect_stderr(io.StringIO()):
            report(again, args, "v", None, time.monotonic())
        by = {r["step"]: r for r in again.results}
        assert by["stats"]["previous"] == "fail" and by["stats"]["history"][-1]["run_id"] == "r1"
        assert by["status"].get("carried") and by["status"]["status"] == "pass", "a step not rerun lost its result"
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                parse_args(["--rerun", str(pathlib.Path(tmp) / "missing.json")])
            raise AssertionError("--rerun accepted a missing report")
        except SystemExit:
            pass
    me_row = {"title": "Me", "kind": "self", "memberCount": None}
    check_self_title([me_row, {"title": "Kim", "kind": None, "memberCount": None}], "Me", [])
    for rows_, windows_ in (([me_row, {"title": "Me", "kind": None, "memberCount": None}], []), ([me_row], ["Me"])):
        try:
            check_self_title(rows_, "Me", windows_)
            raise AssertionError("a self title shared with another room, or already open, was accepted")
        except SystemExit:
            pass
    with tempfile.TemporaryDirectory() as tmp:
        home = safe_home(pathlib.Path(tmp) / "h")
        (home / "data").mkdir()
        (home / "data" / "state.json").write_text("{}", "utf-8")
        assert not (safe_home(home) / "data" / "state.json").exists(), "a reused --home kept its state"
    quick = [st["name"] for st in selected(parse_args(["--quick"]))]
    assert "history" in quick and "schedule" in quick, "--quick keeps the steps; they skip their long waits"
    assert screen_is_locked('  "CGSSessionScreenIsLocked"=Yes\n') and not screen_is_locked('"IOConsoleLocked"=No')
    assert not screen_is_locked('"CGSSessionScreenIsLocked"=No')
    if sys.platform == "darwin" and shutil.which("cupsfilter") and shutil.which("sips"):
        with tempfile.TemporaryDirectory() as tmp:
            assert korean_png(pathlib.Path(tmp), fixture=False)[:8] == b"\x89PNG\r\n\x1a\n", "rendered Korean PNG"
    secret, body = "s3cret", b'{"type":"message"}'
    sig = "sha256=" + hmac.new(secret.encode(), b"1700000000." + body, hashlib.sha256).hexdigest()
    assert verify_signature(secret, {"X-Agent-Kakao-Timestamp": "1700000000", "X-Agent-Kakao-Signature": sig}, body)
    assert not verify_signature("other", {"X-Agent-Kakao-Timestamp": "1700000000", "X-Agent-Kakao-Signature": sig}, body)
    workflow = (ROOT / ".github" / "workflows" / "tests.yml").read_text("utf-8")
    assert "tests/live" not in workflow and "live_check" not in workflow, "the live suite must never run in CI"
    assert set(MCP_CALLS).isdisjoint(MCP_SKIPPED)
    # the scratch home: owner-only, deleted by default, kept with --keep-home, a named --home never deleted. On
    # Windows mode bits mean nothing; mkdtemp's folder is in the user's own %TEMP%, which only that user can open.
    posix = os.name != "nt"
    with contextlib.redirect_stderr(io.StringIO()):
        for keep in (False, True):
            probe = Suite(parse_args([]))
            probe.home, probe.home_created = new_home(), True
            assert not posix or probe.home.stat().st_mode & 0o777 == 0o700, "the scratch home is not 0700"
            (probe.home / "data").mkdir()
            retire_home(probe, keep)
            assert probe.home.exists() is keep, f"scratch home {'deleted despite' if keep else 'kept without'} --keep-home"
            if keep:
                shutil.rmtree(probe.home)
        with tempfile.TemporaryDirectory() as tmp:
            named = Suite(parse_args([]))
            named.home = safe_home(pathlib.Path(tmp) / "named")
            assert not posix or named.home.stat().st_mode & 0o777 == 0o700, "--home is not 0700"
            retire_home(named, False)
            assert named.home.exists(), "a --home the person named was deleted"
    sys.path.insert(0, str(ROOT))
    from agent_kakao import cli
    mcp_tools = {f"kakao_{n.replace('-', '_')}" for n, spec in cli.COMMANDS.items() if spec[1]}
    assert mcp_tools == set(MCP_CALLS) | set(MCP_SKIPPED), f"MCP plan differs: {sorted(mcp_tools ^ (set(MCP_CALLS) | set(MCP_SKIPPED)))}"
    print(f"live suite self-check ok: {len(STEPS)} steps, {len(rows)} commands/options planned "
          f"({sum(1 for r in rows if r[1] == 'skip')} skipped with a reason), {len(mcp_tools)} MCP tools planned")


def safe_home(path):
    """A --home the person named: empty or made by this suite before, never the real ~/.agent-kakao. It is made
    owner-only (0700) and is never deleted by the suite."""
    real = pathlib.Path(os.path.realpath(os.path.expanduser(path)))
    default = pathlib.Path(os.path.realpath(pathlib.Path.home() / ".agent-kakao"))
    env_home = os.environ.get("AGENT_KAKAO_HOME")
    if real == default or (env_home and real == pathlib.Path(os.path.realpath(env_home))):
        raise SystemExit(f"refusing --home {real}: that is a real agent-kakao home")
    if real.exists() and any(real.iterdir()) and not (real / MARKER).exists():
        raise SystemExit(f"refusing --home {real}: not empty and not made by this suite")
    real.mkdir(mode=0o700, parents=True, exist_ok=True)
    real.chmod(0o700)
    reused = (real / MARKER).exists()
    (real / MARKER).write_text("agent-kakao live suite scratch home\n", "utf-8")
    if reused:  # a fresh run: no send counts, ops, circuit or last-sent message carried over from the last one
        (real / "data" / "state.json").unlink(missing_ok=True)
    return real




def preflight(s):
    args = s.args
    if sys.platform not in ("darwin", "win32"):
        raise SystemExit("the live suite runs on macOS and Windows only")
    if sys.platform == "win32" and not s.self_title:
        raise SystemExit(f"pass --self-title on Windows ({WINDOWS_NO_LIST}, so your own chat cannot be found there)")
    found = shutil.which(args.cli) or (args.cli if os.access(args.cli, os.X_OK) else None)
    s.cli_path = os.path.abspath(found) if found else None  # commands run with the scratch home as cwd
    if not s.cli_path:
        raise SystemExit(f"no agent-kakao at {args.cli}; pass --cli PATH")
    if args.home:
        s.home = safe_home(args.home)
    else:
        s.home, s.home_created = new_home(), True
    s.env = {**os.environ, "AGENT_KAKAO_HOME": str(s.home), "PYTHONUTF8": "1"}
    for key in ("AGENT_KAKAO_WEBHOOK_SECRET", "PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP"):
        s.env.pop(key, None)  # an empty PYTHONPATH entry would run the code of the current folder instead
    for cmd, words in NEEDS.items():
        out = subprocess.run([s.cli_path, cmd, "--help"], capture_output=True, timeout=60, env=s.env, cwd=s.home)
        text = out.stdout.decode("utf-8", "replace")
        lacking = [w for w in words if w not in text]
        if out.returncode or lacking:
            raise SystemExit(f"{s.cli_path} lacks {cmd} {lacking or '(no such command)'}: install the current main "
                             "(python3 -m venv VENV && VENV/bin/pip install -e .) and pass --cli VENV/bin/agent-kakao")
    version = subprocess.run([s.cli_path, "--version"], capture_output=True, timeout=60, env=s.env,
                             cwd=s.home).stdout.decode("utf-8", "replace").strip()
    s.cli_version, s.cli_digest = version, installed_digest(s.cli_path)
    print(f"agent-kakao {version} at {s.cli_path}", file=sys.stderr)
    s.write_config({"send_enabled": True, "rooms": {}, "defaults": dict(SELF_LIMITS)})
    if sys.platform == "win32":
        try:
            why = windows_preflight()  # session lock, KakaoTalk running, its main window there
        except ImportError:
            raise SystemExit("run the suite from an agent-kakao checkout: on Windows it checks the session lock with "
                             "the checkout's agent_kakao/backends/windows.py") from None
        if why:
            raise SystemExit(why)
        rows = None  # no chat-list rows on Windows: the title is the person's, the open-window check below still runs
    else:
        if screen_is_locked():
            raise SystemExit(LOCKED_MESSAGE)
        listing = s.run("rooms", "--folder", "전체")  # switches the folder and back; opens nothing
        if not listing.get("ok"):
            code = (listing.get("error") or {}).get("code")
            raise SystemExit({"screen_locked": LOCKED_MESSAGE, "kakao_not_running": NOT_RUNNING_MESSAGE,
                              "chat_tab_unavailable": NO_MAIN_WINDOW_MESSAGE,
                              }.get(code, f"the chat list could not be read ({code})"))
        rows = listing["data"]["rooms"]
        own = [r for r in rows if r.get("kind") == "self"]
        if not s.self_title:
            if len(own) != 1:
                raise SystemExit(f"found {len(own)} own-chat rows in 전체; pass --self-title")
            s.self_title = own[0]["title"]
        elif sum(1 for r in own if r["title"] == s.self_title) != 1:
            raise SystemExit("--self-title does not match exactly one own-chat (나와의 채팅) row in 전체; nothing was sent")
    check_self_title(rows, s.self_title, s.ok("open-windows"))
    if rows is None:
        print(WINDOWS_TITLE_WARNING + " Going on in 10 s.", file=sys.stderr, flush=True)
        s.notes.append(WINDOWS_TITLE_WARNING)
        time.sleep(10)  # nothing has been sent yet: time to read the warning and stop
    s.ok("add", SELF, s.self_title, "--send")
    if args.download_dir and not s.download_dir().is_dir():
        raise SystemExit(f"--download-dir {s.download_dir()} is not a folder")
    s.probes()
    s.ready = True
    return version


def check_self_title(rows, title, open_windows):
    """Sends find a room by its window first (bridge.hwnd), so the self chat's title must name nothing else: exactly
    one row in 전체 of any kind (a friend saved under your own name would be a second one), and no chat window open
    with it yet, since that window could be the friend's. Raises SystemExit, before anything is sent.
    rows None (Windows, where the chat list cannot be read): only the open-window half; that no other room shares
    the title is the person's to check (docs/LIVE_TESTS.md)."""
    same = 1 if rows is None else sum(1 for r in rows if r.get("title") == title)
    if same != 1:
        raise SystemExit(f"{same} chat-list rows are titled like your own chat (another room has the same name); "
                         "nothing was sent")
    if title in (open_windows or []):
        raise SystemExit("a chat window titled like your own chat is already open; close every KakaoTalk chat window "
                         "with that title and run again (it could be another room of the same name); nothing was sent")


def cleanup(s):
    """Always: stop processes, empty the queue, safe mode off, files off, unsend, restore mute, probe. Every action is guarded on its own, so one failure never skips the rest."""
    s.halt()
    if not s.ready:
        return

    def attempt(label, fn):
        try:
            fn()
        except (Exception, KeyboardInterrupt) as e:  # noqa: BLE001 - cleanup goes on whatever one action raised
            s.leftovers.append(f"{label}: {type(e).__name__}: {e}")
    attempt("queue", s.empty_queue)
    if s.safe_touched or s.config().get("safe_mode"):
        attempt("safe-mode off", lambda: s.ok("safe-mode", "off"))
    if s.config().get("files"):
        attempt("files off", lambda: s.files_switch(False))
    attempt(f"unsend {SELF}", lambda: s.tidy(SELF))
    if left := bool(s.pending[SELF]) + len(s.covered):
        s.leftovers.append(f"{SELF}: {left} of the suite's own messages are still in the chat")
    attempt("restore mute", s.restore_mute)
    if s.mute_original is not None:  # "still" makes the run fail (main)
        s.leftovers.append(f"{SELF}: mute is still not back to how it was; check the own chat's notifications by hand")
    if s.left_files:
        s.leftovers.append(f"{SELF}: up to {s.left_files} file/photo messages stay (agent-kakao unsends text only)")
    if s.left_replies:
        s.leftovers.append(f"{SELF}: {s.left_replies} messages of the reply step stay (agent-kakao never unsends a reply, "
                           "and the message it quotes is no longer the last)")
    try:
        s.probe(SELF)
    except Refused:
        pass
    except (Exception, KeyboardInterrupt) as e:  # noqa: BLE001
        s.leftovers.append(f"composer: {e}")




def failed_assert(e):
    """Where an assert without a message failed: its line in this file and its source, so the report says what was
    expected."""
    here = [f for f in traceback.extract_tb(e.__traceback__) if f.filename == __file__] or traceback.extract_tb(e.__traceback__)
    if not here:
        return "assertion failed"
    f = here[-1]
    return f"assertion failed in {f.name} (line {f.lineno}): {f.line}"


def run_steps(s, args):
    aborted = None
    steps = selected(args, s.previous if args.rerun else None)
    probed = time.monotonic()
    for st, after in zip(steps, steps[1:] + [None]):
        if aborted:
            s.results.append({"step": st["name"], "status": "skip", "reason": "run stopped", "seconds": 0})
            continue
        if session_locked():
            aborted = LOCKED_MESSAGE
            s.results.append({"step": st["name"], "status": "skip", "reason": "screen locked", "seconds": 0})
            print(f"STOP: {aborted}", file=sys.stderr, flush=True)
            continue
        t0 = time.monotonic()
        entry = {"step": st["name"], "kind": st["kind"]}
        try:
            extra = st["fn"](s)
            entry["status"] = "pass"
            if extra:
                entry["details"] = extra
        except Skip as e:
            entry.update(status="skip", reason=str(e))
        except Abort as e:
            entry.update(status="fail", reason=str(e))
            aborted = str(e)
        except (AssertionError, Refused) as e:
            entry.update(status="fail", reason=str(e) or failed_assert(e))
        except Exception as e:  # noqa: BLE001 - one broken step must not end the run without cleanup
            entry.update(status="fail", reason=f"{type(e).__name__}: {e}")
        entry["seconds"] = round(time.monotonic() - t0, 1)
        if entry["status"] == "fail":
            entry["reason"] += key_note(time.monotonic() - t0)
        was = s.previous.get(st["name"], {}).get("status")
        print(f"[{entry['status']:4}] {st['name']:24} {entry['seconds']:6.1f}s  {entry.get('reason', '')}"
              f"{f'  (was {was})' if was else ''}",
              file=sys.stderr, flush=True)
        s.results.append(entry)
        # Between two read steps nothing is typed or sent, so the composer is looked at before the next send step,
        # and after the last step: what cleanup finds does not fail the run.
        if not aborted and not (after and st["kind"] == after["kind"] == "read"):
            try:
                s.probes()
                probed = time.monotonic()
            except Abort as e:
                aborted = str(e) + key_note(time.monotonic() - probed, span="since the last composer check")
                print(f"STOP: {aborted}", file=sys.stderr, flush=True)
    return aborted


def report(s, args, version, aborted, started):
    """The summary, the coverage matrix (from the CLI under test) and the JSON report."""
    try:
        surface = cli_surface(s.cli_path, s.env, s.home) if s.cli_path and s.home else cli_surface()
        rows, missing, _ = coverage_plan(surface)
    except Exception as e:  # noqa: BLE001 - the report never hides the step results
        rows, missing = [], []
        s.notes.append(f"coverage matrix unavailable: {type(e).__name__}: {e}")
    matrix = [{"item": item, "plan": how, "detail": why, "ran": item in s.used} for item, how, why in rows]
    for entry in s.results:
        old = s.previous.get(entry["step"])
        if old:
            entry["previous"] = old.get("status")
            entry["history"] = old.get("history", []) + [
                {k: old.get(k) for k in ("status", "reason", "seconds")} | {"run_id": s.previous_run}]
    if s.previous:  # steps not run again keep their last result, so the report stays the whole picture
        ran = {r["step"] for r in s.results}
        s.results += [{**old, "carried": True} for name, old in s.previous.items() if name not in ran]
    counts = {k: sum(1 for r in s.results if r["status"] == k and not r.get("carried")) for k in ("pass", "fail", "skip")}
    print(f"\n{counts['pass']} passed, {counts['fail']} failed, {counts['skip']} skipped in "
          f"{time.monotonic() - started:.0f}s"
          f"{f'; STOPPED: {aborted}' if aborted else ''}", file=sys.stderr)
    print("\ncoverage (command/option -> step, or skip reason; * = ran this time):", file=sys.stderr)
    for m in matrix:
        print(f"  {'*' if m['ran'] else ' '} {m['item']:32} {m['plan']:4} {m['detail']}", file=sys.stderr)
    if missing:
        print(f"NOT PLANNED: {', '.join(missing)}", file=sys.stderr)
    for note in s.notes:
        print(f"NOTE: {note}", file=sys.stderr)
    for left in s.leftovers:
        print(f"LEFT: {left}", file=sys.stderr)
    data = {"version": version, "digest": s.cli_digest, "run_id": s.run_id, "platform": sys.platform, "seconds": round(time.monotonic() - started),
            "aborted": aborted, "no_send": args.no_send, "steps": s.results,
            "leftovers": s.leftovers, "notes": s.notes, "coverage": matrix, "not_planned": missing,
            "mcp_tools_called": sorted(s.mcp_called), "home": str(s.home) if s.home else None,
            "redacted": "room titles and others' messages are left out"}
    if args.json:
        pathlib.Path(args.json).write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf-8")
    return counts


def retire_home(s, keep):
    """The end of the scratch home. One this run created (new_home) is deleted, since it holds chat logs and
    screenshots; --keep-home, or a --home the person gave, is left in place and its path printed. Never moved."""
    if s.home is None:
        return None
    if keep or not s.home_created:
        print(f"scratch home kept: {s.home} (mode 0700; holds chat logs and screenshots)", file=sys.stderr)
        return s.home
    try:
        shutil.rmtree(s.home)  # a folder mkdtemp made for this run, never a path the person named
    except OSError as e:
        print(f"scratch home {s.home} could not be deleted ({e}); delete it yourself", file=sys.stderr)
        return s.home
    print("scratch home deleted (pass --keep-home to keep it)", file=sys.stderr)
    return None


def new_home():
    """A fresh scratch home from tempfile.mkdtemp: owner-only (0700), in the per-user temp folder on macOS."""
    home = pathlib.Path(tempfile.mkdtemp(prefix="agent-kakao-live-"))
    (home / MARKER).write_text("agent-kakao live suite scratch home\n", "utf-8")
    return home




def main(argv=None):
    args = parse_args(argv)
    if args.list:
        for st in STEPS:
            print(f"{st['name']:24} {st['kind']:7} {', '.join(st['covers'])}")
        return 0
    if args.self_check:
        self_check()
        return 0
    if os.environ.get("AGENT_KAKAO_LIVE") != "1":
        print("refusing: set AGENT_KAKAO_LIVE=1 to run against the real KakaoTalk (see docs/LIVE_TESTS.md)", file=sys.stderr)
        return 2

    def terminate(signum, frame):
        raise KeyboardInterrupt
    for name in ("SIGTERM", "SIGHUP", "SIGBREAK"):  # a closed terminal, or Ctrl+Break on Windows, stops the run as
        if hasattr(signal, name):                  # cleanly as Ctrl+C (SIGHUP is POSIX only, SIGBREAK Windows only)
            signal.signal(getattr(signal, name), terminate)
    s = Suite(args)
    started = time.monotonic()
    version, aborted, counts = None, None, None
    try:
        try:
            version = preflight(s)
            aborted = run_steps(s, args)
        except KeyboardInterrupt:
            aborted = "interrupted"
        except Abort as e:
            aborted = str(e)
        except SystemExit as e:
            aborted = str(e.code)
            print(aborted, file=sys.stderr)
        except Exception as e:  # noqa: BLE001 - whatever happens, cleanup below still runs
            aborted = f"{type(e).__name__}: {e}"
    finally:
        try:
            cleanup(s)
        except BaseException as e:  # noqa: BLE001 - even an interrupted cleanup lets the report out
            s.leftovers.append(f"cleanup stopped: {type(e).__name__}: {e}")
        try:
            counts = report(s, args, version, aborted, started)
        except Exception as e:  # noqa: BLE001
            print(f"report failed: {type(e).__name__}: {e}", file=sys.stderr)
        retire_home(s, args.keep_home)
    if counts is None:
        return 1
    return 1 if counts["fail"] or aborted or any("still" in x for x in s.leftovers) else 0




if __name__ == "__main__":
    sys.exit(main())
