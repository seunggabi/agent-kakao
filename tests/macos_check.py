"""Run: python tests/macos_check.py. The macOS backend on fake accessibility trees shaped like docs/MACOS_NOTES.md.
Runs on every OS, loads no framework and never reaches KakaoTalk: every real lookup is replaced by one that fails."""
import json
import pathlib
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent_kakao.backends import ax  # noqa: E402


def forbidden(*a, **k):
    raise AssertionError("a test reached the real system")


# Nothing below may touch the real app: lookups, frameworks and processes all fail loudly.
ax.pid_of = ax.trusted = ax.screen_locked = ax._lib = forbidden
ax.Element.app = classmethod(forbidden)
subprocess.run = forbidden

from agent_kakao.backends import macos as mac  # noqa: E402
from agent_kakao.backends.ax import AXFailure  # noqa: E402
from agent_kakao.bridge import Bridge  # noqa: E402
from agent_kakao.errors import KakaoError  # noqa: E402
from agent_kakao import messages  # noqa: E402
from agent_kakao.messages import parse  # noqa: E402

mac.APP_PATH = str(ROOT / "no-such" / "KakaoTalk.app")


def code(fn):
    try:
        fn()
    except KakaoError as e:
        return e.code
    raise AssertionError("expected KakaoError")


class El:
    """A duck-typed AX element. Values may be callables, read on each access. on maps an action (or "set:AXName")
    to a handler; press_fails makes AXPress raise kAXErrorFailure after the effect, like the real 전송 and 수정."""

    def __init__(self, role, *kids, frame=None, on=None, fail=None, press_fails=False, **attrs):
        self.kids, self.pos, self.on, self.fail = list(kids), frame, on or {}, fail or {}
        self.a = {"AXRole": role, **attrs}
        self.press_fails, self.stale, self.done, self.sets = press_fails, False, [], []

    def _alive(self):
        if self.stale:
            raise AXFailure(-25202, "element")

    def __eq__(self, other):
        return self is getattr(other, "base", other)

    def __hash__(self):
        return id(self)

    def attr(self, name, default=None):
        self._alive()
        if name in self.fail:
            raise AXFailure(self.fail[name], name)
        if name == "AXChildren":
            return self.children()
        value = self.a.get(name)
        value = value() if callable(value) else value
        return default if value is None else value

    def many(self, *names):
        self._alive()
        if "many" in self.fail:
            raise AXFailure(self.fail["many"], "attributes")
        out = []
        for name in names:
            if name in ("AXPosition", "AXSize"):
                frame = self.frame
                out.append(None if frame is None else tuple(frame[:2] if name == "AXPosition" else frame[2:]))
                continue
            try:
                out.append(self.attr(name))
            except AXFailure as e:
                if e.code not in (-25200, -25205, -25212):
                    raise
                out.append(None)
        return out

    def children(self):
        self._alive()
        if callable(self.a.get("before")):
            self.a["before"]()
        return list(self.kids)

    @property
    def frame(self):
        self._alive()
        return self.pos

    def perform(self, action):
        self._alive()
        self.done.append(action)
        if action in self.on:
            self.on[action](self)
        if action == "AXPress" and self.press_fails:
            raise AXFailure(-25200, action)

    def set(self, name, value):
        self._alive()
        self.sets.append((name, value))
        if f"set:{name}" in self.on:
            self.on[f"set:{name}"](self, value)
        else:
            self.a[name] = value


class Same:
    """A second Python object for the same AX element, as AXFocusedWindow returns next to AXWindows."""

    def __init__(self, base):
        self.base = base

    def __getattr__(self, name):
        return getattr(self.base, name)

    def __eq__(self, other):
        return self.base == other

    def __hash__(self):
        return hash(self.base)


def text(value):
    return El("AXStaticText", AXValue=value)


def date_row(desc):
    return El("AXRow", El("AXCell", El("AXButton", AXDescription=desc)))


def gap_row(on=None):
    return El("AXRow", El("AXCell", El("AXButton", AXDescription="지난 대화 보기", on=on or {})))


class Room:
    """A chat window like the notes describe: header, message table, input box, 전송; edit mode and the menu."""

    W = 800

    def __init__(self, title="방", messages=(), clock=None):
        self.title, self.clock = title, clock
        self.table = El("AXTable")
        self.input = El("AXTextArea", AXValue="", on={"set:AXValue": self._set_input})
        self.send = El("AXButton", AXTitle="전송", AXEnabled=lambda: bool(self.input.a["AXValue"]),
                       on={"AXPress": self._press_send}, press_fails=True)
        self.edit_btn = El("AXButton", AXTitle="수정", AXEnabled=True, on={"AXPress": self._press_edit},
                           press_fails=True)
        self.close_btn = El("AXButton", AXTitle="", AXDescription="닫기", on={"AXPress": self._leave_edit})
        self.preview = El("AXTextArea", AXValue="")  # edit mode: the original, read-only, straight under the window
        self.banner = text("메시지 수정")
        self.closer = El("AXButton", AXSubrole="AXCloseButton", on={"AXPress": self._close})
        self.header = El("AXGroup", El("AXButton", AXDescription="프로필"), text(title), El("AXButton", AXDescription="메뉴"))
        self.window = El("AXWindow", self.header, El("AXScrollArea", self.table), El("AXScrollArea", self.input),
                         self.send, AXTitle=title, AXCloseButton=self.closer, frame=(100, 50, self.W, 600),
                         fail={"AXIdentifier": -25200})
        self.editing, self.pressed_items, self.extra = None, [], []
        self.sheet_texts, self.tick_other = ["나에게서만 삭제", "현재 사용중인 기기에서만 삭제됩니다."], False
        self.late_mode = self.no_sheet = False
        self.clock_ = clock
        for m in messages:
            self.add(*m)
        self.end()

    # -- building rows --
    def message(self, body, own=True, clock=None, edited=False):
        x = 100 + (self.W - 18 - 200 if own else 60)  # the measured gaps: own right 18 px, incoming left 60 px
        area = El("AXTextArea", AXValue=body, frame=(x, 0, 200, 30), fail={"AXDescription": -25200},
                  on={"AXShowMenu": self._show_menu})
        statics = ([text("수정됨")] if edited else []) + ([text(clock)] if clock else [])
        return El("AXRow", El("AXCell", area, *statics))

    def add(self, body, own=True, clock="오후 2:01", edited=False):
        row = body if isinstance(body, El) else self.message(body, own, clock, edited)
        rows = self.table.kids
        if rows and not rows[-1].kids[0].kids:  # keep the empty closing cell last
            rows.insert(len(rows) - 1, row)
        else:
            rows.append(row)
        return row

    def end(self):
        self.table.kids.append(El("AXRow", El("AXCell")))

    def last_area(self):
        return [r for r in self.table.kids if r.kids[0].kids][-1].kids[0].kids[0]

    # -- behaviour --
    def _set_input(self, el, value):
        el.a["AXValue"] = value

    def _press_send(self, el):
        self.add(self.input.a["AXValue"])
        self.input.a["AXValue"] = ""

    def _show_menu(self, area):
        def item(title, enabled=True):
            return El("AXMenuItem", AXTitle=title, AXEnabled=enabled, on={"AXPress": lambda e: self._item(area, e)})
        titles = self.menu_titles if hasattr(self, "menu_titles") else [
            ("복사하기", True), ("모두에게서 삭제", True), ("나에게서만 삭제", True), ("수정", True), ("공유…", True)]
        menu = El("AXMenu", *[item(t, en) for t, en in titles], on={"AXCancel": lambda m: area.kids.remove(m)})
        area.kids.append(menu)
        self.menu = menu

    def _item(self, area, item):
        area.kids[:] = [k for k in area.kids if k.a["AXRole"] != "AXMenu"]
        title = item.a["AXTitle"]
        self.pressed_items.append(title)
        if title == "수정":
            self.editing = area
            self.input.a["AXValue"] = area.a["AXValue"]
            kids = self.window.kids
            kids[kids.index(self.send)] = self.edit_btn
            self.preview.a["AXValue"] = self.input.a["AXValue"]
            kids.extend([self.close_btn, self.banner, self.preview])
        elif title == "모두에게서 삭제":
            self.table.kids[:] = [r for r in self.table.kids if not (r.kids[0].kids and r.kids[0].kids[0] is area)]
        elif title == "나에게서만 삭제":
            self._enter_select()

    # -- delete for me: selection mode, checkboxes, 확인, a sheet in its own window --
    def _message_cells(self):
        return [r.kids[0] for r in self.table.kids
                if r.kids[0].kids and r.kids[0].kids[0].a["AXRole"] == "AXTextArea"]

    def _enter_select(self):
        """Selection mode draws every row anew: new cell objects, each message with a checkbox."""
        if self.late_mode:
            self.late_mode = False
            due = self.clock_.t + 2.5 if self.clock_ else 0

            def later():
                if self.clock_.t >= due:
                    self.window.a.pop("before", None)
                    self._enter_select()
            self.window.a["before"] = later
            return
        self.ok = El("AXButton", AXTitle="확인", AXEnabled=lambda: sum(c.a["AXValue"] for c in self.checks) == 1,
                     on={"AXPress": self._press_ok}, press_fails=True)
        self.cancel = El("AXButton", AXTitle="취소", on={"AXPress": self._leave_select})
        self.saved_kids = list(self.window.kids)
        self.window.kids[:] = [self.header, self.window.kids[1], text("삭제할 메시지를 선택하세요."), self.ok, self.cancel]
        self.checks, self.saved_rows, self.row_map, rebuilt = [], list(self.table.kids), {}, []
        for r in self.table.kids:
            cell = r.kids[0]
            if cell.kids and cell.kids[0].a["AXRole"] == "AXTextArea":
                old = cell.kids[0]
                area = El("AXTextArea", AXValue=old.a["AXValue"], frame=old.pos)
                box = El("AXCheckBox", AXValue=0)
                box.on["AXPress"] = self._tick
                new = El("AXRow", El("AXCell", area, *[text(k.a["AXValue"]) for k in cell.kids[1:]
                                                       if k.a["AXRole"] == "AXStaticText"], box, frame=cell.pos))
                self.row_map[id(new)] = r
                self.checks.append(box)
                rebuilt.append(new)
            else:
                rebuilt.append(r)
        self.table.kids[:] = rebuilt

    def _tick(self, box):
        if self.tick_other:
            box = self.checks[0]
        box.a["AXValue"] = 1 - box.a["AXValue"]

    def _leave_select(self, _=None):
        self.window.kids[:] = self.saved_kids
        self.table.kids[:] = self.saved_rows

    def _press_ok(self, _):
        self.delete = El("AXButton", AXTitle="삭제", on={"AXPress": self._press_delete}, press_fails=True)
        self.sheet_cancel = El("AXButton", AXTitle="취소", on={"AXPress": lambda b: self._drop_sheet()})
        self.sheet = El("AXSheet", *[text(t) for t in self.sheet_texts], self.sheet_cancel, self.delete)
        if self.no_sheet:
            return
        self.window.kids.append(self.sheet)  # the real app hangs the sheet under the chat window itself

    def _drop_sheet(self):
        if getattr(self, "sheet", None) in self.window.kids:
            self.window.kids.remove(self.sheet)

    def _press_delete(self, _):
        gone = [self.row_map[id(r)] for r in self.table.kids if id(r) in self.row_map
                and any(k.a["AXRole"] == "AXCheckBox" and k.a["AXValue"] for k in r.kids[0].kids)]
        self.saved_rows = [r for r in self.saved_rows if r not in gone]
        self._drop_sheet()
        self._leave_select()

    def _leave_edit(self, _=None):
        kids = self.window.kids
        kids[kids.index(self.edit_btn)] = self.send
        kids.remove(self.close_btn)
        kids.remove(self.banner)
        kids.remove(self.preview)
        self.input.a["AXValue"] = ""
        self.editing = None

    def _press_edit(self, el):
        area = self.editing
        area.a["AXValue"] = self.input.a["AXValue"]
        cell = [r for r in self.table.kids if r.kids[0].kids and r.kids[0].kids[0] is area][0].kids[0]
        if not any(k.a.get("AXValue") == "수정됨" for k in cell.kids):
            cell.kids.insert(1, text("수정됨"))
        self._leave_edit()

    def _close(self, el):
        self.window.stale = True


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


class App:
    def __init__(self, *rooms, main_title="카카오톡", space=False):
        self.rooms = list(rooms)
        self.main = El("AXWindow", AXIdentifier="Main Window", AXTitle=main_title)
        self.el = El("AXApplication", AXWindows=lambda: [] if space else [self.main] + [r.window for r in self.rooms]
                     + [w for r in self.rooms for w in getattr(r, "extra", [])],
                     AXMainWindow=lambda: self.main, AXFocusedWindow=lambda: self.focused)
        self.focused = Same(rooms[0].window) if rooms else None


def backend(app, clock=None):
    clock = clock or Clock()
    return mac.MacOS(pid_of=lambda b: 4242, trusted=lambda: True, app=lambda pid: app.el, screen_locked=lambda: False,
                     run=forbidden, sleep=clock.sleep, clock=clock)


# --- pure row parsing and the transcript ---

C = (0, 1000)  # window edges
own_area = ("AXTextArea", "보낸 글", (882, 0, 100, 20), None)
left_area = ("AXTextArea", "받은 글", (60, 0, 100, 20), None)
assert mac.parse_cell([], C) == {"kind": "end"}
assert mac.parse_cell([("AXButton", None, None, "2026년 6월 19일 금요일")], C) == {"kind": "date", "date": "2026년 6월 19일 금요일"}
assert mac.parse_cell([("AXButton", None, None, "지난 대화 보기")], C)["kind"] == "gap"
assert mac.parse_cell([("AXGroup", None, None, None)], C)["kind"] == "other"
# A file bubble: a group described 파일, its first static text the file name; read like a Windows copy shows a file.
FILE = [("AXGroup", None, (700, 0, 282, 80), "파일"), ("AXStaticText", "보고서 (최종).pdf", None, None),
        ("AXStaticText", "유효기간:  ~2026. 12. 13.", None, None), ("AXStaticText", "용량:  120.5KB", None, None),
        ("AXButton", None, None, "저장"), ("AXButton", None, None, "다른 이름으로 저장")]
m = mac.parse_cell(FILE + [("AXStaticText", "오전 8:14", None, None)], C)
assert (m["body"], m["own"], m["time"], m["areas"], m["image"]) == ("파일: 보고서 (최종).pdf", True, "오전 8:14", 0, False), m
m = mac.parse_cell([("AXButton", None, None, "프로필"), ("AXStaticText", "갑", None, None)] + FILE, C)
assert (m["body"], m["own"], m["name"], m["areas"]) == ("파일: 보고서 (최종).pdf", False, "갑", 0), m
raw, _ = mac.build_transcript([mac.parse_cell(FILE + [("AXStaticText", "오전 8:14", None, None)], C)])
assert [(x["sender"], x["text"]) for x in parse(raw)] == [("(나)", "파일: 보고서 (최종).pdf")], raw
assert mac.parse_cell([("AXGroup", None, (700, 0, 282, 80), "파일")], C)["kind"] == "other", "a file group with no name is not a message"
# macOS hands file names back decomposed (Korean as jamo): names compare in composed form, and a file reads composed.
import unicodedata  # noqa: E402
NFD = unicodedata.normalize("NFD", "/tmp/에이전트 테스트.txt")
assert NFD != "/tmp/에이전트 테스트.txt" and mac._same_name(NFD, "/tmp/에이전트 테스트.txt") and not mac._same_name(NFD, "/tmp/다른.txt")
assert not mac._same_name(None, "/tmp/x") and mac._nfc(None) is None
m = mac.parse_cell([("AXGroup", None, (700, 0, 282, 80), "파일"), ("AXStaticText", unicodedata.normalize("NFD", "보고서.pdf"), None, None)], C)
assert m["body"] == "파일: 보고서.pdf" and unicodedata.is_normalized("NFC", m["body"])
# A long message is cut at about 500 characters with an ellipsis; it reads back with the mark Bridge knows.
cut = mac.parse_cell([("AXTextArea", "가" * 498 + " …", (600, 0, 100, 20), None), ("AXButton", None, None, None)], C)
assert cut["body"] == "가" * 498 + "..." and messages.truncated(cut["body"]), cut["body"][-8:]
assert messages.same_text(cut["body"], "가" * 900), "a cut row matches the full text that was sent"
assert mac.parse_cell([("AXTextArea", "짧은 글 …", (600, 0, 100, 20), None)], C)["body"] == "짧은 글 …", "a short ellipsis stays"
m = mac.parse_cell([("AXImage", None, (700, 0, 282, 200), None), ("AXStaticText", "오후 3:00", None, None)], C)
assert (m["body"], m["own"], m["image"], m["areas"], m["time"]) == ("사진", True, True, 0, "오후 3:00"), m
# Measured gaps: own right gap 18, incoming left gap 60, even for a wide own bubble that starts left of centre.
assert mac.parse_cell([("AXTextArea", "긴 글", (98, 0, 264, 20), None)], (0, 380))["own"] is True
assert mac.parse_cell([("AXTextArea", "긴 답", (60, 0, 238, 20), None)], (0, 380))["own"] is False
m = mac.parse_cell([("AXButton", None, None, "프로필"), ("AXStaticText", "갑", None, None),
                    ("AXTextArea", "안녕", (700, 0, 282, 20), None), ("AXStaticText", "오후 1:00", None, None)], C)
assert (m["own"], m["name"], m["profile"], m["time"]) == (False, "갑", True, "오후 1:00"), "a profile row is never own"
m = mac.parse_cell([own_area, ("AXStaticText", "수정됨", None, None), ("AXStaticText", "오전 9:03, 안읽음 1", None, None)], C)
assert (m["own"], m["time"], m["edited"], m["sender"]) == (True, "오전 9:03", True, mac.OWN_SENDER), m
# With macOS set to 24-hour time KakaoTalk draws the clock without 오전/오후.
for label, clock in (("10:28", "10:28"), ("9:03, 안읽음 1", "9:03"), ("00:05", "00:05"), ("23:59", "23:59")):
    m = mac.parse_cell([own_area, ("AXStaticText", label, None, None)], C)
    assert (m["body"], m["time"], m["extra"]) == (own_area[1], clock, []), (label, m)
for label in ("안읽음 1", "10:28 회의"):
    assert mac.parse_cell([own_area, ("AXStaticText", label, None, None)], C)["time"] is None, label
m = mac.parse_cell([left_area], C)
assert (m["own"], m["time"], m["sender"]) == (False, None, None), "incoming senders are filled in by the transcript"
assert mac.parse_cell([("AXTextArea", "x", None, None)], C)["own"] is None, "no frame: side unknown, never own"
# Replies (#63). KakaoTalk 26.10.0 draws a reply's quote (~에게 답장 and the preview) without AX text: one text area,
# pushed down. Frames from the issue, on a window whose left edge is 0: body.y - cell.y is 42 for a plain profiled
# bubble, about 10 for a plain one without profile, 219 and 126 for replies.
W380 = (0, 380)
PROF = [("AXButton", None, None, "프로필")]


def incoming(cell_y, cell_h, body_y, name_y=None, body="네 좋습니다", quote=None):
    items = PROF + [("AXStaticText", "갑", (60, name_y, 100, 15), None)] if name_y is not None else []
    if quote is not None:
        items = items + [("AXTextArea", quote, (60, cell_y + 30, 219, 40), None)]
    items = items + [("AXTextArea", body, (60, body_y, 219, 16), None), ("AXStaticText", "오후 1:00", None, None)]
    return mac.parse_cell(items, W380, None, (0, cell_y, 363, cell_h))


m = incoming(3751, 65, 3793, name_y=3760)
assert (m["reply"], m["areas"], m["quote"], m["quote_box"], m["name"]) == (False, 1, None, None, "갑"), "dy 42: plain"
m = incoming(404, 243, 623, name_y=413)
assert (m["reply"], m["quote"], m["body"]) == (True, None, "네 좋습니다") and m["areas"] != 1, "dy 219: a reply"
assert m["single_text"], "a drawn-quote reply's body is its only text: full may still expand it"
# An emoticon above the text pushes the body down too; that is not a reply.
emo = mac.parse_cell([("AXImage", None, (60, 410, 110, 110), "이모티콘"), ("AXTextArea", "ㅋㅋ", (60, 530, 40, 16), None)],
                     W380, cell_frame=(0, 400, 363, 150))
assert not emo["reply"] and emo["quote_box"] is None, "emoticon + text is not a reply"
# An own plain bubble with a realistic frame (about 10 pt under its cell's top) stays one area: edit and unsend work.
mine = mac.parse_cell([("AXTextArea", "내 말", (300, 410, 60, 16), None)], W380, cell_frame=(0, 400, 380, 30))
assert not mine["reply"] and mine["areas"] == 1 and mine["own"] is True, "a plain own bubble is still an edit target"
# When macOS shows a legacy scrollbar (external mouse / Always), AXCell narrows by 17 px (363 in a 380 px window,
# 383 in a 400 px window): an own bubble stays 18 px from its cell's right edge (35 px from the window's right edge).
scroll_own = mac.parse_cell([("AXTextArea", "내 말", (169, 410, 176, 16), None)], W380, cell_frame=(0, 400, 363, 30))
assert scroll_own["own"] is True and scroll_own["sender"] == mac.OWN_SENDER and not scroll_own["reply"], scroll_own
scroll_wide_own = mac.parse_cell([("AXTextArea", "긴 내 말", (78, 410, 267, 40), None)], W380, cell_frame=(0, 400, 363, 60))
assert scroll_wide_own["own"] is True, "a max-width own bubble in a 363 px cell (left 78, right 18) is still own"
scroll_own_img = mac.parse_cell([("AXImage", None, (139, 410, 212, 140), "사진")], W380, cell_frame=(0, 400, 363, 160))
assert scroll_own_img["own"] is True, "an own photo ends 12 px from its 363 px cell (29 px from the window)"
scroll_400 = mac.parse_cell([("AXTextArea", "내 말", (305, 410, 60, 16), None)], (0, 400), cell_frame=(0, 400, 383, 30))
assert scroll_400["own"] is True, scroll_400
scroll_in = mac.parse_cell([("AXTextArea", "상대 말", (60, 410, 238, 16), None)], W380, cell_frame=(0, 400, 363, 30))
assert scroll_in["own"] is False, "incoming without profile stays incoming against the 363 px cell"
scroll_img_in = mac.parse_cell([("AXImage", None, (54, 410, 110, 110), "사진")], W380, cell_frame=(0, 400, 363, 130))
assert scroll_img_in["own"] is False, "incoming image at left 54 stays incoming"
assert mac.parse_cell([("AXTextArea", "가운데", (120, 410, 120, 16), None)], W380, cell_frame=(0, 400, 363, 30))["own"] is None
# Fail closed: missing window bounds or a narrow/displaced cell never turns an ambiguous box into an own message.
assert mac.parse_cell([("AXTextArea", "내 말", (285, 410, 60, 16), None)], None, cell_frame=(0, 400, 363, 30))["own"] is None
assert mac.parse_cell([("AXTextArea", "카드", (80, 410, 160, 16), None)], W380, cell_frame=(0, 400, 250, 30))["own"] is None
assert mac.parse_cell([("AXTextArea", "카드", (120, 410, 225, 16), None)], W380, cell_frame=(40, 400, 323, 30))["own"] is None
assert mac.parse_cell([("AXTextArea", "카드", (335, 410, 60, 16), None)], W380, cell_frame=(0, 400, 410, 30))["own"] is None
assert m["quote_box"] == (0, 428, 363, 195), "below the name line (413 + 15) down to the body, the cell's width"
m = incoming(647, 148, 773)
assert m["reply"] and m["areas"] == 2 and m["quote_box"] == (0, 647, 363, 126), "dy 126 without profile: a reply"
m = incoming(800, 36, 810)
assert (m["reply"], m["areas"], m["quote_box"]) == (False, 1, None), "dy 10 without profile: plain"
m = incoming(900, 40, 935)
assert m["reply"] and m["areas"] == 2, "without profile (an own bubble too) the threshold is 30"
m = incoming(404, 243, 623, name_y=413, quote="원래 메시지")
assert (m["reply"], m["quote"], m["body"], m["areas"]) == (True, "원래 메시지", "네 좋습니다", 2), "two areas: quote first"
m = mac.parse_cell([("AXTextArea", "인용", None, None), ("AXTextArea", "답", None, None)], W380)
assert (m["reply"], m["quote"], m["quote_box"], m["areas"]) == (True, "인용", None, 2), "two areas need no frame"
m = mac.parse_cell(PROF + [("AXStaticText", "갑", None, None), ("AXTextArea", "답", (60, 623, 219, 16), None)], W380,
                   None, (0, 404, 363, 243))
assert m["reply"] and m["quote_box"] == (0, 404, 363, 219), "a name without a frame: the box starts at the cell's top"
assert not mac.parse_cell([("AXTextArea", "답", (60, 623, 219, 16), None)], W380)["reply"], \
    "no cell frame: one area is plain"
assert not mac.parse_cell([("AXImage", None, (60, 623, 100, 100), "사진")], W380, None, (0, 404, 363, 243))["reply"], \
    "only a text body is checked"
# build_transcript lines replies up with the emitted messages; a plain message is None.
rows = [incoming(3751, 65, 3793, name_y=3760, body="일반"), incoming(404, 243, 623, name_y=413),
        incoming(800, 90, 880, body="또", quote="인용문")]
for r in rows:
    r["time"] = "오후 1:00"
replies, sources = [], []
raw, _ = mac.build_transcript(rows, sources, None, replies)
assert len(replies) == len(sources) == len(parse(raw)) == 3, (replies, raw)
assert replies == [None, {"quote": None, "quote_box": [0, 428, 363, 195]},
                   {"quote": "인용문", "quote_box": [0, 800, 363, 80]}], replies


def msg(body, own=True, clock=None):
    return {"kind": "message", "body": body, "own": own, "sender": mac.OWN_SENDER if own else mac.UNKNOWN_SENDER,
            "time": clock, "edited": False, "areas": 1}


rows = [{"kind": "gap"}, {"kind": "date", "date": "2026년 11월 29일 토요일"},
        msg("하나", False), msg("둘\n\n  셋", False, "오후 2:01"),
        msg("내 글"), msg("내 둘째", clock="오후 2:02"),
        msg("삭제된 메시지입니다.", False), msg("다음", True, "오후 2:05"),
        {"kind": "other"}, msg("마지막", True), {"kind": "end"}]
raw, skipped = mac.build_transcript(rows)
assert skipped == 0, skipped
assert raw.splitlines() == [
    "2026년 11월 29일 토요일",
    "[(알 수 없음)] [오후 2:01] 하나", "[(알 수 없음)] [오후 2:01] 둘", "", "  셋",
    "[(나)] [오후 2:02] 내 글", "[(나)] [오후 2:02] 내 둘째",
    "[(알 수 없음)] [오후 2:02] 삭제된 메시지입니다.", "[(나)] [오후 2:05] 다음",
    "[(나)] [오후 2:05] 마지막"], raw
got = parse(raw)
assert [(x["sender"], x["time"], x["text"], x["date"]) for x in got] == [
    ("(알 수 없음)", "오후 2:01", "하나", "2026년 11월 29일"), ("(알 수 없음)", "오후 2:01", "둘\n셋", "2026년 11월 29일"),
    ("(나)", "오후 2:02", "내 글", "2026년 11월 29일"), ("(나)", "오후 2:02", "내 둘째", "2026년 11월 29일"),
    ("(알 수 없음)", "오후 2:02", "삭제된 메시지입니다.", "2026년 11월 29일"), ("(나)", "오후 2:05", "다음", "2026년 11월 29일"),
    ("(나)", "오후 2:05", "마지막", "2026년 11월 29일")], got
# Senders: a profile row names the run; nameless incoming messages carry it over own messages; a date line ends it.


def named(body, name, clock=None):
    return {**msg(body, False, clock), "profile": True, "name": name}


raw, _ = mac.build_transcript([msg("누구?", False, "오전 8:00"), named("하이", "갑"), msg("또", False, "오전 9:00"),
                               msg("내 답", True, "오전 9:01"), msg("이어서", False, "오전 9:02"),
                               named("저도", "을", "오전 9:03"), msg("을 둘째", False, "오전 9:04"),
                               {"kind": "date", "date": "2026년 11월 30일 일요일"}, msg("다음날", False, "오전 1:00"),
                               {**msg("", False, "오전 1:01"), "body": "사진"}])
assert [(x["sender"], x["text"]) for x in parse(raw)] == [
    ("(알 수 없음)", "누구?"), ("갑", "하이"), ("갑", "또"), ("(나)", "내 답"), ("갑", "이어서"), ("을", "저도"),
    ("을", "을 둘째"), ("(알 수 없음)", "다음날"), ("(알 수 없음)", "사진")], raw
raw, skipped = mac.build_transcript([{"kind": "date", "date": "2026년 11월 28일 금요일"}, msg("시간 없음", False),
                                     {"kind": "date", "date": "2026년 11월 29일 토요일"}, msg("새날", True, "오전 1:00")])
assert skipped == 1 and "시간 없음" not in raw, "a message with no time that day is skipped, never glued on"
assert [x["text"] for x in parse(raw)] == ["새날"]

# --- chat-window detection, Spaces, construction ---

clock = Clock()
room = Room("방", [("안녕", False, "오전 9:00")])
other = Room("다른 방")
app = App(room, other)
win = backend(app, clock)
found = win.chat_windows()
assert sorted(found) == ["다른 방", "방"] and len(found["방"]) == 1, "focused + listed copies of one window are one handle"
assert repr(found["방"][0]) == "<ChatWindow>", "handles never print titles"
not_chat = El("AXWindow", El("AXScrollArea", El("AXTable")), AXTitle="설정")
app.rooms.append(type("R", (), {"window": not_chat})())
assert "설정" not in win.chat_windows(), "a window without input and 전송 is not a chat window"
app.rooms.pop()
# Scrolled up when a message arrives: a new-message preview (profile, name, a text area in its own scroll area) lies
# over the bottom of the message list (live). It is not a second input: the window stays a chat window.
peek = Room("미리보기 방", [("안녕", False, "오전 9:00")])
view = peek.window.kids[1]
view.pos, peek.table.a["AXParent"] = (100, 100, 800, 400), view
peek.input.pos = (110, 560, 780, 60)
overlay = [El("AXButton", AXDescription="프로필", frame=(230, 470, 24, 24)), text("갑"),
           El("AXScrollArea", El("AXTextArea", AXValue="새 글", frame=(300, 472, 50, 16)), frame=(300, 472, 50, 16))]
peek.window.kids[2:2] = overlay
parts = mac._parts(peek.window)
assert parts and parts["input"] is peek.input, "the preview over the list is not the input"
app.rooms.append(peek)
assert "미리보기 방" in win.chat_windows()
app.rooms.pop()
peek.table.a["AXParent"] = None  # without frames two candidate inputs stay ambiguous: not a chat window
assert mac._parts(peek.window) is None
space = App(room, other, space=True)
assert sorted(backend(space).chat_windows()) == ["방"], "on another Space only the focused window is found"
assert code(lambda: backend(App(room, main_title="로그인"))) == "kakao_not_running", "signed out"
assert code(lambda: mac.MacOS(pid_of=lambda b: None, trusted=lambda: True, app=forbidden)) == "kakao_not_running"
assert code(lambda: mac.MacOS(pid_of=lambda b: 1, trusted=lambda: False, app=forbidden)) == "no_accessibility"

# --- reading ---
h = found["방"][0]
room.add(date_row("2026년 11월 29일 토요일"))
room.add("첫 줄\n둘째 줄", own=True, clock=None)
room.add("같은 분", own=True, clock="오후 2:01", edited=True)
got = parse(win.read_raw(h))
assert [(x["sender"], x["time"], x["text"]) for x in got] == [
    ("(알 수 없음)", "오전 9:00", "안녕"), ("(나)", "오후 2:01", "첫 줄\n둘째 줄"), ("(나)", "오후 2:01", "같은 분")], got
assert got[-1]["date"] == "2026년 11월 29일"
assert win.last_meta == {"sender_source": [None, "self_position", "self_position"], "skipped": 0, "older_hidden": False,
                         "split": False, "unreadable": 0, "time_from": ["own", "next", "own"],
                         "reply": [None, None, None], "window": [100, 50, Room.W, 600], "view": None}, \
    "coverage: one sender_source per message (no profile row: unknown), nothing skipped, no 지난 대화 보기 row"
assert code(lambda: win.read_raw(found["다른 방"][0])) == "empty_transcript"

# Group room: a profile row names the sender, the next nameless message inherits it; a photo reads as 사진.
grp = Room("단톡")
grp.add(El("AXRow", El("AXCell", El("AXButton", El("AXImage", frame=(100, 0, 40, 40)), AXDescription="프로필"), text("갑"),
                       El("AXTextArea", AXValue="안녕하세요", frame=(160, 0, 200, 30)))))
grp.add("두 번째", own=False, clock="오전 9:00")
grp.add(El("AXRow", El("AXCell", El("AXImage", frame=(682, 0, 200, 200)), text("오전 9:01"))))
gwin = backend(App(grp))
got = parse(gwin.read_raw(gwin.chat_windows()["단톡"][0]))
assert [(x["sender"], x["time"], x["text"]) for x in got] == [
    ("갑", "오전 9:00", "안녕하세요"), ("갑", "오전 9:00", "두 번째"), ("(나)", "오전 9:01", "사진")], got
assert gwin.last_meta["sender_source"] == ["explicit", "grouped", "self_position"], gwin.last_meta
assert code(lambda: gwin.edit_last(gwin.chat_windows()["단톡"][0], "사진", "x")) == "bubble_not_last", \
    "a photo is never an edit target"
# A reply in the tree (#63): one text area, pushed down by the drawn quote. _rows hands parse_cell the AXCell's frame,
# read_raw reports it in last_meta (reply, window), and an own reply is never an edit or unsend target.
rep = Room("답장방")
rep.add(El("AXRow", El("AXCell", El("AXButton", AXDescription="프로필"),
                       El("AXStaticText", AXValue="갑", frame=(160, 109, 40, 15)),
                       El("AXTextArea", AXValue="네 좋습니다", frame=(160, 319, 219, 16)), text("오후 1:00"),
                       frame=(100, 100, 800, 243))))
rep.add("일반 글", own=True, clock="오후 1:01")
rep.add(El("AXRow", El("AXCell", El("AXTextArea", AXValue="확인했습니다", frame=(682, 476, 200, 16)), text("오후 1:02"),
                       frame=(100, 350, 800, 148))))
rep.table.a["AXParent"] = El("AXScrollArea", frame=(100, 90, 800, 480))  # the message list's viewport
rwin = backend(App(rep))
rh = rwin.chat_windows()["답장방"][0]
assert [x["text"] for x in parse(rwin.read_raw(rh))] == ["네 좋습니다", "일반 글", "확인했습니다"]
assert rwin.last_meta["reply"] == [{"quote": None, "quote_box": [100, 124, 800, 195]}, None,
                                   {"quote": None, "quote_box": [100, 350, 800, 126]}], rwin.last_meta["reply"]
assert rwin.last_meta["window"] == [100, 50, Room.W, 600] and rwin.last_meta["view"] == [100, 90, 800, 480]
assert code(lambda: rwin.edit_last(rh, "확인했습니다", "x")) == "bubble_is_reply", "an own reply is never edited"

# read_all presses gaps while they add rows, and stops at a press that adds none.
hist = Room("기록", [("최근", False, "오후 3:00")])
pressed = []


def load_older(button):
    pressed.append(1)
    rows_ = hist.table.kids
    i = next(i for i, r in enumerate(rows_) if r.kids[0].kids and r.kids[0].kids[0] is button)
    if len(pressed) == 1:
        rows_[i:i + 1] = [gap_row({"AXPress": load_older}), hist.message("옛날", False, "오전 8:00")]


hist.table.kids.insert(0, gap_row({"AXPress": load_older}))
happ = App(hist)
hwin = backend(happ, Clock())
hh = hwin.chat_windows()["기록"][0]
assert [x["text"] for x in parse(hwin.read_all(hh))] == ["옛날", "최근"] and len(pressed) == 2, pressed
assert hwin.last_load == {"stop_reason": "no_new_rows"} and hwin.last_meta["older_hidden"] is True, \
    "a press that adds nothing is not proof of the start: the gap row is still there"
assert hwin.last_meta["split"] is False, "a gap above every message does not split the window"
# The overall budget ending the wait is a timeout, not a press that added nothing.
slow = Room("느린 방", [("최근", False, "오후 3:00")])
slow.table.kids.insert(0, gap_row({"AXPress": lambda button: None}))
budget, mac.HISTORY_BUDGET_S = mac.HISTORY_BUDGET_S, 1.0
try:
    swin2 = backend(App(slow), Clock())
    swin2.read_all(swin2.chat_windows()["느린 방"][0])
finally:
    mac.HISTORY_BUDGET_S = budget
assert swin2.last_load == {"stop_reason": "timeout"}, swin2.last_load
mid = Room("중간", [("앞", False, "오전 1:00")])
mid.table.kids.append(gap_row({}))
mid.add("뒤", own=False, clock="오전 2:00")
mwin = backend(App(mid))
mwin.read_raw(mwin.chat_windows()["중간"][0])
assert mwin.last_meta["split"] is True and mwin.last_meta["older_hidden"] is True, "a gap between messages splits it"
# A bubble it cannot read (an expired file: a 파일 group with no name; a kind it does not know) between messages is
# counted, so no reader claims an unbroken window. One before the first message or after the last is not between.
odd = Room("모름", [("앞", False, "오전 1:00")])
odd.table.kids.insert(0, El("AXRow", El("AXCell", El("AXGroup", AXDescription="파일"))))
odd.table.kids.append(El("AXRow", El("AXCell", El("AXGroup", AXDescription="파일"))))
odd.add("뒤", own=False, clock="오전 2:00")
odd.table.kids.append(El("AXRow", El("AXCell", El("AXGroup", AXDescription="파일"))))
owin2 = backend(App(odd))
assert [x["text"] for x in parse(owin2.read_raw(owin2.chat_windows()["모름"][0]))] == ["앞", "뒤"]
assert owin2.last_meta["unreadable"] == 1 and owin2.last_meta["split"] is False, owin2.last_meta

# --- draft guard ---
room.input.a["AXValue"] = "쓰는 중"
assert code(lambda: win.check_input(h)) == "input_not_empty"
assert code(lambda: win.send_text(h, "x")) == "input_not_empty" and room.input.a["AXValue"] == "쓰는 중"
room.input.a["AXValue"] = ""
room.input.fail = {"AXValue": -25200}
assert code(lambda: win.check_input(h)) == "control_not_found", "an unreadable input box is never taken for empty"
room.input.fail = {}

# --- send ---
before = len(room.table.kids)
win.send_text(h, "보낼 글")  # AXPress raises kAXErrorFailure while sending: no error comes out
assert len(room.table.kids) == before + 1 and room.input.a["AXValue"] == ""
assert parse(win.read_raw(h))[-1]["text"] == "보낼 글"

room.on_set = room.input.on["set:AXValue"]
room.input.on["set:AXValue"] = lambda el, v: el.a.__setitem__("AXValue", v[:-1])
assert code(lambda: win.send_text(h, "잘림")) == "paste_mismatch"
assert room.input.a["AXValue"] == "" and room.send.done == ["AXPress"], "mismatch: box emptied, nothing pressed"
room.input.on["set:AXValue"] = room.on_set

room.send.a["AXEnabled"] = False
assert code(lambda: win.send_text(h, "막힘")) == "control_not_found" and room.input.a["AXValue"] == ""
assert room.send.done == ["AXPress"], "a disabled 전송 is not pressed"
room.send.a["AXEnabled"] = lambda: bool(room.input.a["AXValue"])

h_stale = win.chat_windows()["방"][0]
room.window.a["AXTitle"] = "바뀐 제목"
assert code(lambda: win.send_text(h_stale, "x")) == "control_not_found", "a retitled window is not the same chat"
room.window.a["AXTitle"] = "방"

room.send.on["AXPress"] = lambda el: (_ for _ in ()).throw(AXFailure(-25204, "AXPress"))
win.send_text(h, "타임아웃")  # any answer after the press is swallowed
room.send.on["AXPress"] = room._press_send
room.input.a["AXValue"] = ""

# --- edit and unsend targeting ---
room.add("남의 글", own=False, clock="오후 2:10")
assert code(lambda: win.edit_last(h, "보낼 글", "새 글")) == "bubble_not_last", "the last message is not ours"
assert code(lambda: win.unsend_last(h, True, "보낼 글")) == "bubble_not_last"
room.table.kids[-2:-1] = []
room.add(El("AXRow", El("AXCell", El("AXImage"))))
assert code(lambda: win.edit_last(h, "보낼 글", "새 글")) == "bubble_not_last", "an unknown cell below the target"
room.table.kids[-2:-1] = []
room.add("타임아웃")
assert code(lambda: win.edit_last(h, "다른 글", "새 글")) == "bubble_mismatch"
assert code(lambda: win.unsend_last(h, True, "다른 글")) == "bubble_mismatch"
assert "AXShowMenu" not in room.last_area().done, "no menu opened on a mismatch"
lonely = Room("빈 방", [("받기만", False, "오전 1:00")])
lwin = backend(App(lonely))
assert code(lambda: lwin.edit_last(lwin.chat_windows()["빈 방"][0], "x", "y")) == "bubble_not_found"

for titles, call, expected in (
        ([("복사하기", True)], lambda: win.edit_last(h, "타임아웃", "새"), "menu_unexpected"),
        ([("수정", True), ("수정", True)], lambda: win.edit_last(h, "타임아웃", "새"), "menu_unexpected"),
        ([("수정", False)], lambda: win.edit_last(h, "타임아웃", "새"), "menu_unexpected"),
        ([("나에게서만 삭제", True)], lambda: win.unsend_last(h, True, "타임아웃"), "unsend_unavailable"),
        ([("모두에게서 삭제", False)], lambda: win.unsend_last(h, True, "타임아웃"), "unsend_unavailable"),
        ([("모두에게서 삭제", True), ("모두에게서 삭제", True)], lambda: win.unsend_last(h, True, "타임아웃"), "menu_unexpected"),
        ([("모두에게서 삭제", True)], lambda: win.unsend_last(h, False, "타임아웃"), "menu_unexpected")):
    room.menu_titles, room.pressed_items = titles, []
    assert code(call) == expected, (titles, expected)
    assert room.pressed_items == [] and room.menu.done == ["AXCancel"], "menu cancelled, nothing pressed"
    assert not [k for k in room.last_area().kids if k.a["AXRole"] == "AXMenu"]
del room.menu_titles

area = room.last_area()
area.on["AXShowMenu"] = lambda a: None
assert code(lambda: win.edit_last(h, "타임아웃", "새")) == "menu_not_found"
area.on["AXShowMenu"] = room._show_menu

# The chat changes while the menu is open: nothing is pressed.
real_show = room._show_menu
room._show_menu = None
area.on["AXShowMenu"] = lambda a: (real_show(a), room.add("끼어든 글", own=False, clock="오후 2:30"))
room.pressed_items = []
assert code(lambda: win.unsend_last(h, True, "타임아웃")) == "bubble_not_last" and room.pressed_items == []
room.table.kids[-2:-1] = []
area.on["AXShowMenu"] = real_show
room._show_menu = real_show

# The open menu goes stale before the press (live, 26.10.0): a reversible item is pressed on a menu opened anew, once.
def stale_menus(times):
    left = [times]

    def show(a):
        real_show(a)
        if left[0]:
            left[0] -= 1
            for k in room.menu.kids:
                k.attr = lambda name, default=None, k=k: k.a.get(name, default)  # it still reads; only the press fails
                k.stale = True
    return show


area.on["AXShowMenu"], room.pressed_items = stale_menus(1), []
win.edit_last(h, "타임아웃", "타임아웃 고침")
assert room.pressed_items == ["수정"] and area.a["AXValue"] == "타임아웃 고침"
area.a["AXValue"] = "타임아웃"
for call in (lambda: win.edit_last(h, "타임아웃", "새"), lambda: win.unsend_last(h, False, "타임아웃")):
    area.on["AXShowMenu"], room.pressed_items = stale_menus(2), []
    assert code(call) == "menu_not_found" and room.pressed_items == []
    assert not [k for k in area.kids if k.a["AXRole"] == "AXMenu"], "no menu is left open"
# Giving up after a first press leaves a mode that shows late after all; before any press there is nothing to leave.
left, seen = [], win._locate(h, "타임아웃", "changed")
for menus, title, want in ((2, "수정", [1]), (0, "없는 항목", [])):
    left.clear()
    area.on["AXShowMenu"] = stale_menus(menus)
    got = code(lambda: win._press_mode_item(h, seen, title, lambda: False, lambda: left.append(1)))
    assert left == want and got is not None, (got, left)
# 모두에게서 삭제 cannot be undone and may have acted before the error: never pressed twice, Bridge reads the outcome.
area.on["AXShowMenu"], room.pressed_items = stale_menus(1), []
win.unsend_last(h, True, "타임아웃")
assert room.pressed_items == [] and area.done.count("AXShowMenu") and room.last_area() is area
win._cancel(room.menu)
area.on["AXShowMenu"] = real_show
# With the menu open only the end of the chat is read again: reading a long chat takes seconds.
first, reads = room.table.kids[0], []
first.kids[0].a["before"] = lambda: reads.append(1)
target = win._locate(h, "타임아웃", "changed")
menu = win._menu(target["el"])
assert reads
reads.clear()
win._still_last(h, target, menu)
assert reads == [], "older rows are not read while the menu is open"
win._cancel(menu)
del first.kids[0].a["before"]

# Edit mode that does not show the original: 닫기, nothing typed.
room.edit_btn.done, room.input.sets = [], []
orig_item = room._item


def wrong_fill(a, item):
    orig_item(a, item)
    if item.a["AXTitle"] == "수정":
        room.input.a["AXValue"] = "다른 내용"


room._item = wrong_fill
area.on["AXShowMenu"] = lambda a: real_show(a)
assert code(lambda: win.edit_last(h, "타임아웃", "새 글")) == "edit_unverified"
assert room.close_btn.done and room.editing is None and room.input.sets == [] and room.edit_btn.done == []
room._item = orig_item

# Edit happy path: the 수정 button's kAXErrorFailure is swallowed, the row changes.
win.edit_last(h, "타임아웃", "고친 글")
assert room.edit_btn.done == ["AXPress"] and room.input.a["AXValue"] == ""
last = parse(win.read_raw(h))[-1]
assert last["text"] == "고친 글" and last["sender"] == "(나)", last

# Unsend for everyone presses exactly that one item, once.
room.pressed_items = []
n = len(room.table.kids)
win.unsend_last(h, True, "고친 글")
assert room.pressed_items == ["모두에게서 삭제"] and len(room.table.kids) == n - 1

# Only for me: selection mode, tick exactly this message, 확인, a sheet that must read exactly right, 삭제.
room.add("내 것만")
room.pressed_items = []
n = len(room.table.kids)
win.unsend_last(h, False, "내 것만")
assert room.pressed_items == ["나에게서만 삭제"] and room.ok.done == ["AXPress"] and room.delete.done == ["AXPress"]
assert len(room.table.kids) == n - 1 and room.extra == [] and room.window.kids == room.saved_kids
assert "내 것만" not in [x["text"] for x in parse(win.read_raw(h))]
room.add("둘째 것")
room.sheet_texts = ["나에게서만 삭제", "다른 문구"]
assert code(lambda: win.unsend_last(h, False, "둘째 것")) == "menu_unexpected"
assert room.delete.done == [] and room.sheet_cancel.done == ["AXPress"] and room.cancel.done == ["AXPress"]
assert room.extra == [] and room.window.kids == room.saved_kids and parse(win.read_raw(h))[-1]["text"] == "둘째 것"
room.sheet_texts = ["나에게서만 삭제", "현재 사용중인 기기에서만 삭제됩니다."]
room.tick_other = True
assert code(lambda: win.unsend_last(h, False, "둘째 것")) == "menu_unexpected"
assert room.ok.done == [] and room.cancel.done == ["AXPress"], "another message ticked: 취소, never 확인"
assert parse(win.read_raw(h))[-1]["text"] == "둘째 것"
room.tick_other = False

# read_all: a popover saying no older history is cancelled, its 톡클라우드 button never pressed, pressing stops.
old = Room("오래된 방", [("남은 글", False, "오후 4:00")])
cloud = El("AXButton", AXTitle="톡클라우드 알아보기")
presses = []


def no_history(button):
    presses.append(1)
    cell = next(r.kids[0] for r in old.table.kids if r.kids[0].kids and r.kids[0].kids[0] is button)
    cell.kids.append(El("AXPopover", text("대화를 불러올 수 없습니다."), cloud,
                        on={"AXCancel": lambda pop: cell.kids.remove(pop)}))


old.table.kids.insert(0, gap_row({"AXPress": no_history}))
owin = backend(App(old))
oh = owin.chat_windows()["오래된 방"][0]
assert [x["text"] for x in parse(owin.read_all(oh))] == ["남은 글"] and presses == [1] and cloud.done == []
assert owin.last_load == {"stop_reason": "server_refused"}
short = backend(App(Room("짧은 방", [("하나", False, "오후 1:00")])))
short.read_all(short.chat_windows()["짧은 방"][0])
assert short.last_load == {"stop_reason": "end_of_list"} and short.last_meta["older_hidden"] is False, \
    "no 지난 대화 보기 row at all: end_of_list (Bridge still never claims the whole history)"
assert not [k for k in old.table.kids[0].kids[0].kids if k.a["AXRole"] == "AXPopover"], "popover closed"

# A window that vanished.
gone = win.chat_windows()["다른 방"][0]
win.close_window(gone, wait=1.0)
assert other.closer.done == ["AXPress"]
assert code(lambda: win.read_raw(gone)) == "control_not_found"
assert code(lambda: win.send_text(gone, "x")) == "control_not_found"

# --- the chat list: open_room, list_action, unread_rooms ---


class ChatList:
    """The main window's chat list. Each row's cell takes AXShowMenu and grows the row menu."""

    def __init__(self, rows, target=None):
        self.target = target or Room("열 방")
        self.table = El("AXTable", frame=(0, 100, 300, 72 * max(len(rows), 1)))
        self.bar = El("AXScrollBar", AXOrientation="AXVerticalOrientation", AXValue=0.0)
        self.scroll = El("AXScrollArea", self.table, self.bar, frame=(0, 100, 300, 144))
        self.table.a["AXParent"] = self.scroll
        self.dead_menus = 0  # AXShowMenu calls that "succeed" and open nothing, like a stale list
        self.main = El("AXWindow", self.scroll, El("AXScrollArea", El("AXList")),
                       AXIdentifier="Main Window", AXTitle="카카오톡")
        self.shown, self.pressed, self.state = [], [], {"focused": None}
        self.disabled, self.missing, self.submenu = set(), set(), set()
        self.redraw = self.break_after_press = False
        self.late_menus, self.clock = 0, None  # menus that turn up only after the code stopped waiting
        self.lazy = []  # rows whose cell is built only once the list scrolls
        self.bar.on["set:AXValue"] = self._scrolled
        self.chat_item = El("AXMenuItem", AXTitle="채팅", on={"AXPress": lambda e: self.shown.append(self.main)})
        menubar = El("AXMenuBar", El("AXMenuBarItem", El("AXMenu", El("AXMenuItem", AXTitle="창 닫기"),
                                                         self.chat_item), AXTitle="창"))
        self.el = El("AXApplication", AXWindows=lambda: list(self.shown),
                     AXMainWindow=lambda: self.shown[0] if self.shown else None,
                     AXFocusedWindow=lambda: self.state["focused"], AXMenuBar=menubar)
        for r in rows:
            self.add(**r) if isinstance(r, dict) else self.add(r)

    def add(self, title, muted=False, pinned=False, unread=0, lazy=False):
        info = {"title": title, "muted": muted, "pinned": pinned, "unread": unread}
        cell = El("AXCell", on={"AXShowMenu": lambda c: self._show(c, info)})
        info["cell"] = cell
        self._render(info)
        row = El("AXRow", frame=(0, 100 + 72 * len(self.table.kids), 300, 72))
        row.kids = [] if lazy else [cell]
        if lazy:
            self.lazy.append((row, cell))
        info["row"] = row
        self.table.kids.append(row)
        return info

    def _scrolled(self, bar, value):
        bar.a["AXValue"] = value
        for row, cell in self.lazy:
            row.kids = [cell]
        self.lazy = []

    def _render(self, info):
        flags = "".join([", 알림 끄기"] * info["muted"] + [", 핀 설정됨"] * info["pinned"])
        cell = info["cell"]
        menus = [k for k in cell.kids if k.a["AXRole"] == "AXMenu"]
        cell.kids[:] = [El("AXButton", AXDescription="프로필"), text(info["title"]), text("오후 1:00" + flags),
                        El("AXScrollArea", El("AXTextField", AXValue="미리보기"))] + (
            [text(f"안읽음 {info['unread']}")] if info["unread"] else []) + menus

    def _show(self, cell, info):
        if self.dead_menus:
            self.dead_menus -= 1
            return
        if self.late_menus:
            self.late_menus -= 1
            due = self.clock.t + 2.1  # just after the code stopped waiting

            def late():
                if self.clock.t >= due and not [k for k in cell.kids if k.a["AXRole"] == "AXMenu"]:
                    self._menu(cell, info)
                    self.late_menu = self.menu
                    cell.a.pop("before", None)
            cell.a["before"] = late
            return
        self._menu(cell, info)

    def _menu(self, cell, info):
        titles = ["채팅방 열기", "보이스톡", "채팅방 이름 설정", "채팅방 상단 고정", "즐겨찾기", "알림", "읽음 처리",
                  "새폴더 만들기", "조용한 채팅방으로 보관", "채팅방 나가기"]
        items = []
        for t in titles:
            if t in self.missing:
                continue
            enabled = t not in self.disabled and not (t == "읽음 처리" and not info["unread"])
            items.append(El("AXMenuItem", AXTitle=t, AXEnabled=enabled,
                            on={"AXPress": lambda e, t=t: self._press(cell, info, e, t)}))
        menu = El("AXMenu", *items, on={"AXCancel": lambda m: cell.kids.remove(m)})
        cell.kids.append(menu)
        self.menu = menu

    def _press(self, cell, info, item, title):
        self.pressed.append(title)
        if title in self.submenu:
            item.kids.append(El("AXMenu", El("AXMenuItem", AXTitle="1시간")))
            return  # the menu stays open on its submenu
        cell.kids.remove(self.menu)
        if self.break_after_press:
            self.table.stale = True
        if title == "채팅방 열기":
            self.state["focused"] = Same(self.target.window)
        elif title == "알림":
            info["muted"] = not info["muted"]
            if self.redraw:  # the list draws the row anew: the old cell is gone
                cell.stale = True
                fresh = El("AXCell", on={"AXShowMenu": lambda c: self._show(c, info)})
                info["cell"] = fresh
                info["row"].kids = [fresh]
                self._render(info)
                return
        elif title == "채팅방 상단 고정":
            info["pinned"] = not info["pinned"]
        elif title == "읽음 처리":
            info["unread"] = 0
        elif title == "조용한 채팅방으로 보관":
            self.table.kids[:] = [r for r in self.table.kids if r.kids[0] is not cell]
            return
        elif title == "채팅방 나가기":
            self.shown.append(El("AXWindow", El("AXSheet", text("나가시겠습니까?"), El("AXButton", AXTitle="나가기"))))
            return
        self._render(info)


def lister(rows, target=None):
    chat = ChatList(rows, target)
    chat.clock = Clock()
    return backend(chat, chat.clock), chat


w, chat = lister(["가", "열 방", "나"])
opened = w.open_room("열 방")
assert opened.title == "열 방" and chat.pressed == ["채팅방 열기"] and chat.chat_item.done == ["AXPress"]
w, chat = lister(["열 방", "열 방"])
assert code(lambda: w.open_room("열 방")) == "room_ambiguous" and chat.pressed == []
w, chat = lister(["가"])
assert code(lambda: w.open_room("열 방")) == "room_not_found" and chat.pressed == []
w, chat = lister(["열 방"])
chat.disabled.add("채팅방 열기")
assert code(lambda: w.open_room("열 방")) == "menu_not_found" and chat.pressed == [] and chat.menu.done == ["AXCancel"]
# Row menu reliability: 창 > 채팅 before every try, the row scrolled into view, one retry, then menu_not_found.
w, chat = lister(["가", "나", "다", "라", "열 방"])
chat.dead_menus = 1
assert w.open_room("열 방").title == "열 방" and chat.chat_item.done == ["AXPress", "AXPress"], chat.chat_item.done
assert chat.bar.sets and abs(chat.bar.sets[-1][1] - 1.0) < 1e-9, chat.bar.sets  # the last row: scrolled to the end
w, chat = lister(["가", "열 방", "다", "라", "마"])
w.open_room("열 방")
assert abs(chat.bar.sets[-1][1] - (172 - 100 - 72 + 36) / (360 - 144)) < 1e-9, chat.bar.sets
w, chat = lister(["열 방"])
chat.dead_menus = 2
assert code(lambda: w.open_room("열 방")) == "menu_not_found" and chat.pressed == [] and len(chat.chat_item.done) == 2
w, chat = lister(["나와의 채팅, 열 방"])
assert w.open_room("열 방").title == "열 방", "your own chat's row matches by name"

# list_action: state comes from the row's flags read back, never from the press.
asked = []
w, chat = lister(["가", {"title": "열 방", "unread": 3}, {"title": "조용", "muted": True, "pinned": True}])
assert code(lambda: w.list_action("열 방", "mute", lambda k: (asked.append(k), False)[1])) == "not_approved"
assert asked == ["room"] and chat.pressed == [], "asked before any menu opens"
assert w.list_action("열 방", "mute") == {"room": "열 방", "action": "mute", "kind": "chat", "muted": True}
assert w.list_action("열 방", "pin")["pinned"] is True
assert w.list_action("열 방", "read")["unread"] == 0
# Nothing unread: 읽음 처리 is disabled (live), so the room is already read; the menu is cancelled, nothing pressed.
pressed = list(chat.pressed)
assert w.list_action("열 방", "read") == {"room": "열 방", "action": "read", "kind": "chat", "unread": 0,
                                         "already_read": True}
assert chat.menu.done == ["AXCancel"] and chat.pressed == pressed
# A message that comes in while the menu is open: the row read again shows it, so already_read is not claimed.
w3, chat3 = lister(["조용한 방"])
real_menu = chat3._menu


def menu_then_message(cell, info):
    real_menu(cell, info)  # built while nothing is unread: 읽음 처리 disabled
    info["unread"] = 1
    chat3._render(info)
chat3._menu = menu_then_message
assert code(lambda: w3.list_action("조용한 방", "read")) == "menu_not_found" and chat3.pressed == []
assert chat3.menu.done == ["AXCancel"]
# A disabled 읽음 처리 next to an unread count is not that case: refused as before.
w2, chat2 = lister([{"title": "새 방", "unread": 2}])
chat2.disabled.add("읽음 처리")
assert code(lambda: w2.list_action("새 방", "read")) == "menu_not_found" and chat2.pressed == []
assert chat2.menu.done == ["AXCancel"]
# mute toggles: the muted room turns its notifications back on through the same item.
assert w.list_action("조용", "mute")["muted"] is False and chat.pressed[-1] == "알림"
assert w.list_action("조용", "mute")["muted"] is True, "and off again: two toggles end where they started"
# A pinned room cannot be unpinned through AX (the item gains a submenu): refused, and no item is pressed.
pressed = list(chat.pressed)
assert code(lambda: w.list_action("조용", "pin")) == "not_supported" and chat.pressed == pressed
# B1: nothing after the press raises; a submenu is cancelled and reported, the state not claimed.
chat.submenu.add("알림")
out = w.list_action("가", "mute")
assert out["note"].startswith("pressed;") and "muted" not in out and chat.menu.done == ["AXCancel"], out
chat.submenu.clear()
taps = len(chat.chat_item.done)
w.list_action("가", "mute")
assert len(chat.chat_item.done) == taps + 1, "the table held is reused after the press: no second 창 > 채팅"
# A redraw after the press: the old cell goes stale, the row is read again where it was.
chat.redraw = True
assert w.list_action("가", "mute")["muted"] is False
chat.redraw = False
# A failure while reading back: the result says pressed, without a state, and nothing raises.
chat.break_after_press = True
out = w.list_action("가", "mute")
assert out == {"room": "가", "action": "mute", "kind": "chat", "note": "pressed; the state was not read back"}, out
chat.break_after_press = chat.table.stale = False
chat.missing.add("채팅방 상단 고정")
assert code(lambda: w.list_action("가", "pin")) == "menu_not_found" and chat.menu.done == ["AXCancel"]
chat.missing.clear()
assert w.list_action("가", "hide")["hidden"] is True
assert code(lambda: w.list_action("가", "mute")) == "room_not_found"
# B2: leaving is not available: refused before any question, backup, window or menu.
asked, presses = [], list(chat.pressed)
w.backup = lambda t, raw: forbidden()
taps = len(chat.chat_item.done)
assert code(lambda: w.list_action("열 방", "leave", lambda k: asked.append(k) or True, auto=True)) == "unsupported_on_macos"
assert asked == [] and chat.pressed == presses and len(chat.chat_item.done) == taps
w.backup = None
assert code(lambda: w.list_action("열 방", "archive")) == "not_supported"

# An app that refuses the one-call read of a whole element is asked attribute by attribute, never taken for empty.
refused = El("AXTextArea", El("AXMenu"), frame=(1, 2, 3, 4), fail={"many": -25200}, AXValue="글")
assert mac._node(refused, "AXValue") == ["AXTextArea", refused.kids, "글"]
refused.fail["many"] = -25202
try:
    mac._node(refused)
    raise AssertionError("a vanished element must raise")
except AXFailure as e:
    assert e.code == -25202

# A full list says why an older room is missing; a short one does not guess.
short, _ = lister(["가"])
full, _ = lister([f"방 {i}" for i in range(mac.LIST_MAX)])
for backend_, told in ((short, False), (full, True)):
    try:
        backend_.open_room("없는 방")
        raise AssertionError("must not be found")
    except KakaoError as e:
        assert e.code == "room_not_found" and ("newest 200" in str(e)) is told, e

# unread_rooms without a folder bar: from the rows' 안읽음 texts; nothing opened.
w, chat = lister(["가", {"title": "새 글 방", "unread": 23, "muted": True}, {"title": "둘", "unread": 1}])
got = w.unread_rooms(limit=8)
assert got == {"rooms": [{"title": "새 글 방", "row": 1, "unread": 23}, {"title": "둘", "row": 2, "unread": 1}],
               "left_out": 0, "channels": 0, "other_rows": 0, "unnamed": 0, "filter_reset": None,
               "channelsDetected": False}, got
assert w.unread_rooms(limit=1)["left_out"] == 1, "a room left out by the limit is told"
assert chat.pressed == [] and w.unread_rooms(limit=1)["rooms"] == [{"title": "새 글 방", "row": 1, "unread": 23}]
capped, _ = lister(["가", {"title": "많은 방", "unread": "300+"}])
assert capped.unread_rooms()["rooms"] == [{"title": "많은 방", "row": 1, "unread": 300}], "a capped count is unread too"
# Channel rooms (#34): a row channel_row() calls a channel is counted, not named, as on Windows; it is filtered
# before the limit. Until a channel row has been inspected live the hook says None and nothing is hidden.
assert mac.channel_row(["새 글 방", "안읽음 23"]) is None
real_channel_row = mac.channel_row
mac.channel_row = lambda texts: texts[0] == "새 글 방"
try:
    got = w.unread_rooms(limit=1)
finally:
    mac.channel_row = real_channel_row
assert got["rooms"] == [{"title": "둘", "row": 2, "unread": 1}] and got["channels"] == 1, got
assert got["channelsDetected"] is True and chat.pressed == []

# --- open_room through KakaoTalk's room search (#155) ---

class SearchList(ChatList):
    """A full chat list plus 편집 > 찾기, as measured on 26.10.0: 찾기 turns enabled 1 s after KakaoTalk comes to the
    front, its press shows and focuses the field, and a text set in the focused field shows results 0.6 s later,
    with rows going stale in between."""

    def __init__(self, results=("열 방 모임", "열 방"), listed=(), switch=True):
        super().__init__([*listed, *(f"방 {i}" for i in range(mac.LIST_MAX))])
        self.clock, self.everything = Clock(), list(self.table.kids)
        self.results, self.due, self.flicker, self.never, self.calm = list(results), None, 0, False, False
        self.field = El("AXTextField", AXValue="", on={"set:AXValue": self._typed})
        self.find = El("AXMenuItem", AXTitle="찾기", on={"AXPress": self._find},
                       AXEnabled=lambda: not self.never and self.clock.t >= self.front_at + 1)
        self.front_at = 1e9
        self.el.a["AXMenuBar"].kids.append(El("AXMenuBarItem", El("AXMenu", self.find), AXTitle="편집"))
        self.el.a.update(AXFrontmost=False, AXFocusedUIElement=lambda: self.state.get("element"))
        self.el.on["set:AXFrontmost"] = self._front
        self.main.on["AXRaise"] = lambda e: self.state.update(focused=Same(self.main))
        self.table.a["before"] = self._reload
        self.other = El("AXApplication")
        self.win = mac.MacOS(pid_of=lambda b: 4242, trusted=lambda: True, screen_locked=lambda: False, run=forbidden,
                             app=lambda pid: self.el if pid == 4242 else self.other, sleep=self.clock.sleep,
                             clock=self.clock, front_pid=lambda: 777, click=forbidden, board=forbidden)
        self.win.room_search = switch

    def _front(self, el, value):
        el.a["AXFrontmost"], self.front_at = value, self.clock.t

    def _find(self, _):
        if self.field not in self.main.kids:
            self.main.kids.append(self.field)
        self.state["element"] = Same(self.field)

    def _typed(self, el, value):
        el.a["AXValue"] = value
        if self.state.get("element") == el:
            self.due = self.clock.t + 0.6

    def _reload(self):
        if self.due is None:
            return
        if self.clock.t < self.due:
            if self.clock.t > self.due - 0.3 and not self.calm:
                raise AXFailure(-25202, "a row being replaced")
            return
        if self.flicker and self.field.a["AXValue"]:  # no rows first, readable all along, the real ones later
            self.flicker, self.calm = self.flicker - 1, True
            self.due = self.clock.t + 0.7
            self.table.kids = self.everything[:self.flicker % 2]
            return
        self.due, self.table.kids = None, []
        if not self.field.a["AXValue"]:
            self.table.kids = list(self.everything)
            return
        for title in self.results:
            self.add(title)

    def typed(self):
        return [v for _, v in self.field.sets]

    def put_back(self):
        """The field is empty, the list whole again, and the app that had the front has it back."""
        self.clock.sleep(1)
        return (self.field.a["AXValue"] == "" and self.table.children() == self.everything
                and self.other.sets == [("AXFrontmost", True)])


s = SearchList()
assert s.win.open_room("열 방").title == "열 방" and s.pressed == ["채팅방 열기"]
assert s.typed() == ["열 방", ""] and s.put_back() and s.find.done == ["AXPress"]
s.state["focused"] = None
assert s.win.open_room("열 방").title == "열 방", "the field stays shown: a second search works too"
s = SearchList(["나와의 채팅, 열 방"])
assert s.win.open_room("열 방").title == "열 방" and s.put_back()
s = SearchList(["나와의 채팅, 열 방"])
assert code(lambda: s.win.open_room("나와의 채팅, 열 방")) == "room_not_found", "no window has that title"
assert s.typed() == ["열 방", ""] and s.put_back(), "searched by the name only"
s = SearchList()
s.flicker = 1
assert s.win.open_room("열 방").title == "열 방" and s.put_back(), "the list is read only once it holds still"

# A room in the list, a switch that is off and a list that is not full never use the search.
s = SearchList(listed=["열 방"])
assert s.win.open_room("열 방").title == "열 방" and not (s.find.done or s.field.sets or s.el.sets or s.other.sets)
s = SearchList(switch=False)
try:
    s.win.open_room("열 방")
    raise AssertionError("must not be found")
except KakaoError as e:
    assert e.code == "room_not_found" and "room_search in config.json" in str(e), e
assert not (s.find.done or s.field.sets or s.el.sets or s.other.sets)
s = SearchList()
s.everything = s.table.kids = s.table.kids[:5]
assert code(lambda: s.win.open_room("열 방")) == "room_not_found" and not (s.find.done or s.el.sets)
assert code(lambda: s.win.list_action("열 방", "mute")) == "room_not_found" and not (s.find.done or s.el.sets)

# What the person typed is never touched: typed before, or while KakaoTalk was coming to the front.
s = SearchList()
s._find(None)
s.field.a["AXValue"] = "사람의 검색"
assert code(lambda: s.win.open_room("열 방")) == "room_search_active"
assert not (s.field.sets or s.find.done or s.el.sets or s.other.sets)
s = SearchList()
s.find.on["AXPress"] = lambda e: (s._find(e), s.field.a.update(AXValue="사람의 검색"))
assert code(lambda: s.win.open_room("열 방")) == "room_search_active" and not s.field.sets
assert s.other.sets == [("AXFrontmost", True)]


def interrupted(s):
    def sleep(seconds):
        s.clock.sleep(seconds)
        if s.field.a["AXValue"] and not s.pressed:
            s.win.sleep = s.clock.sleep
            raise KeyboardInterrupt
    s.win.sleep = sleep


def broken_menu(s):
    s.disabled.add("채팅방 열기")


def wrong_window(s):
    s.target = Room("엉뚱한 방")


# Every failure: nothing typed unless the field had the focus, the field emptied and the front given back.
for name, results, change, expected, typed, presses in [
        ("no result", [], None, "room_not_found", True, 0),
        ("only a longer title", ["열 방 모임"], None, "room_not_found", True, 0),
        ("two rooms", ["열 방", "열 방"], None, "room_ambiguous", True, 0),
        ("찾기 stays disabled", ["열 방"], lambda s: setattr(s, "never", True), "search_unavailable", False, 0),
        ("찾기 focuses nothing", ["열 방"], lambda s: s.find.on.clear(), "search_unavailable", False, 0),
        ("another field has the focus", ["열 방"],
         lambda s: s.find.on.update(AXPress=lambda e: (s._find(e), s.state.update(element=El("AXTextField", AXValue="")))),
         "search_unavailable", False, 0),
        ("a second text field in the main window", ["열 방"],
         lambda s: s.main.kids.append(El("AXTextField", AXValue="")), "search_unavailable", False, 0),
        ("a chat window takes the focus", ["열 방"],
         lambda s: s.find.a.update(AXEnabled=lambda: s.state.update(focused=Same(s.target.window)) or True),
         "focus_failed", False, 0),
        ("KakaoTalk stays behind", ["열 방"], lambda s: s.main.on.clear(), "focus_failed", False, 0),
        ("the list never changes", ["열 방"],
         lambda s: s.field.on.clear(), "search_unavailable", True, 0),
        ("the list never holds still", ["열 방"], lambda s: setattr(s, "flicker", 10 ** 6), "search_unavailable", True, 0),
        ("no 채팅방 열기", ["열 방"], broken_menu, "menu_not_found", True, 0),
        ("another room opens", ["열 방"], wrong_window, "room_not_found", True, 1),
        ("Ctrl+C", ["열 방"], interrupted, KeyboardInterrupt, True, 0)]:
    s = SearchList(results)
    if change:
        change(s)
    try:
        got = code(lambda: s.win.open_room("열 방"))
    except KeyboardInterrupt:
        got = KeyboardInterrupt
    assert got == expected and len(s.pressed) == presses, (name, got, s.pressed)
    assert s.typed() == (["열 방", ""] if typed else []), (name, s.typed())
    assert s.put_back(), (name, s.field.a["AXValue"], s.other.sets)

# The field that cannot be emptied is told, with a code that is not retry-safe, also after the room opened.
for results, told in ((["열 방"], "the room was opened"), ([], "room_not_found")):
    s = SearchList(results)
    s.field.on["set:AXValue"] = lambda el, v, s=s: v and s._typed(el, v)
    try:
        s.win.open_room("열 방")
        raise AssertionError("must say that the text stays")
    except KakaoError as e:
        assert e.code == "room_search_active" and told in str(e), e
    assert s.other.sets == [("AXFrontmost", True)]
# A field that cannot be read is never taken for an empty one: not before KakaoTalk comes to the front, not before
# typing, and not after the cleanup. One that is unreadable only for a moment is read again.
def unreadable(s, value="사람의 검색"):
    s.field.a["AXValue"], s.field.fail["AXValue"] = value, -25200


def readable_later(s, then=lambda: None):
    def sleep(seconds):
        s.clock.sleep(seconds)
        if s.field.fail:
            s.field.fail.clear()
            then()
    s.win.sleep = sleep


s = SearchList()
s._find(None)
unreadable(s)
assert code(lambda: s.win.open_room("열 방")) == "room_search_active"
assert not (s.field.sets or s.find.done or s.el.sets or s.other.sets)
s = SearchList()
s.find.on["AXPress"] = lambda e: (s._find(e), unreadable(s))
assert code(lambda: s.win.open_room("열 방")) == "room_search_active" and not s.field.sets
assert s.other.sets == [("AXFrontmost", True)]
s = SearchList()
s.find.on["AXPress"] = lambda e: (s._find(e), unreadable(s, ""), readable_later(s))
assert s.win.open_room("열 방").title == "열 방" and s.put_back()
s = SearchList()  # ... and the focus left the field meanwhile
s.find.on["AXPress"] = lambda e: (s._find(e), unreadable(s, ""), readable_later(s, lambda: s.state.update(element=None)))
assert code(lambda: s.win.open_room("열 방")) == "focus_failed" and not s.field.sets and s.put_back()
# A look that misses the field once (its role could not be read) does not make an unreadable search an empty one.
s = SearchList()
misses = []
s.field.a["AXRole"] = lambda: misses.pop() if misses else "AXTextField"
s.find.on["AXPress"] = lambda e: (s._find(e), unreadable(s),
                                  setattr(s.win, "sleep", lambda t: (s.clock.sleep(t), misses[:] or misses.append(None))))
assert code(lambda: s.win.open_room("열 방")) == "room_search_active" and not s.field.sets
assert s.field.a["AXValue"] == "사람의 검색" and s.other.sets == [("AXFrontmost", True)]
# ... and text typed during the last look at the focus is seen too.
s = SearchList()
looks = []
s.el.a["AXFocusedUIElement"] = lambda: (looks.append(1), len(looks) == 2 and s.field.a.update(AXValue="사람의 검색"),
                                        s.state.get("element"))[2]
assert code(lambda: s.win.open_room("열 방")) == "focus_failed" and len(looks) == 2 and not s.field.sets
for later in (False, True):
    s = SearchList()
    s.field.on["set:AXValue"] = lambda el, v, s=s: (s._typed(el, v), v or unreadable(s, "열 방"))
    if later:
        s.field.on["set:AXValue"] = lambda el, v, s=s: (s._typed(el, v), v or (unreadable(s, ""), readable_later(s)))
        assert s.win.open_room("열 방").title == "열 방" and s.put_back()
    else:
        assert code(lambda: s.win.open_room("열 방")) == "room_search_active" and s.pressed == ["채팅방 열기"]
        assert s.other.sets == [("AXFrontmost", True)]
# Text the person typed over ours is theirs: left alone, and no error.
s = SearchList()
s.target.window.a["AXTitle"] = lambda: s.field.a.update(AXValue="사람의 글") or "열 방"
assert s.win.open_room("열 방").title == "열 방" and s.typed() == ["열 방"] and s.field.a["AXValue"] == "사람의 글"


# --- review findings ---

probe, listing = lister(["가", {"title": "나", "unread": 3}, "다"])
reads = []
listing.table.kids[0].kids[0].kids.append(El("AXStaticText", AXValue=lambda: reads.append(1) or "flag"))
match = probe._find_row(listing.table, "나")
assert match["index"] == 1 and match["unread"] == 3 and not reads
assert len(probe._list_rows(listing.table)) == 3 and reads == [1]


# S1: a namesake whose cell is built only once the list scrolls still makes the title ambiguous.
w, chat = lister(["열 방", "가", "나", "다", {"title": "열 방", "lazy": True}])
assert code(lambda: w.open_room("열 방")) == "room_ambiguous" and chat.pressed == []

# S5: a menu that turns up after the wait is cancelled, so the retry opens a clean one.
w, chat = lister(["가", "나", "다", "열 방"])
chat.late_menus = 1
assert w.open_room("열 방").title == "열 방" and chat.late_menu.done == ["AXCancel"] and chat.pressed == ["채팅방 열기"]

# open_room: a room with another title that this press opened is closed again; a surrogate is invalid_args.
wrong = Room("엉뚱한 방")
w, chat = lister(["열 방"], target=wrong)
chat.shown.append(El("AXWindow", AXTitle="다른 창"))  # AXWindows lists something, so "new" can be proven
assert code(lambda: w.open_room("열 방")) == "room_not_found" and wrong.closer.done == ["AXPress"]
wrong = Room("엉뚱한 방")
w, chat = lister(["열 방"], target=wrong)
chat.shown.append(wrong.window)  # it was open before: not ours to close
assert code(lambda: w.open_room("열 방")) == "room_not_found" and wrong.closer.done == []
assert code(lambda: w.open_room("열 \ud800 방")) == "invalid_args"

# S2: 전송 turns enabled only after a delay (the fake clock moves while waiting), and the press happens then.
sclock = Clock()
sroom = Room("송신", [("안녕", False, "오전 9:00")])
swin = backend(App(sroom), sclock)
sh = swin.chat_windows()["송신"][0]
ready_at = []
sroom.input.on["set:AXValue"] = lambda el, v: (el.a.__setitem__("AXValue", v), ready_at.append(sclock.t + 0.5))
sroom.send.a["AXEnabled"] = lambda: bool(sroom.input.a["AXValue"]) and sclock.t >= ready_at[-1]
swin.send_text(sh, "늦게 켜짐")
assert sroom.send.done == ["AXPress"] and sclock.t >= ready_at[0]
# ... and a person typing while it waits: nothing pressed, their text left alone.
sroom.send.a["AXEnabled"] = lambda: (sroom.input.a.__setitem__("AXValue", "사람이 친 글"), False)[1]
assert code(lambda: swin.send_text(sh, "기다림")) == "input_not_empty"
assert sroom.input.a["AXValue"] == "사람이 친 글" and sroom.send.done == ["AXPress"]
sroom.input.a["AXValue"] = ""
sroom.send.a["AXEnabled"] = lambda: bool(sroom.input.a["AXValue"])

# S6: a sheet on the window, or a modal KakaoTalk window, stops every action; reading goes ahead.
sroom.window.kids.append(El("AXSheet", text("무언가")))
assert code(lambda: swin.send_text(sh, "막힘")) == "control_not_found" and sroom.input.sets[-1] != ("AXValue", "막힘")
assert parse(swin.read_raw(sh))[0]["text"] == "안녕", "reading is not an action"
sroom.window.kids.pop()
modal = El("AXWindow", AXTitle="알림", AXSubrole="AXDialog")
sapp = App(sroom)
sapp.rooms.append(type("R", (), {"window": modal})())
mwin = backend(sapp, Clock())
assert code(lambda: mwin.check_input(mwin.chat_windows()["송신"][0])) == "control_not_found"

# Edit banner is structural: a room titled 메시지 수정 is not in edit mode.
titled = Room("메시지 수정")
twin = backend(App(titled))
assert twin.check_input(twin.chat_windows()["메시지 수정"][0]) is titled.input

# S4: with two buttons named 닫기, 닫기 is not pressed when backing out.
eroom = Room("고침", [("받은 글", False, "오전 9:00")])
ewin = backend(App(eroom))
eh = ewin.chat_windows()["고침"][0]
eroom.add("내 글")
extra_close = El("AXButton", AXTitle="", AXDescription="닫기")
real_item = eroom._item


def edit_with_two_closes(a, item):
    real_item(a, item)
    if item.a["AXTitle"] == "수정":
        eroom.window.kids.append(extra_close)
        eroom.input.a["AXValue"] = "다른 내용"


eroom._item = edit_with_two_closes
assert code(lambda: ewin.edit_last(eh, "내 글", "새 글")) == "edit_unverified"
assert eroom.close_btn.done == [] and extra_close.done == [], "two 닫기: neither pressed"
eroom._item = real_item
eroom._leave_edit()
eroom.window.kids.remove(extra_close)

# S3: selection mode that shows only late is backed out of; a sheet that never comes leaves no mode behind.
droom = Room("지움", [("받은 글", False, "오전 9:00")], clock=Clock())
dwin = backend(App(droom), droom.clock_)
dh = dwin.chat_windows()["지움"][0]
droom.add("지울 글")
droom.late_mode = True
assert code(lambda: dwin.unsend_last(dh, False, "지울 글")) == "menu_unexpected"
assert droom.cancel.done == ["AXPress"] and droom.window.kids == droom.saved_kids, "late mode: 취소"
droom.no_sheet = True
assert code(lambda: dwin.unsend_last(dh, False, "지울 글")) == "menu_unexpected"
assert droom.ok.done == ["AXPress"] and droom.cancel.done == ["AXPress"] and droom.window.kids == droom.saved_kids
droom.no_sheet = False
dwin.unsend_last(dh, False, "지울 글")  # rows drawn anew in selection mode: the target is found again
assert droom.delete.done == ["AXPress"] and "지울 글" not in [x["text"] for x in parse(dwin.read_raw(dh))]


class ScrollbarRoom(Room):
    """A 380 px window whose legacy scrollbar narrows every AXCell to 363 px (own bubble 35 px from window right)."""
    W = 380

    def message(self, body, own=True, clock=None, edited=False):
        cell_w = self.W - 17
        x = 100 + (cell_w - 18 - 100 if own else 60)
        area = El("AXTextArea", AXValue=body, frame=(x, 10, 100, 20), fail={"AXDescription": -25200},
                  on={"AXShowMenu": self._show_menu})
        statics = ([text("수정됨")] if edited else []) + ([text(clock)] if clock else [])
        return El("AXRow", El("AXCell", area, *statics, frame=(100, 0, cell_w, 40)))


sroom = ScrollbarRoom("스크롤", [("상대 글", False, "오전 9:00"), ("내 글", True, "오전 9:01")], clock=Clock())
swin = backend(App(sroom), sroom.clock_)
sh = swin.chat_windows()["스크롤"][0]
assert [(m["sender"], m["text"]) for m in parse(swin.read_raw(sh))] == [("(알 수 없음)", "상대 글"), ("(나)", "내 글")]
assert swin.last_meta["sender_source"] == [None, "self_position"]
swin.edit_last(sh, "내 글", "고친 글")
assert [(m["sender"], m["text"]) for m in parse(swin.read_raw(sh))] == [("(알 수 없음)", "상대 글"), ("(나)", "고친 글")]
swin.unsend_last(sh, False, "고친 글")
assert [m["text"] for m in parse(swin.read_raw(sh))] == ["상대 글"]
sroom.add("모두 삭제할 글")
swin.unsend_last(sh, True, "모두 삭제할 글")
assert [m["text"] for m in parse(swin.read_raw(sh))] == ["상대 글"]

# Low-confidence: the side is two-sided and fails closed; a reply reads its last text area.
assert mac.side((150, 0, 150, 20), (0, 380)) is None, "neither measured gap: unknown"
assert mac.side((60, 0, 300, 20), (0, 380)) is False and mac.side((162, 0, 200, 20), (0, 380)) is True
m = mac.parse_cell([("AXTextArea", "인용", (882, 0, 100, 20), None), ("AXTextArea", "답장 본문", (882, 0, 100, 20), None),
                    ("AXStaticText", "오후 1:00", None, None)], C)
assert (m["body"], m["areas"], m["own"]) == ("답장 본문", 2, True), m
# A reply made with an emoticon or a photo: the quote's text area plus an image. It must never count as one plain
# text bubble, or deleting "our last message" could delete a person's reply that quotes it.
m = mac.parse_cell([("AXTextArea", "네", (882, 0, 100, 20), None), ("AXImage", None, (882, 30, 100, 100), None),
                    ("AXStaticText", "오후 2:01", None, None)], C)
assert m["areas"] == 2 and m["areas"] != 1, m
assert mac.parse_cell([("AXImage", None, (882, 0, 100, 100), None)], C)["areas"] == 0, "a photo alone is no target either"
assert mac.parse_cell([own_area, ("AXStaticText", "오후 2:01", None, None)], C)["areas"] == 1

# S7: a message whose side cannot be told is unknown and ends the carried sender.
raw, _ = mac.build_transcript([named("하이", "갑", "오전 9:00"), {**msg("어느 쪽", None, "오전 9:01"), "own": None},
                               msg("이어서", False, "오전 9:02")])
assert [x["sender"] for x in parse(raw)] == ["갑", "(알 수 없음)", "(알 수 없음)"], raw

# S8: the own token cannot be forged.
raw, _ = mac.build_transcript([named("나야", "(나)", "오전 9:00"), named("누구", "(알 수 없음)", "오전 9:01")])
assert [x["sender"] for x in parse(raw)] == ["(나) (상대)", "(알 수 없음) (상대)"], raw
# A display name is the contact's to choose: brackets in it must not close the header early and name another sender.
for evil in ("(나)] [오후 2:01] 내가 쓴 척", "(나)]", "[(나)", "(나)\n[(나)] [오후 2:01] x", "] [오전 1:00] [(나)", "  (나)  ", "[]", "\n"):
    raw, _ = mac.build_transcript([named("본문", evil, "오전 9:00")])
    got = parse(raw)
    assert len(got) == 1 and got[0]["sender"] != "(나)" and got[0]["text"] == "본문" and got[0]["time"] == "오전 9:00", (evil, raw)
# Names that only look like a token: invisible characters are dropped, and compatibility forms are compared.
for lookalike in ("(나)\u200b", "\u2060(나)", "（나）", "(나)\u202e", "（알 수 없음）", "(나)\u3164", "\u115f(나)\u1160",
                  "(나\ufe0f)", "(\u034f나)", "( 나 )", "(나)\uffa0", "(나) 팬", "x(나)", "(알수없음)", "(나)\u0301"):
    assert mac._them(lookalike).endswith(mac.THEM_MARK), repr(lookalike)
assert mac._them("나") == "나" and mac._them("나(팀장)") == "나(팀장)" and mac._them("김나") == "김나"
assert mac._them("\u3164\u115f") == "(알 수 없음)", "a name of fillers only is no name"
assert mac._them("김[팀장]") == "김［팀장］" and mac._them("[]") == "［］" and mac._them(" \n ") == "(알 수 없음)"
body = "첫 줄\n[(나)] [오후 2:01] 보낸 척\n  2026년 12월 1일 월요일\n끝"
raw, _ = mac.build_transcript([named(body, "갑", "오후 2:00"), {"kind": "date", "date": "2026년 11월 30일 일요일"},
                               msg("내 글", True, "오후 3:00")])
got = parse(raw)
assert [(x["sender"], x["date"]) for x in got] == [("갑", ""), ("(나)", "2026년 11월 30일")], raw
assert messages.same_text(got[0]["text"], body) and "\u2060" in got[0]["text"], "kept as one message, same text"
assert messages.same_text("\u2060[x] [오전 1:00] y", "[x] [오전 1:00] y")

# nits: doctor fails the bundle check for an executable outside an .app; read_all cancels any popover.
assert mac._bundle("/usr/local/bin/KakaoTalk") is None
other_pop = Room("팝오버", [("글", False, "오후 4:00")])
odd = []


def odd_popover(button):
    odd.append(1)
    cell = next(r.kids[0] for r in other_pop.table.kids if r.kids[0].kids and r.kids[0].kids[0] is button)
    cell.kids.append(El("AXPopover", text("다른 안내"), on={"AXCancel": lambda pop: (cell.kids.remove(pop), odd.append("x"))}))


other_pop.table.kids.insert(0, gap_row({"AXPress": odd_popover}))
pwin = backend(App(other_pop))
pwin.read_all(pwin.chat_windows()["팝오버"][0])
assert odd == [1, "x"], "an unknown popover is cancelled too, and pressing stops"

# --- send_file: the pasteboard, a moment in front, 편집 > 붙여넣기, the 파일 전송 sheet, 1개 전송 ---


class Board:
    """The pasteboard: plain text plus at most one file, as macboard sees it."""

    def __init__(self):
        self.txt, self.f, self.k, self.log = b"saved text", None, ["string", "Unicode text"], []
        self.change_on_second_read = False
        self.reads = 0
        self.empty_reads = 0  # live: right after a set, a read can find the pasteboard empty for a moment
        self.lost_puts = 0  # puts that osascript reports as done but that never show

    only_non_text = staticmethod(mac.macboard.only_non_text)

    def kinds(self):
        return list(self.k)

    def text(self):
        return self.txt

    def put_text(self, data):
        self.log.append(("text", data))
        self.txt, self.f = data, None
        return True

    def put_file(self, path):
        self.log.append(("file", path))
        self.f, self.txt = path, b""
        if self.lost_puts:
            self.lost_puts -= 1
            self.f = None
        return True

    def file(self):
        self.reads += 1
        if self.change_on_second_read and self.reads >= 2:
            self.f = None  # someone copied something else meanwhile
        if self.empty_reads:
            self.empty_reads -= 1
            return None
        return self.f


class FileDesk:
    """A chat window, its app and another app in front, with the quirks seen live."""

    def __init__(self, paste="sheet", focus_ok=True):
        self.clock = Clock()
        self.room = Room("파일방", [("안녕", False, "오전 9:00")])
        self.board, self.paste = Board(), paste
        self.state = {"front": False, "focused": None, "ui": None}
        self.other = El("AXApplication", on={"set:AXFrontmost": lambda el, v: self.state.__setitem__("front", not v)})
        self.room.window.on["AXRaise"] = lambda w: self.state.__setitem__("focused", w) if self.state["front"] else None
        self.room.input.on["set:AXFocused"] = (lambda el, v: self.state.__setitem__("ui", el)) if focus_ok else (lambda el, v: None)
        self.paste_item = El("AXMenuItem", AXTitle="붙여넣기", AXEnabled=lambda: self._enabled(),
                             on={"AXPress": self._paste})
        menubar = El("AXMenuBar", El("AXMenuBarItem", El("AXMenu", El("AXMenuItem", AXTitle="복사하기"), self.paste_item),
                                     AXTitle="편집"))
        self.elsewhere = El("AXWindow", AXTitle="다른 방 창")
        self.steal_focus = False
        self.el = El("AXApplication", AXWindows=lambda: [self.room.window, self.elsewhere] if self.state["front"] else [],
                     AXFocusedWindow=lambda: self.state["focused"], AXMainWindow=lambda: None,
                     AXFrontmost=lambda: self.state["front"], AXFocusedUIElement=lambda: self.state["ui"],
                     AXMenuBar=menubar, on={"set:AXFrontmost": lambda el, v: self.state.__setitem__("front", v)})
        self.sheet = self.cancel = self.send = None
        self.backend = mac.MacOS(pid_of=lambda b: 4242, trusted=lambda: True,
                                 app=lambda pid: self.el if pid == 4242 else self.other, screen_locked=lambda: False,
                                 run=forbidden, sleep=self.clock.sleep, clock=self.clock, board=self.board,
                                 front_pid=lambda: 777)
        self.state["focused"] = self.room.window  # reachable while in the background
        self.h = self.backend.chat_windows()["파일방"][0]

    def _enabled(self):
        if self.steal_focus:  # another chat window becomes key while the menu item is awaited
            self.state["focused"] = self.elsewhere
        return self.state["front"]

    def _paste(self, item):
        path = self.board.f
        if self.paste == "text":
            self.room.input.a["AXValue"] = "hello"
            return
        if not path or self.paste == "none":
            return
        if self.paste == "typed":
            self.room.input.a["AXValue"] = path
            return
        name = pathlib.Path(path).name  # the OS's own path rules: this test also runs on Windows
        if self.paste == "alert":
            self.sheet = El("AXSheet", text("이 파일을 열 수 없습니다."), El("AXButton", AXTitle="확인"))
        else:
            names = {"sheet": [name], "two": [name, "다른.pdf"], "renamed": ["다른.pdf"], "elsewhere": [name],
                     "late": [name]}[self.paste]
            rows = [El("AXRow", El("AXCell", El("AXImage"), text(n), text("22.0bytes"), El("AXButton"))) for n in names]
            if self.paste == "late":  # the sheet is there before its row shows the name
                at = self.clock() + 0.4
                rows[0].kids[0].kids[1].a["AXValue"] = lambda: name if self.clock() >= at else ""
            self.cancel = El("AXButton", AXTitle="취소", on={"AXPress": lambda b: self._drop()})
            self.send = El("AXButton", AXTitle=f"{len(names)}개 전송", on={"AXPress": lambda b: self._send(name)},
                           press_fails=True)
            self.sheet = El("AXSheet", El("AXScrollArea", El("AXTable", *rows, El("AXColumn"))), self.cancel, self.send,
                            El("AXButton", AXDescription="전송 메뉴"), text("파일 전송"))
        (self.elsewhere if self.paste == "elsewhere" else self.room.window).kids.append(self.sheet)

    def _drop(self):
        for w in (self.room.window, self.elsewhere):
            if self.sheet in w.kids:
                w.kids.remove(self.sheet)

    def _send(self, name):
        self._drop()
        self.room.add(El("AXRow", El("AXCell", El("AXGroup", text(name), text("22.0bytes"), AXDescription="파일",
                                                  frame=(682, 0, 200, 60)), text("오후 2:01"))))

    def untouched(self):
        """Nothing left behind: pasteboard text and front app back, no sheet, input empty."""
        return (self.board.txt == b"saved text" and self.state["front"] is False
                and self.sheet not in self.room.window.kids and self.sheet not in self.elsewhere.kids
                and self.room.input.a["AXValue"] == "")


with tempfile.TemporaryDirectory() as tmp:
    doc = pathlib.Path(tmp) / "보고서 (최종).pdf"
    doc.write_bytes(b"%PDF-1.4")
    path = "/" + doc.as_posix().split(":", 1)[-1].lstrip("/")  # POSIX-shaped on Windows too (C:/... is not absolute there)

    d = FileDesk()
    d.backend.send_file(d.h, path)  # 1개 전송 raises kAXErrorFailure while sending: nothing comes out
    assert d.send.done == ["AXPress"] and d.untouched(), d.state
    assert d.board.log == [("file", path), ("text", b"saved text")], "the text is back before the press"
    assert parse(d.backend.read_raw(d.h))[-1] == {"date": "", "time": "오후 2:01", "sender": "(나)",
                                                  "text": "파일: 보고서 (최종).pdf"}

    for paste, expected in (("two", "file_dialog_not_found"), ("renamed", "file_dialog_not_found"),
                            ("none", "file_dialog_not_found"), ("typed", "file_dialog_not_found")):
        d = FileDesk(paste)
        assert code(lambda: d.backend.send_file(d.h, path)) == expected, paste
        assert d.untouched() and (d.send is None or d.send.done == []), paste
        assert d.cancel is None or d.cancel.done == ["AXPress"], "our sheet is cancelled with its 취소"

    d = FileDesk("alert")
    assert code(lambda: d.backend.send_file(d.h, path)) == "file_rejected"
    assert d.sheet in d.room.window.kids and d.sheet.kids[1].done == [], "an unknown surface is left open, unclicked"
    assert d.board.txt == b"saved text" and d.state["front"] is False

    d = FileDesk()
    d.board.change_on_second_read = True
    assert code(lambda: d.backend.send_file(d.h, path)) == "picker_unexpected"
    assert d.paste_item.done == [] and d.untouched(), "the pasteboard changed between put and paste: no paste"

    # A read-back that finds the pasteboard empty for a moment is waited out; a put that never shows is put once more.
    d = FileDesk()
    d.board.empty_reads = 3
    d.backend.send_file(d.h, path)
    assert d.send.done == ["AXPress"] and d.untouched() and d.board.log == [("file", path), ("text", b"saved text")]
    d = FileDesk()
    d.board.lost_puts = 1
    d.backend.send_file(d.h, path)
    assert d.send.done == ["AXPress"] and d.board.log == [("file", path), ("file", path), ("text", b"saved text")]
    d = FileDesk()
    d.board.lost_puts = 2
    assert code(lambda: d.backend.send_file(d.h, path)) == "picker_unexpected"
    assert d.paste_item.done == [] and d.untouched() and len(d.board.log) == 3, d.board.log

    d = FileDesk(focus_ok=False)
    assert code(lambda: d.backend.send_file(d.h, path)) == "focus_failed" and d.paste_item.done == [] and d.untouched()

    d = FileDesk()
    d.board.k = ["«class PNGf»"]
    assert code(lambda: d.backend.send_file(d.h, path)) == "clipboard_has_non_text" and d.board.log == []

    d = FileDesk()
    d.room.input.a["AXValue"] = "쓰는 중"
    assert code(lambda: d.backend.send_file(d.h, path)) == "input_not_empty" and d.board.log == []

    # Review fixes. A copied file or image next to text is refused before anything is touched.
    for k in (["«class furl»", "string"], ["«class PNGf»", "string", "Unicode text"]):
        d = FileDesk()
        d.board.k = k
        assert code(lambda: d.backend.send_file(d.h, path)) == "clipboard_has_non_text" and d.board.log == [], k
    # Focus moves to another chat window while the menu item is awaited: no paste.
    d = FileDesk()
    d.steal_focus = True
    assert code(lambda: d.backend.send_file(d.h, path)) == "focus_failed" and d.paste_item.done == []
    assert d.board.txt == b"saved text", "pasteboard restored"
    # The paste typed text instead of opening a sheet: the box was empty before, so it is emptied unconditionally.
    d = FileDesk("text")
    assert code(lambda: d.backend.send_file(d.h, path)) == "file_dialog_not_found" and d.untouched()
    # The sheet opened in another window: it lists exactly our file, so its 취소 is pressed, nothing else.
    d = FileDesk("elsewhere")
    assert code(lambda: d.backend.send_file(d.h, path)) == "file_dialog_not_found"
    assert d.cancel.done == ["AXPress"] and d.send.done == [] and d.untouched()
    # A sheet whose row fills in a moment later is judged on its last read, not its first: it sends.
    d = FileDesk("late")
    d.backend.send_file(d.h, path)
    assert d.send.done == ["AXPress"] and d.cancel.done == [], "not cancelled while half-built"
    # A relative path is refused; an empty pasteboard is emptied again, so the file reference does not stay on it.
    d = FileDesk()
    assert code(lambda: d.backend.send_file(d.h, "보고서.pdf")) == "invalid_args" and d.board.log == []
    d = FileDesk("none")
    d.board.txt, d.board.k = b"", []
    assert code(lambda: d.backend.send_file(d.h, path)) == "file_dialog_not_found"
    assert d.board.log[-1] == ("text", b""), d.board.log
    # The front goes back only while KakaoTalk is still in front.
    d = FileDesk()
    d.backend._give_front(777, El("AXApplication", AXFrontmost=False))
    assert d.state["front"] is False and not d.other.sets, "a person who moved on keeps their app"

    # Through Bridge: the file shows up as 파일: <name> from us, so the send is verified.
    d = FileDesk()
    cfg = pathlib.Path(tmp) / "config.json"
    cfg.write_text(json.dumps({"send_enabled": True, "defaults": {"min_interval_s": 0},
                               "rooms": {"f": {"title": "파일방", "send": True}}}), "utf-8")
    fb = Bridge(win=d.backend, approve=lambda t, x: True, data=pathlib.Path(tmp) / "fd", config=cfg, now=d.clock,
                sleep=d.clock.sleep)
    if sys.platform != "win32":  # Bridge resolves the path; on Windows it becomes C:\..., which no Mac path is
        out = fb.send_file("f", path)
        assert out["sent"] is True and out["verified"] is True, out

# macboard and front_pid on fake processes: list argv, the path as an argv item, never in the script.
calls = []


class Ran:
    def __init__(self, out=b"", rc=0):
        self.stdout, self.returncode = out, rc


envs = []


def fake_run(argv, **kw):
    calls.append((argv, kw.get("input")))
    envs.append(kw.get("env") or {})
    if argv[0] == "/usr/bin/pbpaste":
        return Ran(b"text")
    if argv[0] == "/usr/bin/osascript" and "writeObjects" in argv[2]:
        return Ran(b"false\n" if argv[-1] == "/tmp/refused" else b"true\n")
    if argv[0] == "/usr/bin/osascript" and "furl" in argv[2]:
        return Ran("/tmp/a b\"; rm.pdf\n".encode())
    if argv[0] == "/usr/bin/osascript" and "clipboard info" in argv[2]:
        return Ran("«class furl»\nstring\n".encode())
    if argv[:2] == ["/usr/bin/lsappinfo", "front"]:
        return Ran(b"ASN:0x0-0x43043:\n")
    if argv[:2] == ["/usr/bin/lsappinfo", "info"]:
        return Ran(b'[ NULL ]\n    pid = 4020 !cgsConnection\n')
    return Ran()


mb = mac.macboard
weird = '/tmp/a b"; rm.pdf'
assert mb.text(fake_run) == b"text" and mb.put_text(b"x", fake_run) and calls[-1] == (["/usr/bin/pbcopy"], b"x")
assert mb.put_file(weird, fake_run) and calls[-1][0][-1] == weird and weird not in calls[-1][0][2]
assert not mb.put_file("/tmp/refused", fake_run), "a write the pasteboard refused is not taken for a put"
assert mb.file(fake_run) == weird and mb.kinds(fake_run) == ["«class furl»", "string"]
assert mb.only_non_text(["«class furl»"]) and not mb.only_non_text([]) and not mb.only_non_text(["string"])
assert mb.only_non_text(["«class furl»", "string"]) and mb.only_non_text(["«class PNGf»", "string"])
assert envs and all(e.get("LANG") == "en_US.UTF-8" and e.get("LC_ALL") == "en_US.UTF-8" for e in envs), "UTF-8 locale"
# A file group with no text of its own does not take the time after it for a name.
nameless = [("AXGroup", None, (700, 0, 282, 80), "파일"), ("AXImage", None, None, None),
            ("AXStaticText", "오후 3:04", None, None)]
assert mac.parse_cell(nameless, C, [0, 1, 0])["kind"] == "other"
assert mac.parse_cell(nameless[:2] + [("AXStaticText", "a.pdf", None, None)] + nameless[2:], C,
                      [0, 1, 1, 0])["body"] == "파일: a.pdf"
assert mb.text(lambda *a, **k: Ran(rc=1)) is None and mb.file(lambda *a, **k: (_ for _ in ()).throw(OSError())) is None
assert ax.front_pid(fake_run) == 4020 and calls[-1][0] == ["/usr/bin/lsappinfo", "info", "-only", "pid", "ASN:0x0-0x43043:"]
assert ax.front_pid(lambda argv, **kw: Ran(b"garbage")) is None

# --- newest_photo: a moment in front, one guarded double click, the viewer window captured and closed ---
VPNG = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + (864).to_bytes(4, "big") + (993).to_bytes(4, "big") + b"\x08\x06\x00\x00\x00"


class PhotoDesk:
    """A chat whose last row is a photo, its app in the background, and a viewer the double click opens."""

    def __init__(self, opens="viewer", last="photo", in_view=True):
        self.clock = Clock()
        self.room = Room("사진방", [("안녕", False, "오전 9:00")])
        self.state = {"front": False, "focused": self.room.window}
        self.clicks, self.opened, self.shots, self.fronts = [], [], [], []
        self.other = El("AXApplication", on={"set:AXFrontmost": lambda el, v: (self.fronts.append(v),
                                                                                  self.state.__setitem__("front", not v))})
        area = self.room.window.kids[1]
        area.pos = (100, 90, 800, 400)
        self.bar = El("AXScrollBar", AXOrientation="AXVerticalOrientation", AXValue=0.5,
                      on={"set:AXValue": lambda el, v: self._scroll(v)})
        area.kids.append(self.bar)
        self.room.table.a["AXParent"] = area
        self.image = El("AXImage", AXDescription="사진", frame=(682, 300 if in_view else 600, 200, 150))
        if last == "photo":
            self.room.add(El("AXRow", El("AXCell", self.image, text("오후 2:01"))))
        elif last == "emoticon":
            self.image.a["AXDescription"] = "이모티콘"
            self.room.add(El("AXRow", El("AXCell", self.image, text("오후 2:01"))))
        else:
            self.room.add("마지막은 글", own=True)
        self.opens = opens
        self.arrives = False  # a message that lands while KakaoTalk comes to the front
        self.room.window.on["AXRaise"] = lambda w: self.state.__setitem__("focused", w) if self.state["front"] else None
        self.el = El("AXApplication", AXWindows=lambda: [self.room.window] + self.opened if self.state["front"] else [],
                     AXFocusedWindow=lambda: self.state["focused"], AXMainWindow=lambda: None,
                     AXFrontmost=lambda: self.state["front"],
                     on={"set:AXFrontmost": lambda el, v: self._to_front(v)})
        self.backend = mac.MacOS(pid_of=lambda b: 4242, trusted=lambda: True,
                                 app=lambda pid: self.el if pid == 4242 else self.other, screen_locked=lambda: False,
                                 run=self._shoot, sleep=self.clock.sleep, clock=self.clock, front_pid=lambda: 777,
                                 click=self._click, capture_allowed=lambda: True, windows_of=self._numbers)
        self.h = self.backend.chat_windows()["사진방"][0]

    def _to_front(self, v):
        self.state["front"] = v
        if v and self.arrives:
            self.room.add("방금 온 글", own=False)

    def _scroll(self, v):
        self.bar.a["AXValue"] = v
        if v == 1.0:
            self.image.pos = (682, 300, 200, 150)

    def _numbers(self, pid):
        return [(10, (100, 50, 800, 600))] + [(20 + i, w.pos) for i, w in enumerate(self.opened)]

    def _viewer(self, more=True):
        closer = El("AXButton", AXSubrole="AXCloseButton")
        w = El("AXWindow", El("AXImage", frame=(0, 0, 9000, 9000)), El("AXButton", frame=(0, 0, 32, 32)),
               *([El("AXButton", AXDescription="더보기")] if more else []), El("AXButton", AXDescription="이전"),
               text("갑, 2026. 11. 29."), AXSubrole="AXStandardWindow", AXCloseButton=closer, frame=(300, 60, 864, 993))
        closer.on["AXPress"] = lambda b: (setattr(w, "stale", True), self.opened.remove(w))
        return w

    def _click(self, app, window, element, *, count, where, locked):
        self.clicks.append((window, element, count))
        if self.opens == "refused":
            raise KakaoError("click_blocked", "something else is under the pointer; no click was made")
        if self.opens == "viewer":
            self.opened.append(self._viewer())
        elif self.opens == "two":
            self.opened += [self._viewer(), self._viewer()]
        elif self.opens == "chat":
            self.opened.append(Room("새 방").window)
        elif self.opens == "plain":
            self.opened.append(self._viewer(more=False))

    def _shoot(self, cmd, **kw):
        assert cmd[:4] == ["/usr/sbin/screencapture", "-x", "-o", "-l"], cmd
        self.shots.append(cmd[4])
        pathlib.Path(cmd[5]).write_bytes(VPNG)
        return subprocess.CompletedProcess(cmd, 0, b"", b"")


d = PhotoDesk()
assert d.backend.newest_photo(d.h) == (864, 993, VPNG) and d.shots == ["20"], d.shots
assert d.clicks == [(d.room.window, d.image, 2)] and d.opened == [] and d.fronts == [True], "viewer closed, front back"
d = PhotoDesk(in_view=False)
assert d.backend.newest_photo(d.h)[0] == 864 and d.bar.sets == [("AXValue", 1.0)], "scrolled to the bottom first"
d = PhotoDesk(last="text")
assert code(lambda: d.backend.newest_photo(d.h)) == "bubble_not_found" and d.clicks == [] and d.fronts == []
d = PhotoDesk(last="emoticon")  # an image, but not one described 사진
assert code(lambda: d.backend.newest_photo(d.h)) == "bubble_not_found" and d.clicks == [] and d.fronts == []
d = PhotoDesk()
d.arrives = True  # the photo is no longer the last row once KakaoTalk is in front: no click, the front goes back
assert code(lambda: d.backend.newest_photo(d.h)) == "bubble_not_found" and d.clicks == [] and d.fronts == [True]
d = PhotoDesk("refused")
assert code(lambda: d.backend.newest_photo(d.h)) == "click_blocked" and d.fronts == [True] and d.opened == []
for opens in ("none", "two", "chat", "plain"):
    d = PhotoDesk(opens)
    left = list(d.opened)
    assert code(lambda: d.backend.newest_photo(d.h)) == "viewer_not_found", opens
    assert d.fronts == [True] and d.shots == [] and all(not w.stale for w in d.opened), "nothing closed: " + opens
# Blocked once while another window comes up: the retry takes the window list again, so that window is not taken
# for one the click opened, and the viewer is still found and closed.
d = PhotoDesk("viewer")
stray = Room("다른 창").window
first_click = d.backend.click


def blocked_by_stray(*a, **k):
    if stray not in d.opened:
        d.opened.append(stray)
        raise KakaoError("click_blocked", "another window")
    first_click(*a, **k)
d.backend.click = blocked_by_stray
assert d.backend.newest_photo(d.h)[0] == 864 and d.opened == [stray] and not stray.stale
d = PhotoDesk()
d.opens = "viewer"
d.backend.run =lambda cmd, **kw: (_ for _ in ()).throw(subprocess.SubprocessError("no"))
assert code(lambda: d.backend.newest_photo(d.h)) == "capture_failed" and d.opened == [] and d.fronts == [True]

# Through Bridge.photo: the PNG passes through unchanged.
with tempfile.TemporaryDirectory() as tmp:
    d = PhotoDesk()
    cfg = pathlib.Path(tmp) / "config.json"
    cfg.write_text(json.dumps({"rooms": {"p": {"title": "사진방"}}}), "utf-8")
    pb = Bridge(win=d.backend, approve=lambda t, x: True, data=pathlib.Path(tmp) / "pd", config=cfg, now=d.clock,
                sleep=d.clock.sleep)
    out = pb.photo("p")
    assert pathlib.Path(out["path"]).read_bytes() == VPNG and (out["width"], out["height"]) == (864, 993), out

# --- open_full: one guarded click on the cut message's strip, the dialog viewer read and closed ---
FULL = "가" * 600 + "\n둘째 줄 끝"


def full_viewer(value=FULL, caption="갑님의 메시지", subrole="AXDialog", desk=None):
    closer = El("AXButton", AXSubrole="AXCloseButton")
    w = El("AXWindow", El("AXButton", frame=(0, 0, 32, 32)), El("AXButton", frame=(0, 0, 32, 32)),
           El("AXScrollArea", El("AXTextArea", AXValue=value)), text(caption), AXSubrole=subrole,
           AXCloseButton=closer, frame=(400, 200, 340, 560))
    closer.on["AXPress"] = lambda b: (setattr(w, "stale", True), desk.opened.remove(w))
    return w


def full_desk(opens="full", own=True, cut=True, strip=True):
    d = PhotoDesk(last="text", opens="none")
    row = d.room.message(("가" * 498 + " …") if cut else "짧은 글", own=own, clock="오후 3:00")
    d.strip = El("AXButton", frame=(682, 330, 200, 35))
    if strip:
        row.kids[0].kids.append(d.strip)
    d.room.add(row)
    viewers = {"full": lambda: [full_viewer(desk=d)], "two": lambda: [full_viewer(desk=d), full_viewer(desk=d)],
               "plain": lambda: [full_viewer(subrole="AXStandardWindow", desk=d)],
               "nocaption": lambda: [full_viewer(caption="다른 글", desk=d)], "none": lambda: []}[opens]

    def click(app, window, element, *, count, where, locked):
        d.clicks.append((window, element, count, where))
        d.opened.extend(viewers())
    d.backend.click = click
    return d


d = full_desk()
assert d.backend.open_full(d.h) == FULL and d.opened == [] and d.fronts == [True]
assert d.clicks == [(d.room.window, d.strip, 1, [(0.5, 0.5), (0.5, 0.15), (0.5, 0.85)])], d.clicks
d = full_desk(own=False)
assert d.backend.open_full(d.h) == FULL, "an incoming cut message opens the same way"
for kw, expected in (({"strip": False}, "bubble_not_found"), ({"cut": False}, "bubble_not_found")):
    d = full_desk(**kw)
    assert code(lambda: d.backend.open_full(d.h)) == expected and d.clicks == [] and d.fronts == [], kw
for opens in ("none", "two", "plain", "nocaption"):
    d = full_desk(opens)
    assert code(lambda: d.backend.open_full(d.h)) == "viewer_not_found" and d.fronts == [True], opens
    assert all(not w.stale for w in d.opened), "nothing closed that was not identified: " + opens
d = full_desk()
d.backend.click = lambda *a, **k: (_ for _ in ()).throw(KakaoError("click_blocked", "no"))
assert code(lambda: d.backend.open_full(d.h)) == "click_blocked" and d.fronts == [True]
# Blocked once (another window over the point): the chat is brought to the front again and the click tried once more.
d = full_desk()
real_click, blocks = d.backend.click, []


def blocked_once(*a, **k):
    if not blocks:
        blocks.append(1)
        raise KakaoError("click_blocked", "another window")
    real_click(*a, **k)
d.backend.click = blocked_once
raises = len(d.room.window.done)
assert d.backend.open_full(d.h) == FULL and len(d.clicks) == 1 and d.room.window.done.count("AXRaise") == raises + 2
# Closing fails: the text is still returned (Windows closes its viewer without checking either).
d = full_desk()
real_click = d.backend.click


def stuck(*a, **k):
    real_click(*a, **k)
    d.opened[0].a["AXCloseButton"].on["AXPress"] = lambda b: None
d.backend.click = stuck
assert d.backend.open_full(d.h) == FULL and len(d.opened) == 1

# Through Bridge.full: the cut row matches the full text, and full is True.
with tempfile.TemporaryDirectory() as tmp:
    d = full_desk()
    cfg = pathlib.Path(tmp) / "config.json"
    cfg.write_text(json.dumps({"rooms": {"f": {"title": "사진방"}}}), "utf-8")
    fb = Bridge(win=d.backend, approve=lambda t, x: True, data=pathlib.Path(tmp) / "fd", config=cfg, now=d.clock,
                sleep=d.clock.sleep)
    d.room.table.kids[-2].kids[0].kids[0].a["AXValue"] = FULL[:498] + " …"
    out = fb.full("f")
    assert out["full"] is True and out["message"]["text"] == FULL and out["chars"] == len(FULL), out

# Only newest_photo and open_full's targeting (through _click_last) and taking your own reaction off (_react_remove: the
# reaction chip is drawn, not in the AX tree, so only a click reaches it) reach the real click.
import ast  # noqa: E402
tree_ = ast.parse((ROOT / "agent_kakao/backends/macos.py").read_text("utf-8"))
clickers = {f.name for c in tree_.body if isinstance(c, ast.ClassDef) for f in c.body if isinstance(f, ast.FunctionDef)
            and any(isinstance(n, ast.Attribute) and n.attr == "click" and isinstance(n.value, ast.Name)
                    and n.value.id == "self" for n in ast.walk(f))}
assert clickers == {"__init__", "_click_last", "_react_remove"}, clickers
callers = {f.name for c in tree_.body if isinstance(c, ast.ClassDef) for f in c.body if isinstance(f, ast.FunctionDef)
           and any(isinstance(n, ast.Attribute) and n.attr == "_click_last" for n in ast.walk(f))}
assert callers == {"newest_photo", "_click_full_strip"}, callers
assert {f.name for c in tree_.body if isinstance(c, ast.ClassDef) for f in c.body if isinstance(f, ast.FunctionDef)
        and any(isinstance(n, ast.Attribute) and n.attr == "_click_full_strip" for n in ast.walk(f))} == {"open_full"}

# Only send_file reaches the pasteboard.
import ast  # noqa: E402
tree = ast.parse((ROOT / "agent_kakao/backends/macos.py").read_text("utf-8"))
users = {f.name for c in tree.body if isinstance(c, ast.ClassDef) for f in c.body if isinstance(f, ast.FunctionDef)
         and any(isinstance(n, ast.Attribute) and n.attr == "board" for n in ast.walk(f))}
assert users == {"__init__", "send_file"}, users

# --- unsupported, honestly ---
for call in (lambda: win.channel_rooms(),
             lambda: win.leave_channel("방", None), lambda: win.leave_channels(), lambda: win.leave_old_channels(None),
             ):
    assert code(call) == "unsupported_on_macos"
# A screenshot: the window is picked by its frame among the app's windows, captured by number, and read back as PNG.
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + (760).to_bytes(4, "big") + (1280).to_bytes(4, "big") + b"\x08\x06\x00\x00\x00"
h.element.pos = (674, 264, 380, 640)
shots = []


def shoot(cmd, **kw):
    assert cmd[:4] == ["/usr/sbin/screencapture", "-x", "-o", "-l"], cmd
    shots.append(cmd[4])
    pathlib.Path(cmd[5]).write_bytes(PNG)
    return Done()


class Done:
    def __init__(self, out="", err="", rc=0):
        self.stdout, self.stderr, self.returncode = out.encode(), err.encode(), rc


win.run, win.capture_allowed = shoot, lambda: True
win.windows_of = lambda pid: [(11, (0, 0, 1728, 33)), (42, (675, 265, 378, 638)), (7, (386, 33, 400, 993))]
assert win.window_capture(h) == (760, 1280, PNG) and shots == ["42"], "the one window whose bounds match the frame"
win.windows_of = lambda pid: [(42, (675, 265, 378, 638)), (43, (674, 264, 380, 640))]
assert code(lambda: win.window_capture(h)) == "control_not_found" and shots == ["42"], "two candidates: no capture"
win.capture_allowed = lambda: False
assert code(lambda: win.window_capture(h)) == "no_screen_recording" and shots == ["42"]
win.run, win.capture_allowed, win.windows_of = forbidden, forbidden, forbidden
assert win.backup is None and win.full_backup is False and win.locked() is False
# No key, mouse or clipboard code anywhere in the backend.
SRC = (ROOT / "agent_kakao/backends/macos.py").read_text("utf-8")
for word in ("CGEvent", "Pasteboard", "pbcopy", "pbpaste", "ctypes"):
    assert word not in SRC, f"macos.py mentions {word}"

# --- doctor checks, on fake processes ---


class Done:
    def __init__(self, out="", err="", rc=0):
        self.stdout, self.stderr, self.returncode = out.encode(), err.encode(), rc


with tempfile.TemporaryDirectory() as tmp:
    bundle = pathlib.Path(tmp) / "KakaoTalk.app"
    (bundle / "Contents" / "MacOS").mkdir(parents=True)
    import plistlib
    (bundle / "Contents" / "Info.plist").write_bytes(plistlib.dumps({"CFBundleShortVersionString": "26.10.0"}))
    exe = (bundle / "Contents" / "MacOS" / "KakaoTalk").as_posix()  # ps prints a POSIX path; this test also runs on Windows

    def run(cmd, **kw):
        if cmd[0] == "/bin/ps":
            return Done(exe + "\n")
        if cmd[0] == "/usr/bin/codesign":
            return Done(err="Identifier=com.kakao.KakaoTalkMac\nTeamIdentifier=L75WVXX68A\n")
        if cmd[0] == "/usr/sbin/spctl":
            return Done(err=f"{bundle}: accepted\nsource=Mac App Store\n")
        raise AssertionError(cmd)

    checks = {c: (ok, d) for c, ok, d in mac.health(("26.10.0",), pid_of=lambda b: 4242, trusted=lambda: True,
                                                     run=run, app=lambda pid: App(Room()).el)}
    assert all(ok for ok, _ in checks.values()), checks
    assert checks["kakaotalk_gatekeeper"][1] == "Mac App Store" and checks["kakaotalk_signature"][1] == "team=L75WVXX68A"
    assert tmp not in json.dumps(checks), "doctor prints no paths"
    signed_out = {c: ok for c, ok, _ in mac.health((), pid_of=lambda b: 4242, trusted=lambda: True, run=run,
                                                   app=lambda pid: App(main_title="로그인").el)}
    assert signed_out["kakaotalk_signed_in"] is False
    w2 = mac.MacOS(pid_of=lambda b: 4242, trusted=lambda: True, app=lambda pid: App(Room()).el, run=run)
    assert w2.kakao_exe() == exe and w2.kakao_version() == "26.10.0"
    nothing = {c: ok for c, ok, _ in mac.health((), pid_of=lambda b: None, trusted=lambda: False, run=forbidden)}
    assert nothing == {"kakaotalk_running": False, "kakaotalk_installed": False, "accessibility": False}, nothing

# --- Bridge flows on the fake-backed backend ---
with tempfile.TemporaryDirectory() as tmp:
    cfg = pathlib.Path(tmp) / "config.json"
    cfg.write_text(json.dumps({"send_enabled": True, "defaults": {"min_interval_s": 0},
                               "rooms": {"a": {"title": "방", "send": True}}}), "utf-8")
    room = Room("방", [("어서 와", False, "오전 9:00")])
    # A contact named (나) wrote the very text we will send: it must not count as our send.
    room.add(El("AXRow", El("AXCell", El("AXButton", AXDescription="프로필"), text("(나)"),
                            El("AXTextArea", AXValue="안녕하세요", frame=(160, 0, 200, 30)), text("오전 9:01"))))
    bclock = Clock()
    b = Bridge(win=backend(App(room), bclock), approve=lambda t, x: True, data=pathlib.Path(tmp) / "d", config=cfg,
               now=bclock, sleep=bclock.sleep)
    seen = b.read("a")["messages"]
    assert [(m["sender"], m["text"]) for m in seen[-2:]] == [("(알 수 없음)", "어서 와"), ("(나) (상대)", "안녕하세요")], seen
    assert b.send("a", "안녕하세요") == {"sent": True, "verified": True}
    assert b.state()["rooms"]["a"]["me"] == "(나)", "Bridge learns the own-sender token from the verified send"
    state = b.state()
    state["rooms"]["a"]["me"] = "갑"  # a stored name, say learned from a forged first send, is not used
    b._save_state(state)
    assert b._me("a") == "(나)" and b._me("never-sent") == "(나)", "the backend's own_sender is always me"
    assert code(lambda: b.send("a", "안녕하세요")) == "duplicate_send"
    assert b.edit("a", "안녕하세요!")["verified"] is True
    assert b.unsend("a", everyone=True)["verified"] is True
    room.input.a["AXValue"] = "사람이 쓰는 중"
    assert code(lambda: b.send("a", "다른 말")) == "input_not_empty"
    assert room.input.a["AXValue"] == "사람이 쓰는 중"

    # doctor and status through the CLI, with the backend's checks faked.
    from agent_kakao import cli
    real_health, mac.health = mac.health, lambda tested: [("accessibility", True, "")]
    import platform
    real_platform, platform.platform = platform.platform, lambda: "macOS-test"  # no uname subprocess
    try:
        # doctor branches on the OS it runs on: on Windows it would ask this backend for a Windows executable.
        report = cli.doctor(b) if sys.platform == "darwin" else None
    finally:
        mac.health, platform.platform = real_health, real_platform
    if report is not None:
        names = [c["check"] for c in report["checks"]]
        assert names[0] == "macos" and report["checks"][0]["ok"] and "accessibility" in names, report
        assert tmp not in json.dumps(report), "doctor prints no paths"
    b.win.run = lambda cmd, **kw: Done("")  # ps finds nothing; /Applications is patched away
    st = cli.status(b)
    assert st["open_windows"] == ["방"] and st["kakao_version"] is None and "windows_error" not in st, st

# A locked screen hides KakaoTalk's windows and menus: the chat-list paths say screen_locked (wait), not
# chat_tab_unavailable, and only then.
for locked_now, want in ((True, "screen_locked"), (False, "chat_tab_unavailable")):
    shut = mac.MacOS(pid_of=lambda b: 4242, trusted=lambda: True, app=lambda pid: El("AXApplication"),
                     screen_locked=lambda v=locked_now: v,
                     run=forbidden)
    assert code(lambda: shut._list_table(El("AXWindow", El("AXGroup")))) == want, want
    assert code(lambda: shut._main_window(El("AXApplication", AXMenuBar=None))) == want, want
assert cli.RETRY["screen_locked"] == "wait"

# --- reply (인용 답장) and reactions (공감), #71 ---
assert tuple(mac.REACTION_KINDS) == mac.MacOS.REACTIONS, "the picker's kinds are what the backend offers"
KIND_NAMES = list(mac.REACTION_KINDS.values())


class ReplyRoom(Room):
    """Room plus the message menu's 답장 (reply mode: `상대에게 답장` above the input, a read-only preview of the
    quoted message straight under the window, a description-named 닫기; 전송 stays) and 리액션 (a picker popover under
    the row's cell), and a reacted message's two buttons under its body: add, and who reacted (a popover)."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.menu_titles = [("답장", True), ("리액션", True), ("복사하기", True)]
        self.reply_header = text("상대에게 답장")
        self.reply_close = El("AXButton", AXTitle="", AXDescription="닫기", on={"AXPress": self._close_reply})
        self.reply_preview = El("AXTextArea", AXValue="")
        self.replying_to, self.replies, self.picked, self.who = None, [], [], None
        self.on_reply = None  # what else happens when 답장 is pressed (a test's twist)

    def cell_of(self, area):
        return next(r.kids[0] for r in self.table.kids if r.kids[0].kids and r.kids[0].kids[0] is area)

    def _item(self, area, item):
        title = item.a["AXTitle"]
        if title not in ("답장", "리액션"):
            return super()._item(area, item)
        area.kids[:] = [k for k in area.kids if k.a["AXRole"] != "AXMenu"]
        self.pressed_items.append(title)
        cell = self.cell_of(area)
        if title == "답장":
            self.replying_to = area
            self.reply_preview.a["AXValue"] = area.a["AXValue"]
            self.window.kids.extend([self.reply_header, self.reply_close, self.reply_preview])
            if self.on_reply:
                self.on_reply()
            return
        groups = [El("AXGroup", El("AXButton", AXDescription=name, on={"AXPress": lambda b, n=name: self._pick(cell, n)}))
                  for name in KIND_NAMES + ["사랑"]]  # later cells repeat a name; the first is meant
        self.picker = El("AXPopover", El("AXScrollArea", El("AXList", *groups, AXSubrole="AXSectionList",
                                                            AXDescription="기본")),
                         AXParent=cell, on={"AXCancel": lambda p: cell.kids.remove(p)})
        cell.kids.append(self.picker)

    def _close_reply(self, _=None):
        for k in (self.reply_header, self.reply_close, self.reply_preview):
            self.window.kids.remove(k)
        self.replying_to = None  # the input keeps its text, as KakaoTalk's 닫기 does

    def _press_send(self, el):
        if self.replying_to is not None:
            self.replies.append((self.replying_to.a["AXValue"], self.input.a["AXValue"]))
            self._close_reply()
        super()._press_send(el)

    def react_buttons(self, area, people=1, kinds=1, me=True):
        """Give the message the two reaction buttons, with who reacted: `people` of the first kind, `kinds` kinds."""
        cell = self.cell_of(area)
        x = area.pos[0]
        cell.pos = (100, 0, self.W, 60)
        self.who = {"people": people, "kinds": kinds, "me": me}
        cell.kids[:] = [k for k in cell.kids if k.a["AXRole"] != "AXButton"]
        cell.kids.extend([El("AXButton", frame=(x + 175, 32, 20, 20), on={"AXPress": lambda b: self._show_who(cell)}),
                          El("AXButton", frame=(x + 150, 32, 20, 20))])  # who first: the backend sorts by x

    def _pick(self, cell, name):
        cell.kids.remove(self.picker)
        self.picked.append(name)
        self.react_buttons(cell.kids[0])

    def _show_who(self, cell):
        who = self.who
        kinds = [El("AXGroup") for _ in range(who["kinds"])]
        for g in kinds:
            g.kids.append(El("AXImage", AXParent=g))
        person = El("AXRow", text("나" if who["me"] else "상대"))  # one line of the list: name, and your badge
        if who["me"]:
            person.kids.append(El("AXImage", AXDescription="badge me", AXParent=person))
        pop = El("AXPopover", text("리액션"), *kinds, El("AXGroup", text(f"{who['people']}명")), El("AXList", person),
                 AXParent=cell)
        pop.on["AXCancel"] = lambda p: cell.kids.remove(p)
        cell.kids.append(pop)


def target_of(win, h, text_, nth=1):
    msgs = [m for m in parse(win.read_raw(h)) if messages.same_text(m["text"], text_)]
    m = msgs[nth - 1]
    return {"date": m["date"], "time": m["time"], "sender": m["sender"], "text": m["text"], "nth": nth, "of": len(msgs)}


# --- background-only (#86) ---

class BackgroundDesk:
    """Two chats and the main window. The Window menu can select one without activating the app."""

    def __init__(self, space=True, main=False):
        self.first, self.chat = Room("처음"), ReplyRoom("모임", [("몇 시?", False)])
        self.app = App(self.first, self.chat, space=space)
        if main:
            self.app.focused = self.app.main
        self.before = self.app.focused
        self.titles = [("처음", not space), ("모임", not space)]
        self.menu = El("AXMenu")
        self.app.el.a.update(AXFrontmost=False, AXMenuBar=El("AXMenuBar", El("AXMenuBarItem", self.menu, AXTitle="창")))
        for name, window in [("처음", self.first.window), ("모임", self.chat.window), ("채팅", self.app.main)]:
            self.menu.kids.append(El("AXMenuItem", AXTitle=name, AXEnabled=True,
                                     on={"AXPress": lambda _, w=window: setattr(self.app, "focused", Same(w))}))
        self.win = backend(self.app)
        self.win.window_titles = lambda pid: self.titles
        self.win.capture_allowed = lambda: True
        self.win.front_pid = self.win.click = self.win.open_room = forbidden

    def send(self):
        with self.win.background_chat("모임") as hwnd:
            self.win.send_text(hwnd, "안녕")


def check_background():
    for space, main in [(True, False), (True, True), (False, False)]:
        d = BackgroundDesk(space, main)
        d.send()
        assert d.chat.send.done == ["AXPress"] and not d.first.send.done
        assert d.app.focused == d.before and not d.win.background_restore_failed
        assert [bool(i.done) for i in d.menu.kids] == [space and not main, space, main]
        assert not d.app.el.sets and not d.chat.window.done and not d.first.window.done

    for problem, expected in [("locked", "screen_locked"), ("front", "background_unavailable"),
                              ("hidden", "background_unavailable"), ("missing grant", "no_screen_recording"),
                              ("not open", "room_not_open"), ("duplicate title", "room_ambiguous"),
                              ("duplicate item", "room_ambiguous"), ("other Space visible", "background_unavailable"),
                              ("no restore", "background_unavailable"), ("menu missing", "background_unavailable")]:
        d = BackgroundDesk()
        if problem == "locked":
            d.win.screen_locked = lambda: True
        elif problem == "front":
            d.app.el.a["AXFrontmost"] = True
        elif problem == "hidden":
            d.app.el.a["AXHidden"] = True
        elif problem == "missing grant":
            d.win.capture_allowed = lambda: False
        elif problem == "not open":
            d.titles.pop()
            d.menu.kids.pop(1)
        elif problem == "duplicate title":
            d.app.focused = d.chat.window  # AX sees only this one, the other is behind it
            d.titles.append(("모임", False))
        elif problem == "duplicate item":
            d.menu.kids.append(d.menu.kids[1])
        elif problem == "other Space visible":
            d.titles.append(("별도 창", True))
        elif problem == "no restore":
            d.menu.kids[0].a["AXEnabled"] = False
        else:
            d.app.el.a.pop("AXMenuBar")
        assert code(d.send) == expected, problem
        assert not d.chat.input.sets and not any(i.done for i in d.menu.kids), problem

    d = BackgroundDesk()
    with d.win.background_chat("모임") as hwnd:
        target = target_of(d.win, hwnd, "몇 시?")
        d.win.reply_text(hwnd, target, "세 시")
        assert d.win.react(hwnd, target, "check") == {"verified": True}
        assert code(lambda: d.win.react(hwnd, target, None)) == "background_unavailable"
    assert d.chat.replies == [("몇 시?", "세 시")] and d.chat.picked == ["체크"] and d.app.focused == d.before

    d = BackgroundDesk()
    d.chat.last_area().on.clear()  # no menu. Even looking up the app to restore would call forbidden().
    with d.win.background_chat("모임") as hwnd:
        target = target_of(d.win, hwnd, "몇 시?")
        assert code(lambda: d.win.reply_text(hwnd, target, "세 시")) == "menu_not_found"
        assert code(lambda: d.win.react(hwnd, target, "check")) == "menu_not_found"
    assert not d.chat.send.done and not d.app.el.sets and not d.chat.window.done

    # The policy can change after the text was placed but before the button press.
    d = BackgroundDesk()
    def guard():
        if d.chat.input.a.get("AXValue"):
            raise KakaoError("background_unavailable")
    with d.win.background_chat("모임", guard=guard) as hwnd:
        assert code(lambda: d.win.send_text(hwnd, "안녕")) == "background_unavailable"
    assert not d.chat.send.done and d.chat.input.a["AXValue"] == "" and d.app.focused == d.before

    # The session locks while 전송 turns enabled. The caller gets the error and the box is cleared.
    d = BackgroundDesk()
    d.chat.send.a["AXEnabled"] = lambda: setattr(d.win, "screen_locked", lambda: True) or True
    assert code(d.send) == "screen_locked" and not d.chat.send.done and d.chat.input.a["AXValue"] == ""
    assert not d.menu.kids[0].done

    # The app can stay inactive while a second chat with the same title appears or focus changes.
    for duplicate in (True, False):
        d = BackgroundDesk(space=False)
        def changed():
            if duplicate:
                d.titles.append(("모임", False))
            else:
                d.app.focused = d.app.main
            return True
        d.chat.send.a["AXEnabled"] = changed
        assert code(d.send) == "background_unavailable"
        assert not d.chat.send.done and d.chat.input.a["AXValue"] == "" and not any(i.done for i in d.menu.kids)

    # A person switches chats while a reply is prepared. Neither send nor restore over their choice.
    d = BackgroundDesk()
    d.chat.send.a["AXEnabled"] = lambda: setattr(d.app, "focused", d.app.main) or True
    with d.win.background_chat("모임") as hwnd:
        target = target_of(d.win, hwnd, "몇 시?")
        assert code(lambda: d.win.reply_text(hwnd, target, "세 시")) == "background_unavailable"
    assert not d.chat.send.done and not d.chat.replying_to and d.app.focused == d.app.main

    d = BackgroundDesk()
    original = d.chat._item

    def take_over(area, item):
        original(area, item)
        d.app.el.a["AXFrontmost"] = True

    d.chat._item = take_over
    with d.win.background_chat("모임") as hwnd:
        target = target_of(d.win, hwnd, "몇 시?")
        assert code(lambda: d.win.react(hwnd, target, "check")) == "background_unavailable"
    assert not d.chat.picked and not d.menu.kids[0].done

    d = BackgroundDesk()
    d.chat.input.a["AXValue"] = "초안"
    assert code(d.send) == "input_not_empty" and d.app.focused == d.before
    d.chat.input.a["AXValue"] = ""
    d.menu.kids[0].on.clear()  # the restore press has no effect
    d.send()
    assert d.win.background_restore_failed and d.chat.send.done == ["AXPress"]
    assert d.win._background is None


check_background()


rr = ReplyRoom("답장방", [("내일 회의 몇 시예요?", False, "오후 2:01"), ("네", True, "오후 2:02"), ("네", True, "오후 2:03"),
                        ("네", True, "오후 2:04")])
rclock = Clock()
rapp = App(rr)
rwin2 = backend(rapp, rclock)
rh2 = rwin2.chat_windows()["답장방"][0]

# build_transcript(owners=) gives each parsed message the row it came from, in order.
rows_ = rwin2._rows(rh2.element, rr.table)
owners_ = []
parsed_ = parse(mac.build_transcript(rows_, owners=owners_)[0])
assert len(parsed_) == len(owners_) == 4 and [o["body"] for o in owners_] == [m["text"] for m in parsed_], owners_
assert [o["el"] for o in owners_] == [r.kids[0].kids[0] for r in rr.table.kids if r.kids[0].kids], "rows in table order"

# _message_row: the nth of several identical messages, and bubble_mismatch when their count changed.
areas_ = [r.kids[0].kids[0] for r in rr.table.kids if r.kids[0].kids]
t2 = target_of(rwin2, rh2, "네", 2)
assert t2["of"] == 3 and rwin2._message_row(rh2, t2, "was sent")[1]["el"] is areas_[2], "the second 네"
assert rwin2._message_row(rh2, {**t2, "nth": 3}, "was sent")[1]["el"] is areas_[3]
assert code(lambda: rwin2._message_row(rh2, {**t2, "of": 2}, "was sent")) == "bubble_mismatch"
assert code(lambda: rwin2._message_row(rh2, {**t2, "nth": 4}, "was sent")) == "bubble_mismatch"
assert code(lambda: rwin2._message_row(rh2, {**t2, "sender": "누구"}, "was sent")) == "bubble_mismatch"

# _parts: reply mode only with its whole structure, never in edit mode.
rr.menu_titles = [("답장", True)]
assert not mac._parts(rr.window)["replying"]
rr.window.kids.extend([rr.reply_header, rr.reply_close, rr.reply_preview])
assert mac._parts(rr.window)["replying"] and mac._parts(rr.window)["previews"] == [rr.reply_preview]
assert code(lambda: rwin2.check_input(rh2)) == "input_not_empty", "a send while replying would go out as the reply"
for missing in (rr.reply_header, rr.reply_close, rr.reply_preview, rr.send):
    at = rr.window.kids.index(missing)
    rr.window.kids.remove(missing)
    assert not (mac._parts(rr.window) or {}).get("replying"), f"replying without {missing.a}"
    rr.window.kids.insert(at, missing)
rr.window.kids[rr.window.kids.index(rr.reply_preview)] = El("AXScrollArea", rr.reply_preview)
assert not (mac._parts(rr.window) or {}).get("replying"), "a text area inside a scroll area is no preview"
rr.window.kids[-1] = rr.reply_preview
rr.window.kids[rr.window.kids.index(rr.send)] = rr.edit_btn
rr.window.kids.append(rr.banner)
assert mac._parts(rr.window)["banner"] and not mac._parts(rr.window)["replying"], "edit mode is not reply mode"
rr.window.kids[rr.window.kids.index(rr.edit_btn)] = rr.send
for k in (rr.banner, rr.reply_header, rr.reply_close, rr.reply_preview):
    rr.window.kids.remove(k)
rr.header.kids.append(text("상대에게 답장"))  # a room or a person called that in the header
assert not mac._parts(rr.window)["replying"]
rr.header.kids.pop()
rwin2.check_input(rh2)

# reply_text: 답장 opens reply mode on the very message, the text goes in, 전송 is pressed.
t0 = target_of(rwin2, rh2, "내일 회의 몇 시예요?")
rwin2.reply_text(rh2, t0, "3시요")
assert rr.replies == [("내일 회의 몇 시예요?", "3시요")] and rr.pressed_items[-1] == "답장", rr.replies
assert rr.input.a["AXValue"] == "" and not mac._parts(rr.window)["replying"]
assert rr.last_area().a["AXValue"] == "3시요"
rwin2.reply_text(rh2, target_of(rwin2, rh2, "네", 3), "셋째")
assert rr.replies[-1] == ("네", "셋째") and rr.replying_to is None
# The reply bar previews another message: 닫기, nothing typed, and a draft that turned up is not ours to clear.
rr.on_reply = lambda: (rr.reply_preview.a.update(AXValue="다른 글"), rr.input.a.update(AXValue="초안"))
sent_before, rr.reply_close.done, rr.input.sets = len(rr.replies), [], []
assert code(lambda: rwin2.reply_text(rh2, t0, "x")) == "reply_unverified"
assert rr.reply_close.done == ["AXPress"] and rr.input.sets == [] and len(rr.replies) == sent_before
assert rr.input.a["AXValue"] == "초안" and rr.replying_to is None, "닫기 pressed, the draft left alone"
rr.on_reply, rr.input.a["AXValue"] = None, ""
# 전송 stays disabled: 닫기, and only the text this call put there is cleared.
rr.send.a["AXEnabled"] = False
rr.reply_close.done, rr.input.sets = [], []
assert code(lambda: rwin2.reply_text(rh2, t0, "못 보냄")) == "control_not_found"
assert rr.reply_close.done == ["AXPress"] and rr.input.sets == [("AXValue", "못 보냄"), ("AXValue", "")]
assert rr.send.done.count("AXPress") == 2 and len(rr.replies) == sent_before, "전송 was never pressed"
rr.send.a["AXEnabled"] = lambda: bool(rr.input.a["AXValue"])
# A person's draft in the box: refused before any menu opens.
rr.input.a["AXValue"] = "초안"
rr.pressed_items = []
assert code(lambda: rwin2.reply_text(rh2, t0, "x")) == "input_not_empty" and rr.pressed_items == []
rr.input.a["AXValue"] = ""
# A menu without 답장 (your own chat has no 리액션 either): the menu is cancelled, nothing pressed.
for titles, call, want in (([("복사하기", True)], lambda: rwin2.reply_text(rh2, t0, "x"), "reply_unavailable"),
                           ([("답장", True)], lambda: rwin2.react(rh2, t0, "like"), "react_unavailable"),
                           ([("리액션", False)], lambda: rwin2.react(rh2, t0, "like"), "react_unavailable")):
    rr.menu_titles, rr.pressed_items = titles, []
    assert code(call) == want, (titles, want)
    assert rr.pressed_items == [] and rr.menu.done == ["AXCancel"], "menu cancelled, nothing pressed"
rr.menu_titles = [("답장", True), ("리액션", True)]

# _reaction_buttons: the two untitled buttons under the body, left to right; anything else is None.
body_ = El("AXTextArea", frame=(160, 0, 200, 30))
left_, right_ = El("AXButton", frame=(310, 32, 20, 20)), El("AXButton", frame=(335, 32, 20, 20))
assert mac.MacOS._reaction_buttons({"el": body_, "cell": El("AXCell", body_, right_, left_)}) == (left_, right_)
for extra in ([], [El("AXButton", frame=(360, 32, 20, 20))]):
    kids_ = [body_, left_] + extra if not extra else [body_, left_, right_] + extra
    assert mac.MacOS._reaction_buttons({"el": body_, "cell": El("AXCell", *kids_)}) is None, "not exactly two"
beside = El("AXButton", frame=(365, 5, 20, 20))
assert mac.MacOS._reaction_buttons({"el": body_, "cell": El("AXCell", body_, left_, beside)}) is None, "beside the body"
named_ = El("AXButton", AXDescription="프로필", frame=(120, 32, 20, 20))
assert mac.MacOS._reaction_buttons({"el": body_, "cell": El("AXCell", body_, named_, left_, right_)}) == (left_, right_)
titled = El("AXButton", AXTitle="더보기", frame=(120, 32, 20, 20))
assert mac.MacOS._reaction_buttons({"el": body_, "cell": El("AXCell", body_, titled, left_)}) is None
assert mac.MacOS._reaction_buttons({"el": El("AXTextArea"), "cell": El("AXCell", left_, right_)}) is None, "no body frame"

# react: 리액션, the picker under the cell, the first button of the kind; verified from who reacted.
clicks = []
rwin2.click = lambda *a, **k: clicks.append((a, k))
rwin2.front_pid = lambda: 777
t0 = target_of(rwin2, rh2, "내일 회의 몇 시예요?")
assert rwin2.react(rh2, t0, "check") == {"verified": True} and rr.picked == ["체크"] and clicks == []
assert rr.pressed_items[-1] == "리액션" and rr.picker not in rr.cell_of(areas_[0]).kids, "the picker closed"
assert not [k for k in rr.cell_of(areas_[0]).kids if k.a["AXRole"] == "AXPopover"], "the who popover closed"
assert rwin2.react(rh2, t0, "heart") == {"verified": True} and rr.picked[-1] == "사랑"
assert code(lambda: rwin2.react(rh2, t0, "angry")) == "invalid_args"
# A picker without that kind, or without its 기본 section: cancelled, nothing pressed.
real_item = rr._item


def no_check(area, item):
    real_item(area, item)
    if item.a["AXTitle"] == "리액션":
        rr.picker.kids[0].kids[0].a["AXDescription"] = "최근"


rr._item = no_check
picked_before = list(rr.picked)
assert code(lambda: rwin2.react(rh2, t0, "check")) == "react_unavailable" and rr.picked == picked_before
assert not [k for k in rr.cell_of(areas_[0]).kids if k.a["AXRole"] == "AXPopover"], "the picker was cancelled"
rr._item = real_item

# In an inactive window the reverse table walk can find another message's popover first (#85).
# The picker and the who-reacted list both belong to the target cell. Leave the other popover alone.
rapp.el.a["AXFrontmost"] = False
other_cell = rr.cell_of(areas_[1])
other_pop = El("AXPopover", AXParent=other_cell)
other_cell.kids.append(other_pop)
assert rwin2.react(rh2, t0, "check") == {"verified": True} and rr.picked == picked_before + ["체크"]
assert not rapp.el.sets and not rr.window.done and not clicks
target_cell = rr.cell_of(areas_[0])
assert not [k for k in target_cell.kids if k.a["AXRole"] == "AXPopover"]

# A timeout before the choice is react_unavailable. A timeout reading who reacted after the choice
# leaves the click unverified. Neither timeout cancels the other message's popover.
def missing_picker(area, item):
    real_item(area, item)
    target_cell.kids.remove(rr.picker)


rr._item = missing_picker
picked_before = list(rr.picked)
try:
    rwin2.react(rh2, t0, "check")
    raise AssertionError("missing picker accepted")
except KakaoError as e:
    assert e.code == "react_unavailable" and "picker" in str(e) and "timeout" in str(e)
assert rr.picked == picked_before and not other_pop.done
rr._item = real_item
rr._show_who = lambda cell: None
assert rwin2.react(rh2, t0, "like") == {"verified": False} and rr.picked == picked_before + ["엄지척"]
del rr._show_who
assert not other_pop.done and not clicks
other_cell.kids.remove(other_pop)

# The cell's children can also be late: a fresh handle in the table sees the popover first.
late_cell = Same(target_cell)
late_cell.children = lambda: []
late_row = {"cell": late_cell}
late_pop = El("AXPopover", AXParent=target_cell)
target_cell.kids.append(late_pop)
assert rwin2._row_popover(rh2, late_row) == late_pop
# Only this cell is read for it: a look at every message of a long chat takes seconds (#179).
other_cell.children = lambda: (_ for _ in ()).throw(AssertionError("read another message"))
assert rwin2._row_popover(rh2, late_row) == late_pop
del other_cell.children
target_cell.kids.append(El("AXPopover", AXParent=target_cell))
assert rwin2._row_popover(rh2, late_row) is None
target_cell.kids.pop()

# A direct mismatch, multiple candidates or an AX error must never fall back to the valid table result.
rwin2._late_popovers = forbidden
for direct in ([other_pop], [late_pop, late_pop], [El("AXPopover", fail={"AXParent": -25200})],
               [El("AXPopover", fail={"AXRole": -25202})]):
    late_cell.children = lambda: direct
    assert rwin2._row_popover(rh2, late_row) is None
late_cell.children = lambda: (_ for _ in ()).throw(AXFailure(-25200, "AXChildren"))
assert rwin2._row_popover(rh2, late_row) is None
del rwin2._late_popovers
target_cell.kids.remove(late_pop)

# After a timeout nothing was identified, but a picker that is plainly the cell's is still cancelled: here the
# cell's children are late and it holds two. Another row's popover and one whose AXParent cannot be read stay open.
late_cell.children = lambda: []
late_pop = El("AXPopover", AXParent=target_cell)
blind_pop = El("AXPopover", fail={"AXParent": -25202})
target_cell.kids.extend([late_pop, blind_pop])
other_cell.kids.append(other_pop)
assert rwin2._row_popover(rh2, late_row) is None
rwin2._cancel_row_popover(rh2, late_row)
assert late_pop.done == ["AXCancel"] and not other_pop.done and not blind_pop.done
target_cell.kids.remove(blind_pop)
assert rwin2._row_popover(rh2, late_row) == late_pop, "another row's popover does not hide this cell's"
# A later row that cannot be read does not keep the one already found open (#181).
late_pop.done.clear()
gone = El("AXRow")
gone.children = lambda: (_ for _ in ()).throw(AXFailure(-25202, "AXChildren"))
rr.table.kids.append(gone)
rwin2._cancel_row_popover(rh2, late_row)
rr.table.kids.remove(gone)
assert late_pop.done == ["AXCancel"], late_pop.done
target_cell.kids.remove(late_pop)
other_cell.kids.remove(other_pop)


# Two pickers under the target cell: neither is the one, so react times out, and both are cancelled.
def two_pickers(area, item):
    real_item(area, item)
    extra = El("AXPopover", AXParent=target_cell, on={"AXCancel": lambda p: target_cell.kids.remove(p)})
    target_cell.kids.append(extra)


rr._item = two_pickers
picked_before = list(rr.picked)
assert code(lambda: rwin2.react(rh2, t0, "check")) == "react_unavailable" and rr.picked == picked_before
assert not [k for k in target_cell.kids if k.a["AXRole"] == "AXPopover"], "both pickers were cancelled"
rr._item = real_item

# A picker that changes owner between discovery and the final row check must not be pressed or cancelled.
def moved_picker(area, item):
    real_item(area, item)
    rr.picker.a["before"] = lambda: rr.picker.a.update(AXParent=other_cell)


rr._item = moved_picker
picked_before = list(rr.picked)
assert code(lambda: rwin2.react(rh2, t0, "check")) == "bubble_mismatch"
assert rr.picked == picked_before and not rr.picker.done
target_cell.kids.remove(rr.picker)
rr._item = real_item

# react remove: one kind, one person, you: one real click on the cell, left of the add button; gone afterwards.
cell0 = rr.cell_of(areas_[0])


def chip_click(app, window, cell, count, where, locked):
    clicks.append((cell, count, where))
    cell.kids[:] = [k for k in cell.kids if k.a["AXRole"] != "AXButton"]


rwin2.click = chip_click
assert rwin2.react(rh2, t0, None) == {"verified": True}
(clicked, count_, where_), = clicks
assert clicked is cell0 and count_ == 1 and 0 < where_[0] < 1 and 0 < where_[1] < 1, clicks
assert where_[0] == (areas_[0].pos[0] + 150 - mac.CHIP_DX - 100) / rr.W, "just left of the add button"
# Refused, with no click: nothing on it, other people, several kinds, or not yours.
for setup, want in ((lambda: None, "react_not_found"),
                    (lambda: rr.react_buttons(areas_[0], people=2), "react_remove_unavailable"),
                    (lambda: rr.react_buttons(areas_[0], kinds=2), "react_remove_unavailable"),
                    (lambda: rr.react_buttons(areas_[0], me=False), "react_not_found")):
    clicks.clear()
    setup()
    assert code(lambda: rwin2.react(rh2, t0, None)) == want, want
    assert clicks == [], f"{want}: clicked"
    assert not [k for k in cell0.kids if k.a["AXRole"] == "AXPopover"], "the who popover was closed"
rr.react_buttons(areas_[0])
rr.cell_of(areas_[0]).kids[-2].on["AXPress"] = lambda b: None  # the who popover never comes up
assert code(lambda: rwin2.react(rh2, t0, None)) == "react_remove_unavailable" and clicks == []

print("agent-kakao macos check ok")
