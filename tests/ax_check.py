"""Run: python tests/ax_check.py. CF marshalling, AX error mapping and the macOS probe's redaction and row collapsing.
Needs no Accessibility grant and never touches KakaoTalk: the probe runs on small fake elements."""
import ast
import ctypes
import os
import pathlib
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# Importing loads no framework, on every OS: CDLL is broken in a fresh interpreter and both modules still import.
# This runs before the macOS-only skip so the Windows and Linux jobs prove importability too.
lazy = subprocess.run([sys.executable, "-c", (
    "import ctypes\n"
    "def boom(*a, **k): raise AssertionError('framework loaded at import')\n"
    "ctypes.CDLL = boom\n"
    "import agent_kakao.backends.ax as ax, agent_kakao.backends.macos_probe\n"
    "assert ax._L is None\n")], cwd=ROOT, capture_output=True, text=True)
assert lazy.returncode == 0, lazy.stderr

if sys.platform != "darwin":
    from agent_kakao.backends import ax  # noqa: E402
    from agent_kakao.errors import KakaoError  # noqa: E402
    try:
        ax.Element.app(1)
        raise AssertionError("Element.app must refuse off macOS")
    except KakaoError as e:
        assert e.code == "unsupported_platform", e.code
    print("agent-kakao ax check skipped: macOS only")
    sys.exit(0)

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

# Both views must exclude other apps and panels; only windows_of has a chat kept on top (layer 3). A title may be absent even on a visible window.
real_list = L.CG.CGWindowListCopyWindowInfo
try:
    def list_windows(option, relative):
        assert (option, relative) == (0, 0)
        bounds = {"X": 3, "Y": 6, "Width": 300, "Height": 500}
        w = {"kCGWindowOwnerPID": 123, "kCGWindowLayer": 0, "kCGWindowBounds": bounds, "kCGWindowNumber": 9}
        return ax._cf([{**w, "kCGWindowOwnerPID": 456}, {**w, "kCGWindowLayer": 2},
                       {**w, "kCGWindowName": "예시"}, {**w, "kCGWindowNumber": 10, "kCGWindowIsOnscreen": True},
                       {**w, "kCGWindowNumber": 11, "kCGWindowLayer": 3}, {**w, "kCGWindowLayer": 25}])

    L.CG.CGWindowListCopyWindowInfo = list_windows
    assert ax.window_titles(123) == [("예시", False), (None, True)]
    assert ax.windows_of(123) == [(n, (3, 6, 300, 500)) for n in (9, 10, 11)]
    L.CG.CGWindowListCopyWindowInfo = lambda *args: None
    assert ax.window_titles(123) == ax.windows_of(123) == []
finally:
    L.CG.CGWindowListCopyWindowInfo = real_list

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

# int64 bounds: the edges round-trip, one past them raises instead of wrapping.
for edge in (2 ** 63 - 1, -2 ** 63):
    ref = ax._cf(edge)
    assert ax._py(ref) == edge, edge
    ax._release(ref)
for big in (2 ** 63, -2 ** 63 - 1, 10 ** 30, [1, 2 ** 64], {"k": 2 ** 63}):
    try:
        ax._cf(big)
        raise AssertionError(f"{big} must not wrap")
    except OverflowError:
        pass
# An integer CFNumber beyond int64 reads as its float value, never as the 0 an int64 read returns "successfully".
# Such numbers are built here with CF's private 128-bit type (17, CFSInt128Struct {SInt64 high; UInt64 low}).
for big in (2 ** 64, -2 ** 64 - 3, 2 ** 100):
    wide = (ctypes.c_int64 * 2)(big >> 64, (big & (2 ** 64 - 1)) - (2 ** 64 if big & 2 ** 63 else 0))
    ref = L.CF.CFNumberCreate(None, 17, ctypes.byref(wide))
    assert ref and ax._py(ref) == float(big) and type(ax._py(ref)) is float, (big, ax._py(ref))
    ax._release(ref)
# A NULL from a Create function raises a clear error instead of travelling on.
for lib, name, call in ((L.CF, "CFNumberCreate", lambda: ax._cf(1)), (L.CF, "CFNumberCreate", lambda: ax._cf(1.5)),
                        (L.CF, "CFArrayCreate", lambda: ax._cf([1])), (L.CF, "CFDictionaryCreate", lambda: ax._cf({})),
                        (L.AS, "AXValueCreate", lambda: ax._axvalue(ax.POINT, 1, 2)),
                        (L.CF, "CFStringCreateWithBytes", lambda: ax._cfstr("x"))):
    real = getattr(lib, name)
    setattr(lib, name, lambda *a: None)
    try:
        call()
        raise AssertionError(f"{name} NULL must raise")
    except (RuntimeError, ValueError) as e:
        assert "NULL" in str(e) or "failed" in str(e), e
    finally:
        setattr(lib, name, real)
for lone in ("\ud800", "ok \udfff"):
    try:
        ax._cfstr(lone)
        raise AssertionError("a lone surrogate must not convert")
    except ValueError as e:
        assert "surrogate" in str(e), e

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
assert ax.pid_of(None) is None and ax.pid_of(123) is None and ax.pid_of(b"com.apple.finder") is None

# The lock decision, over CGSessionCopyCurrentDictionary-shaped dicts (key spellings as on a live Mac).
UNLOCKED = {"kCGSSessionOnConsoleKey": True, "kCGSessionLoginDoneKey": True, "kCGSSessionUserIDKey": 501}
assert ax.session_locked(UNLOCKED) is False and ax.session_locked({}) is False
assert ax.session_locked(None) is True and ax.session_locked([]) is True
assert ax.session_locked({**UNLOCKED, "CGSSessionScreenIsLocked": True}) is True
assert ax.session_locked({**UNLOCKED, "CGSSessionScreenIsLocked": False}) is False
assert ax.session_locked({**UNLOCKED, "kCGSSessionOnConsoleKey": False}) is True, "fast user switching"
assert ax.session_locked({**UNLOCKED, "kCGSessionLoginDoneKey": False}) is True, "login not finished"

# _lib() loads once even when threads race for it.
race = subprocess.run([sys.executable, "-c", (
    "import threading, agent_kakao.backends.ax as ax\n"
    "got = []\n"
    "ts = [threading.Thread(target=lambda: got.append(id(ax._lib()))) for _ in range(16)]\n"
    "[t.start() for t in ts]; [t.join() for t in ts]\n"
    "assert len(got) == 16 and len(set(got)) == 1, got\n")], cwd=ROOT, capture_output=True, text=True)
assert race.returncode == 0, race.stderr

# Off macOS Element.app says unsupported_platform, not a missing grant.
real_platform = sys.platform
sys.platform = "linux"
try:
    ax.Element.app(1)
    raise AssertionError("Element.app must refuse off macOS")
except KakaoError as e:
    assert e.code == "unsupported_platform", e.code
finally:
    sys.platform = real_platform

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
    twin = ax.Element(L.CF.CFRetain(app_ref))
    assert again == twin and hash(again) == hash(twin) and hash(again)
    h = hash(again)
assert hash(again) == h, "the hash survives close()"
assert repr(again) == "<Element closed>" and repr(ax.Element(None)) == "<Element closed>"
# A list of Elements becomes a CFArray of the same AXUIElements (AXSelectedChildren), and releases cleanly.
before = L.CF.CFGetRetainCount(app_ref)
arr = ax._cf([twin])
assert L.CF.CFGetRetainCount(app_ref) == before + 1
[back] = ax._py(arr)
assert back == twin
back.close()
ax._release(arr)
assert L.CF.CFGetRetainCount(app_ref) == before
try:
    ax._cf([again])
    raise AssertionError("a closed Element must not convert")
except ValueError:
    pass
twin.close()

# Children inherit the messaging timeout of the element they were read from.
arr = L.CF.CFArrayCreate(None, items, 1, L.array_cb)
[kid] = ax._py(arr, 1.25)
assert kid._timeout == 1.25 and ax._py(arr)[0]._timeout is None
kid.close()
ax._release(arr)

# lenient=True maps only kAXErrorFailure to the default; the default stays strict.
copy = L.AS.AXUIElementCopyAttributeValue
probe_el = ax.Element(L.CF.CFRetain(app_ref))
try:
    L.AS.AXUIElementCopyAttributeValue = lambda ref, key, out: -25200
    assert probe_el.attr("AXDescription", "dflt", lenient=True) == "dflt"
    assert probe_el.attr("AXDescription", lenient=True) is None
    try:
        probe_el.attr("AXDescription")
        raise AssertionError("kAXErrorFailure must raise without lenient")
    except ax.AXFailure as e:
        assert e.code == -25200
    L.AS.AXUIElementCopyAttributeValue = lambda ref, key, out: -25202
    try:
        probe_el.attr("AXDescription", lenient=True)
        raise AssertionError("lenient does not hide a vanished element")
    except ax.AXFailure as e:
        assert e.code == -25202
finally:
    L.AS.AXUIElementCopyAttributeValue = copy
    probe_el.close()


# many: one call, answers in the order asked. A missing attribute or kAXErrorFailure is None; a stale element raises.
def answers(*values):
    """A fake AXUIElementCopyMultipleAttributeValues that answers these values; an ax.AXFailure stands for that error."""
    def fake(ref, keys, options, out):
        assert L.CF.CFArrayGetCount(keys) == len(values) and options == 0
        refs = (ctypes.c_void_p * len(values))()
        for i, v in enumerate(values):
            code = ctypes.c_int32(v.code) if isinstance(v, ax.AXFailure) else None
            refs[i] = L.AS.AXValueCreate(ax.AXERR, ctypes.byref(code)) if code is not None else ax._cf(v)
        out._obj.value = L.CF.CFArrayCreate(None, refs, len(values), L.array_cb)
        for r in refs:
            ax._release(r)
        return 0
    return fake


def short(ref, keys, options, out):
    out._obj.value = ax._cf(["AXRow"])
    return 0


several = L.AS.AXUIElementCopyMultipleAttributeValues
probe_el = ax.Element(L.CF.CFRetain(app_ref))
try:
    L.AS.AXUIElementCopyMultipleAttributeValues = answers("AXRow", ax.AXFailure(-25205), -25205, ax.AXFailure(-25212),
                                                          ax.AXFailure(-25200), ["x"])
    assert probe_el.many(*"abcdef") == ["AXRow", None, -25205, None, None, ["x"]], "a number is not an error"
    for fake in (answers("AXRow", ax.AXFailure(-25202)), lambda ref, keys, options, out: -25202):
        L.AS.AXUIElementCopyMultipleAttributeValues = fake
        try:
            probe_el.many("AXRole", "AXValue")
            raise AssertionError("a vanished element must raise")
        except ax.AXFailure as e:
            assert e.code == -25202
    L.AS.AXUIElementCopyMultipleAttributeValues = short
    try:
        probe_el.many("AXRole", "AXValue")
        raise AssertionError("fewer answers than asked must raise")
    except ax.AXFailure as e:
        assert e.code == -25200
finally:
    L.AS.AXUIElementCopyMultipleAttributeValues = several
    probe_el.close()


class NotAList(ax.Element):
    def attr(self, name, default=None, lenient=False):
        return "AXChildren is a string here"


assert NotAList(None).children() == [], "a non-list AXChildren yields no children"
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

# ALLOW words are labels on controls only: a one-word message in a value, a text role or a group stays a shape.
for word in ("확인", "예", "OK", "Yes", "사진", "오늘", "친구"):
    assert word in mp.ALLOW, word
    for role in ("AXStaticText", "AXTextArea", "AXTextField", "AXCell", "AXRow", "AXGroup", "AXWindow", ""):
        for field in ("AXTitle", "AXValue", "AXDescription", "AXHelp", "AXPlaceholderValue"):
            assert R(word, role, field).startswith("["), (word, role, field)
        assert R(word, role, "AXRoleDescription") == f'"{word}"', "system role descriptions print on every role"
for rd in ("스크롤 영역", "그룹", "이미지", "텍스트 영역"):
    assert R(rd, "AXStaticText", "AXRoleDescription") == f'"{rd}"', rd
    for role in ("AXButton", "AXMenuItem", "AXCheckBox", "AXRadioButton"):
        assert R(word, role, "AXValue").startswith("["), (word, role, "AXValue")
        for field in ("AXTitle", "AXDescription", "AXHelp", "AXPlaceholderValue", "AXRoleDescription"):
            assert R(word, role, field) == f'"{word}"', (word, role, field)
    assert R(word, "AXMenuItem", "AXValue", menus=True).startswith("["), "menus never print a value"
assert all(not any(ch.isdigit() for ch in w) for w in mp.ALLOW), "no allowlisted word carries digits"
assert R("오후 2:01") == "[time len=7 lines=1]" and R("오전 11:59") == "[time len=8 lines=1]" and R("14:05").startswith("[time")
assert R("2:01 PM").startswith("[time") and R("오후 2:01 홍길동").startswith("[text")
assert R("2026년 11월 29일 토요일").startswith("[date") and R("11월 27일").startswith("[date")
assert R("2026. 11. 29.").startswith("[date") and R("2026-11-29").startswith("[date")
assert R("300+") == "[number len=4 lines=1]" and R("1,234").startswith("[number") and R("5").startswith("[number")
assert R("") == "[empty len=0 lines=1]" and R("   ").startswith("[empty")
assert R(5) == "number" and R(2.5) == "number" and R(True) == "bool" and R(None) == "none" and R((1.0, 2.0)) == "tuple"
assert R(["홍길동"]) == "list" and R({"홍길동": 1}) == "dict"

# Identifiers, roles, subroles: raw only when they fit the identifier grammar, every digit run printed as #.
for keep, out in (("friends", "friends"), ("chatrooms", "chatrooms"), ("more", "more"), ("help", "help"),
                  ("Logo", "Logo"), ("Main Window", "Main Window"), ("_NS:123", "_NS:#"), ("_NS:1085", "_NS:#"),
                  ("App_Menu_Edit", "App_Menu_Edit"), ("makeKeyAndOrderFront:", "makeKeyAndOrderFront:"),
                  ("toggleFullScreen:", "toggleFullScreen:"),
                  ("_removeWindowFromStageManagerSet:", "_removeWindowFromStageManagerSet:"),
                  ("__NSTextViewContextSubmenuIdentifierWritingTools", "__NSTextViewContextSubmenuIdentifierWritingTools"),
                  ("_NSMenuItemAutoFillIdentifier", "_NSMenuItemAutoFillIdentifier"),
                  ("AutomaticTableColumnIdentifier.0", "AutomaticTableColumnIdentifier.#"),
                  ("NSAlternateQuitMenuItem", "NSAlternateQuitMenuItem"), ("RoomListView", "RoomListView"),
                  ("AXButton", "AXButton"), ("AXStandardWindow", "AXStandardWindow"), ("AXCell12", "AXCell#")):
    for field in ("AXIdentifier", "AXRole", "AXSubrole"):
        assert R(keep, field=field) == out, (keep, field, R(keep, field=field))
for secret in ("user@example.com", "https://kakao.com/u/abc", "Alice Kim", "alice.kim", "Alice.Kim", "john.doe.smith",
               "010-1234-5678", "+82 10 1234", "+821012345678", "1234", "방목록", "홍길동", "alice kim", "a\nb", "x" * 81,
               "name:Alice Kim", "kakao.com", "u/abc", "a..b", ".hidden", "trailing.", "Main  Window", "main window",
               "seung_gabi", "kim-minsu", "Hong-GilDong", "user:alice", "aliceKim.chat", "Alice_Kim.x", "alice_kim92",
               "room_1234", "Kim_Minsu", "chatInput", "ALICE", "_alice_kim", "NSOutlineView.row-12"):
    for field in ("AXIdentifier", "AXRole", "AXSubrole"):
        assert R(secret, field=field) == f"[id len={len(secret)}]", (secret, field, R(secret, field=field))
assert R("AXPress", field="action") == "AXPress" and R("Name:홍길동\nTarget:0x0", field="action").startswith("[custom-action")

# Menu titles print with --menus only, never when a window title (a chat room name) occurs in them.
assert R("채팅방 설정", "AXMenuItem", "AXTitle", menus=True) == '"채팅방 설정"'
for name in ("홍길동", "홍길동님과 채팅", "Alice", "Chat with Alice", "엄마에게 보내기", "김철수 채팅방"):
    assert R(name, "AXMenuBarItem", "AXTitle", menus=True) == R(name), ("a name is not menu vocabulary", name)
for generic in ("카카오톡 정보", "KakaoTalk 종료", "환경설정…", "다른 앱 숨기기", "모두 보여주기", "로그아웃", "잠금모드",
                "실행 취소", "오려두기", "붙여넣기", "전체 선택", "글쓰기 도구", "받아쓰기 시작", "이모지 및 기호",
                "확대/축소", "채팅창 닫기", "모두 앞으로 가져오기", "세트에서 윈도우 제거", "Spelling and Grammar", "Services",
                "업데이트 확인", "Window 1", ""):
    assert R(generic, "AXMenuItem", "AXTitle", menus=True) == f'"{generic}"', generic
assert R("홍길동", "AXMenuItem", "AXTitle", menus=True, hide={"홍길동"}).startswith("[")
assert R("홍길동 (3)", "AXMenuItem", "AXTitle", menus=True, hide={"홍길동"}).startswith("[")
assert R("홍길동", "AXStaticText", "AXTitle", menus=True).startswith("["), "only menu roles"

# Quoted spans in menu titles (the current selection) become shapes; the rest must still be free of hidden names.
assert R("‘데스크탑’의 경로 이름을 복사", "AXMenuItem", "AXTitle", menus=True) == '"‘[text len=4 lines=1]’의 경로 이름을 복사"'
for quoted in ("Open “홍길동 사진.jpg”", "Rename '홍길동'", 'Copy "홍길동"', "「홍길동」 열기", "『홍길동』 열기", "‘a’ and ‘홍길동’",
               "«홍길동» 열기", "‹홍길동› 열기", "＂홍길동＂ 열기", "열기 (홍길동)", "열기 [홍길동]", "열기 <홍길동>"):
    out = R(quoted, "AXMenuItem", "AXTitle", menus=True)
    assert "홍길동" not in out and out.startswith('"') and "[text len=" in out, (quoted, out)
assert R("‘보고서’ 홍길동", "AXMenuItem", "AXTitle", menus=True, hide={"홍길동"}).startswith("["), "names outside quotes"
assert R("Open ‘홍길동’", "AXMenuItem", "AXTitle", menus=True, hide={"홍길동"}) == '"Open ‘[text len=3 lines=1]’"'
for broken in ("Rename 'it's mine'", "‘Bob’s File’의 경로 이름을 복사", "Open “홍길동", "홍길동’ 열기", "Don't Save",
               "열기 (홍길동", "열기 «홍길동", "열기 홍길동)"):
    assert R(broken, "AXMenuItem", "AXTitle", menus=True) == R(broken), (broken, "unbalanced quotes: the whole title")


class Fake:
    """Duck-typed stand-in for ax.Element."""

    def __init__(self, role, kids=(), frame=None, acts=(), sets=(), fail=False, code=-25200, delay=0, **attrs):
        self.a = {"AXRole": role, **{f"AX{k[0].upper()}{k[1:]}": v for k, v in attrs.items()}}
        self.kids, self.frame, self.acts, self.sets, self.fail = list(kids), frame, list(acts), set(sets), fail
        self.code, self.delay = code, delay

    def attr(self, name, default=None, lenient=False):
        if self.fail is True or name in (self.fail or ()):
            code = -25202 if self.fail is True else self.code
            if lenient and code == -25200:
                return default
            raise ax.AXFailure(code, name)
        if self.delay:
            time.sleep(self.delay)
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
table = Fake("AXTable", rows + [Fake("AXButton", title="전송"), Fake("AXButton", title="닫기")], identifier="RoomList")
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
assert any("AXTextArea" in ln and "settable=value,focused" in ln and "placeholder=[text len=6 lines=1]" in ln
           and "value=[text len=5 lines=1]" in ln for ln in lines), "no ALLOW word on a text role"
assert any("<stale: kAXErrorInvalidUIElement>" in ln for ln in lines), "a vanished element does not abort the dump"
assert "window #1 looks like: chat window" in text and "window #2 looks like: main window" in text
assert "window #1 title=[text len=6 lines=1] main=yes" in text and "menu bar skipped" in text
assert "act=AXPress,AXShowMenu" in text and "id=RoomList" in text

menu_text = "\n".join(mp.probe(app, rows=3, menus=True))
assert "Apple menu skipped" in menu_text and "홍길동" not in menu_text, "the Apple menu (recent items) is never walked"
assert '"모두 앞으로 가져오기"' in menu_text and '"윈도우"' in menu_text and '"최근"' in menu_text
assert "회사 동기방" not in menu_text and "깊은 항목" not in menu_text, "window titles and submenu items stay shapes"

many = Fake("AXApplication", menuBar=Fake("AXMenuBar", [Fake("AXMenuBarItem", title="Apple"), Fake("AXMenuBarItem", [
    Fake("AXMenu", [Fake("AXMenuItem", title="복사") for _ in range(6)])], title="편집")]))
assert "\n".join(mp.probe(many, rows=2, menus=True)).count('title="복사"') == 6, "a top menu's items never collapse"

# Inside windows, menu items stay shapes even with --menus: a pop-up or context menu can list names.
popup = Fake("AXPopUpButton", [Fake("AXMenu", [Fake("AXMenuItem", title="홍길동")])], title="채팅")
flaky = Fake("AXToolbar", [Fake("AXButton", title="확인")], fail={"AXHelp"}, title="전체")
ids = Fake("AXList", [Fake("AXCell", identifier=f"cell_{i}") for i in range(20)])
other = Fake("AXApplication", windows=[Fake("AXWindow", [popup, flaky, ids], frame=(0, 0, 10, 10))])
other_text = "\n".join(mp.probe(other, rows=3, menus=True))
assert "홍길동" not in other_text and "AXMenuItem title=[text len=3 lines=1]" in other_text, other_text
assert 'AXToolbar title="전체" help=<err:Failure>' in other_text and 'AXButton title="확인"' in other_text, \
    "one failed attribute does not hide the node or its children"
assert "+17 more of same shape (AXCell×17; 1 distinct" in other_text, "per-row ids with digits still collapse"
broken = Fake("AXApplication", windows=[Fake("AXWindow", fail=True)])
broken_text = "\n".join(mp.probe(broken))
assert "title=<err:InvalidUIElement>" in broken_text and "  <stale: kAXErrorInvalidUIElement>" in broken_text \
    and "window #1 looks like" in broken_text, "a vanished window does not abort the dump"

# A role that always answers kAXErrorFailure, a non-string role and NaN coordinates do not abort a node.
odd = Fake("AXApplication", windows=[Fake("AXWindow", [
    Fake("AXButton", fail={"AXRole", "AXIdentifier"}, title="전송"),
    Fake(ax.Opaque("CFURL"), frame=(float("nan"), 0, 1, 1)),
    Fake("AXImage", frame=(0, 0, float("inf"), 1))], frame=(float("nan"), 0, 5, 5), title="x")])
odd_text = "\n".join(mp.probe(odd))
assert 'none id=<err:Failure> title=[text len=2 lines=1]' in odd_text, odd_text
assert "<CFURL> frame=nonfinite" in odd_text and "AXImage frame=nonfinite" in odd_text, odd_text
assert "window #1 role counts:" in odd_text and "<CFURL>=1" in odd_text, odd_text

# The first kAXErrorCannotComplete stops the whole walk with a note; nothing after it is read.
hung = Fake("AXApplication", windows=[Fake("AXWindow", [
    Fake("AXButton", title="전송"), Fake("AXGroup", fail={"AXTitle"}, code=-25204),
    Fake("AXButton", title="닫기")], title="x")], menuBar=Fake("AXMenuBar"))
hung_lines = mp.probe(hung, menus=True)
hung_text = "\n".join(hung_lines)
assert 'title="전송"' in hung_text and 'title="닫기"' not in hung_text and "menu bar" not in hung_text, hung_text
assert hung_lines[-1].startswith("truncated: the app stopped answering (kAXErrorCannotComplete) after 3 nodes"), hung_lines
assert "window #1 role counts:" in hung_text, "a stopped window still reports its counts"

# The deadline is checked inside a node: a slow app cannot spend ~15 reads x timeout on one node.
slow = Fake("AXApplication", windows=[Fake("AXWindow", [Fake("AXButton", delay=0.05) for _ in range(5)], title="x")])
start = time.monotonic()
slow_lines = mp.probe(slow, seconds=0.12)
assert time.monotonic() - start < 1.0, "the walk stopped soon after the deadline"
assert slow_lines[-1].startswith("truncated: time budget spent"), slow_lines

capped = mp.probe(app, rows=100, max_nodes=10)
assert capped[-1] == "truncated: node cap 10 reached after 10 nodes", capped[-1]
shallow = "\n".join(mp.probe(app, depth=1))
assert "… depth limit 1" in shallow and "AXRow" not in shallow
assert mp.probe(Fake("AXApplication"))[0].endswith("0 window(s)")
assert mp.main(["--bundle", "com.example.agent-kakao.nothing"]) in (2, 3), "a missing app exits non-zero"


class WalkFake(ax.Element):
    """An ax.Element whose children and role come from Python, to test walk() and find() without AX."""
    __slots__ = ("kids", "code", "name")

    def __init__(self, name, kids=(), code=None):
        super().__init__(None)
        self.name, self.kids, self.code = name, list(kids), code

    def children(self):
        if self.code:
            raise ax.AXFailure(self.code, "AXChildren")
        return self.kids


gone = WalkFake("gone", code=-25202)
tree = WalkFake("root", [gone, WalkFake("a", [WalkFake("target")])])
assert [el.name for _, el in tree.walk()] == ["root", "gone", "a", "target"], "a vanished child is skipped"
assert tree.find(lambda el: el.name == "target").name == "target"
assert tree.find(lambda el: el.name == "x" or (_ for _ in ()).throw(ax.AXFailure(-25202, "AXRole"))) is None
hung_tree = WalkFake("root", [WalkFake("busy", code=-25204), WalkFake("after")])
for run in (lambda: list(hung_tree.walk()), lambda: hung_tree.find(lambda el: el.name == "after"),
            lambda: tree.find(lambda el: (_ for _ in ()).throw(ax.AXFailure(-25204, "AXRole")))):
    try:
        run()
        raise AssertionError("kAXErrorCannotComplete must propagate")
    except ax.AXFailure as e:
        assert e.code == -25204
print("agent-kakao ax check ok")
