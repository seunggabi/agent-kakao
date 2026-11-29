"""KakaoTalk for macOS automation through the Accessibility API (docs/MACOS_NOTES.md). Reading, sending, editing
and deleting use AX attributes and actions only: no clipboard, no keys, no mouse. Knows nothing of allowlists or
limits."""
import functools
import pathlib
import plistlib
import re
import struct
import subprocess
import tempfile
import time
from . import ax
from .ax import AXFailure
from ..errors import KakaoError
from ..messages import DATE_RE, same_text, truncated

BUNDLE = "com.kakao.KakaoTalkMac"
TEAM_ID = "L75WVXX68A"
APP_PATH = "/Applications/KakaoTalk.app"
MAIN_ID, SIGNED_OUT_TITLE = "Main Window", "로그인"
# Sender tokens. Bridge learns "me" from the first verified send, so a fixed token works for own messages. An
# incoming message with no profile row before it in the loaded rows has an unknown sender.
OWN_SENDER, UNKNOWN_SENDER = "(나)", "(알 수 없음)"
GAP, EDITED, BANNER, PROFILE, PHOTO = "지난 대화 보기", "수정됨", "메시지 수정", "프로필", "사진"
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
SEND, EDIT, CLOSE = "전송", "수정", "닫기"
EVERYONE, ONLY_ME = "모두에게서 삭제", "나에게서만 삭제"
OWN_CHAT_PREFIX = "나와의 채팅, "
TIME_RE = re.compile(r"((?:오전|오후|AM|PM)\s*\d{1,2}:\d{2})(?:,.*)?", re.S)  # "오전 9:03, 안읽음 1" -> "오전 9:03"
FAILURE = -25200  # kAXErrorFailure: on optional attributes this means "no value"
SKIP_ROLES = frozenset({"AXMenu", "AXMenuBar", "AXPopover"})
OPEN_ITEM = "채팅방 열기"
# Delete for me: selection mode, one ticked checkbox, 확인, then a sheet in its own small window.
SELECT_PROMPT, OK, CANCEL, DELETE = "삭제할 메시지를 선택하세요.", "확인", "취소", "삭제"
SHEET_TEXTS = ["나에게서만 삭제", "현재 사용중인 기기에서만 삭제됩니다."]
NO_HISTORY = "대화를 불러올 수 없습니다."
# Chat-list row menu items, by Bridge action. Only the direction verified from the row's flags is pressed.
LIST_ITEMS = {"read": "읽음 처리", "pin": "채팅방 상단 고정", "mute": "알림", "hide": "조용한 채팅방으로 보관",
              "leave": "채팅방 나가기"}
MUTED_FLAG, PINNED_FLAG = "알림 끄기", "핀 설정됨"
UNREAD_RE = re.compile(r"안읽음\s*(\d+)(?:,.*)?", re.S)
MAX_DEPTH, MAX_NODES = 12, 3000
LIST_MENU_WAIT_S = 2.0
MENU_WAIT_S, MODE_WAIT_S, OPEN_WAIT_S, GAP_WAIT_S = 1.5, 2.0, 3.0, 5.0
HISTORY_MAX_ROUNDS, HISTORY_BUDGET_S = 400, 180.0
UNSUPPORTED = "not available on macOS yet"


# --- tolerant reads: kAXErrorFailure on an optional attribute is "no value"; a stale element still raises ---

def _get(el, name, default=None):
    try:
        return el.attr(name, default)
    except AXFailure as e:
        if e.code == FAILURE:
            return default
        raise


def _str(el, name):
    value = _get(el, name)
    return value if isinstance(value, str) else None


def _kids(el):
    try:
        return el.children()
    except AXFailure as e:
        if e.code == FAILURE:
            return []
        raise


def _frame(el):
    try:
        frame = el.frame
    except AXFailure as e:
        if e.code == FAILURE:
            return None
        raise
    return frame if isinstance(frame, tuple) and len(frame) == 4 else None


def _walk(el, depth=0, limit=6):
    yield el
    if depth < limit:
        for k in _kids(el):
            yield from _walk(k, depth + 1, limit)


def _quiet(fn, *args):
    """Run an action whose AX answer says nothing (AXPress returns kAXErrorFailure and still acts). Never raises."""
    try:
        return fn(*args)
    except Exception:
        return None


def _norm(text):
    return text.replace("\r\n", "\n").replace("\r", "\n")


# --- pure row parsing, so it can be tested and extended without AX ---

def parse_cell(items, bounds):
    """One message-table row from its cells' descendants, as (role, value, frame, description) tuples in tree order.
    bounds is the window's (left, right) edge. Returns {"kind": "end" | "date" | "gap" | "message" | "other", ...}.

    A message is a text area, or an image (photo or emoticon, emitted as `사진`, the text Windows copies for a photo).
    A sender's first message in a run carries a 프로필 button and the name right after it; such a cell is never own.
    Otherwise a message is own when its body's gap to the window's right edge is smaller than to the left edge
    (measured: own right gap 18 px, incoming left gap 60 px); with no frame or bounds the side is unknown and the
    message is not treated as own. name is None on a nameless message: build_transcript carries the sender over."""
    if not items:
        return {"kind": "end"}
    bodies = [i for i, it in enumerate(items) if it[0] in ("AXTextArea", "AXImage")]
    if bodies:
        a = bodies[0]
        role, value, frame, _ = items[a]
        profile = next((i for i, it in enumerate(items[:a]) if it[0] == "AXButton" and it[3] == PROFILE), None)
        name = None
        if profile is not None and profile + 1 < a and items[profile + 1][0] == "AXStaticText":
            name = items[profile + 1][1] if isinstance(items[profile + 1][1], str) and items[profile + 1][1].strip() else None
        clock, edited, extra = None, False, []
        for r, v, _, _ in items[a + 1:]:
            if r != "AXStaticText" or not isinstance(v, str):
                continue
            t = v.strip()
            m = TIME_RE.fullmatch(t)
            if t == EDITED:
                edited = True
            elif m and clock is None:
                clock = m[1]
            else:
                extra.append(t)
        if profile is not None:
            own = False
        elif frame and bounds:
            own = (bounds[1] - (frame[0] + frame[2])) < (frame[0] - bounds[0])
        else:
            own = None
        image = role == "AXImage"
        body = PHOTO if image else (value if isinstance(value, str) else "")
        if not image and len(body) >= 490 and body.rstrip().endswith("…"):
            # A long message shows about 500 characters and an ellipsis. Windows' copy ends such text with three
            # dots, and that is the mark Bridge looks for (messages.truncated), so use the same one.
            body = body.rstrip()[:-1].rstrip() + "..."
        areas = sum(1 for it in items if it[0] == "AXTextArea")
        return {"kind": "message", "body": body, "time": clock, "edited": edited, "own": own, "profile": profile is not None,
                "name": name, "sender": OWN_SENDER if own else name, "image": image, "area": a,
                "areas": 0 if image else areas, "extra": extra}
    for i, (role, _, _, desc) in enumerate(items):
        if role == "AXButton" and isinstance(desc, str):
            if desc.strip() == GAP:
                return {"kind": "gap", "button": i}
            if DATE_RE.match(desc.strip()):
                return {"kind": "date", "date": desc.strip()}
    return {"kind": "other"}


def assign_senders(rows):
    """Fill in the sender of nameless incoming messages: the name of the latest profile row, carried over own
    messages; a date line or a gap ends it, and with no profile row before, the sender is unknown."""
    current = None
    for row in rows:
        if row["kind"] in ("date", "gap"):
            current = None
        elif row["kind"] == "message" and not row["own"]:
            if row.get("profile"):
                current = row["name"] or UNKNOWN_SENDER
            row["sender"] = current or UNKNOWN_SENDER
    return rows


def build_transcript(rows):
    """(text, skipped) in the line format messages.parse reads. Only the last message of a minute carries the time,
    so a time-less message takes the time of the next timed message of the same sender, side and day. One with no
    such message (a deleted placeholder, say) takes the latest time before it that day; with none it is skipped,
    because a line without a header would be glued onto the previous message. Gaps and unknown cells emit nothing
    and end a run; `수정됨` is not part of the body."""
    lines, pending, last, skipped = [], [], None, 0
    assign_senders(rows)

    def emit(m, clock):
        body = _norm(m["body"]).strip().split("\n")
        lines.append(f"[{m['sender']}] [{clock}] {body[0]}".rstrip())
        lines.extend(body[1:])

    def flush():
        nonlocal skipped
        for m in pending:
            if last:
                emit(m, last)
            else:
                skipped += 1
        pending.clear()

    for row in rows:
        kind = row["kind"]
        if kind == "message":
            if pending and (pending[-1]["own"], pending[-1]["sender"]) != (row["own"], row["sender"]):
                flush()
            pending.append(row)
            if row["time"]:
                for m in pending:
                    emit(m, row["time"])
                pending.clear()
                last = row["time"]
        elif kind != "end":
            flush()
            if kind == "date":
                lines.append(row["date"])
                last = None
    flush()
    return "\n".join(lines), skipped


# --- the window handle ---

class ChatWindow:
    """A chat window handle: the window element and its title when handed out. Bridge only passes it back."""
    __slots__ = ("element", "title")

    def __init__(self, element, title):
        self.element, self.title = element, title

    def __eq__(self, other):
        return isinstance(other, ChatWindow) and self.element == other.element

    def __hash__(self):
        return hash(self.element)

    def __repr__(self):
        return "<ChatWindow>"  # no title: handles end up in tracebacks


def _scan(window):
    """Everything outside the message table: tables, input text areas, buttons by name (window close button
    excluded), static text values, sheets. Menus, popovers and the table's rows are not walked.

    A text area counts as an input only inside a scroll area: edit mode adds a second, read-only text area straight
    under the window that previews the original message. A button's name is its title, or its description when it
    has no title, which is how the edit banner's 닫기 is labelled."""
    found = {"tables": [], "areas": [], "buttons": {}, "texts": [], "checkboxes": []}
    stack, seen = [(0, window, None)], 0
    while stack and seen < MAX_NODES:
        depth, el, parent_role = stack.pop()
        seen += 1
        role = _str(el, "AXRole")
        if role in SKIP_ROLES:
            continue
        if depth:
            if role == "AXTable":
                found["tables"].append(el)
                continue
            if role == "AXTextArea":
                if parent_role == "AXScrollArea":
                    found["areas"].append(el)
            elif role == "AXButton" and _str(el, "AXSubrole") != "AXCloseButton":
                found["buttons"].setdefault(_str(el, "AXTitle") or _str(el, "AXDescription"), []).append(el)
            elif role == "AXStaticText":
                found["texts"].append(_get(el, "AXValue"))
        if depth < MAX_DEPTH:
            stack.extend((depth + 1, k, role) for k in reversed(_kids(el)))
    return found


def _parts(window):
    """The pieces of a chat window, or None when it is not one. A chat window has exactly one table (messages),
    exactly one input text area and a button titled 전송 or 수정."""
    found = _scan(window)
    buttons = found["buttons"]
    if len(found["tables"]) != 1 or len(found["areas"]) != 1 or not (buttons.get(SEND) or buttons.get(EDIT)):
        return None
    return {"table": found["tables"][0], "input": found["areas"][0], "buttons": buttons,
            "banner": BANNER in found["texts"]}


def _flatten(el, items, els, depth=0):
    for k in _kids(el):
        role = _str(k, "AXRole")
        if role in SKIP_ROLES:  # an open context menu hangs under the text area
            continue
        value = _get(k, "AXValue") if role in ("AXTextArea", "AXStaticText", "AXCheckBox") else None
        frame = _frame(k) if role in ("AXTextArea", "AXImage") else None
        desc = _str(k, "AXDescription") if role == "AXButton" else None
        items.append((role, value, frame, desc))
        els.append(k)
        if depth < 4:
            _flatten(k, items, els, depth + 1)


def _ax_errors(fn):
    """An AX failure before any action becomes control_not_found: the window went away or stopped answering."""
    @functools.wraps(fn)
    def wrapped(*args, **kw):
        try:
            return fn(*args, **kw)
        except AXFailure as e:
            raise KakaoError("control_not_found", f"the KakaoTalk window did not answer ({e}); nothing was done") from e
    return wrapped


class MacOS:
    """Construction finds KakaoTalk by bundle id and raises kakao_not_running (not running, or signed out) or
    no_accessibility. Every call checks again, so a relaunch or a sign-out later is noticed.

    Spaces: while KakaoTalk sits on another Space, AXWindows is empty and only the focused and the main window can be
    found. chat_windows() then misses a chat window that is neither; Bridge's auto_open reaches it through open_room.
    """
    backup = None
    full_backup = False

    def __init__(self, pid_of=None, trusted=None, app=None, screen_locked=None, run=None,
                 sleep=None, clock=None, windows_of=None, capture_allowed=None):
        self.pid_of = pid_of or ax.pid_of
        self.trusted = trusted or ax.trusted
        self.make_app = app or ax.Element.app
        self.screen_locked = screen_locked or ax.screen_locked
        self.run = run or subprocess.run
        self.windows_of = windows_of or ax.windows_of
        self.capture_allowed = capture_allowed or ax.capture_allowed
        self.sleep = sleep or time.sleep
        self.clock = clock or time.monotonic
        self.pid, self._el = None, None
        self._resolve()

    # --- app and windows ---

    def _resolve(self):
        pid = self.pid_of(BUNDLE)
        if not pid:
            raise KakaoError("kakao_not_running", "start KakaoTalk and log in")
        if not self.trusted():
            raise KakaoError("no_accessibility", ax.NO_ACCESS)
        el = self.make_app(pid)
        for w in self._windows(el):
            if _str(w, "AXIdentifier") == MAIN_ID and _str(w, "AXTitle") == SIGNED_OUT_TITLE:
                raise KakaoError("kakao_not_running", "KakaoTalk is signed out; log in")
        self.pid, self._el = pid, el

    def _app(self):
        try:
            self._el.attr("AXRole")
            return self._el
        except AXFailure as e:
            if not e.stale:
                return self._el
        self._resolve()
        return self._el

    @staticmethod
    def _windows(app):
        """AXWindows, AXFocusedWindow and AXMainWindow, without duplicates (equal elements, not identical ones)."""
        found = []
        listed = _get(app, "AXWindows", []) or []
        for w in list(listed) + [_get(app, "AXFocusedWindow"), _get(app, "AXMainWindow")]:
            if w is not None and hasattr(w, "attr") and not any(w == x for x in found):
                found.append(w)
        return found

    def kakao_exe(self):
        """The running KakaoTalk executable's path, or None."""
        pid = self.pid or self.pid_of(BUNDLE)
        if not pid:
            return None
        try:
            out = self.run(["/bin/ps", "-o", "comm=", "-p", str(int(pid))], capture_output=True, timeout=5)
        except (OSError, subprocess.SubprocessError):
            return None
        path = out.stdout.decode("utf-8", "replace").strip()
        return path or None

    def kakao_version(self):
        """CFBundleShortVersionString of the running app's bundle (or /Applications/KakaoTalk.app), or None."""
        return _version(_bundle(self.kakao_exe()))

    def locked(self):
        return self.screen_locked()

    @_ax_errors
    def chat_windows(self):
        """{title: [handle]} for open chat windows, told apart by structure, not by title. The main window is left
        out. A chat window that is neither focused nor main cannot be found while KakaoTalk is on another Space."""
        app = self._app()
        out = {}
        for w in self._windows(app):
            try:
                ident, title = _str(w, "AXIdentifier"), _str(w, "AXTitle")
                if ident == MAIN_ID:
                    if title == SIGNED_OUT_TITLE:
                        raise KakaoError("kakao_not_running", "KakaoTalk is signed out; log in")
                    continue
                if title and _parts(w):
                    out.setdefault(title, []).append(ChatWindow(w, title))
            except AXFailure as e:
                if not e.stale:
                    raise
        return out

    def _chat(self, h):
        """The parts of the handle's window, after checking it still is the same chat window."""
        try:
            if _str(h.element, "AXTitle") != h.title:
                raise KakaoError("control_not_found", "the chat window closed or changed its title; nothing was done")
            parts = _parts(h.element)
        except AXFailure as e:
            raise KakaoError("control_not_found", f"the chat window is gone ({e}); nothing was done") from e
        if not parts:
            raise KakaoError("control_not_found", "the window no longer looks like a chat window; nothing was done")
        return parts

    @_ax_errors
    def close_window(self, hwnd, wait=0.0):
        try:
            button = _get(hwnd.element, "AXCloseButton")
        except AXFailure:
            return
        if hasattr(button, "perform"):
            _quiet(button.perform, "AXPress")
        deadline = self.clock() + wait
        while wait and self.clock() < deadline:
            try:
                hwnd.element.attr("AXRole")
            except AXFailure:
                return
            self.sleep(0.1)

    @_ax_errors
    def open_room(self, title):
        """Open the room through the chat list: 창 > 채팅 brings the main window back, then the row menu's 채팅방 열기
        on the one row whose title equals `title`. Opening marks the room read; for an open window it focuses it,
        which is how a window lost on another Space is reached again. Your own chat's row reads
        `나와의 채팅, <name>`; either that whole text or the name matches it. Only rows the list has loaded count."""
        app = self._app()
        row, menu = self._row_menu(app, title)
        self._press_row_item(row, menu, OPEN_ITEM)
        deadline = self.clock() + OPEN_WAIT_S
        while True:
            w = _get(app, "AXFocusedWindow")
            if w is not None and hasattr(w, "attr") and _str(w, "AXTitle") == title and _parts(w):
                return ChatWindow(w, title)
            if self.clock() >= deadline:
                raise KakaoError("room_not_found", "채팅방 열기 was pressed but no chat window with this title came up")
            self.sleep(0.1)

    @staticmethod
    def _list_rows(table):
        """Chat-list rows: the title (first static text in the cell) and the texts after it (time, flags, unread).
        The preview is a text field and never read."""
        return [MacOS._list_row(i, row) for i, row in enumerate(r for r in _kids(table) if _str(r, "AXRole") == "AXRow")]

    @staticmethod
    def _list_row(index, row):
        cells = [c for c in _kids(row) if _str(c, "AXRole") == "AXCell"]
        texts = [_str(k, "AXValue") for k in _kids(cells[0]) if _str(k, "AXRole") == "AXStaticText"] if cells else []
        texts = [t for t in texts if t is not None]
        flags = " ".join(texts[1:])
        unread = next((int(m[1]) for t in texts[1:] if (m := UNREAD_RE.fullmatch(t.strip()))), 0)
        return {"index": index, "row": row, "cell": cells[0] if cells else None,
                "title": texts[0] if texts else None, "muted": MUTED_FLAG in flags,
                "pinned": PINNED_FLAG in flags, "unread": unread}

    def _row_again(self, table, known):
        """The row found a moment ago, read afresh at the same place. Reading every row of a long list takes
        seconds, so after the one full scan that proved the title unique, only that place is read again. None when
        another room sits there now (the list moved): the caller then scans again."""
        rows = [r for r in _kids(table) if _str(r, "AXRole") == "AXRow"]
        if known["index"] >= len(rows):
            return None
        row = self._list_row(known["index"], rows[known["index"]])
        if row["cell"] is None or not self._matches(row["title"], known["want"]):
            return None
        return {**row, "want": known["want"]}

    @staticmethod
    def _matches(shown, title):
        return shown is not None and (shown == title or (
            shown.startswith(OWN_CHAT_PREFIX) and shown[len(OWN_CHAT_PREFIX):] == title))

    @staticmethod
    def _cell_title(cell):
        texts = [k for k in _kids(cell) if _str(k, "AXRole") == "AXStaticText"]
        return _str(texts[0], "AXValue") if texts else None

    def _find_row(self, table, title, required=True):
        rows = [{**r, "want": title} for r in self._list_rows(table)
                if r["cell"] is not None and self._matches(r["title"], title)]
        if len(rows) > 1:
            raise KakaoError("room_ambiguous", "several chat-list rows have this title; nothing was done")
        if not rows and required:
            raise KakaoError("room_not_found", "no chat-list row with exactly this title among the loaded rows")
        return rows[0] if rows else None

    def _main_window(self, app):
        items = [m for m in _kids(_get(app, "AXMenuBar")) if _str(m, "AXTitle") == "창"] if _get(app, "AXMenuBar") else []
        menus = [k for m in items for k in _kids(m) if _str(k, "AXRole") == "AXMenu"]
        chat = [i for m in menus for i in _kids(m) if _str(i, "AXTitle") == "채팅"]
        if len(chat) != 1:
            raise KakaoError("chat_tab_unavailable", "the 창 > 채팅 menu item was not found")
        _quiet(chat[0].perform, "AXPress")
        deadline = self.clock() + MODE_WAIT_S
        while True:
            main = [w for w in self._windows(app) if _str(w, "AXIdentifier") == MAIN_ID]
            if main:
                return main[0]
            if self.clock() >= deadline:
                raise KakaoError("chat_tab_unavailable", "the main window did not come back")
            self.sleep(0.1)

    @staticmethod
    def _list_table(main):
        tables, stack = [], [(0, main)]
        while stack:
            depth, el = stack.pop()
            role = _str(el, "AXRole")
            if role == "AXTable":
                tables.append(el)
                continue
            if depth < MAX_DEPTH and role not in SKIP_ROLES:
                stack.extend((depth + 1, k) for k in _kids(el))
        if len(tables) != 1:
            raise KakaoError("chat_tab_unavailable", f"expected one chat list, found {len(tables)}")
        return tables[0]

    # --- reading ---

    def _rows(self, window, table):
        frame = _frame(window)
        bounds = (frame[0], frame[0] + frame[2]) if frame else None
        out = []
        for row in _kids(table):
            if _str(row, "AXRole") != "AXRow":
                continue
            items, els = [], []
            for cell in _kids(row):
                _flatten(cell, items, els)
            parsed = parse_cell(items, bounds)
            index = parsed.get("area", parsed.get("button"))
            parsed["el"] = els[index] if index is not None else None
            parsed["checks"] = [(el, bool(it[1])) for it, el in zip(items, els) if it[0] == "AXCheckBox"]
            out.append(parsed)
        return out

    @_ax_errors
    def read_raw(self, hwnd):
        parts = self._chat(hwnd)
        text, _ = build_transcript(self._rows(hwnd.element, parts["table"]))
        if not text:
            raise KakaoError("empty_transcript", "the chat window shows no messages")
        return text

    @staticmethod
    def _popover(table):
        """(popover, first static text) of a popover open in a message row, or (None, None)."""
        stack = [(0, k) for k in _kids(table)]
        while stack:
            depth, el = stack.pop()
            if _str(el, "AXRole") == "AXPopover":
                first = next((_str(e, "AXValue") for e in _walk(el) if _str(e, "AXRole") == "AXStaticText"), None)
                return el, first
            if depth < 5:
                stack.extend((depth + 1, k) for k in _kids(el))
        return None, None

    @_ax_errors
    def read_all(self, hwnd):
        """Press 지난 대화 보기 while each press adds rows, then read_raw. A press that adds nothing ends it. When the
        server keeps no older history a popover says 대화를 불러올 수 없습니다.: it is closed with AXCancel (its
        톡클라우드 button is never pressed) and pressing stops. Any other popover is left alone and pressing stops."""
        start = self.clock()
        for _ in range(HISTORY_MAX_ROUNDS):
            if self.clock() - start > HISTORY_BUDGET_S:
                break
            parts = self._chat(hwnd)
            rows = self._rows(hwnd.element, parts["table"])
            gaps = [r for r in rows if r["kind"] == "gap"]
            if not gaps:
                break
            before = len(rows)
            _quiet(gaps[0]["el"].perform, "AXPress")
            deadline, grew, popover = self.clock() + GAP_WAIT_S, False, None
            while self.clock() < deadline:
                self.sleep(0.2)
                table = self._chat(hwnd)["table"]
                popover, first = self._popover(table)
                if popover is not None:
                    if first == NO_HISTORY:
                        _quiet(popover.perform, "AXCancel")
                    break
                if len(self._rows(hwnd.element, table)) != before:
                    grew = True
                    break
            if not grew:
                break
        return self.read_raw(hwnd)

    # --- sending and changing messages ---

    @staticmethod
    def _value(el):
        value = el.attr("AXValue")  # not tolerant: an unreadable input box is never taken for an empty one
        if value is None:
            return ""
        if not isinstance(value, str):
            raise KakaoError("control_not_found", "the input box value is not text; nothing was done")
        return _norm(value)

    def _guard_input(self, parts):
        buttons = parts["buttons"]
        if parts["banner"] or (buttons.get(EDIT) and not buttons.get(SEND)):
            raise KakaoError("input_not_empty", "the window is editing a message; it is never typed over")
        if self._value(parts["input"]):
            raise KakaoError("input_not_empty", "the input box holds a draft; it is never overwritten")

    @_ax_errors
    def check_input(self, hwnd):
        parts = self._chat(hwnd)
        self._guard_input(parts)
        return parts["input"]

    @staticmethod
    def _clear(el):
        _quiet(el.set, "AXValue", "")

    @staticmethod
    def _one_enabled(buttons, title):
        found = buttons.get(title, [])
        return found[0] if len(found) == 1 and _get(found[0], "AXEnabled") is True else None

    @_ax_errors
    def send_text(self, hwnd, text):
        """Set the input box, read it back, press 전송. Before the press every failure empties the box and raises;
        after it nothing raises, because AXPress reports kAXErrorFailure even when the message went out."""
        parts = self._chat(hwnd)
        self._guard_input(parts)
        box = parts["input"]
        try:
            try:
                box.set("AXValue", text)
            except AXFailure:
                pass  # judged by the read-back
            if self._value(box) != text:
                raise KakaoError("paste_mismatch", "the input box did not match the text; nothing was sent")
            # The button turns enabled a moment after the value is set, so wait for it rather than look once.
            button = self._wait(lambda: self._one_enabled(self._chat(hwnd)["buttons"], SEND))
            if button is None:
                raise KakaoError("control_not_found", "the 전송 button is missing or disabled; nothing was sent")
        except (KakaoError, AXFailure) as e:
            self._clear(box)
            if isinstance(e, AXFailure):
                raise KakaoError("control_not_found", f"the chat window did not answer ({e}); nothing was sent") from e
            raise
        _quiet(button.perform, "AXPress")

    def _target(self, rows):
        """The last row, which must be an own message with a known layout."""
        content = [r for r in rows if r["kind"] != "end"]
        if not any(r["kind"] == "message" and r["own"] for r in content):
            raise KakaoError("bubble_not_found", "no own message in the chat window")
        last = content[-1]
        if last["kind"] != "message" or not last["own"] or last["areas"] != 1:
            raise KakaoError("bubble_not_last", "something is below your last message; nothing was changed")
        return last

    def _menu(self, area, wait=MENU_WAIT_S, required=True):
        """The AXMenu that AXShowMenu adds under this very element, or menu_not_found (None when not required)."""
        if any(_str(k, "AXRole") == "AXMenu" for k in _kids(area)):
            raise KakaoError("menu_unexpected", "a menu is already open there; nothing was clicked")
        try:
            area.perform("AXShowMenu")
        except AXFailure:
            pass  # judged by whether the menu appears
        deadline = self.clock() + wait
        while True:
            menus = [k for k in _kids(area) if _str(k, "AXRole") == "AXMenu"]
            if menus:
                return menus[0]
            if self.clock() >= deadline:
                if not required:
                    return None
                raise KakaoError("menu_not_found", "the menu did not appear; nothing was clicked")
            self.sleep(0.1)

    def _scroll_into_view(self, table, row):
        """Set the list's scroll bar so the row sits mid-viewport. AXShowMenu on a row outside the viewport opens
        nothing. Without frames or a scroll bar it does nothing."""
        area = _get(table, "AXParent")
        if area is None or not hasattr(area, "attr"):
            return
        bars = [k for k in _kids(area) if _str(k, "AXRole") == "AXScrollBar"]
        vertical = [b for b in bars if _str(b, "AXOrientation") == "AXVerticalOrientation"]
        bars = vertical or bars
        tf, vf, rf = _frame(table), _frame(area), _frame(row)
        if len(bars) != 1 or not (tf and vf and rf) or tf[3] <= vf[3]:
            return
        value = (rf[1] - tf[1] - vf[3] / 2 + rf[3] / 2) / (tf[3] - vf[3])
        _quiet(bars[0].set, "AXValue", float(min(1.0, max(0.0, value))))
        self.sleep(0.2)

    def _row_menu(self, app, title):
        """(row, menu) for the one chat-list row titled `title`. Before each try 창 > 채팅 is pressed and the row
        is scrolled into view and fetched again (cells are reused), since AXShowMenu on a stale list opens nothing.
        One retry, then menu_not_found. The menu is always a child of the re-checked cell."""
        found = None
        for _ in range(2):
            table = self._list_table(self._main_window(app))
            found = (found and self._row_again(table, found)) or self._find_row(table, title)
            self._scroll_into_view(table, found["row"])
            row = self._row_again(table, found) or self._find_row(table, title)
            menu = self._menu(row["cell"], wait=LIST_MENU_WAIT_S, required=False)
            if menu is not None:
                return row, menu
        raise KakaoError("menu_not_found", "the chat-list row menu did not appear; nothing was clicked")

    def _press_row_item(self, row, menu, title, unavailable="menu_not_found"):
        item = self._item(menu, title, unavailable)
        if not self._matches(self._cell_title(row["cell"]), row["want"]):
            self._cancel(menu)
            raise KakaoError("menu_unexpected", "the row changed while its menu was open; nothing was clicked")
        _quiet(item.perform, "AXPress")

    @staticmethod
    def _cancel(menu):
        _quiet(menu.perform, "AXCancel")

    def _item(self, menu, title, unavailable="menu_unexpected"):
        """The one enabled item titled exactly `title` among the menu's own items, else the menu is cancelled."""
        found = [k for k in _kids(menu) if _str(k, "AXRole") == "AXMenuItem" and _str(k, "AXTitle") == title]
        if len(found) == 1 and _get(found[0], "AXEnabled") is True:
            return found[0]
        self._cancel(menu)
        if len(found) > 1:
            raise KakaoError("menu_unexpected", f"the menu has {len(found)} items titled {title}; nothing was clicked")
        raise KakaoError(unavailable, f"the menu offers no enabled {title}; nothing was clicked")

    def _still_last(self, hwnd, target, menu):
        """Right before the press: the same text area is still the last row and says the same."""
        try:
            parts = self._chat(hwnd)
            now = self._target(self._rows(hwnd.element, parts["table"]))
            same = now["el"] == target["el"] and _norm(now["body"]) == _norm(target["body"])
        except (KakaoError, AXFailure):
            same = False
        if not same:
            self._cancel(menu)
            raise KakaoError("bubble_not_last", "the chat changed while the menu was open; nothing was changed")

    def _locate(self, hwnd, expected, what):
        parts = self._chat(hwnd)
        self._guard_input(parts)
        rows = self._rows(hwnd.element, parts["table"])
        target = dict(self._target(rows), messages=sum(r["kind"] == "message" for r in rows))
        if not same_text(expected, target["body"]):
            raise KakaoError("bubble_mismatch", f"your last message is not the one to change; nothing {what}")
        return target

    def _back_out(self, hwnd, ours):
        """Leave edit mode with 닫기 and empty the box when it still holds text this call put there."""
        try:
            parts = self._chat(hwnd)
            for button in parts["buttons"].get(CLOSE, []):
                _quiet(button.perform, "AXPress")
            self.sleep(0.2)
            parts = self._chat(hwnd)
            if self._value(parts["input"]) in ours:
                self._clear(parts["input"])
        except (KakaoError, AXFailure):
            pass

    def _edit_mode(self, hwnd, body):
        deadline = self.clock() + MODE_WAIT_S
        while True:
            try:
                parts = self._chat(hwnd)
                shown = self._value(parts["input"])
                # A cut message fills the input with its full text, which starts with what the row shows.
                same = shown == body or (truncated(body) and isinstance(shown, str)
                                         and _norm(shown).startswith(body[:-3].rstrip()))
                if parts["banner"] and len(parts["buttons"].get(EDIT, [])) == 1 and same:
                    return parts
            except (KakaoError, AXFailure):
                pass
            if self.clock() >= deadline:
                return None
            self.sleep(0.1)

    @_ax_errors
    def edit_last(self, hwnd, original, text):
        """Edit your last message. Pressing the menu's 수정 is undone with 닫기; the irreversible step is the 수정
        button, after which nothing raises and Bridge confirms by reading the chat."""
        target = self._locate(hwnd, original, "changed")
        body = _norm(target["body"])
        menu = self._menu(target["el"])
        item = self._item(menu, EDIT)
        self._still_last(hwnd, target, menu)
        _quiet(item.perform, "AXPress")
        parts = self._edit_mode(hwnd, body)
        if parts is None:
            self._back_out(hwnd, (body,))
            raise KakaoError("edit_unverified", "edit mode did not show the original message; nothing changed")
        box = parts["input"]
        try:
            try:
                box.set("AXValue", text)
            except AXFailure:
                pass
            if self._value(box) != text:
                raise KakaoError("paste_mismatch", "the input box did not match the new text; nothing changed")
            # The button turns enabled a moment after the value is set, so wait for it rather than look once.
            button = self._wait(lambda: self._one_enabled(self._chat(hwnd)["buttons"], EDIT))
            if button is None:
                raise KakaoError("control_not_found", "the 수정 button is missing or disabled; nothing changed")
        except (KakaoError, AXFailure) as e:
            self._back_out(hwnd, (body, text))
            if isinstance(e, AXFailure):
                raise KakaoError("control_not_found", f"the chat window did not answer ({e}); nothing changed") from e
            raise
        _quiet(button.perform, "AXPress")

    @_ax_errors
    def unsend_last(self, hwnd, everyone, expected):
        """Delete your last message. 모두에게서 삭제 acts at once with no confirmation, so every check comes before
        the press and nothing is touched after it. 나에게서만 삭제 goes through selection mode: tick only this
        message, 확인, then a sheet whose texts must read exactly as expected before 삭제. Any surprise backs out with
        취소 (the sheet, then the mode) and raises; after 삭제 nothing raises."""
        target = self._locate(hwnd, expected, "deleted")
        menu = self._menu(target["el"])
        item = self._item(menu, EVERYONE if everyone else ONLY_ME,
                          "unsend_unavailable" if everyone else "menu_unexpected")
        self._still_last(hwnd, target, menu)
        _quiet(item.perform, "AXPress")
        if not everyone:
            self._delete_for_me(hwnd, target)

    def _selection(self, hwnd):
        """The window's selection-mode parts, or None."""
        if _str(hwnd.element, "AXTitle") != hwnd.title:
            return None
        found = _scan(hwnd.element)
        buttons = found["buttons"]
        if (SELECT_PROMPT in found["texts"] and len(found["tables"]) == 1 and len(buttons.get(OK, [])) == 1
                and len(buttons.get(CANCEL, [])) == 1):
            return {"table": found["tables"][0], "ok": buttons[OK][0], "cancel": buttons[CANCEL][0]}
        return None

    def _wait(self, probe):
        deadline = self.clock() + MODE_WAIT_S
        while True:
            try:
                got = probe()
            except (KakaoError, AXFailure):
                got = None
            if got or self.clock() >= deadline:
                return got
            self.sleep(0.1)

    def _leave_selection(self, hwnd, sheet=None):
        if sheet is not None:
            for button in _scan(sheet)["buttons"].get(CANCEL, [])[:1]:
                _quiet(button.perform, "AXPress")
            self.sleep(0.2)
        mode = _quiet(self._selection, hwnd)
        if mode:
            _quiet(mode["cancel"].perform, "AXPress")

    def _delete_for_me(self, hwnd, target):
        mode = self._wait(lambda: self._selection(hwnd))
        if not mode:
            raise KakaoError("menu_unexpected", "selection mode did not appear; nothing deleted")

        def target_row():
            rows = self._rows(hwnd.element, mode["table"])
            last = self._target(rows)
            # Selection mode rebuilds the rows, so the element is a new one: the target is known by being the last
            # row, ours, with the same text, in a table that still has as many messages as before.
            if (_norm(last["body"]) != _norm(target["body"]) or len(last["checks"]) != 1
                    or sum(r["kind"] == "message" for r in rows) != target["messages"]):
                raise KakaoError("bubble_not_last", "the chat changed in selection mode; nothing deleted")
            return rows, last

        try:
            rows, last = target_row()
            if any(ticked for r in rows for _, ticked in r["checks"]):
                raise KakaoError("menu_unexpected", "a message was already ticked; nothing deleted")
            _quiet(last["checks"][0][0].perform, "AXPress")

            def one_ticked():
                rows_, last_ = target_row()
                ticked = [el for r in rows_ for el, on in r["checks"] if on]
                return len(ticked) == 1 and ticked[0] == last_["checks"][0][0] and _get(mode["ok"], "AXEnabled") is True
            if not self._wait(one_ticked):
                raise KakaoError("menu_unexpected", "could not tick exactly this message; nothing deleted")
        except (KakaoError, AXFailure) as e:
            self._leave_selection(hwnd)
            if isinstance(e, AXFailure):
                raise KakaoError("control_not_found", f"the chat window did not answer ({e}); nothing deleted") from e
            raise
        app = self._app()
        _quiet(mode["ok"].perform, "AXPress")

        def sheets():
            # The confirmation is an AXSheet child of this very chat window. While it is up it is also what
            # AXFocusedWindow returns, so it must be looked for here and not among other windows.
            found = [k for k in _kids(hwnd.element) if _str(k, "AXRole") == "AXSheet"]
            return found if len(found) == 1 else None
        found = self._wait(sheets)
        sheet = found[0] if found else None
        parts = _scan(sheet) if sheet is not None else None
        texts = [t for t in parts["texts"] if t is not None] if parts else None
        deletes = parts["buttons"].get(DELETE, []) if parts else []
        if texts != SHEET_TEXTS or len(deletes) != 1 or len(parts["buttons"].get(CANCEL, [])) != 1:
            self._leave_selection(hwnd, sheet)
            raise KakaoError("menu_unexpected", "the delete confirmation did not read as expected; nothing deleted")
        _quiet(deletes[0].perform, "AXPress")

    # --- not available on macOS yet ---

    def _unsupported(self, what):
        raise KakaoError("unsupported_on_macos", f"{what}: {UNSUPPORTED}")

    def open_full(self, hwnd):
        self._unsupported("the full-text viewer")

    def newest_photo(self, hwnd):
        self._unsupported("the photo viewer")

    @_ax_errors
    def window_capture(self, hwnd):
        """(width, height, PNG bytes) of the chat window. The window server captures it by number, so it works while
        the window is covered or on another Space. The number comes from matching the window's frame against the
        app's windows, which needs no title. Needs the Screen Recording grant; the file lives in a private temporary
        folder only for the moment of the capture."""
        self._chat(hwnd)
        frame = _frame(hwnd.element)
        if frame is None:
            raise KakaoError("control_not_found", "the chat window has no frame; no screenshot was taken")
        if not self.capture_allowed():
            raise KakaoError("no_screen_recording", "allow Screen Recording for the app that runs agent-kakao "
                             "(System Settings > Privacy & Security), then try again")
        # The window server's bounds sit a pixel inside the frame AX reports.
        hits = [number for number, bounds in self.windows_of(self.pid)
                if all(abs(a - b) <= 2 for a, b in zip(bounds, frame))]
        if len(hits) != 1:
            raise KakaoError("control_not_found", "could not tell which window to capture; no screenshot was taken")
        with tempfile.TemporaryDirectory(prefix="agent-kakao-") as tmp:
            path = pathlib.Path(tmp) / "window.png"
            try:
                self.run(["/usr/sbin/screencapture", "-x", "-o", "-l", str(int(hits[0])), str(path)],
                         capture_output=True, timeout=20)
                data = path.read_bytes()
            except (OSError, subprocess.SubprocessError) as e:
                raise KakaoError("capture_failed", "the screenshot could not be taken") from e
        if data[:8] != PNG_SIGNATURE or len(data) < 24:
            raise KakaoError("capture_failed", "the screenshot was not a PNG")
        width, height = struct.unpack(">II", data[16:24])
        return width, height, data

    def send_file(self, hwnd, path):
        self._unsupported("sending files")

    @_ax_errors
    def unread_rooms(self, limit=8):
        """Rooms whose chat-list row shows `안읽음 N`, from the rows the list has loaded under whatever filter is
        showing. Nothing is opened or marked read and no filter is touched. Channel rooms cannot be told apart yet,
        so they are listed like any room and `channels` stays 0."""
        rows = self._list_rows(self._list_table(self._main_window(self._app())))
        rooms = [{"title": r["title"], "row": r["index"], "unread": r["unread"]}
                 for r in rows if r["title"] and r["unread"]][:limit]
        return {"rooms": rooms, "channels": 0, "other_rows": sum(1 for r in rows if not r["title"]), "unnamed": 0,
                "filter_reset": None}

    def channel_rooms(self, limit=5):
        self._unsupported("the channel filter")

    def _popups(self, app):
        """Every window and sheet the app shows now."""
        out = []
        for w in self._windows(app):
            out.append(w)
            out.extend(k for k in _kids(w) if _str(k, "AXRole") == "AXSheet")
        return out

    @_ax_errors
    def list_action(self, title, action, confirm=None, auto=False):
        """A chat-list row menu action (read, mute, pin, hide, leave) on the one row with exactly this title. The
        result is the state read back from the row, never the press result.

        mute toggles, as on Windows: 알림 is one item for both directions. pin only turns the pin on: on a pinned
        room 채팅방 상단 고정 gains a submenu (move up, move down) and pressing it through AX no longer toggles, so
        unpinning is refused and left to the person. Pinning moves the row to the top, so the row is looked up again
        by title after the press. Leave stops at KakaoTalk's own confirmation, also with auto.

        Pressed on the real app: pin. Tested on fake trees only: read, mute, hide, leave."""
        if action not in LIST_ITEMS:
            raise KakaoError("not_supported", f"{action} is not a chat-list action")
        if confirm and not confirm("room"):
            raise KakaoError("not_approved")
        saved = None
        if action == "leave" and self.backup:
            hwnd = next(iter(self.chat_windows().get(title, [])), None) or self.open_room(title)
            try:
                raw = self.read_all(hwnd) if self.full_backup else self.read_raw(hwnd)
            except KakaoError:
                raw = ""  # a room that cannot be copied is backed up as empty text
            saved = self.backup(title, raw)
            self.close_window(hwnd, wait=3)
        app = self._app()
        row, menu = self._row_menu(app, title)
        if action == "pin" and row["pinned"]:
            self._cancel(menu)
            raise KakaoError("not_supported", "the room is pinned, and unpinning is not available on macOS: "
                             "do it in KakaoTalk; nothing was clicked")
        before = self._popups(app)
        self._press_row_item(row, menu, LIST_ITEMS[action])
        self.sleep(0.5)
        out = {"room": title, "action": action, "kind": "chat", **({"backup": saved} if saved else {})}
        if action == "leave":
            out["note"] = "KakaoTalk now asks for confirmation; the person at the computer decides there"
            return out
        new = [p for p in self._popups(app) if not any(p == b for b in before)]
        try:
            still = [k for k in _kids(row["cell"]) if _str(k, "AXRole") == "AXMenu"]
        except (KakaoError, AXFailure):
            still = []  # the row moved (a pinned room jumps to the top), so its old cell is gone, menu and all
        if new or still:
            for el in still + new:
                _quiet(el.perform, "AXCancel")
            raise KakaoError("menu_unexpected", f"{LIST_ITEMS[action]} opened something else; it was cancelled, "
                             "nothing in it was clicked")
        table = self._list_table(self._main_window(app))
        after = self._row_again(table, row) or self._find_row(table, title, required=False)
        if action == "hide":
            out["hidden"] = after is None
        elif after is None:
            out["note"] = "the row moved out of the loaded list; its state was not read back"
        else:
            key = {"read": "unread", "mute": "muted", "pin": "pinned"}[action]
            out[key] = after[key]
        return out

    def leave_channel(self, title, confirm, limit=10, auto=False):
        self._unsupported("leaving rooms")

    def leave_channels(self, wanted=None, keep=(), limit=30):
        self._unsupported("leaving rooms")

    def leave_old_channels(self, cutoff, keep=(), limit=40, unknown="stop", preview=False):
        self._unsupported("leaving rooms")


# --- doctor: works whether or not the backend can be constructed ---

def _bundle(exe):
    if exe and ".app/Contents/MacOS/" in exe:
        return pathlib.Path(exe.split(".app/Contents/MacOS/")[0] + ".app")
    path = pathlib.Path(APP_PATH)
    return path if path.is_dir() else None


def _version(bundle):
    try:
        with open(bundle / "Contents" / "Info.plist", "rb") as f:
            version = plistlib.load(f).get("CFBundleShortVersionString")
    except (OSError, TypeError, ValueError, plistlib.InvalidFileException):
        return None
    return version if isinstance(version, str) else None


def health(tested=(), pid_of=None, trusted=None, run=None, app=None):
    """(check, ok, detail) for doctor: running, version, signature (bundle id, team id, spctl), Accessibility,
    signed in. No room titles, names or paths."""
    pid_of, trusted, run = pid_of or ax.pid_of, trusted or ax.trusted, run or subprocess.run
    checks = []
    pid = pid_of(BUNDLE)
    checks.append(("kakaotalk_running", bool(pid), "" if pid else "start KakaoTalk and log in"))
    exe = None
    if pid:
        try:
            exe = run(["/bin/ps", "-o", "comm=", "-p", str(int(pid))], capture_output=True,
                      timeout=5).stdout.decode("utf-8", "replace").strip() or None
        except (OSError, subprocess.SubprocessError):
            exe = None
    bundle = _bundle(exe)
    if not bundle:
        checks.append(("kakaotalk_installed", False, "KakaoTalk.app not found"))
    else:
        version = _version(bundle) or "?"
        checks.append(("kakaotalk_version_tested", version.startswith(tuple(tested)) if tested else False, version))
        try:
            sign = run(["/usr/bin/codesign", "-dv", "--verbose=4", str(bundle)], capture_output=True, timeout=30)
            info = sign.stderr.decode("utf-8", "replace")
        except (OSError, subprocess.SubprocessError):
            info = ""
        ident = re.search(r"(?m)^Identifier=(\S+)$", info)
        team = re.search(r"(?m)^TeamIdentifier=(\S+)$", info)
        ok = bool(ident and ident[1] == BUNDLE and team and team[1] == TEAM_ID)
        checks.append(("kakaotalk_signature", ok, f"team={team[1] if team else '?'}"))
        try:
            gate = run(["/usr/sbin/spctl", "-a", "-vv", str(bundle)], capture_output=True, timeout=30)
            source = re.search(r"(?m)^source=(.+)$", (gate.stdout + gate.stderr).decode("utf-8", "replace"))
            accepted = gate.returncode == 0
        except (OSError, subprocess.SubprocessError):
            source, accepted = None, False
        checks.append(("kakaotalk_gatekeeper", accepted, source[1].strip() if source else "rejected or unknown"))
    granted = bool(trusted())
    checks.append(("accessibility", granted, "" if granted else ax.NO_ACCESS))
    if pid and granted:
        try:
            MacOS(pid_of=lambda _: pid, trusted=lambda: True, app=app, run=run)
            checks.append(("kakaotalk_signed_in", True, ""))
        except KakaoError as e:
            checks.append(("kakaotalk_signed_in", False, str(e)))
        except AXFailure as e:
            checks.append(("kakaotalk_signed_in", False, f"KakaoTalk did not answer ({e})"))
    return checks
