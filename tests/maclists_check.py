"""Run: python tests/maclists_check.py. members, folders and folder-aware room lists on fake accessibility trees
shaped like the live KakaoTalk for Mac (docs/MACOS_NOTES.md). Runs on every OS and never reaches KakaoTalk."""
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


ax.pid_of = ax.trusted = ax.screen_locked = ax._lib = forbidden
ax.Element.app = classmethod(forbidden)
subprocess.run = forbidden

from agent_kakao import cli  # noqa: E402
from agent_kakao.backends import maclists as L, macos as mac, windows  # noqa: E402
from agent_kakao.backends.ax import AXFailure  # noqa: E402
from agent_kakao.bridge import Bridge  # noqa: E402
from agent_kakao.errors import KakaoError  # noqa: E402


def code(fn):
    try:
        fn()
    except KakaoError as e:
        return e.code
    raise AssertionError("expected KakaoError")


def message(fn):
    try:
        fn()
    except KakaoError as e:
        return str(e)
    raise AssertionError("expected KakaoError")


class El:
    """A duck-typed AX element. on maps an action, or "set:AXName", to a handler."""

    def __init__(self, role, *kids, frame=None, on=None, **attrs):
        self.kids, self.pos, self.on = list(kids), frame, on or {}
        self.a = {"AXRole": role, **attrs}
        self.stale, self.done, self.sets = False, [], []

    def _alive(self):
        if self.stale:
            raise AXFailure(-25202, "element")

    def attr(self, name, default=None):
        self._alive()
        if name == "AXChildren":
            return self.children()
        value = self.a.get(name)
        value = value() if callable(value) else value
        return default if value is None else value

    def many(self, *names):
        self._alive()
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

    def set(self, name, value):
        self._alive()
        self.sets.append((name, value))
        if f"set:{name}" in self.on:
            self.on[f"set:{name}"](self, value)
        else:
            self.a[name] = value


def text(value):
    return El("AXStaticText", AXValue=value)


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


def backend(app_el, clock):
    return mac.MacOS(pid_of=lambda b: 4242, trusted=lambda: True, app=lambda pid: app_el, screen_locked=lambda: False,
                     run=forbidden, sleep=clock.sleep, clock=clock)


# --- pure parsing ---

assert L.parse_member_button("대화상대 12명", "12") == 12
assert L.parse_member_button("대화상대 12명", "3") is None, "title and description must agree"
assert L.parse_member_button("대화상대 12명", None) is None and L.parse_member_button(None, "1") is None
assert L.parse_member_button("보이스톡", "") is None
assert L.member_role(["badge openchat king"]) == "owner" and L.member_role(["badge openchat staff"]) == "staff"
assert L.member_role(["badge me", "badge openchat king", "badge openchat staff"]) == "owner"
assert L.member_role([]) is None and L.member_role(["something new"]) is None
assert L.member_item("갑", ["badge me"]) == {"name": "갑", "isSelf": True, "role": None}

assert L.parse_folder_label("안읽음 폴더, 새로운 메시지 47개") == ("안읽음", 47)
assert L.parse_folder_label("전체 폴더") == ("전체", 0)
assert L.parse_folder_label("가, 나 폴더, 새로운 메시지 3개") == ("가, 나", 3), "a folder name may hold a comma"
assert L.parse_folder_label("브밸 폴더, 새로운 메시지 많음") == ("브밸", None), "an unreadable count is null"
assert L.parse_folder_label("채팅방 폴더 관리") is None and L.parse_folder_label(None) is None
assert L.parse_folder_label(" 폴더") is None

facts = L.row_facts(["102명", "오후 1:42, 알림 끄기, 핀 설정됨", "안읽음 35"])
assert facts == {"unread": 35, "memberCount": 102, "time": "오후 1:42", "muted": True, "pinned": True}, facts
assert L.row_facts(["어제"]) == {"unread": 0, "memberCount": None, "time": "어제", "muted": False, "pinned": False}
assert L.row_facts(["1,024명", "11월 3일"])["memberCount"] == 1024
assert L.row_facts(["2025. 11. 3."])["time"] == "2025. 11. 3."
assert L.row_facts(["안읽음 300+"])["unread"] == 300 and L.row_facts(["안읽음 5, 멘션"])["unread"] == 5
assert L.row_facts(["안읽음 많음"])["unread"] is None, "a count it cannot read is null, not 0"
unknown = L.row_facts(["Yesterday, Muted"])
assert unknown["muted"] is None and unknown["pinned"] is None and unknown["time"] is None, "another language: unknown"
assert L.room_entry([]) is None and L.room_entry([None, "어제"]) is None
assert L.room_entry(["나와의 채팅, 갑", "어제"])["title"] == "갑"
assert L.room_entry(["나와의 채팅, 갑", "어제"])["kind"] == "self"
group_like = L.room_entry(["나와의 채팅, 갑", "5명", "어제"])
assert (group_like["title"], group_like["kind"]) == ("나와의 채팅, 갑", None), "a group named like your own chat"
assert L.room_entry(["오픈채팅, 모임", "30명", "오전 9:05"])["kind"] == "open"
assert L.room_entry(["팀채팅, 팀", "4명", "오전 9:05"])["title"] == "팀"
assert L.split_kind("오픈채팅, ") == ("오픈채팅, ", None)

# --- members on a fake chat window ---


class GroupRoom:
    """A group chat window: header with 대화상대 N명, message table, input, 전송. The button toggles a popover."""

    def __init__(self, title="모임", members=(), count=None, ignore_presses=0, never_open=False):
        self.title, self.ignore, self.never = title, ignore_presses, never_open
        self.members = list(members)
        n = len(self.members) if count is None else count
        self.button = El("AXButton", AXTitle=f"대화상대 {n}명", AXDescription=str(n), on={"AXPress": self._toggle})
        self.table = El("AXTable", El("AXRow", El("AXCell", El("AXTextArea", AXValue="안녕", frame=(160, 0, 200, 30)),
                                                  text("오후 1:00"))), El("AXRow", El("AXCell")))
        header = El("AXGroup", El("AXButton", AXDescription="프로필"), text(title), self.button,
                    El("AXButton", AXDescription="메뉴"))
        self.window = El("AXWindow", header, El("AXScrollArea", self.table),
                         El("AXScrollArea", El("AXTextArea", AXValue="")), El("AXButton", AXTitle="전송"),
                         AXTitle=title, frame=(100, 50, 800, 600))
        self.cancelled = 0

    def _rows(self):
        rows = []
        for name, badges in self.members:
            kids = ([text(name)] if name is not None else []) + [El("AXImage", AXDescription=b) for b in badges]
            rows.append(El("AXRow", El("AXCell", El("AXImage", AXDescription=""), *kids)))
        return rows + [El("AXRow", El("AXCell"))]  # the trailing spacer row

    def open(self):
        pop = El("AXPopover", El("AXTextField", AXValue=""), El("AXScrollArea", El("AXTable", *self._rows())),
                 on={"AXCancel": self._close})
        self.button.kids.append(pop)
        return pop

    def _toggle(self, button):
        if self.never:
            return
        if self.ignore:
            self.ignore -= 1
            return
        if button.kids:
            button.kids.clear()
        else:
            self.open()

    def _close(self, pop):
        self.cancelled += 1
        self.button.kids.remove(pop)


class App:
    def __init__(self, *rooms):
        self.rooms = list(rooms)
        self.main = El("AXWindow", AXIdentifier="Main Window", AXTitle="카카오톡")
        self.el = El("AXApplication", AXWindows=lambda: [self.main] + [r.window for r in self.rooms],
                     AXMainWindow=lambda: self.main, AXFocusedWindow=lambda: None)


PEOPLE = [("방장님", ["badge openchat king"]), ("부방장", ["badge openchat staff"]), ("나", ["badge me"]), ("손님", [])]
room = GroupRoom(members=PEOPLE)
clock = Clock()
w = backend(App(room).el, clock)
h = w.chat_windows()["모임"][0]
got = w.member_list(h)
assert got["members"] == [{"name": "방장님", "isSelf": False, "role": "owner"},
                          {"name": "부방장", "isSelf": False, "role": "staff"},
                          {"name": "나", "isSelf": True, "role": None},
                          {"name": "손님", "isSelf": False, "role": None}], got
assert (got["memberCount"], got["complete"], got["stopReason"], got["skippedRows"]) == (4, True, "complete", 0), got
assert got["listWasOpen"] is False and got["listClosed"] is True and room.cancelled == 1 and not room.button.kids
assert room.button.done == ["AXPress"], "one press opens it; it is closed with AXCancel, not a second press"

# A list the person already had open is read and left open.
room = GroupRoom(members=PEOPLE)
room.open()
w = backend(App(room).el, Clock())
got = w.member_list(w.chat_windows()["모임"][0])
assert got["listWasOpen"] is True and got["listClosed"] is False and room.button.kids and room.cancelled == 0
assert room.button.done == [], "nothing pressed"
# While the popover is open the window still reads as a chat window, and its rows are not taken for messages.
assert "안녕" in w.read_raw(w.chat_windows()["모임"][0]) and "방장님" not in w.read_raw(w.chat_windows()["모임"][0])

# KakaoTalk ignores a press shortly after the list closed: pressed again, never twice into an open list.
room = GroupRoom(members=PEOPLE, ignore_presses=1)
w = backend(App(room).el, Clock())
assert w.member_list(w.chat_windows()["모임"][0])["complete"] is True and room.button.done == ["AXPress", "AXPress"]
room = GroupRoom(members=PEOPLE, never_open=True)
w = backend(App(room).el, Clock())
assert code(lambda: w.member_list(w.chat_windows()["모임"][0])) == "member_list_not_observed"
assert len(room.button.done) == 3, "three presses, then it gives up"
# A list that opens only after the last wait is closed again before giving up, so nothing is left open.
late_room = GroupRoom(members=PEOPLE, never_open=True)
real_popover = L._popover
late_opened = []


def slow_popover(button):
    # The third press is slow: its list turns up only at the last look, after the code stopped waiting.
    if len(button.done) == 3 and not late_opened and sys._getframe(1).f_code.co_name == "_quiet":
        late_opened.append(1)
        late_room.open()
    return real_popover(button)


room = late_room
L._popover = slow_popover
try:
    w = backend(App(room).el, Clock())
    assert code(lambda: w.member_list(w.chat_windows()["모임"][0])) == "member_list_not_observed"
finally:
    L._popover = real_popover
assert room.cancelled == 1 and not room.button.kids, "the late list was cancelled"
# Later still: it turns up only after the error was decided. The looks go on for LATE_WATCH_S (fake clock), every
# LATE_LOOK_S, and close a list that turns up at any of them (#34: before, only two looks over 0.5 s); then it stops.
LOOKS = int(L.LATE_WATCH_S / L.LATE_LOOK_S) + 1
for opens_at in (2, LOOKS - 1, LOOKS):
    later_room = GroupRoom(members=PEOPLE, never_open=True)
    late_looks = []

    def later_popover(button):
        if len(button.done) == 3 and sys._getframe(1).f_code.co_name == "_quiet":
            late_looks.append(1)
            if len(late_looks) == opens_at and not button.kids:
                later_room.open()
        return real_popover(button)

    room = later_room
    L._popover = later_popover
    try:
        w = backend(App(room).el, Clock())
        assert code(lambda: w.member_list(w.chat_windows()["모임"][0])) == "member_list_not_observed"
    finally:
        L._popover = real_popover
    assert room.cancelled == 1 and not room.button.kids, ("the later list was cancelled too", opens_at)
    assert len(late_looks) == LOOKS and room.button.done == ["AXPress"] * 3, "bounded looks after giving up, no presses"

# A list that ignores the first cancel after a read is cancelled again, so it does not stay open.
room = GroupRoom(members=PEOPLE)
first_close = room._close
missed = []


def deaf_once(pop):
    if not missed:
        missed.append(1)
        return
    first_close(pop)


room._close = deaf_once
w = backend(App(room).el, Clock())
got = w.member_list(w.chat_windows()["모임"][0])
assert got["listClosed"] is True and not room.button.kids and missed and room.cancelled == 1, got

# Fewer rows than the count, or a row without a name: incomplete, and said so.
room = GroupRoom(members=PEOPLE[:2], count=5)
w = backend(App(room).el, Clock())
got = w.member_list(w.chat_windows()["모임"][0])
assert got["complete"] is False and got["memberCount"] == 5 and len(got["members"]) == 2
room = GroupRoom(members=PEOPLE[:2] + [(None, [])])
w = backend(App(room).el, Clock())
got = w.member_list(w.chat_windows()["모임"][0])
assert got["skippedRows"] == 1 and got["complete"] is False and got["listClosed"] is True

# 1:1 and your own chat have no member button.
room = GroupRoom(members=PEOPLE)
room.window.kids[0].kids.remove(room.button)
w = backend(App(room).el, Clock())
assert code(lambda: w.member_list(w.chat_windows()["모임"][0])) == "member_list_unavailable"
# A sheet on the window is in the way: nothing pressed.
room = GroupRoom(members=PEOPLE)
room.window.kids.append(El("AXSheet"))
w = backend(App(room).el, Clock())
assert code(lambda: w.member_list(w.chat_windows()["모임"][0])) == "control_not_found" and not room.button.done
# A failure while reading still closes the list it opened.
room = GroupRoom(members=PEOPLE)
real = L._member_rows
L._member_rows = lambda *a: (_ for _ in ()).throw(KakaoError("member_list_unavailable", "x"))
try:
    w = backend(App(room).el, Clock())
    assert code(lambda: w.member_list(w.chat_windows()["모임"][0])) == "member_list_unavailable"
finally:
    L._member_rows = real
assert room.cancelled == 1 and not room.button.kids

# --- folders on a fake main window ---


class Lists:
    """The main window: a folder bar (AXList 채팅방 폴더 > AXSectionList > one group per folder) over the chat list.
    Setting the bar's AXSelectedChildren swaps the table's rows for that folder's and scrolls it to the top."""

    def __init__(self, folders, selected=0, search=""):
        self.folders = folders  # [(label, [row texts...])]
        self.groups = [El("AXGroup", text(label)) for label, _ in folders]
        self.groups.append(El("AXGroup", El("AXButton", AXDescription="채팅방 폴더 관리")))
        self.selected = [self.groups[selected]] if selected is not None else []
        self.bar = El("AXList", El("AXList", *self.groups, AXSubrole="AXSectionList"), AXTitle="채팅방 폴더",
                      AXSelectedChildren=lambda: list(self.selected), on={"set:AXSelectedChildren": self._select})
        self.table = El("AXTable")
        self.scroll = El("AXScrollBar", AXOrientation="AXVerticalOrientation", AXValue=0.6)
        self.area = El("AXScrollArea", self.table, self.scroll)
        self.table.a["AXParent"] = self.area
        self.search = El("AXTextField", AXValue=search)
        self.main = El("AXWindow", El("AXGroup", self.search), El("AXScrollArea", self.bar), self.area,
                       AXIdentifier="Main Window", AXTitle="카카오톡")
        self.chat_item = El("AXMenuItem", AXTitle="채팅")
        menubar = El("AXMenuBar", El("AXMenuBarItem", El("AXMenu", self.chat_item), AXTitle="창"))
        self.el = El("AXApplication", AXWindows=lambda: [self.main], AXMainWindow=lambda: self.main,
                     AXFocusedWindow=lambda: self.main, AXMenuBar=menubar)
        self.refuse, self.frozen = set(), False
        self._show(selected if selected is not None else 0)

    def _show(self, index):
        self.table.kids = [El("AXRow", El("AXCell", El("AXButton", AXDescription="프로필"), *[text(t) for t in texts],
                                          El("AXScrollArea", El("AXTextField", AXValue="미리보기"))))
                           for texts in self.folders[index][1]]

    def _select(self, bar, value):
        group = value[0]
        index = self.groups.index(group)
        if index in self.refuse:
            self.selected = []
            return
        self.selected = [group]
        if not self.frozen:
            self._show(index)
        self.scroll.a["AXValue"] = 0.0

    def titles(self):
        return [r.kids[0].kids[1].a["AXValue"] for r in self.table.kids]


ALL = [["나와의 채팅, 나", "어제"], ["모임", "12명", "오후 1:42, 알림 끄기", "안읽음 3"], ["갑", "오전 9:05, 핀 설정됨"]]
UNREAD = [["모임", "12명", "오후 1:42, 알림 끄기", "안읽음 3"], ["을", "오전 8:00", "안읽음 1"]]
FOLDERS = [("전체 폴더", ALL), ("안읽음 폴더, 새로운 메시지 4개", UNREAD), ("ChatGPT 폴더", [])]

ui = Lists(FOLDERS)
w = backend(ui.el, Clock())
assert w.room_folders() == {"folders": [{"name": "전체", "unread": 0, "selected": True},
                                        {"name": "안읽음", "unread": 4, "selected": False},
                                        {"name": "ChatGPT", "unread": 0, "selected": False}], "selected": "전체"}
assert ui.bar.sets == [], "listing folders changes nothing"

got = w.folder_rooms("안읽음", 50)
assert (got["folderChanged"], got["folderRestored"], got["folder"]) == (True, True, {"name": "안읽음", "unread": 4}), got
assert [r["title"] for r in got["rooms"]] == ["모임", "을"] and got["rooms"][0]["memberCount"] == 12
assert got["rooms"][0]["muted"] is True and got["rooms"][1]["muted"] is False and got["rooms"][1]["memberCount"] is None
assert ui.selected == [ui.groups[0]] and ui.titles() == ["나와의 채팅, 나", "모임", "갑"], "back on 전체"
assert ui.scroll.a["AXValue"] == 0.6, "and at the scroll position it had"
assert [s[1][0] for s in ui.bar.sets] == [ui.groups[1], ui.groups[0]], "selected through AXSelectedChildren only"
assert ui.chat_item.done, "창 > 채팅 brought the main window back first"

got = w.folder_rooms("전체", 50)
assert got["folderChanged"] is False and got["folderRestored"] is None and len(ui.bar.sets) == 2, "already showing"
own = got["rooms"][0]
assert (own["title"], own["kind"], own["unread"], own["time"]) == ("나", "self", 0, "어제"), own
assert [r["title"] for r in w.folder_rooms("전체", 50, unread_only=True)["rooms"]] == ["모임"]
assert w.folder_rooms("전체", 1)["more"] is True
# Channel rooms (#34): none can be told apart yet, so nothing is hidden and channelsDetected says so; a row the hook
# calls a channel is counted in channels and left out, before the limit.
assert (got["channels"], got["channelsDetected"]) == (0, False)
L.channel_row = lambda texts: texts[0] == "모임"
try:
    hidden = w.folder_rooms("전체", 50)
finally:
    L.channel_row = mac.channel_row
assert "모임" not in [r["title"] for r in hidden["rooms"]] and hidden["channels"] == 1 and hidden["channelsDetected"]
assert len(hidden["rooms"]) == len(got["rooms"]) - 1

# unread reads the 안읽음 folder and switches back; without that folder, or when it cannot be shown, the whole list.
ui = Lists(FOLDERS)
w = backend(ui.el, Clock())
got = w.unread_rooms(1)
assert (got["rooms"], got["left_out"], got["filter_reset"]) == ([{"title": "모임", "row": 0, "unread": 3}], 1, True), got
assert ui.selected == [ui.groups[0]] and ui.scroll.a["AXValue"] == 0.6
for folders, frozen in ((FOLDERS[:1], False), (FOLDERS, True)):
    ui = Lists(folders)
    ui.frozen = frozen
    got = backend(ui.el, Clock()).unread_rooms(8)
    assert (got["rooms"], got["filter_reset"]) == ([{"title": "모임", "row": 1, "unread": 3}], None), got
    assert ui.selected == [ui.groups[0]]
# A folder whose rows come late reads empty although its label counts unread: the whole list is scanned instead.
ui = Lists([FOLDERS[0], ("안읽음 폴더, 새로운 메시지 4개", [])])
got = backend(ui.el, Clock()).unread_rooms(8)
assert (got["rooms"], got["filter_reset"]) == ([{"title": "모임", "row": 1, "unread": 3}], None), got
assert ui.selected == [ui.groups[0]]
# No unread by the label, or only channels unread, stays the folder's answer.
got = backend(Lists([FOLDERS[0], ("안읽음 폴더", [])]).el, Clock()).unread_rooms(8)
assert (got["rooms"], got["filter_reset"]) == ([], True), got
L.channel_row = lambda texts: True
try:
    got = backend(Lists(FOLDERS).el, Clock()).unread_rooms(8)
finally:
    L.channel_row = mac.channel_row
assert (got["rooms"], got["channels"], got["filter_reset"]) == ([], 2, True), got
# Ctrl+C while the folder shows switches back too.
ui = Lists(FOLDERS)
w = backend(ui.el, Clock())
real_read = L.read_rooms


def interrupted(*a):
    raise KeyboardInterrupt


L.read_rooms = interrupted
try:
    w.unread_rooms(8)
    raise AssertionError("Ctrl+C must end the command")
except KeyboardInterrupt:
    pass
finally:
    L.read_rooms = real_read
assert ui.selected == [ui.groups[0]] and len(ui.bar.sets) == 2, "switched, and switched back"
# The folder bar is found without reading the chat list's rows: that took 17 s on a full list.
ui = Lists(FOLDERS)
main_window, asked = backend(ui.el, Clock()).chat_list_window(), []
for r in ui.table.kids:
    r.many = lambda *names: asked.append(names)
assert len(L.folder_bar(main_window)[1]) == 3 and asked == []

ui = Lists(FOLDERS)
w = backend(ui.el, Clock())
assert code(lambda: w.folder_rooms("없음", 50)) == "folder_not_found" and ui.bar.sets == []
# A folder KakaoTalk does not select (live: ChatGPT empties the selection): error, and 전체 is selected again.
ui.refuse.add(2)
assert "switched back" in message(lambda: w.folder_rooms("ChatGPT", 50))
assert ui.selected == [ui.groups[0]] and code(lambda: w.folder_rooms("ChatGPT", 50)) == "folder_select_not_observed"
# A switch whose reload is never seen fails closed, never reporting the old folder's rooms under the new name.
ui = Lists(FOLDERS)
ui.frozen = True
w = backend(ui.el, Clock())
assert code(lambda: w.folder_rooms("안읽음", 50)) == "folder_reload_not_observed" and ui.selected == [ui.groups[0]]
assert cli.RETRY["folder_reload_not_observed"] == "safe" and "folder_select_not_observed" not in cli.RETRY
# Unknown current folder: it could not be restored, so nothing is switched.
ui = Lists(FOLDERS, selected=None)
w = backend(ui.el, Clock())
assert code(lambda: w.folder_rooms("안읽음", 50)) == "folder_selection_unknown" and ui.bar.sets == []
assert w.room_folders()["selected"] is None
# A typed room search hides the folders: refused before anything changes.
ui = Lists(FOLDERS, search="모")
w = backend(ui.el, Clock())
assert code(lambda: w.folder_rooms("안읽음", 50)) == "room_search_active" and ui.bar.sets == []
assert code(w.room_folders) == "room_search_active"
# No folder bar at all.
ui = Lists(FOLDERS)
ui.main.kids.pop(1)
w = backend(ui.el, Clock())
assert code(w.room_folders) == "folders_unavailable"
# A read that fails after the switch still switches back.
ui = Lists(FOLDERS)
w = backend(ui.el, Clock())
real = L.read_rooms
L.read_rooms = lambda *a: (_ for _ in ()).throw(KakaoError("control_not_found", "gone"))
try:
    assert message(lambda: w.folder_rooms("안읽음", 50)) == "control_not_found: gone; the folder was switched back"
finally:
    L.read_rooms = real
assert ui.selected == [ui.groups[0]] and ui.scroll.a["AXValue"] == 0.6
# An AX failure during the read (the table went stale) still switches back, even though the list can no longer be
# read for the reload wait, and is reported as such rather than as "nothing was done".
ui = Lists(FOLDERS)
w = backend(ui.el, Clock())


def stale_read(table, *a):
    table.stale = True
    raise AXFailure(-25202, "row")


L.read_rooms = stale_read
try:
    text_ = message(lambda: w.folder_rooms("안읽음", 50))
finally:
    L.read_rooms = real
assert text_.startswith("control_not_found:") and text_.endswith("the folder was switched back"), text_
assert "nothing was done" not in text_ and ui.selected == [ui.groups[0]]
# Switching back fails: folder_not_restored, which is never retry-safe, whatever went wrong before.
ui = Lists(FOLDERS)
ui.refuse.add(0)
w = backend(ui.el, Clock())
assert code(lambda: w.folder_rooms("안읽음", 50)) == "folder_not_restored" and ui.selected == []
assert cli.envelope("rooms", lambda: w.folder_rooms("안읽음", 50))["error"]["retry"] == "no"
ui = Lists(FOLDERS)
ui.frozen = True
ui.refuse.add(0)
w = backend(ui.el, Clock())
err = cli.envelope("rooms", lambda: w.folder_rooms("안읽음", 50))["error"]
assert err["code"] == "folder_not_restored" and "folder_reload_not_observed" in err["message"] and err["retry"] == "no"
# No switch happened: an error carries no note about switching back.
ui = Lists(FOLDERS)
w = backend(ui.el, Clock())
L.read_rooms = lambda *a: (_ for _ in ()).throw(KakaoError("control_not_found", "gone"))
try:
    assert message(lambda: w.folder_rooms("전체", 50)) == "control_not_found: gone"
finally:
    L.read_rooms = real
assert ui.bar.sets == []

# --- Bridge: allowlist, untrusted marking, aliases; the Windows backend says unsupported ---

with tempfile.TemporaryDirectory() as tmp:
    cfg = pathlib.Path(tmp) / "config.json"
    cfg.write_text(json.dumps({"rooms": {"g": {"title": "모임"}, "me": {"title": "나"}}}), "utf-8")
    room = GroupRoom(members=PEOPLE)
    b = Bridge(win=backend(App(room).el, Clock()), data=pathlib.Path(tmp) / "d", config=cfg)
    out = b.members("g")
    assert out["untrusted"] is True and out["room"] == "g" and len(out["members"]) == 4 and out["complete"] is True
    assert room.window.done == [], "an open window stays open"
    assert code(lambda: b.members("other")) == "room_not_allowed"

    class NoMembers:
        """A backend without a member list (Windows): members must refuse before any room is opened."""
        member_list_supported = False
        member_list = windows.Win32.member_list

        def chat_windows(self):
            raise AssertionError("looked for the room's window")

        def open_room(self, title):
            raise AssertionError("opened the room, marking it read")

    auto = pathlib.Path(tmp) / "auto.json"
    auto.write_text(json.dumps({"rooms": {"g": {"title": "모임", "auto_open": True}}}), "utf-8")
    nb = Bridge(win=NoMembers(), data=pathlib.Path(tmp) / "d", config=auto)
    assert code(lambda: nb.members("g")) == "member_list_unsupported"
    assert code(lambda: nb.members("other")) == "room_not_allowed", "the allowlist still comes first"
    ui = Lists(FOLDERS)
    b = Bridge(win=backend(ui.el, Clock()), data=pathlib.Path(tmp) / "d", config=cfg)
    got = b.folder_rooms("전체")
    assert got["untrusted"] is True and [(r["alias"], r["readable"]) for r in got["rooms"]] == [
        ("me", True), ("g", True), (None, False)], got["rooms"]
    assert b.folders()["untrusted"] is True
    assert code(lambda: b.folder_rooms("  ")) == "invalid_args"
    # Through the CLI table: rooms without --folder stays the allowlist; with it, the folder's rows.
    assert cli.COMMANDS["rooms"][3](b, {"folder": "안읽음"})["folder"]["name"] == "안읽음"
    assert cli.COMMANDS["unread"][3](b, {"folder": "전체", "n": 5})["rooms"][0]["title"] == "모임"
    assert cli.COMMANDS["folders"][3](b, {})["selected"] == "전체"
    assert ui.selected == [ui.groups[0]]

assert code(lambda: windows.Win32.member_list(None, None)) == "member_list_unsupported"
assert code(lambda: windows.Win32.room_folders(None)) == "folder_unsupported"
assert code(lambda: windows.Win32.folder_rooms(None, "안읽음", 8)) == "folder_unsupported"
assert cli.envelope("members", lambda: windows.Win32.member_list(None, None))["error"]["retry"] == "no"
assert {"members", "folders"} <= set(cli.COMMANDS) and not {"members", "folders"} & cli.NO_LOCK
SRC = (ROOT / "agent_kakao/backends/maclists.py").read_text("utf-8")
for word in ("CGEvent", "Pasteboard", "ctypes", "macinput", "click"):
    assert word not in SRC, f"maclists.py mentions {word}"
print("agent-kakao maclists check ok")
