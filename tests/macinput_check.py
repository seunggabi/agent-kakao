"""Run: python tests/macinput_check.py. The guarded click on fake elements, a fake hit-test and a recording post.
Runs on every OS, loads no framework for the click tests and never posts an event: the real loaders fail loudly. On
macOS only, two read-only calls run for real: the pointer position and a hit-test at it."""
import ast
import math
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# Importing loads no framework, on every OS: CDLL is broken in a fresh interpreter and the module still imports.
lazy = subprocess.run([sys.executable, "-c", (
    "import ctypes\n"
    "def boom(*a, **k): raise AssertionError('framework loaded at import')\n"
    "ctypes.CDLL = boom\n"
    "import agent_kakao.backends.macinput as mi, agent_kakao.backends.ax as ax\n"
    "assert mi._I is None and ax._L is None\n")], cwd=ROOT, capture_output=True, text=True)
assert lazy.returncode == 0, lazy.stderr

from agent_kakao.backends import ax  # noqa: E402
from agent_kakao.backends import macinput as mi  # noqa: E402
from agent_kakao.errors import KakaoError  # noqa: E402

# The source: mouse only, nothing typed, nothing copied, no policy imports, exactly one down and one up posted.
SRC = (ROOT / "agent_kakao/backends/macinput.py").read_text("utf-8")
for word in ("CGEventCreateKeyboardEvent", "Keyboard", "KeyDown", "KeyUp", "Pasteboard", "pasteboard", "pbcopy",
             "pbpaste", "clipboard", "osascript", "CGEventPostToPid"):
    assert word not in SRC, f"macinput mentions {word}"
assert SRC.count("L.CG.CGEventPost(") == 2, "post_click posts exactly one down and one up"
found = set()
for node in ast.walk(ast.parse(SRC)):
    if isinstance(node, ast.ImportFrom):
        found.add("." * node.level + (node.module or ""))
        if node.level:
            found |= {"." * node.level + (node.module or "") + ("." if node.module else "") + a.name for a in node.names}
assert not found & {"..bridge", "..cli", "..core", "..win32"}, found

reached = []


def forbidden(*a, **k):
    reached.append(a)
    raise AssertionError("a test reached the real system")


real_mi_lib, real_ax_lib = mi._lib, ax._lib
mi._lib = ax._lib = forbidden  # post_click, move_cursor, cursor and element_at all go through these


class Fake:
    """Duck-typed ax.Element: attr(), frame, pid and CFEqual-like equality by key, so a fresh copy of the same UI
    element (what a hit-test returns) equals the original."""

    def __init__(self, key, pid=10, frame=None, parent=None, **attrs):
        self.key, self._pid, self.frame, self.attrs = key, pid, frame, dict(attrs, AXParent=parent)

    def attr(self, name, default=None, lenient=False):
        value = self.attrs.get(name)
        return default if value is None else value

    @property
    def pid(self):
        if self._pid is None:
            raise ax.AXFailure(ax.INVALID, "pid")
        return self._pid

    def copy(self):
        return Fake(self.key, self._pid, self.frame, self.attrs["AXParent"],
                    **{k: v for k, v in self.attrs.items() if k != "AXParent"})

    def __eq__(self, other):
        return isinstance(other, Fake) and other.key == self.key

    def __hash__(self):
        return hash(self.key)


def world():
    win = Fake("win", frame=(100.0, 100.0, 400.0, 600.0))
    app = Fake("app", AXFrontmost=True, AXFocusedWindow=win.copy())
    table = Fake("table", frame=(100.0, 150.0, 400.0, 500.0), parent=win)
    cell = Fake("cell", frame=(110.0, 500.0, 380.0, 80.0), parent=table)
    strip = Fake("strip", frame=(120.0, 550.0, 360.0, 20.0), parent=cell)
    label = Fake("label", frame=(130.0, 552.0, 40.0, 16.0), parent=strip)
    sibling = Fake("cell2", frame=(110.0, 580.0, 380.0, 80.0), parent=table)
    return app, win, cell, strip, label, sibling


class Run:
    """click_element with every effect recorded; hits is the list of elements the hit-test returns in turn."""

    def __init__(self, hits, locked=False, pointer=(5.0, 6.0), post_error=None, restore_error=None, cursor_error=None,
                 displayed=True):
        self.hits, self.calls, self.posts, self.restores = list(hits), [], [], []
        self.displayed = displayed
        self.is_locked, self.pointer = locked, pointer
        self.post_error, self.restore_error, self.cursor_error = post_error, restore_error, cursor_error

    def hit(self, x, y):
        self.calls.append((x, y))
        return self.hits.pop(0) if len(self.hits) > 1 else self.hits[0]

    def post(self, x, y):
        self.posts.append((x, y))
        if self.post_error:
            raise self.post_error

    def cursor(self):
        if self.cursor_error:
            raise self.cursor_error
        return self.pointer

    def restore(self, x, y):
        self.restores.append((x, y))
        if self.restore_error:
            raise self.restore_error

    def shown(self, x, y):
        return self.displayed

    def click(self, app, win, element):
        return mi.click_element(app, win, element, locked=lambda: self.is_locked, hit=self.hit, post=self.post,
                                cursor_now=self.cursor, restore=self.restore, shown=self.shown)


def refused(code, app, win, element, run):
    try:
        run.click(app, win, element)
    except KakaoError as e:
        assert e.code == code, (code, e.code, str(e))
    else:
        raise AssertionError(f"expected {code}")
    assert run.posts == [] and run.restores == [], (code, run.posts, run.restores)


# Happy path: one click at the exact centre, two hit-tests (check and re-check), the pointer goes back.
app, win, cell, strip, label, sibling = world()
run = Run([strip.copy()])
assert run.click(app, win, strip) == (300.0, 560.0)
assert run.posts == [(300.0, 560.0)] and run.restores == [(5.0, 6.0)], (run.posts, run.restores)
assert run.calls == [(300.0, 560.0), (300.0, 560.0)], run.calls

# A descendant of the target under the point is the target (the strip's label); deep but bounded chains.
run = Run([label.copy()])
assert run.click(app, win, strip) == (300.0, 560.0) and len(run.posts) == 1
deep = strip
for i in range(mi.PARENT_DEPTH):
    deep = Fake(f"d{i}", parent=deep)
run = Run([deep])
assert run.click(app, win, strip) and len(run.posts) == 1, "PARENT_DEPTH levels below the target still count"
refused("click_blocked", app, win, strip, Run([Fake("too-deep", parent=deep)]))

# Each refusal posts nothing and leaves the pointer alone.
refused("screen_locked", app, win, strip, Run([strip.copy()], locked=True))
for front in (False, None, 1, "true"):
    a = Fake("app", AXFrontmost=front, AXFocusedWindow=win.copy())
    refused("focus_failed", a, win, strip, Run([strip.copy()]))
refused("focus_failed", Fake("app", AXFrontmost=True, AXFocusedWindow=Fake("other-win")), win, strip, Run([strip.copy()]))
refused("focus_failed", Fake("app", AXFrontmost=True), win, strip, Run([strip.copy()]))
for frame in (None, (1, 2), (120.0, 550.0, 0.0, 20.0), (120.0, 550.0, 360.0, -1.0), (math.nan, 550.0, 360.0, 20.0),
              (120.0, math.inf, 360.0, 20.0), (True, 550.0, 360.0, 20.0), ("120", 550.0, 360.0, 20.0)):
    refused("control_not_found", app, win, Fake("strip", frame=frame, parent=cell), Run([strip.copy()]))
for frame in (None, (100.0, 100.0, 0.0, 600.0), (math.nan, 100.0, 400.0, 600.0)):
    w = Fake("win", frame=frame)
    refused("control_not_found", Fake("app", AXFrontmost=True, AXFocusedWindow=w), w, strip, Run([strip.copy()]))
for frame in ((90.0, 550.0, 360.0, 20.0), (120.0, 690.0, 360.0, 20.0), (120.0, 550.0, 400.0, 20.0),
              (120.0, 50.0, 360.0, 20.0), (-5000.0, -5000.0, 10.0, 10.0)):
    refused("control_not_found", app, win, Fake("strip", frame=frame, parent=cell), Run([strip.copy()]))
run = Run([strip.copy()], displayed=False)  # the window sits off every display (a detached monitor)
refused("control_not_found", app, win, strip, run)
assert run.calls == [], "no hit-test off the displays"
refused("click_blocked", app, win, strip, Run([Fake("strip", pid=99, parent=cell)]))  # equal-looking, other app
refused("click_blocked", app, win, strip, Run([Fake("menu", pid=77)]))  # another app's window or menu on top
refused("click_blocked", app, win, strip, Run([sibling.copy()]))  # a different cell of KakaoTalk
refused("click_blocked", app, win, strip, Run([cell.copy()]))  # an ancestor is not the target
refused("click_blocked", app, win, strip, Run([Fake("app-el")]))
refused("click_blocked", app, win, strip, Run([None]))
refused("click_blocked", app, win, strip, Run([Fake("stale", pid=None)]))  # hit element vanished: AXFailure
run = Run([strip.copy(), sibling.copy()])  # passes the first check, then the row under the point changes
refused("click_blocked", app, win, strip, run)
assert len(run.calls) == 2, run.calls
run = Run([strip.copy(), None])
refused("click_blocked", app, win, strip, run)
refused("click_blocked", app, win, strip, Run([strip.copy()], cursor_error=RuntimeError("no event")))


class Flips:
    """True on the given calls (0-based) only, so a state change between the check and the re-check shows."""

    def __init__(self, on):
        self.n, self.on = 0, on

    def __call__(self):
        self.n += 1
        return self.n - 1 in self.on


# State changes between the first check and the re-check: lock, losing the front.
run = Run([strip.copy()])
try:
    mi.click_element(app, win, strip, locked=Flips({1}), hit=run.hit, post=run.post, cursor_now=run.cursor,
                     restore=run.restore, shown=run.shown)
    raise AssertionError("a lock before the re-check must refuse")
except KakaoError as e:
    assert e.code == "screen_locked" and run.posts == [] and run.restores == [], e.code


class Front(Fake):
    def __init__(self, win, flips):
        super().__init__("app", AXFocusedWindow=win.copy())
        self.flips = flips

    def attr(self, name, default=None, lenient=False):
        return (not self.flips()) if name == "AXFrontmost" else super().attr(name, default)


refused("focus_failed", Front(win, Flips({1})), win, strip, Run([strip.copy()]))


class Stale(Fake):
    @property
    def frame(self):
        raise ax.AXFailure(ax.CANNOT_COMPLETE, "AXPosition")

    @frame.setter
    def frame(self, value):
        pass


refused("control_not_found", app, win, Stale("strip", parent=cell), Run([strip.copy()]))

# After the post nothing propagates, the pointer is restored, and there is no second attempt.
run = Run([strip.copy()], post_error=RuntimeError("post failed"))
assert run.click(app, win, strip) == (300.0, 560.0)
assert run.posts == [(300.0, 560.0)] and run.restores == [(5.0, 6.0)], (run.posts, run.restores)
run = Run([strip.copy()], post_error=KeyboardInterrupt())  # even then the pointer goes back first
try:
    run.click(app, win, strip)
except KeyboardInterrupt:
    pass
assert run.posts == [(300.0, 560.0)] and run.restores == [(5.0, 6.0)], (run.posts, run.restores)
run = Run([strip.copy()], restore_error=RuntimeError("warp failed"))
assert run.click(app, win, strip) == (300.0, 560.0) and len(run.posts) == 1 and len(run.restores) == 1

assert reached == [], f"a test reached the real system: {reached}"
mi._lib, ax._lib = real_mi_lib, real_ax_lib

if sys.platform != "darwin":
    for fn, args in ((mi.cursor, ()), (mi.element_at, (0, 0)), (mi.on_display, (0, 0))):
        try:
            fn(*args)
            raise AssertionError(f"{fn.__name__} must refuse off macOS")
        except KakaoError as e:
            assert e.code == "unsupported_platform", e.code
else:
    # Read-only and real: where the pointer is, and what is under it. Nothing is moved, clicked or read from the
    # element (not even its role: it may belong to any app, KakaoTalk included); it is only type-checked and closed.
    x, y = mi.cursor()
    assert all(isinstance(v, float) and math.isfinite(v) for v in (x, y)), (x, y)
    under = mi.element_at(x, y)
    assert under is None or isinstance(under, ax.Element), type(under)
    if under is not None:
        under.close()
    assert mi.on_display(x, y) is True and mi.on_display(-1e7, -1e7) is False
print("agent-kakao macinput check ok")
