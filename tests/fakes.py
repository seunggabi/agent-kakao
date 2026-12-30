"""Shared stand-ins for the *_check.py scripts: a fake KakaoTalk window, a fake clock, and tripwires so no check can
reach the real KakaoTalk, a real approval dialog, or the user's real ~/.agent-kakao.

Import this module before anything from agent_kakao: HOME, CONFIG and DATA are fixed when agent_kakao is imported.
"""
import contextlib
import io
import json
import os
import pathlib
import sys
import tempfile

_HOME_DIR = tempfile.TemporaryDirectory(prefix="agent-kakao-test-home-", ignore_cleanup_errors=True)  # removed when the process exits
_HOME = _HOME_DIR.name
os.environ["AGENT_KAKAO_HOME"] = _HOME

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from agent_kakao import backends, bridge as _bridge  # noqa: E402
from agent_kakao.core import Bridge, KakaoError  # noqa: E402

assert str(_bridge.HOME) == _HOME, "agent_kakao was imported before tests/fakes.py"


def _no_backend():
    raise AssertionError("a check tried to create the real KakaoTalk backend")


def _no_dialog(title, text):
    raise AssertionError("a check tried to open the real approval dialog")


backends.pick = _no_backend
backends.approve_dialog = _no_dialog
# Bridge bound the real dialog as a default argument when it was defined; swap that default too.
_defaults = list(Bridge.__init__.__defaults__)
_defaults[Bridge.__init__.__code__.co_varnames.index("approve") - 1] = _no_dialog  # every argument after self has a default
Bridge.__init__.__defaults__ = tuple(_defaults)
assert Bridge().approve is _no_dialog
backends.health = lambda tested=(): [("fake_backend", True, "")]


class FakeWin:
    """One chat window per title. lines is what a copy of the open room gives back."""
    own_sender = None  # like Windows: our name is learned from the first verified send

    def __init__(self, title="방"):
        self.title, self.lines, self.sent, self.files_sent = title, [], [], []
        self.reply, self.draft, self.is_locked = None, False, False
        self.openable, self.older, self.closed, self.calls = set(), [], [], []
        self.extra_windows = {}
        self.version = "26.10.0"

    def locked(self):
        return self.is_locked

    def chat_windows(self):
        out = {self.title: [1]} if self.title else {}
        return {**out, **self.extra_windows}

    def open_room(self, title):
        self.calls.append(("open_room", title))
        if title in self.openable:
            self.title = title
            return 1
        raise KakaoError("room_not_found")

    def check_input(self, hwnd):
        if self.draft:
            raise KakaoError("input_not_empty")

    def read_raw(self, hwnd):
        return "\n".join(self.lines)

    def read_all(self, hwnd):
        return "\n".join(self.older + self.lines)

    def close_window(self, hwnd):
        self.closed.append(hwnd)

    def send_text(self, hwnd, text):
        self.sent.append(text)
        self.lines.append(f"[나] [10:00] {text}")
        if self.reply:
            self.lines.append(f"[상대] [10:00] {self.reply}")

    REACTIONS = ("heart", "like", "check", "smile", "wow", "sad")  # like macOS; a backend without reactions has ()

    def reply_text(self, hwnd, target, text):
        self.calls.append(("reply_text", target, text))
        self.send_text(hwnd, text)

    def react(self, hwnd, target, kind):
        self.calls.append(("react", target, kind))
        return {"verified": True}

    def send_file(self, hwnd, path):
        self.files_sent.append(path)
        self.lines.append(f"[나] [10:00] 파일: {pathlib.Path(path).name}")

    def edit_last(self, hwnd, original, text):
        self.calls.append(("edit_last", original, text))
        self.lines[-1] = self.lines[-1][: -len(original)] + text

    def unsend_last(self, hwnd, everyone, expected=None):
        self.calls.append(("unsend_last", everyone, expected))
        self.lines.pop()

    def open_full(self, hwnd):
        return self.full_text

    def window_capture(self, hwnd):
        return 2, 1, bytes(8)  # raw BGRA, two black pixels

    def newest_photo(self, hwnd):
        return 3, 3, b"\x89PNG\r\n\x1a\n" + b"fake"

    def kakao_version(self):
        return self.version

    def kakao_exe(self):
        return None  # Windows doctor: "not running", so it never runs PowerShell on a real KakaoTalk.exe

    def unread_rooms(self, limit):
        self.calls.append(("unread_rooms", limit))
        return {"rooms": [{"title": "방", "unread": 2}, {"title": "모르는 방", "unread": 1}], "channels": 1}

    def channel_rooms(self, limit):
        self.calls.append(("channel_rooms", limit))
        return [{"title": "채널", "ads": 0.5, "last": "(광고) 쿠폰"}]

    def list_action(self, title, action, confirm=None, auto=False):
        self.calls.append(("list_action", title, action, auto))
        if confirm and action in ("leave", "hide") and not confirm("group"):
            return {"done": False, "reason": "not_approved"}
        if action == "leave" and getattr(self, "backup", None):
            self.backup(title, "\n".join(self.lines))
        return {"done": True, "action": action}

    def leave_channel(self, title, confirm, auto=False):
        self.calls.append(("leave_channel", title, auto))
        if not confirm("channel"):
            return {"left": False}
        self.backup(title, "")
        return {"left": True}

    def leave_channels(self, wanted=None, keep=(), limit=30):
        self.calls.append(("leave_channels", wanted, keep, limit))
        return {"left": []}

    def leave_old_channels(self, cutoff, keep=(), limit=40, unknown="stop", preview=False):
        self.calls.append(("leave_old_channels", keep, limit, unknown, preview))
        return {"left": [], "preview": preview}


class SignalWin(FakeWin):
    """Chat windows by handle, each with its own lines, and a scripted stand-in for Win32.attention(): inside it,
    wait() moves the fake clock to the next scripted moment within its timeout and returns the handles that flash
    then. Only wait() and a read that takes time (read_takes) move the clock during an on-signal watch."""

    def __init__(self, windows):
        super().__init__(title=None)
        self.windows = dict(windows)                              # hwnd -> title: the open chat windows
        self.room_lines = {hwnd: [] for hwnd in windows}          # hwnd -> what a copy of that window gives back
        self.reads, self.attempts, self.waits = [], [], []        # (clock time, hwnd) of reads that worked / were tried
        self.read_error = {}                                      # hwnd -> the exception read_raw raises
        self.read_takes = 0                                       # seconds one read takes (the UI lock, the copy)
        self.attached = self.detached = 0
        self.attach_error = None
        self.script, self.clock = [], None                        # signal_room() gives it the Bridge's clock
        self.idle = (None, 0)                                     # (clock, how many waits in a row ended there empty)

    def at(self, when, action=None, flashing=()):
        """When the clock reaches `when`: run action(), and let wait() return the handles in `flashing`."""
        self.script.append((when, len(self.script), action, list(flashing)))
        self.script.sort(key=lambda item: item[:2])

    def flash(self, when, hwnd, times=1, every=1.06):
        for i in range(times):
            self.at(when + i * every, flashing=[hwnd])

    def chat_windows(self):
        found = {}
        for hwnd, title in self.windows.items():
            found.setdefault(title, []).append(hwnd)
        return found

    def read_raw(self, hwnd):
        self.attempts.append((self.clock.t, hwnd))
        self.clock.t += self.read_takes
        if hwnd in self.read_error:
            raise self.read_error[hwnd]
        self.reads.append((self.clock.t, hwnd))
        return "\n".join(self.room_lines[hwnd])

    @contextlib.contextmanager
    def attention(self):
        if self.attach_error:
            raise self.attach_error
        self.attached += 1
        try:
            yield self
        finally:
            self.detached += 1

    def wait(self, seconds):
        self.waits.append(seconds)
        end, flashing = self.clock.t + seconds, []
        # Everything that is already overdue (it came while a read took time) comes out at once, as from the real queue.
        while self.script and self.script[0][0] <= end and (not flashing or self.script[0][0] <= self.clock.t):
            when = self.script[0][0]
            self.clock.t = max(self.clock.t, when)
            while self.script and self.script[0][0] == when:
                _, _, action, handles = self.script.pop(0)
                if action:
                    action()
                flashing += [hwnd for hwnd in handles if hwnd not in flashing]
        if not flashing:
            self.clock.t = max(self.clock.t, end)
        self.idle = (self.clock.t, self.idle[1] + 1 if not flashing and self.idle[0] == self.clock.t else 0)
        assert self.idle[1] < 50, "the watch loop is spinning: wait() came back 50 times in a row with no time passing"
        return flashing


class Clock:
    """Time stands still unless a check or a sleep moves it."""

    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


class Ctx:
    def __init__(self, b, win, clock, asked, tmp):
        self.b, self.win, self.clock, self.asked, self.tmp = b, win, clock, asked, pathlib.Path(tmp)

    def config(self, **changes):
        """Change top-level config keys in place (None deletes the key)."""
        cfg = json.loads(self.b.config_path.read_text("utf-8"))
        for k, v in changes.items():
            if v is None:
                cfg.pop(k, None)
            else:
                cfg[k] = v
        self.b.config_path.write_text(json.dumps(cfg, ensure_ascii=False), "utf-8")

    def state(self):
        return self.b.state()


def make(tmp, rooms, send_enabled=True, approve=True, defaults=None, win=None, **top):
    """A Bridge on a temp config and data folder, a fake window and a fake clock. Every limit is off by default
    except what the check turns on, so a check sees exactly the gate it is about."""
    cfg = pathlib.Path(tmp) / "config.json"
    body = {"send_enabled": send_enabled, "defaults": {"min_interval_s": 0, "max_per_minute": 100, **(defaults or {})},
            "rooms": rooms, **top}
    cfg.write_text(json.dumps(body, ensure_ascii=False), "utf-8")
    clock, win, asked = Clock(), win or FakeWin(), []
    answer = approve if callable(approve) else (lambda t, x: approve)

    def ask(t, x):
        asked.append((t, x))
        return answer(t, x)
    b = Bridge(win=win, approve=ask, data=pathlib.Path(tmp) / "d", config=cfg, now=clock, sleep=clock.sleep)
    return Ctx(b, win, clock, asked, tmp)


def code(fn):
    """The KakaoError code fn raises; anything else, or no error, fails the check."""
    try:
        fn()
    except KakaoError as e:
        return e.code
    raise AssertionError("expected KakaoError")


@contextlib.contextmanager
def room(rooms, **kw):
    with tempfile.TemporaryDirectory() as tmp:
        yield make(tmp, rooms, **kw)


@contextlib.contextmanager
def signal_room(rooms, windows, **kw):
    """room() on a SignalWin that shares the Bridge's fake clock."""
    with room(rooms, win=SignalWin(windows), **kw) as c:
        c.win.clock = c.clock
        yield c


def capture(fn, stdin=""):
    """Run fn with stdin and stdout swapped for byte buffers (main and serve_mcp call reconfigure on them).
    Returns (exit code or None, stdout text)."""
    old_in, old_out = sys.stdin, sys.stdout
    sys.stdin = io.TextIOWrapper(io.BytesIO(stdin.encode("utf-8")), encoding="utf-8")
    out = sys.stdout = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")
    exit_code = None
    try:
        fn()
    except SystemExit as e:
        exit_code = e.code
    finally:
        sys.stdin, sys.stdout = old_in, old_out
    out.flush()
    out.seek(0)
    return exit_code, out.read()


def json_values(text):
    """Every JSON value printed one after another (event lines, then the indented envelope)."""
    decoder, values, i = json.JSONDecoder(), [], 0
    while True:
        while i < len(text) and text[i].isspace():
            i += 1
        if i >= len(text):
            return values
        value, i = decoder.raw_decode(text, i)
        values.append(value)


ROOM = {"title": "방", "send": True}


def run_all(namespace, label):
    """Run every test_* function in the order it was defined; one failure stops the script with its name."""
    tests = [(name, fn) for name, fn in namespace.items() if name.startswith("test_") and callable(fn)]
    for name, fn in tests:
        try:
            fn()
        except BaseException:
            print(f"FAILED: {label} {name}", file=sys.stderr)
            raise
    print(f"agent-kakao {label} check ok ({len(tests)} checks)")
