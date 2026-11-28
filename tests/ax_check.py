"""Run: python tests/ax_check.py. CF marshalling, AX error mapping and the macOS probe's redaction and row collapsing.
Needs no Accessibility grant and never touches KakaoTalk: the probe runs on small fake elements."""
import ast
import os
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if sys.platform != "darwin":
    print("agent-kakao ax check skipped: macOS only")
    sys.exit(0)

# Importing loads no framework: CDLL is broken in a fresh interpreter and both modules still import.
lazy = subprocess.run([sys.executable, "-c", (
    "import ctypes\n"
    "def boom(*a, **k): raise AssertionError('framework loaded at import')\n"
    "ctypes.CDLL = boom\n"
    "import agent_kakao.backends.ax as ax, agent_kakao.backends.macos_probe\n"
    "assert ax._L is None\n")], cwd=ROOT, capture_output=True, text=True)
assert lazy.returncode == 0, lazy.stderr

from agent_kakao.backends import ax  # noqa: E402
from agent_kakao.backends import macos_probe as mp  # noqa: E402
from agent_kakao.errors import KakaoError  # noqa: E402

# Read-only probe, no event posting or clipboard anywhere; neither module knows policy or the CLI.
PROBE_SRC = (ROOT / "agent_kakao/backends/macos_probe.py").read_text("utf-8")
AX_SRC = (ROOT / "agent_kakao/backends/ax.py").read_text("utf-8")
mutating = [n.attr for n in ast.walk(ast.parse(PROBE_SRC)) if isinstance(n, ast.Attribute) and n.attr in ("perform", "set")]
assert not mutating, f"the probe must not mutate: {mutating}"
for word in ("CGEvent", "Pasteboard", "pbcopy", "pbpaste", "osascript", "PerformAction", "SetAttributeValue"):
    assert word not in PROBE_SRC, f"probe mentions {word}"
for word in ("CGEvent", "Pasteboard", "pbcopy", "pbpaste", "osascript"):
    assert word not in AX_SRC, f"ax mentions {word}"
for src in (PROBE_SRC, AX_SRC):
    found = set()
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.ImportFrom):
            found.add("." * node.level + (node.module or ""))
    assert not found & {"..bridge", "..cli", "..core", "..win32"}, found

# CF round trips; each created ref is released once.
L = ax._lib()
for value in ["", "전송", "한글 😀 emoji \x00 nul", "a" * 5000, 0, -2 ** 40, 2 ** 62, 1.5, -0.25, True, False,
              [], [1, "둘", [3.0, [True, "😀"]]], {"키": [1, {"n": False}]}, ("t", 1)]:
    ref = ax._cf(value)
    back = ax._py(ref)
    ax._release(ref)
    expect = list(value) if isinstance(value, tuple) else value
    assert back == expect and type(back) is type(expect), (value, back)
try:
    ax._cf(object())
    raise AssertionError("an unknown type must not convert")
except TypeError:
    pass

# Converting does not consume or leak: the retain count stays put across many reads.
arr = ax._cf(["x", "y", 3])
first = ax._py(L.CF.CFArrayGetValueAtIndex(arr, 0))
before = L.CF.CFGetRetainCount(arr)
for _ in range(500):
    ax._py(arr)
assert L.CF.CFGetRetainCount(arr) == before and first == "x"
ax._release(arr)

# AXValue structs, built without any grant.
for kind, nums, expect in ((ax.POINT, (1.5, -2), (1.5, -2.0)), (ax.SIZE, (30, 40), (30.0, 40.0)),
                           (ax.RECT, (1, 2, 3, 4), (1.0, 2.0, 3.0, 4.0)), (ax.RANGE, (5, 6), (5, 6))):
    ref = ax._axvalue(kind, *nums)
    assert ref and ax._py(ref) == expect, (kind, ax._py(ref))
    ax._release(ref)

# An unconverted CF type keeps only its type name.
opaque = ax.Opaque("CFURL")
assert repr(opaque) == "<CFURL>" and mp.redact(opaque) == "<CFURL>"

# AXError mapping.
assert ax.ERRORS[-25212] == "NoValue" and ax.ERRORS[-25211] == "APIDisabled" and len(ax.ERRORS) == 16
fail = ax.AXFailure(-25202, "AXRole")
assert fail.stale and fail.code == -25202 and "InvalidUIElement" in str(fail)
assert not ax.AXFailure(-25206, "AXPress").stale
ax._check(0, "ok")
for code, expect in ((-25211, "no_accessibility"), (-25205, "AXFailure"), (-25202, "AXFailure"),
                     (-25204, "AXFailure" if ax.trusted() else "no_accessibility")):
    try:
        ax._check(code, "x")
        raise AssertionError(f"{code} must raise")
    except KakaoError as e:
        assert expect == e.code, (code, e.code)
    except ax.AXFailure as e:
        assert expect == "AXFailure" and e.code == code, code

# Platform helpers that need no grant.
assert isinstance(ax.trusted(), bool) and isinstance(ax.screen_locked(), bool)
assert ax.pid_of("com.example.agent-kakao.nothing") is None
assert ax.pid_of("bad id; rm") is None and ax.pid_of("") is None

# An Element owns one retain: values taken out of an array are retained, close() is idempotent.
app_ref = L.AS.AXUIElementCreateApplication(os.getpid())
items = (ax.P * 1)(app_ref)
arr = L.CF.CFArrayCreate(None, items, 1, L.array_cb)
base = L.CF.CFGetRetainCount(app_ref)
[el] = ax._py(arr)
assert isinstance(el, ax.Element) and L.CF.CFGetRetainCount(app_ref) == base + 1
el.close()
el.close()
assert L.CF.CFGetRetainCount(app_ref) == base
ax._release(arr)
with ax.Element(L.CF.CFRetain(app_ref)) as again:
    assert again == ax.Element(L.CF.CFRetain(app_ref)) and hash(again)
if not ax.trusted():
    try:
        ax.Element.app(os.getpid())
        raise AssertionError("an untrusted process cannot open an app")
    except KakaoError as e:
        assert e.code == "no_accessibility"
ax._release(app_ref)

# Redaction: personal-looking strings never pass.
R = mp.redact
for secret in ("홍길동", "김철수님", "엄마", "Alice Kim", "내일 3시에 봐요", "010-1234-5678", "user@example.com",
               "https://example.com/x", "가족방 (5)", "😀", "회의록\n두 번째 줄", "전송 ", " 전송", "전송완료", "프로젝트 A",
               "Re: 견적서", "send"):
    for field in ("AXTitle", "AXValue", "AXDescription", "AXHelp", "AXPlaceholderValue", "AXRoleDescription"):
        out = R(secret, "AXStaticText", field)
        assert out.startswith("[") and secret.strip() not in out, (secret, field, out)
    assert R(secret, "AXMenuItem", "AXTitle") == R(secret, "AXStaticText", "AXTitle"), "menus are shapes without --menus"
assert R("회의록\n두 번째 줄") == "[text len=10 lines=2]"
for word in ("전송", "안읽음", "채널", "알림 끄기", "상단 고정", "Send", "Mark as Read", "버튼", "텍스트 영역", "button"):
    assert R(word, "AXButton", "AXTitle") == f'"{word}"', word
assert all(not any(ch.isdigit() for ch in w) for w in mp.ALLOW), "no allowlisted word carries digits"
assert R("오후 2:01") == "[time len=7 lines=1]" and R("오전 11:59") == "[time len=8 lines=1]" and R("14:05").startswith("[time")
assert R("2:01 PM").startswith("[time") and R("오후 2:01 홍길동").startswith("[text")
assert R("2026년 11월 29일 토요일").startswith("[date") and R("11월 27일").startswith("[date")
assert R("2026. 11. 29.").startswith("[date") and R("2026-11-29").startswith("[date")
assert R("300+") == "[number len=4 lines=1]" and R("1,234").startswith("[number") and R("5").startswith("[number")
assert R("") == "[empty len=0 lines=1]" and R("   ").startswith("[empty")
assert R(5) == "number" and R(2.5) == "number" and R(True) == "bool" and R(None) == "none" and R((1.0, 2.0)) == "tuple"
assert R(["홍길동"]) == "list" and R({"홍길동": 1}) == "dict"

# Identifiers, roles, subroles: raw when ASCII without 5+ digit runs.
assert R("_NS:1085", field="AXIdentifier") == "_NS:1085" and R("chatInput", field="AXIdentifier") == "chatInput"
assert R("room_1234", field="AXIdentifier") == "room_1234"
assert R("room_123456789", field="AXIdentifier") == "[id len=14]" and R("방목록", field="AXIdentifier") == "[id len=3]"
assert R("x" * 81, field="AXIdentifier").startswith("[id") and R("a\nb", field="AXIdentifier").startswith("[id")
assert R("AXButton", field="AXRole") == "AXButton" and R("홍길동", field="AXSubrole") == "[id len=3]"
assert R("AXPress", field="action") == "AXPress" and R("Name:홍길동\nTarget:0x0", field="action").startswith("[custom-action")

# Menu titles print with --menus only, never when a window title (a chat room name) occurs in them.
assert R("채팅방 설정", "AXMenuItem", "AXTitle", menus=True) == '"채팅방 설정"'
assert R("홍길동", "AXMenuBarItem", "AXTitle", menus=True) == '"홍길동"'
assert R("홍길동", "AXMenuItem", "AXTitle", menus=True, hide={"홍길동"}).startswith("[")
assert R("홍길동 (3)", "AXMenuItem", "AXTitle", menus=True, hide={"홍길동"}).startswith("[")
assert R("홍길동", "AXStaticText", "AXTitle", menus=True).startswith("["), "only menu roles"


class Fake:
    """Duck-typed stand-in for ax.Element."""

    def __init__(self, role, kids=(), frame=None, acts=(), sets=(), fail=False, **attrs):
        self.a = {"AXRole": role, **{f"AX{k[0].upper()}{k[1:]}": v for k, v in attrs.items()}}
        self.kids, self.frame, self.acts, self.sets, self.fail = list(kids), frame, list(acts), set(sets), fail

    def attr(self, name, default=None):
        if self.fail is True or name in (self.fail or ()):
            raise ax.AXFailure(-25202 if self.fail is True else -25200, name)
        return self.a.get(name, default)

    def actions(self):
        return self.acts

    def settable(self, name):
        return name in self.sets

    def children(self):
        return list(self.kids)

    def count(self, name="AXChildren"):
        return len(self.kids)


PERSONAL = ["홍길동", "김영희", "회사 동기방", "엄마", "Bob"]


def row(i, extra=False):
    kids = [Fake("AXStaticText", value=PERSONAL[i % 5] + str(i)), Fake("AXStaticText", value="오후 3:1" + str(i % 10))]
    if extra:
        kids.append(Fake("AXImage", description="프로필 " + PERSONAL[i % 5]))
    return Fake("AXRow", kids, frame=(110, 230 + 72 * i, 300, 72), acts=["AXPress", "AXShowMenu"])


rows = [row(i, extra=i % 7 == 0) for i in range(50)]
table = Fake("AXTable", rows + [Fake("AXButton", title="전송"), Fake("AXButton", title="닫기")], identifier="roomList")
inp = Fake("AXTextArea", value="쓰던 초안", sets={"AXValue", "AXFocused"}, placeholderValue="메시지 입력")
win = Fake("AXWindow", [Fake("AXScrollArea", [table]), inp, Fake("AXGroup", fail=True)], frame=(100, 200, 800, 600),
           subrole="AXStandardWindow", title="회사 동기방", main=True)
main_win = Fake("AXWindow", [Fake("AXGroup", [Fake("AXButton", title="친구")])], frame=(0, 0, 400, 700), title="카카오톡")
menubar = Fake("AXMenuBar", [Fake("AXMenuBarItem", [Fake("AXMenu", [Fake("AXMenuItem", title="최근 문서 홍길동.pdf")])], title="Apple"),
                             Fake("AXMenuBarItem", [Fake("AXMenu", [Fake("AXMenuItem", title="회사 동기방"),
                                                                    Fake("AXMenuItem", title="모두 앞으로 가져오기"),
                                                                    Fake("AXMenuItem", [Fake("AXMenu", [
                                                                        Fake("AXMenuItem", title="깊은 항목")])], title="최근")])],
                                  title="윈도우")])
app = Fake("AXApplication", windows=[win, main_win], menuBar=menubar)

lines = mp.probe(app, rows=3)
text = "\n".join(lines)
for secret in PERSONAL + ["쓰던 초안", "회사 동기방", "카카오톡", "오후 3:1", "최근 문서", "깊은 항목"]:
    assert secret not in text, secret
row_lines = [ln for ln in lines if ln.strip().startswith("AXRow")]
assert len(row_lines) == 3, row_lines
more = [ln for ln in lines if "more of same shape" in ln]
assert len(more) == 1 and "+47 more" in more[0] and "AXRow×47" in more[0] and "2 distinct child-shape" in more[0], more
assert any('title="전송"' in ln for ln in lines) and any('title="닫기"' in ln for ln in lines), "distinct buttons stay"
assert any("size=300x72 at=10,30" in ln for ln in lines), "frames are relative to the window"
assert any("AXTextArea" in ln and "settable=value,focused" in ln and 'placeholder="메시지 입력"' in ln
           and "value=[text len=5 lines=1]" in ln for ln in lines)
assert any("<stale: kAXErrorInvalidUIElement>" in ln for ln in lines), "a vanished element does not abort the dump"
assert "window #1 looks like: chat window" in text and "window #2 looks like: main window" in text
assert "window #1 title=[text len=6 lines=1] main=yes" in text and "menu bar skipped" in text
assert "act=AXPress,AXShowMenu" in text and "id=roomList" in text

menu_text = "\n".join(mp.probe(app, rows=3, menus=True))
assert "Apple menu skipped" in menu_text and "홍길동" not in menu_text, "the Apple menu (recent items) is never walked"
assert '"모두 앞으로 가져오기"' in menu_text and '"윈도우"' in menu_text and '"최근"' in menu_text
assert "회사 동기방" not in menu_text and "깊은 항목" not in menu_text, "window titles and submenu items stay shapes"

many = Fake("AXApplication", menuBar=Fake("AXMenuBar", [Fake("AXMenuBarItem", title="Apple"), Fake("AXMenuBarItem", [
    Fake("AXMenu", [Fake("AXMenuItem", title="복사") for _ in range(6)])], title="편집")]))
assert "\n".join(mp.probe(many, rows=2, menus=True)).count('title="복사"') == 6, "a top menu's items never collapse"

# Inside windows, menu items stay shapes even with --menus: a pop-up or context menu can list names.
popup = Fake("AXPopUpButton", [Fake("AXMenu", [Fake("AXMenuItem", title="홍길동")])], title="채팅")
flaky = Fake("AXGroup", [Fake("AXButton", title="확인")], fail={"AXHelp"}, title="전체")
ids = Fake("AXList", [Fake("AXCell", identifier=f"cell_{i}") for i in range(20)])
other = Fake("AXApplication", windows=[Fake("AXWindow", [popup, flaky, ids], frame=(0, 0, 10, 10))])
other_text = "\n".join(mp.probe(other, rows=3, menus=True))
assert "홍길동" not in other_text and "AXMenuItem title=[text len=3 lines=1]" in other_text, other_text
assert 'AXGroup title="전체" help=<err:Failure>' in other_text and 'AXButton title="확인"' in other_text, \
    "one failed attribute does not hide the node or its children"
assert "+17 more of same shape (AXCell×17; 1 distinct" in other_text, "per-row ids with digits still collapse"
broken = Fake("AXApplication", windows=[Fake("AXWindow", fail=True)])
broken_text = "\n".join(mp.probe(broken))
assert "title=<err:InvalidUIElement>" in broken_text and "  <stale: kAXErrorInvalidUIElement>" in broken_text \
    and "window #1 looks like" in broken_text, "a vanished window does not abort the dump"

capped = mp.probe(app, rows=100, max_nodes=10)
assert capped[-1] == "truncated: node cap 10 reached after 10 nodes", capped[-1]
shallow = "\n".join(mp.probe(app, depth=1))
assert "… depth limit 1" in shallow and "AXRow" not in shallow
assert mp.probe(Fake("AXApplication"))[0].endswith("0 window(s)")
assert mp.main(["--bundle", "com.example.agent-kakao.nothing"]) in (2, 3), "a missing app exits non-zero"
print("agent-kakao ax check ok")
