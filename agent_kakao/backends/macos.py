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
import unicodedata
from contextlib import contextmanager
from . import ax, macboard, macinput
from .ax import AXFailure
from ..errors import KakaoError
from ..messages import DATE_RE, MSG_RE, parse, same_text, truncated

BUNDLE = "com.kakao.KakaoTalkMac"
TEAM_ID = "L75WVXX68A"
APP_PATH = "/Applications/KakaoTalk.app"
MAIN_ID, SIGNED_OUT_TITLE = "Main Window", "로그인"
# Sender tokens. Own messages always read as OWN_SENDER; MacOS.own_sender tells Bridge so it never has to learn it.
# An incoming message with no profile row before it in the loaded rows, or whose side cannot be told, has an unknown
# sender. A contact whose name is one of these tokens is shown with THEM_MARK after it, so it can never pass as us.
OWN_SENDER, UNKNOWN_SENDER, THEM_MARK = "(나)", "(알 수 없음)", " (상대)"
# A body line after the first that parse() would read as a header or a date line gets this invisible prefix, so it
# stays part of its message. messages._lines drops it again when texts are compared.
GUARD = "\u2060"
GAP, EDITED, BANNER, PROFILE, PHOTO = "지난 대화 보기", "수정됨", "메시지 수정", "프로필", "사진"
FILE_GROUP, FILE_PREFIX = "파일", "파일: "  # a file bubble's group description, and how a transcript shows a file
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
SEND, EDIT, CLOSE = "전송", "수정", "닫기"
# Reply mode (the message menu's 답장): a static text `<name>에게 답장` above the input, a description-named 닫기 and a
# read-only text area straight under the window that previews the quoted message. 전송 stays.
REPLY, REPLY_HEADER_RE = "답장", re.compile(r".+에게 답장")
# Reactions (공감): the message menu's 리액션 opens a picker popover under the row's cell, whose 기본 section holds one
# button per kind, named by its description. A message with reactions gains two untitled buttons under the body: add
# a reaction, and who reacted (a popover: 리액션, one image per kind, `N명`, then the people, yours with a `badge me`
# image). The reaction chips themselves are drawn, not in AX.
REACTION, PICKER_SECTION, WHO_TITLE, ME_BADGE = "리액션", "기본", "리액션", "badge me"
REACTION_KINDS = {"heart": "사랑", "like": "엄지척", "check": "체크", "smile": "웃음", "wow": "놀라움", "sad": "슬픔"}
PEOPLE_RE = re.compile(r"(\d+)명")
CHIP_DX = 20  # the last chip's middle lies this far left of the add button (a one-digit chip is about 37 wide)
EVERYONE, ONLY_ME = "모두에게서 삭제", "나에게서만 삭제"
OWN_CHAT_PREFIX = "나와의 채팅, "
TIME_RE = re.compile(r"((?:(?:오전|오후|AM|PM)\s*)?\d{1,2}:\d{2})(?:,.*)?", re.S)  # "오전 9:03, 안읽음 1" -> "오전 9:03"
FAILURE = -25200  # kAXErrorFailure: on optional attributes this means "no value"
SKIP_ROLES = frozenset({"AXMenu", "AXMenuBar", "AXPopover"})
OPEN_ITEM = "채팅방 열기"
# Delete for me: selection mode, one ticked checkbox, 확인, then a sheet hung under the chat window itself.
SELECT_PROMPT, OK, CANCEL, DELETE = "삭제할 메시지를 선택하세요.", "확인", "취소", "삭제"
SHEET_TEXTS = ["나에게서만 삭제", "현재 사용중인 기기에서만 삭제됩니다."]
NO_HISTORY = "대화를 불러올 수 없습니다."
# Chat-list row menu items, by Bridge action. Only the direction verified from the row's flags is pressed.
LIST_ITEMS = {"read": "읽음 처리", "pin": "채팅방 상단 고정", "mute": "알림", "hide": "조용한 채팅방으로 보관",
              "leave": "채팅방 나가기"}
MUTED_FLAG, PINNED_FLAG = "알림 끄기", "핀 설정됨"
LIST_MAX = 200  # rows the chat list holds, even scrolled to its end (live, 26.10.0)
UNREAD_RE = re.compile(r"안읽음\s*(\d+)\+?(?:,.*)?", re.S)  # a busy open chat shows "300+": read as 300, at least


def channel_row(texts):
    """Whether a chat-list row is a channel (business) room, from its cell's static texts, title first: True, False,
    or None when it cannot be told. Only True hides a row (unread and rooms --folder count it in `channels`, as
    Windows does), so None and False both keep today's listing.

    Always None for now. In the AX tree a channel room's row looks like any other: the cell holds the title, time,
    flags and 안읽음 N as static texts and the preview as a text field, and no title prefix, badge image or attribute
    marking a channel has been seen (KIND_PREFIXES in maclists knows only 나와의 채팅, 오픈채팅 and 팀채팅). Windows
    tells channel rows apart by their row menu having no rename item; opening a menu on every row would click in
    the list, which unread promises not to do. Fill this in once a channel row has been inspected live with
    macos_probe (see docs/MACOS_NOTES.md, "Still to inspect")."""
    return None
# Sending a file: 편집 > 붙여넣기 with the file on the pasteboard opens this sheet on the chat window.
EDIT_MENU, PASTE_ITEM, FILE_SHEET_TEXTS, SEND_ONE = "편집", "붙여넣기", ["파일 전송"], "1개 전송"
# The room search: 편집 > 찾기. Results came about 0.6 s after the text was set (live, 26.10.0); the list must hold still
# for longer than that, so a list empty for a moment is not read as no result.
FIND_ITEM, SEARCH_WAIT_S, SEARCH_STILL_S, SEARCH_READ_S = "찾기", 5.0, 1.0, 1.0
FILE_SHEET_WAIT_S, FRONT_WAIT_S, BOARD_WAIT_S = 3.0, 2.0, 1.0
# The photo viewer: a new window with the photo, a 더보기 button and its own close button.
VIEWER_MORE, VIEWER_WAIT_S, VIEWER_DRAW_S, CLOSE_WAIT_S = "더보기", 3.0, 0.8, 2.0
# The "view all" strip answers a hit-test 15% or 85% down, not at its centre (live); its viewer's caption ends so.
STRIP_POINTS, FULL_CAPTION = [(0.5, 0.5), (0.5, 0.15), (0.5, 0.85)], "님의 메시지"
MAX_DEPTH, MAX_NODES = 12, 3000
# Measured on a 380 px window: an own body's right gap to its cell is always 18 px (35 px to the window when a
# scrollbar reserves a 17 px gutter on the right), and an incoming body's left gap is 60 px (54 px for images).
OWN_RIGHT_MAX, OWN_LEFT_MIN, IN_LEFT, SCROLLBAR_MAX = 30, 70, (50, 70), 24
# A reply (인용 답장) draws its quote header (~에게 답장 and the quoted preview) above the body without AX text, so
# KakaoTalk 26.10.0 shows one text area, pushed down: body.y - cell.y was 42 for a plain bubble with profile and
# name, about 10 for one without, 219 (4-line quote) and 126 (3-line quote) for replies (#63). Own replies were
# not measured; they take the no-profile threshold.
REPLY_DY_PROFILE, REPLY_DY_PLAIN = 60, 30
MODAL_SUBROLES = frozenset({"AXDialog", "AXSystemDialog"})
LIST_MENU_WAIT_S = 2.0
MENU_WAIT_S, MODE_WAIT_S, OPEN_WAIT_S, GAP_WAIT_S = 1.5, 2.0, 3.0, 5.0
PICKER_WAIT_S = 4.0  # a reaction popover came up about a second after its press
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


def _node(el, *names):
    """(role, children, *names) of an element in one call to the app; None, or no children, where it has none."""
    try:
        role, kids, *rest = el.many("AXRole", "AXChildren", *names)
    except AXFailure as e:
        if e.code != FAILURE:
            raise
        # Asked again one by one: a row wrongly taken for empty would make the message above it the last one.
        return [_str(el, "AXRole"), _kids(el), *(_get(el, n) for n in names)]
    return [role if isinstance(role, str) else None,
            [k for k in kids if hasattr(k, "attr")] if isinstance(kids, list) else [], *rest]


def _box(pos, size):
    return (*pos, *size) if isinstance(pos, tuple) and isinstance(size, tuple) else None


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

def parse_cell(items, bounds, depths=None, cell_frame=None):
    """One message-table row from its cells' descendants, as (role, value, frame, description) tuples in tree order.
    bounds is the window's (left, right) edge, cell_frame the row's AXCell frame (x, y, w, h) or None.
    Returns {"kind": "end" | "date" | "gap" | "message" | "other", ...}.

    A message is a text area, or an image (photo or emoticon, emitted as `사진`, the text Windows copies for a photo),
    or a file: a group described `파일` whose first static text is the file name, emitted as `파일: <name>` like a
    Windows copy. Photos and files are never edit or delete targets.
    A reply (인용 답장) is never an edit or delete target (areas != 1); its body is the last text area (what the
    person wrote). It holds two text areas, the quote first (quote is that text), or, on KakaoTalk 26.10.0, only the
    body: the quote is drawn, not in AX, and pushes the body down, so a body more than REPLY_DY_PROFILE (with a
    profile) or REPLY_DY_PLAIN below the cell's top is a reply (quote None). quote_box is the screen region (x, y, w,
    h) between the name line (or the cell's top) and the body, the cell's width, where the quote is drawn; None
    without a cell frame or a body frame. Only a text body is checked: a photo or emoticon reply keeps its count.
    A sender's first message in a run carries a 프로필 button and the name right after it; such a cell is incoming.
    Otherwise the side comes from the body's gaps to the row's edges (cell_frame when it spans the window up to a
    scrollbar gutter, else bounds), both sides checked (measured: own right gap 18 px, incoming left gap 60 px): own
    when the right gap is at most 30 and the left gap over 70, incoming when the left gap is 50-70; anything else, or
    no frame or bounds, is unknown (None) and never own. name is None on a nameless message: build_transcript carries
    the sender over."""
    if not items:
        return {"kind": "end"}
    texts_ = [i for i, it in enumerate(items) if it[0] == "AXTextArea"]
    images = [i for i, it in enumerate(items) if it[0] == "AXImage"]
    files = [i for i, it in enumerate(items) if it[0] == "AXGroup" and it[3] == FILE_GROUP]
    file_name = None
    if files and not texts_:
        # The file name is the first static text inside the group; validity and size follow it. With depths (the
        # tree depth of each item) only the group's own subtree counts, so a group with no text of its own never
        # takes the time or the read count after it for a name.
        g = files[0]
        inside = items[g + 1:]
        if depths is not None:
            end = next((j for j in range(g + 1, len(items)) if depths[j] <= depths[g]), len(items))
            inside = items[g + 1:end]
        file_name = next((it[1].strip() for it in inside
                          if it[0] == "AXStaticText" and isinstance(it[1], str) and it[1].strip()), None)
    if files and not texts_ and file_name is None:
        return {"kind": "other"}  # a file bubble without its name (expired, unknown): neither a file nor a photo
    if texts_ or images or file_name:
        a = texts_[-1] if texts_ else files[0] if file_name else images[0]
        role, value, frame, label = items[a]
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
        own = False if profile is not None else side(frame, _row_bounds(bounds, cell_frame))
        image = role == "AXImage"
        # A file name is emitted composed, the form a path on disk compares equal to (see _nfc).
        body = PHOTO if image else FILE_PREFIX + _nfc(file_name) if role == "AXGroup" else (value if isinstance(value, str) else "")
        if not image and len(body) >= 490 and body.rstrip().endswith("…"):
            # A long message shows about 500 characters and an ellipsis. Windows' copy ends such text with three
            # dots, and that is the mark Bridge looks for (messages.truncated), so use the same one.
            body = body.rstrip()[:-1].rstrip() + "..."
        # `areas` is what edit and delete look at: exactly 1 means one plain text bubble. An image counts too, so a
        # reply made with an emoticon or a photo (a quote's text area plus an image) can never pass for the quoted
        # message and be edited or deleted in its place.
        areas = len(texts_) + len(images)
        reply, quote_box = len(texts_) >= 2, None
        # Only a bubble with nothing but text: an emoticon or photo above the text also pushes the body down.
        if texts_ and not images and cell_frame and frame:
            top = cell_frame[1]
            named = items[profile + 1][2] if name is not None else None
            if named:  # the quote starts below the sender's name
                top = max(top, named[1] + named[3])
            reply = reply or frame[1] - cell_frame[1] > (REPLY_DY_PROFILE if profile is not None else REPLY_DY_PLAIN)
            if reply and frame[1] > top:
                quote_box = (cell_frame[0], top, cell_frame[2], frame[1] - top)
        if reply:
            areas = max(areas, 2)
        quote = items[texts_[0]][1] if len(texts_) >= 2 and isinstance(items[texts_[0]][1], str) else None
        return {"kind": "message", "body": body, "time": clock, "edited": edited, "own": own, "profile": profile is not None,
                "name": name, "sender": OWN_SENDER if own else None, "image": image, "area": a,
                # An emoticon is an image too; only one described 사진 is a photo the viewer opens.
                "photo": image and isinstance(label, str) and label.strip() == PHOTO,
                "areas": 0 if (image or role == "AXGroup") and not texts_ else areas, "extra": extra,
                "reply": reply, "quote": quote, "quote_box": quote_box,
                # The body is the bubble's only text and nothing else is in it: full may still open its viewer even
                # when it is a reply (KakaoTalk 26.10.0 draws the quote, so a reply has one text area).
                "single_text": len(texts_) == 1 and not images}
    for i, (role, _, _, desc) in enumerate(items):
        if role == "AXButton" and isinstance(desc, str):
            if desc.strip() == GAP:
                return {"kind": "gap", "button": i}
            if DATE_RE.match(desc.strip()):
                return {"kind": "date", "date": desc.strip()}
    return {"kind": "other"}


def _row_bounds(bounds, cell_frame):
    """The row's (left, right) inside the window: cell_frame when it spans the window up to a scrollbar, else bounds."""
    if not bounds or not cell_frame or cell_frame[2] <= 0:
        return bounds
    left, right = cell_frame[0], cell_frame[0] + cell_frame[2]
    if -2 <= left - bounds[0] <= 2 and 0 <= bounds[1] - right <= SCROLLBAR_MAX:
        return (left, right)
    return bounds


def side(frame, bounds):
    """True (own), False (incoming) or None (cannot tell) from a body's frame and the row's (left, right)."""
    if not frame or not bounds:
        return None
    left, right = frame[0] - bounds[0], bounds[1] - (frame[0] + frame[2])
    if 0 <= right <= OWN_RIGHT_MAX and left > OWN_LEFT_MIN:
        return True
    if IN_LEFT[0] <= left <= IN_LEFT[1]:
        return False
    return None


def _them(name):
    """An incoming name, made safe to sit inside a `[name] [time] text` header. A display name is the contact's
    to choose, so it is untrusted: square brackets and line breaks in it could close the header early and make
    parse() read another sender, `(나)` included. They become full-width brackets and spaces, so the header's
    sender is always this whole name. A name that then equals a sender token gets THEM_MARK, and an empty one is
    the unknown sender."""
    # Characters that draw nothing are dropped: they would let a name look like a token while differing from it.
    name = "".join(c for c in name if not _invisible(c))
    name = " ".join(name.replace("[", "［").replace("]", "］").split())
    if not name:
        return UNKNOWN_SENDER
    # Any name that contains a sender token once it is reduced to what a reader sees (compatibility form, so
    # full-width `（나）` counts; no spaces or marks) gets THEM_MARK. Marking too often costs nothing.
    looks = _skeleton(name)
    return name + THEM_MARK if any(_skeleton(token) in looks for token in (OWN_SENDER, UNKNOWN_SENDER)) else name


_BLANK = {0x034F, 0x115F, 0x1160, 0x3164, 0xFFA0, 0x2800}  # grapheme joiner, Hangul fillers, braille blank


def _invisible(c):
    """Format controls, the fillers and joiners that render as nothing, and variation selectors."""
    o = ord(c)
    return (unicodedata.category(c) in ("Cf", "Cc", "Cn", "Co", "Cs") or o in _BLANK
            or 0xFE00 <= o <= 0xFE0F or 0xE0100 <= o <= 0xE01EF)


def _skeleton(text):
    """What is left of a name for comparing: compatibility form, then letters, digits and punctuation only."""
    text = unicodedata.normalize("NFKC", text)
    return "".join(c for c in text if not _invisible(c) and unicodedata.category(c)[0] in "LNP")


def assign_senders(rows):
    """Fill in the sender of incoming messages: the name of the latest profile row, carried over own messages; a
    date line, a gap or a message whose side cannot be told ends it, and with no profile row before, the sender is
    unknown. Own messages are OWN_SENDER.
    sender_source says how the sender was told: explicit (the row shows the name), grouped (carried over from the
    run's first row), self_position (own, from the bubble's place) or None (unknown)."""
    current = None
    for row in rows:
        if row["kind"] in ("date", "gap"):
            current = None
        elif row["kind"] == "message":
            if row["own"] is None:
                row["sender"], current, row["sender_source"] = UNKNOWN_SENDER, None, None
            elif row["own"]:
                row["sender"], row["sender_source"] = OWN_SENDER, "self_position"
            else:
                if row.get("profile"):
                    current = _them(row["name"]) if row.get("name") else UNKNOWN_SENDER
                    row["sender_source"] = "explicit" if row.get("name") else None
                else:
                    row["sender_source"] = "grouped" if current and current != UNKNOWN_SENDER else None
                row["sender"] = current or UNKNOWN_SENDER
    return rows


def _guard_line(line):
    stripped = line.strip()
    return GUARD + line if MSG_RE.match(stripped) or DATE_RE.match(stripped) else line


def build_transcript(rows, sources=None, clocks=None, replies=None, owners=None):
    """(text, skipped) in the line format messages.parse reads. Only the last message of a minute carries the time,
    so a time-less message takes the time of the next timed message of the same sender, side and day. One with no
    such message (a deleted placeholder, say) takes the latest time before it that day; with none it is skipped,
    because a line without a header would be glued onto the previous message. Gaps and unknown cells emit nothing
    and end a run; `수정됨` is not part of the body. A list given as sources gets each emitted message's
    sender_source, in transcript order; one given as clocks gets where its time came from: own, next (the next
    timed message of its run: it was sent no later) or previous (an earlier time: it may be later than that); one
    given as replies gets None for a plain message and {"quote": text or None, "quote_box": [x, y, w, h] or None}
    for a reply (see parse_cell); one given as owners gets the row each emitted message came from."""
    lines, pending, last, skipped = [], [], None, 0
    assign_senders(rows)

    def emit(m, clock, how):
        body = _norm(m["body"]).strip().split("\n")
        header = f"[{m['sender']}] [{clock}] {body[0]}".rstrip()
        parsed = MSG_RE.match(header)
        source = m.get("sender_source")
        if not parsed or parsed[1] != m["sender"]:  # never emit a header that reads back as someone else
            header, source = f"[{UNKNOWN_SENDER}] [{clock}] {body[0]}".rstrip(), None
        lines.append(header)
        if sources is not None:
            sources.append(source)
        if clocks is not None:
            clocks.append(how)
        if owners is not None:
            owners.append(m)
        if replies is not None:
            box = m.get("quote_box")
            replies.append({"quote": m.get("quote"), "quote_box": list(box) if box else None}
                           if m.get("reply") else None)
        lines.extend(_guard_line(line) for line in body[1:])

    def flush():
        nonlocal skipped
        for m in pending:
            if last:
                emit(m, last, "previous")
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
                    emit(m, row["time"], "own" if m is row else "next")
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

def _nfc(text):
    """Composed form. macOS hands file names back decomposed (Korean as separate jamo), so names are compared in one
    form; nothing else is folded."""
    return unicodedata.normalize("NFC", text) if isinstance(text, str) else text


def _same_name(a, b):
    return isinstance(a, str) and isinstance(b, str) and _nfc(a) == _nfc(b)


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
    found = {"tables": [], "areas": [], "previews": [], "buttons": {}, "described": {}, "texts": [], "checkboxes": []}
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
                elif depth == 1:
                    found["previews"].append(el)  # edit and reply mode: the message being edited or quoted
            elif role == "AXButton" and _str(el, "AXSubrole") != "AXCloseButton":
                title = _str(el, "AXTitle")
                name = title or _str(el, "AXDescription")
                found["buttons"].setdefault(name, []).append(el)
                if not title:
                    found["described"].setdefault(name, []).append(el)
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
    if len(found["tables"]) == 1 and len(found["areas"]) > 1:
        found["areas"] = _inputs(found["tables"][0], found["areas"])
    if len(found["tables"]) != 1 or len(found["areas"]) != 1 or not (buttons.get(SEND) or buttons.get(EDIT)):
        return None
    # The edit banner is structural: its text with the 수정 button and the description-named 닫기 that come with
    # it, so a room titled 메시지 수정 in the header is not taken for it.
    banner = BANNER in found["texts"] and bool(buttons.get(EDIT)) and bool(found["described"].get(CLOSE))
    # Reply mode is structural too: its header text with the 전송 button, the description-named 닫기 and the preview
    # of the quoted message, so a room or a person called `…에게 답장` in the header is not taken for it.
    headers = [t for t in found["texts"] if isinstance(t, str) and REPLY_HEADER_RE.fullmatch(t.strip())]
    replying = (not banner and bool(headers) and bool(buttons.get(SEND)) and bool(found["described"].get(CLOSE))
                and bool(found["previews"]))
    return {"table": found["tables"][0], "input": found["areas"][0], "buttons": buttons, "banner": banner,
            "close": found["described"].get(CLOSE, []), "replying": replying, "previews": found["previews"]}


def _inputs(table, areas):
    """The text areas that can be the input box. When the chat is scrolled up and a message arrives, KakaoTalk lays
    a new-message preview over the bottom of the message list: a profile button, the sender's name and a text area
    in its own scroll area, which would otherwise read as a second input (live, 26.10.0). A text area whose centre
    lies inside the message list's viewport is that overlay, never the input. Without frames nothing is dropped."""
    area = _get(table, "AXParent")
    view = _frame(area) if hasattr(area, "frame") else None
    if not view:
        return areas

    def over_list(el):
        f = _frame(el)
        if not f:
            return False
        x, y = f[0] + f[2] / 2, f[1] + f[3] / 2
        return view[0] <= x <= view[0] + view[2] and view[1] <= y <= view[1] + view[3]
    return [a for a in areas if not over_list(a)]


def _flatten(kids, items, els, depth=0, depths=None):
    for k in kids:
        role, below, value, desc, pos, size = _node(k, "AXValue", "AXDescription", "AXPosition", "AXSize")
        if role in SKIP_ROLES:  # an open context menu hangs under the text area
            continue
        value = value if role in ("AXTextArea", "AXStaticText", "AXCheckBox") else None
        # The name after a 프로필 button gets its frame too: a reply's quote is drawn below it (parse_cell).
        named = role == "AXStaticText" and items and items[-1][0] == "AXButton" and items[-1][3] == PROFILE
        frame = _box(pos, size) if role in ("AXTextArea", "AXImage", "AXGroup") or named else None
        desc = desc if role in ("AXButton", "AXGroup", "AXImage") and isinstance(desc, str) else None
        items.append((role, value, frame, desc))
        els.append(k)
        if depths is not None:
            depths.append(depth)
        if depth < 4 and role != "AXButton":  # an avatar image inside the 프로필 button is not a photo
            _flatten(below, items, els, depth + 1, depths)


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
    room_search = False  # Bridge sets it from config.json: open_room may use KakaoTalk's room search
    own_sender = OWN_SENDER  # Bridge uses this as "me" instead of learning it from the first send

    def __init__(self, pid_of=None, trusted=None, app=None, screen_locked=None, run=None,
                 sleep=None, clock=None, windows_of=None, capture_allowed=None, board=None, front_pid=None,
                 click=None, window_titles=None):
        self.pid_of = pid_of or ax.pid_of
        self.trusted = trusted or ax.trusted
        self.make_app = app or ax.Element.app
        self.screen_locked = screen_locked or ax.screen_locked
        self.run = run or subprocess.run
        self.windows_of = windows_of or ax.windows_of
        self.window_titles = window_titles or ax.window_titles
        self._background = None
        self.background_restore_failed = False
        self.capture_allowed = capture_allowed or ax.capture_allowed
        self.board = board or macboard  # the pasteboard: send_file only
        self.front_pid = front_pid or ax.front_pid
        self.click = click or macinput.click_element  # the one guarded real click: newest_photo and react's remove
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

    # --- opt-in background sends, replies and reactions ---

    def _inactive(self, app):
        if self.locked():
            raise KakaoError("screen_locked", "the session is locked")
        if app != self._app() or _get(app, "AXFrontmost") is not False or _get(app, "AXHidden") is True:
            raise KakaoError("background_unavailable", "KakaoTalk must be running behind another app and not hidden")

    def _window_item(self, app, title, off_space, main=False):
        """Only select a window the server and the Window menu agree on. The main window has a fixed command."""
        bar = _get(app, "AXMenuBar")
        menus = [m for item in (_kids(bar) if bar else []) if _str(item, "AXTitle") == "창"
                 for m in _kids(item) if _str(m, "AXRole") == "AXMenu"]
        if len(menus) != 1:
            raise KakaoError("background_unavailable", "the Window menu is unavailable")
        label = "채팅" if main else title
        items = [i for i in _kids(menus[0]) if _str(i, "AXRole") == "AXMenuItem" and _str(i, "AXTitle") == label]
        windows = self.window_titles(self.pid)
        if not windows or (off_space and any(visible for _, visible in windows)):
            raise KakaoError("background_unavailable", "could not verify the windows on the other Space")
        if not main:
            count = sum(name == title for name, _ in windows)
            if count > 1 or len(items) > 1:
                raise KakaoError("room_ambiguous", "several windows have this title")
            if not count and not items:
                raise KakaoError("room_not_open", "the chat must already be open")
            if not count or title == "채팅":
                raise KakaoError("background_unavailable", "could not verify the chat window")
        if len(items) != 1 or _get(items[0], "AXEnabled") is not True:
            raise KakaoError("background_unavailable", "no unique enabled window menu item")
        return items[0]

    def _select_window(self, app, previous, title, main=False):
        item = self._window_item(app, title, True, main)
        self._inactive(app)
        if _get(app, "AXFocusedWindow") != previous or _str(item, "AXTitle") != ("채팅" if main else title):
            raise KakaoError("background_unavailable", "the selected window changed")
        _quiet(item.perform, "AXPress")

        def selected():
            w = _get(app, "AXFocusedWindow")
            if w is not None and (_str(w, "AXIdentifier") == MAIN_ID if main else _str(w, "AXTitle") == title):
                return w
        return self._wait(selected)

    def _check_background(self, hwnd):
        """Recheck the pinned AX object and the session immediately before a press."""
        if self._background is None:
            return
        app, pinned, focused, guard = self._background
        if (pinned != hwnd or _str(hwnd.element, "AXTitle") != pinned.title or hwnd.element not in self._windows(app)
                or _get(app, "AXFocusedWindow") != focused):
            raise KakaoError("background_unavailable", "the background chat changed")
        if sum(name == pinned.title for name, _ in self.window_titles(self.pid)) != 1:
            raise KakaoError("background_unavailable", "could not confirm a unique chat window")
        self._inactive(app)
        if guard is not None:
            guard()  # settings may have changed while waiting for a menu or the send button

    @contextmanager
    def background_chat(self, title, guard=None):
        """Pin one already-open chat. On another Space AXWindows can be empty. If necessary select the chat
        inside the inactive app, then give the selection back only if it is still ours. Never activate the app."""
        if self._background is not None:
            raise KakaoError("background_unavailable", "another background chat is in use")
        self.background_restore_failed = False
        selected = None
        try:
            try:
                app = self._app()
                self._inactive(app)
                if not self.capture_allowed():
                    raise KakaoError("no_screen_recording", "Screen Recording is needed to check window titles")
                matches = self.chat_windows().get(title, [])
                old = _get(app, "AXFocusedWindow")
                if not matches:
                    main = old is not None and _str(old, "AXIdentifier") == MAIN_ID
                    prior = _str(old, "AXTitle") if old is not None else None
                    if not main and (not prior or prior == title):
                        raise KakaoError("background_unavailable", "no window to restore")
                    self._window_item(app, prior, True, main)
                    selected = self._select_window(app, old, title)
                    if selected is None:
                        raise KakaoError("background_unavailable", "could not select the existing chat")
                    matches = self.chat_windows().get(title, [])
                if len(matches) != 1 or (selected is not None and matches[0].element != selected):
                    raise KakaoError("room_ambiguous", "could not identify a single chat window")
                hwnd = matches[0]
                self._window_item(app, title, hwnd.element not in (_get(app, "AXWindows") or []))
                self._background = app, hwnd, selected if selected is not None else old, guard
                self._check_background(hwnd)
            except AXFailure as e:
                raise KakaoError("background_unavailable", "could not verify the background chat") from e
            yield hwnd
        finally:
            self._background = None
            if selected is not None:
                try:
                    if (_get(app, "AXFocusedWindow") == selected and _get(app, "AXFrontmost") is False
                            and not self.locked() and _str(selected, "AXTitle") == title):
                        still_old = _str(old, "AXIdentifier") == MAIN_ID if main else _str(old, "AXTitle") == prior
                        if not still_old or self._select_window(app, selected, prior, main) != old:
                            self.background_restore_failed = True
                except Exception:
                    # A failure restoring the selection must never turn a completed send into a retry.
                    self.background_restore_failed = True

    def _chat(self, h, act=True):
        """The parts of the handle's window, after checking it still is the same chat window. With act (anything
        that will press or type), a sheet on the window or a modal window in the app stops it: something is in the
        way. Reading does not interact, so it goes ahead."""
        try:
            if _str(h.element, "AXTitle") != h.title:
                raise KakaoError("control_not_found", "the chat window closed or changed its title; nothing was done")
            parts = _parts(h.element)
            blocked = self._blocked(h) if act and parts else None
        except AXFailure as e:
            raise KakaoError("control_not_found", f"the chat window is gone ({e}); nothing was done") from e
        if not parts:
            raise KakaoError("control_not_found", "the window no longer looks like a chat window; nothing was done")
        if blocked:
            raise KakaoError("control_not_found", f"{blocked} is in the way; close it in KakaoTalk. Nothing was done")
        return parts

    def _blocked(self, h):
        """What stands in the way of acting on the window: a sheet on it, or a modal window of the app; else None."""
        if any(_str(k, "AXRole") == "AXSheet" for k in _kids(h.element)):
            return "a sheet on the chat window"
        for w in self._windows(self._app()):
            try:
                if _get(w, "AXModal") is True or _str(w, "AXSubrole") in MODAL_SUBROLES:
                    return "a KakaoTalk dialog"
            except AXFailure:
                continue  # a window closing meanwhile is not in the way
        return None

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
        `나와의 채팅, <name>`; either that whole text or the name matches it. Only rows the list has loaded count.
        A full list (LIST_MAX) leaves older rooms out: with room_search on, KakaoTalk's room search looks for those.
        After the press it raises only room_not_found, or room_search_active when the search text could not be
        emptied (never a retry-safe code). A chat window with another title that this press opened is closed again,
        as on Windows; one that was open before is left alone."""
        self._encodable(title)
        app = self._app()
        listed = _get(app, "AXWindows", []) or []
        before = self._windows(app)
        try:
            _, row, menu = self._row_menu(app, title)
        except KakaoError as e:
            if not getattr(e, "list_full", False):
                raise
            if not self.room_search:
                raise KakaoError(e.code, f"{str(e)[len(e.code) + 2:]}; or a person can turn on room_search in "
                                 "config.json, which looks for it with KakaoTalk's room search") from e
            return self._open_searched(app, title, listed, before)
        return self._open_row(app, title, row, menu, listed, before)

    def _open_searched(self, app, title, listed, before):
        """open_room through the room search (편집 > 찾기), for a room the full chat list leaves out. KakaoTalk comes to
        the front for it. Whatever happens, Ctrl+C too, the search text is emptied and the front given back."""
        from . import maclists
        main = self._main_window(app)
        self._check_no_search(lambda: maclists.search_fields(main))
        # Your own chat is found by its name only, not by the whole `나와의 채팅, <name>`.
        text = title.removeprefix(OWN_CHAT_PREFIX)
        front, field, opened, error, emptied = self.front_pid(), None, None, None, True
        try:
            self._activate(app, ChatWindow(main, None), "was typed")
            unfiltered = maclists.signature(self._list_table(main))
            field = self._search_field(app, main)
            field.set("AXValue", text)
            self._wait_results(main, unfiltered)
            _, row, menu = self._row_menu(app, title, main)
            opened = self._open_row(app, title, row, menu, listed, before)
        except BaseException as e:  # noqa: BLE001 - every failure, Ctrl+C too, empties the field first
            error = e
        try:
            if field is not None:
                emptied = self._empty_search(field, text)
        finally:
            self._give_front(front, app)
        if error is not None and (emptied or not isinstance(error, Exception)):
            raise error
        if not emptied:
            raise KakaoError("room_search_active", "the searched title could not be emptied from KakaoTalk's room search; "
                             f"clear it by hand ({error or 'the room was opened'})") from error
        return opened

    def _check_no_search(self, fields):
        """Each of fields() must read exactly "": one that cannot be read may hold what the person typed."""
        if not self._wait(lambda: all(_str(f, "AXValue") == "" for f in fields()), limit=SEARCH_READ_S):
            raise KakaoError("room_search_active", "a room search is typed in KakaoTalk, or its field could not be read; "
                             "clear it first. Nothing was typed")

    def _search_field(self, app, main):
        """The empty room-search field, focused through 편집 > 찾기: only then does a text set in it filter the list."""
        from . import maclists

        def in_front():
            return _get(app, "AXFrontmost") is True and _get(app, "AXFocusedWindow") == main

        def focused():
            fields = list(maclists.search_fields(main))
            ours = len(fields) == 1 and fields[0] == _get(app, "AXFocusedUIElement") and in_front()
            return fields[0] if ours else None
        find = self._wait(lambda: self._edit_item(app, FIND_ITEM), limit=FRONT_WAIT_S)
        if find is None:
            raise KakaoError("search_unavailable", "편집 > 찾기 is missing or disabled; nothing was typed")
        if not in_front():  # in a chat window 찾기 searches that chat
            raise KakaoError("focus_failed", "the focus left the main window; nothing was typed")
        _quiet(find.perform, "AXPress")
        field = self._wait(focused)
        if field is None:
            raise KakaoError("search_unavailable", "편집 > 찾기 did not focus the one room search; nothing was typed")
        self._check_no_search(lambda: [field])  # this very field: a fresh look could miss it and find nothing typed
        if focused() is None or _str(field, "AXValue") != "":  # reading the field may have taken a moment
            raise KakaoError("focus_failed", "the focus left the room search; nothing was typed")
        return field

    def _wait_results(self, main, unfiltered):
        """Wait until the list differs from unfiltered and has held still. The table is looked up each time, and a row
        going stale while it reloads only means not yet (_wait)."""
        from . import maclists
        seen, since = unfiltered, self.clock()

        def still():
            nonlocal seen, since
            now = maclists.signature(self._list_table(main))
            if now != seen:
                seen, since = now, self.clock()
            return now != unfiltered and self.clock() - since >= SEARCH_STILL_S
        if not self._wait(still, limit=SEARCH_WAIT_S):
            raise KakaoError("search_unavailable", "the chat list did not settle on search results; no room was opened")

    def _empty_search(self, field, text):
        """Empty the search field while it holds text; anything else in it is the person's. False when text stays,
        or when the field cannot be read."""
        def emptied():
            value = _str(field, "AXValue")
            if _same_name(value, text):
                _quiet(field.set, "AXValue", "")
                value = _str(field, "AXValue")
            return value is not None and not _same_name(value, text)
        return bool(self._wait(emptied))

    def _open_row(self, app, title, row, menu, listed, before):
        """Press 채팅방 열기 in the row's menu and wait for the chat window titled exactly `title` (see open_room)."""
        self._press_row_item(row, menu, OPEN_ITEM)
        deadline, other = self.clock() + OPEN_WAIT_S, None
        while True:
            try:
                w = _get(app, "AXFocusedWindow")
                if w is not None and hasattr(w, "attr"):
                    shown = _str(w, "AXTitle")
                    if shown == title and _parts(w):
                        return ChatWindow(w, title)
                    if shown and shown != title and _parts(w):
                        other = w
            except (KakaoError, AXFailure):
                pass
            if self.clock() >= deadline:
                break
            self.sleep(0.1)
        note = ""
        try:
            # Only a window provably new is closed: with AXWindows empty (another Space) nothing can be proven.
            if other is not None and listed and not any(other == b for b in before):
                button = _get(other, "AXCloseButton")
                if hasattr(button, "perform"):
                    _quiet(button.perform, "AXPress")
                    note = " A room with another title opened and was closed again."
        except (KakaoError, AXFailure):
            pass
        raise KakaoError("room_not_found", f"채팅방 열기 was pressed but no chat window with this title came up.{note}")

    @staticmethod
    def _list_rows(table, target=None):
        """Chat-list rows: the title (first static text in the cell) and the texts after it (time, flags, unread).
        The preview is a text field and never read."""
        rows = ((row, kids) for row in _kids(table) for role, kids in [_node(row)] if role == "AXRow")
        return [item for i, (row, kids) in enumerate(rows)
                if (item := MacOS._list_row(i, row, target, kids)) is not None]

    @staticmethod
    def _list_row(index, row, target=None, kids=None):
        cell, children = None, []
        for c in _kids(row) if kids is None else kids:
            role, below = _node(c)
            if role == "AXCell":
                cell, children = c, below
                break
        texts = []
        for child in children:  # the preview sits deeper, in a scroll area, so its text is never asked for
            role, _, value = _node(child, "AXValue")
            if role != "AXStaticText" or not isinstance(value, str):
                continue
            # Skip remote AX calls for unrelated flags, but still scan every title for duplicates.
            if not texts and target is not None and not MacOS._matches(value, target):
                return None
            texts.append(value)
        flags = " ".join(texts[1:])
        unread = next((int(m[1]) for t in texts[1:] if (m := UNREAD_RE.fullmatch(t.strip()))), 0)
        return {"index": index, "row": row, "cell": cell, "texts": texts,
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
        kids = _kids(table)
        rows = [{**r, "want": title} for r in self._list_rows(table, title)
                if r["cell"] is not None and self._matches(r["title"], title)]
        if len(rows) > 1:
            raise KakaoError("room_ambiguous", "several chat-list rows have this title; nothing was done")
        if not rows and required:
            older = (f"; KakaoTalk lists only the newest {LIST_MAX} rooms, so an older room is not there: open it by "
                     "hand once, or pin it so that it always is") if len(kids) >= LIST_MAX else ""
            missing = KakaoError("room_not_found", "no chat-list row with exactly this title among the loaded rows; "
                                 f"check the exact title in the chat list or open the room separately for reading{older}")
            missing.list_full = bool(older)
            raise missing
        return rows[0] if rows else None

    def _main_window(self, app):
        items = [m for m in _kids(_get(app, "AXMenuBar")) if _str(m, "AXTitle") == "창"] if _get(app, "AXMenuBar") else []
        menus = [k for m in items for k in _kids(m) if _str(k, "AXRole") == "AXMenu"]
        chat = [i for m in menus for i in _kids(m) if _str(i, "AXTitle") == "채팅"]
        if len(chat) != 1:
            self._list_unavailable("the 창 > 채팅 menu item was not found")
        _quiet(chat[0].perform, "AXPress")
        deadline = self.clock() + MODE_WAIT_S
        while True:
            main = [w for w in self._windows(app) if _str(w, "AXIdentifier") == MAIN_ID]
            if main:
                return main[0]
            if self.clock() >= deadline:
                self._list_unavailable("the main window did not come back")
            self.sleep(0.1)

    def _list_unavailable(self, detail):
        """The chat list cannot be reached. A locked screen hides KakaoTalk's windows and menus from Accessibility, so
        it is told apart (screen_locked: wait and run again once unlocked) from a chat list that is really missing."""
        if self.screen_locked():
            raise KakaoError("screen_locked", "the screen is locked, or there is no GUI session (a login over SSH, "
                             "the login window): unlock it, or run in the logged-in desktop session; nothing was done")
        raise KakaoError("chat_tab_unavailable", detail)

    def _list_table(self, main):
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
            self._list_unavailable(f"expected one chat list, found {len(tables)}")
        return tables[0]

    # --- reading ---

    def _rows(self, window, table, tail=False):
        """The message table's rows, parsed. With tail only the last row that is not the closing one, and what is
        below it: reading a whole chat takes seconds."""
        frame = _frame(window)
        bounds = (frame[0], frame[0] + frame[2]) if frame else None
        out = []
        for row in reversed(_kids(table)) if tail else _kids(table):
            role, kids = _node(row)
            if role != "AXRow":
                continue
            items, els, depths, cell, cell_frame = [], [], [], None, None
            for k in kids:
                role, below, pos, size = _node(k, "AXPosition", "AXSize")
                if role == "AXCell" and cell is None:
                    cell, cell_frame = k, _box(pos, size)
                _flatten(below, items, els, 0, depths)
            parsed = parse_cell(items, bounds, depths, cell_frame)
            index = parsed.get("area", parsed.get("button"))
            parsed["el"] = els[index] if index is not None else None
            parsed["cell"] = cell
            parsed["checks"] = [(el, bool(it[1])) for it, el in zip(items, els) if it[0] == "AXCheckBox"]
            out.append(parsed)
            if tail and parsed["kind"] != "end":
                break
        return out[::-1] if tail else out

    @_ax_errors
    def read_raw(self, hwnd):
        """The loaded messages as copy text. Also sets last_meta for Bridge: each message's sender_source in order,
        the rows skipped (no time to give them), the rows between messages that could not be read as one (an
        expired file, a bubble kind it does not know: voice, transfer, poll, ...), whether a 지난 대화 보기 row
        (history not loaded) shows and whether one sits between messages, so the loaded messages are not one
        unbroken run, where each message's time came from and which messages are replies (see build_transcript),
        and the frames of the window and of the message list's viewport in screen points, which a reply's quote_box
        is measured in (Bridge maps it onto a capture to recognize the quote, when it lies inside the viewport)."""
        parts = self._chat(hwnd, act=False)
        rows = self._rows(hwnd.element, parts["table"])
        sources, clocks, replies = [], [], []
        text, skipped = build_transcript(rows, sources, clocks, replies)
        frame = _frame(hwnd.element)
        area = _get(parts["table"], "AXParent")  # the message list's viewport: rows outside it are scrolled away
        view = _frame(area) if hasattr(area, "frame") else None
        kinds = [r["kind"] for r in rows if r["kind"] in ("gap", "message", "other")]
        first = kinds.index("message") if "message" in kinds else len(kinds)
        inner = kinds[first:len(kinds) - kinds[::-1].index("message")] if "message" in kinds else []
        self.last_meta = {"sender_source": sources, "skipped": skipped, "older_hidden": "gap" in kinds,
                          "split": "gap" in inner, "unreadable": inner.count("other"), "time_from": clocks,
                          "reply": replies, "window": list(frame) if frame else None,
                          "view": list(view) if view else None}
        if not text:
            raise KakaoError("empty_transcript", "the chat window shows no messages")
        return text

    @staticmethod
    def _popovers(table):
        """Popovers in message rows, in reverse order. Do not descend into the popovers themselves."""
        stack = [(0, k) for k in _kids(table)]
        while stack:
            depth, el = stack.pop()
            if _str(el, "AXRole") == "AXPopover":
                yield el
            elif depth < 5:
                stack.extend((depth + 1, k) for k in _kids(el))

    @staticmethod
    def _popover(table):
        """(popover, first static text) of a popover open in a message row, or (None, None)."""
        el = next(MacOS._popovers(table), None)
        if el is None:
            return None, None
        first = next((_str(e, "AXValue") for e in _walk(el) if _str(e, "AXRole") == "AXStaticText"), None)
        return el, first

    @_ax_errors
    def read_all(self, hwnd):
        """Press 지난 대화 보기 while each press adds rows, then read_raw. A press that adds nothing ends it, as does
        the time budget or anything in the way (no press then). When the server keeps no older history a popover
        says 대화를 불러올 수 없습니다.; any popover that appears is closed with AXCancel on the popover itself (its
        톡클라우드 button is never pressed) and pressing stops. Growth is the table's row count, read cheaply."""
        start, self.last_load = self.clock(), {"stop_reason": "limit"}  # last_load: why loading stopped, for Bridge
        for _ in range(HISTORY_MAX_ROUNDS):
            if self.clock() - start > HISTORY_BUDGET_S:
                self.last_load = {"stop_reason": "timeout"}
                break
            try:
                parts = self._chat(hwnd)
            except KakaoError:
                self.last_load = {"stop_reason": "blocked"}
                break  # something is in the way: read what is loaded, press nothing
            table = parts["table"]
            gaps = [r for r in self._rows(hwnd.element, table) if r["kind"] == "gap"]
            if not gaps:
                self.last_load = {"stop_reason": "end_of_list"}
                break
            before = len(_kids(table))
            _quiet(gaps[0]["el"].perform, "AXPress")
            deadline, grew, reason = min(self.clock() + GAP_WAIT_S, start + HISTORY_BUDGET_S), False, "no_new_rows"
            while self.clock() < deadline:
                self.sleep(0.2)
                table = self._chat(hwnd, act=False)["table"]
                popover, _ = self._popover(table)
                if popover is not None:
                    _quiet(popover.perform, "AXCancel")
                    reason = "server_refused"
                    break
                if len(_kids(table)) != before:
                    grew = True
                    break
            if not grew:
                if reason == "no_new_rows" and self.clock() - start >= HISTORY_BUDGET_S:
                    reason = "timeout"  # the overall budget, not the press, ended the wait
                self.last_load = {"stop_reason": reason}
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
        if parts["replying"]:
            raise KakaoError("input_not_empty", "the window is replying to a message; a send would go out as that "
                             "reply, so nothing is typed. Close the reply bar in KakaoTalk")
        if self._value(parts["input"]):
            raise KakaoError("input_not_empty", "the input box holds a draft; it is never overwritten")

    @_ax_errors
    def check_input(self, hwnd):
        parts = self._chat(hwnd)
        self._guard_input(parts)
        return parts["input"]

    @staticmethod
    def _clear(el, ours):
        """Empty the box only when it holds exactly what this call put there (the text, or what setting it produced,
        read back right after); a person's typing is never removed."""
        try:
            if MacOS._value(el) in ours:
                _quiet(el.set, "AXValue", "")
        except (KakaoError, AXFailure):
            pass

    @staticmethod
    def _one_enabled(buttons, title):
        found = buttons.get(title, [])
        return found[0] if len(found) == 1 and _get(found[0], "AXEnabled") is True else None

    @staticmethod
    def _encodable(text):
        try:
            text.encode("utf-8")
        except UnicodeEncodeError as e:
            raise KakaoError("invalid_args", "the text holds a lone surrogate, which cannot be sent or matched") from e

    def _still_ours(self, box, text, what):
        """Right before an irreversible press: the box still holds exactly our text. Otherwise raise without
        touching it: an empty box means it was lost (paste_mismatch), anything else is someone typing."""
        now = self._value(box)
        if now == text:
            return
        if not now:
            raise KakaoError("paste_mismatch", f"the input box emptied before the press; nothing {what}")
        raise KakaoError("input_not_empty", f"the input box changed before the press; it was left as it is, nothing "
                         f"{what}. Someone is typing: their draft may now start with the text this call put there")

    @_ax_errors
    def send_text(self, hwnd, text):
        """Set the input box, read it back, wait for 전송 to turn enabled while the box still holds exactly the
        text, check once more, press. Before the press every failure raises, and the box is emptied only when it
        still holds exactly this text; after the press nothing raises, because AXPress reports kAXErrorFailure even
        when the message went out."""
        self._encodable(text)
        self._check_background(hwnd)
        parts = self._chat(hwnd)
        self._guard_input(parts)
        box = parts["input"]
        placed = (text,)
        try:
            try:
                box.set("AXValue", text)
            except AXFailure:
                pass  # judged by the read-back
            placed = (text, self._value(box))
            if placed[1] != text:
                raise KakaoError("paste_mismatch", "the input box did not match the text; nothing was sent")

            def ready():
                now = self._chat(hwnd)
                if now["banner"] or now["replying"] or self._value(box) != text:
                    raise KakaoError("input_not_empty", "the input box changed while waiting; nothing was sent")
                return self._one_enabled(now["buttons"], SEND)
            # The button turns enabled a moment after the value is set, so wait for it rather than look once.
            button = self._wait(ready, stop=(KakaoError,))
            if button is None:
                raise KakaoError("control_not_found", "the 전송 button is missing or disabled; nothing was sent")
            self._chat(hwnd)
            self._check_background(hwnd)
            self._still_ours(box, text, "was sent")
        except (KakaoError, AXFailure) as e:
            self._clear(box, placed)
            if isinstance(e, AXFailure):
                raise KakaoError("control_not_found", f"the chat window did not answer ({e}); nothing was sent") from e
            raise
        _quiet(button.perform, "AXPress")

    # --- replying to one message, anywhere in the loaded rows ---

    def _message_row(self, hwnd, target, what):
        """The row of the message Bridge picked: target is its date, sender and text, and it is the nth of `of` loaded
        messages with exactly those (times are left out: a hovered row reads another one, #53). The count must be
        the same now, so a chat that changed since Bridge read it raises bubble_mismatch instead of hitting a
        neighbour. The row must have an element a menu can open on."""
        parts = self._chat(hwnd)
        self._guard_input(parts)
        rows = self._rows(hwnd.element, parts["table"])
        owners = []
        messages = parse(build_transcript(rows, owners=owners)[0])
        if len(messages) != len(owners):
            raise KakaoError("bubble_mismatch", f"the chat could not be read row by row; nothing {what}")
        same = [row for m, row in zip(messages, owners)
                if (m["sender"], m["date"]) == (target["sender"], target["date"]) and same_text(m["text"], target["text"])]
        if len(same) != target["of"] or not 1 <= target["nth"] <= len(same):
            raise KakaoError("bubble_mismatch", f"the chat changed since it was read; nothing {what}. Read it again")
        row = same[target["nth"] - 1]
        if row.get("el") is None:
            raise KakaoError("bubble_not_found", f"this message has nothing a menu opens on; nothing {what}")
        return parts, row

    def _shown_row(self, hwnd, target, what):
        """(parts, row) of the target message, scrolled into the viewport first when it lies outside (a menu does not
        open on a row outside it) and found again."""
        parts, row = self._message_row(hwnd, target, what)
        area = _get(parts["table"], "AXParent")
        view, frame = (_frame(area) if hasattr(area, "attr") else None), _frame(row["el"])
        if view and frame and not view[1] <= frame[1] + frame[3] / 2 <= view[1] + view[3]:
            self._scroll_into_view(parts["table"], row["cell"] if row.get("cell") is not None else row["el"])
            parts, row = self._message_row(hwnd, target, what)
        return parts, row

    def _same_row(self, hwnd, target, row, what):
        try:
            _, now = self._message_row(hwnd, target, what)
        except (KakaoError, AXFailure):
            return False
        # The final check before pressing the chosen reaction, also used before entering reply mode.
        self._check_background(hwnd)
        return now["el"] == row["el"] and _norm(now["body"]) == _norm(row["body"])

    def _message_menu(self, hwnd, target, title, unavailable, what, fronts):
        """(row, enabled menu item titled `title`) on the target message, its menu left open. When the menu does not
        open, the window may be covered or not settled: KakaoTalk is brought to the front with this chat raised and
        the menu is tried once more; the app that had the front is appended to fronts, for the caller to give it
        back when done. Right before returning, the same element must still be the target and say the same, else the
        menu is cancelled."""
        self._check_background(hwnd)
        parts, row = self._shown_row(hwnd, target, what)
        menu = self._menu(row["el"], required=False)
        if menu is None:
            if self._background is not None:
                raise KakaoError("menu_not_found", "the message menu did not open in the background")
            fronts.append(self.front_pid())
            self._activate(self._app(), hwnd, what)
            parts, row = self._shown_row(hwnd, target, what)
            menu = self._menu(row["el"])
        item = self._item(menu, title, unavailable)
        try:
            if not self._same_row(hwnd, target, row, what):
                raise KakaoError("bubble_mismatch", f"the chat changed while the menu was open; nothing {what}")
        except (KakaoError, AXFailure):
            self._cancel(menu)
            raise
        return row, item

    def _reply_mode(self, hwnd, body):
        """The window's parts once it is in reply mode and previews this very message, else None after the wait. A
        long message is previewed cut, so the preview has to be the start of the body's first line or the other way
        round."""
        first = _norm(body).strip().split("\n")[0].strip()

        def shown():
            parts = self._chat(hwnd)
            if not parts["replying"] or len(parts["previews"]) != 1 or self._value(parts["input"]):
                return None
            preview = self._value(parts["previews"][0]).strip().split("\n")[0].strip().rstrip("…").rstrip()
            cut = first[:-3].rstrip() if first.endswith("...") else first
            return parts if preview and (cut.startswith(preview) or preview.startswith(cut)) else None
        return self._wait(shown)

    def _leave_reply(self, hwnd, ours):
        """Leave reply mode with 닫기, only while it shows and exactly one 닫기 is there, then empty the box when it
        still holds text this call put there. A reply bar left behind would turn the next send into a reply."""
        try:
            parts = self._chat(hwnd)
            if parts["replying"] and len(parts["close"]) == 1:
                _quiet(parts["close"][0].perform, "AXPress")
                self.sleep(0.2)
                parts = self._chat(hwnd)
            if self._value(parts["input"]) in ours:
                _quiet(parts["input"].set, "AXValue", "")
        except (KakaoError, AXFailure):
            pass

    @_ax_errors
    def reply_text(self, hwnd, target, text):
        """Send text as a reply (인용 답장) to the target message (see _message_row). The message menu's 답장 only
        opens the reply bar, which 닫기 undoes; the irreversible step is 전송, pressed only while the bar still
        previews the target and the box holds exactly the text. Every failure before it leaves reply mode again and
        raises; after it nothing raises, as in send_text."""
        self._encodable(text)
        fronts = []
        try:
            return self._reply(hwnd, target, text, fronts)
        finally:
            for front in fronts[:1]:
                self._give_front(front, self._app())

    def _reply(self, hwnd, target, text, fronts):
        row, item = self._message_menu(hwnd, target, REPLY, "reply_unavailable", "was sent", fronts)
        _quiet(item.perform, "AXPress")
        parts = self._reply_mode(hwnd, row["body"])
        if parts is None:
            self._leave_reply(hwnd, ())
            raise KakaoError("reply_unverified", "the reply bar did not show the message to reply to; nothing was sent")
        box, placed = parts["input"], (text,)
        try:
            self._check_background(hwnd)
            try:
                box.set("AXValue", text)
            except AXFailure:
                pass  # judged by the read-back
            placed = (text, self._value(box))
            if placed[1] != text:
                raise KakaoError("paste_mismatch", "the input box did not match the text; nothing was sent")

            def ready():
                now = self._chat(hwnd)
                if not now["replying"] or self._value(box) != text:
                    raise KakaoError("input_not_empty", "the reply bar or the input box changed while waiting; "
                                     "nothing was sent")
                return self._one_enabled(now["buttons"], SEND)
            button = self._wait(ready, stop=(KakaoError,))
            if button is None:
                raise KakaoError("control_not_found", "the 전송 button is missing or disabled; nothing was sent")
            if not self._chat(hwnd)["replying"]:
                raise KakaoError("input_not_empty", "the reply bar closed before the press; nothing was sent")
            self._check_background(hwnd)
            self._still_ours(box, text, "was sent")
        except (KakaoError, AXFailure) as e:
            self._leave_reply(hwnd, placed)
            if isinstance(e, AXFailure):
                raise KakaoError("control_not_found", f"the chat window did not answer ({e}); nothing was sent") from e
            raise
        _quiet(button.perform, "AXPress")

    # --- reactions (공감) ---

    REACTIONS = tuple(REACTION_KINDS)

    def _late_popovers(self, hwnd, cell):
        """The cell's popovers through a fresh handle from the table. Only this cell is read: reading every message
        of a long chat takes longer than PICKER_WAIT_S."""
        # One by one: a row that fails to read later must not lose a popover already found.
        yield from (k for r in _kids(self._chat(hwnd, act=False)["table"]) for c in _kids(r) if c == cell
                    for k in _kids(c) if _str(k, "AXRole") == "AXPopover")

    def _row_popover(self, hwnd, row):
        """The picker or who-reacted list belonging to this cell, or None if not uniquely identified."""
        cell = row.get("cell")
        try:
            if cell is None or cell.attr("AXRole") != "AXCell":
                return None
            # In an inactive window the cell can expose its popover before the table does. An AX error
            # is not an empty list. Only fall back when the cell answered but its children are late.
            found = [k for k in cell.children() if k.attr("AXRole") == "AXPopover"]
            if not found:
                found = list(self._late_popovers(hwnd, cell))
            return found[0] if len(found) == 1 and found[0].attr("AXParent") == cell else None
        except (KakaoError, AXFailure):  # cell.children() failing lands here: None, not the table's guess
            return None

    def _cancel_row_popover(self, hwnd, row, expected=None):
        """Cancel this cell's popover and leave another row's alone. With expected, only that one (a replacement for
        ours stays). Without it, after a timeout, every popover whose AXParent is the cell, from its children and the
        table, even when two are open (then _row_popover finds none)."""
        if expected is not None:
            if self._row_popover(hwnd, row) == expected:
                _quiet(expected.perform, "AXCancel")
            return
        # A popover whose AXParent cannot be read, or one that shows up after this, stays open.
        cell, found = row.get("cell"), []
        if cell is None:
            return
        for look in (lambda: cell.children(), lambda: self._late_popovers(hwnd, cell)):
            try:
                for k in look():
                    try:
                        if _str(k, "AXRole") == "AXPopover" and _get(k, "AXParent") == cell and k not in found:
                            found.append(k)
                    except AXFailure:
                        pass
            except (KakaoError, AXFailure):
                pass
        for popover in found:
            _quiet(popover.perform, "AXCancel")

    @staticmethod
    def _reaction_buttons(row):
        """The (add, who) buttons a message with reactions shows under its body, or None: exactly two untitled,
        undescribed buttons straight under the cell that start below the body's bottom (a hovered row's quick-action
        buttons sit beside the body, and a profile button has a description)."""
        body = _frame(row["el"])
        if not body:
            return None
        found = [k for k in _kids(row["cell"]) if _str(k, "AXRole") == "AXButton" and not _str(k, "AXTitle")
                 and not _str(k, "AXDescription") and (_frame(k) or (0, 0))[1] >= body[1] + body[3]]
        found.sort(key=lambda k: _frame(k)[0])
        return tuple(found) if len(found) == 2 else None

    def _who(self, hwnd, row):
        """Who reacted to the row's message, read from the popover its second button opens and closed again:
        {"kinds": n, "people": n, "me": bool}; {"kinds": 0, "people": 0, "me": False} when the message has no
        reaction buttons; None when the popover does not come up or does not read as expected. people is the count
        of the kind the popover shows first."""
        buttons = self._reaction_buttons(row)
        if buttons is None:
            return {"kinds": 0, "people": 0, "me": False}
        _quiet(buttons[1].perform, "AXPress")
        popover = self._wait(lambda: self._row_popover(hwnd, row), limit=PICKER_WAIT_S)
        if popover is None:
            self._cancel_row_popover(hwnd, row)
            return None
        try:
            self.sleep(0.3)  # the list fills in a moment after the popover shows
            els = list(_walk(popover, 0, 8))
            texts = [_str(e, "AXValue") for e in els if _str(e, "AXRole") == "AXStaticText"]
            counts = [int(m[1]) for t in texts if t and (m := PEOPLE_RE.fullmatch(t.strip()))]
            if WHO_TITLE not in texts or len(counts) != 1 or self._row_popover(hwnd, row) != popover:
                return None
            def in_group(e):  # a kind's tab: an image inside a group (a parent that cannot be read is not one)
                parent = _get(e, "AXParent")
                return hasattr(parent, "attr") and _str(parent, "AXRole") == "AXGroup"
            kinds = sum(1 for e in els if _str(e, "AXRole") == "AXImage" and in_group(e))
            return {"kinds": kinds, "people": counts[0],
                    "me": any(_str(e, "AXRole") == "AXImage" and _str(e, "AXDescription") == ME_BADGE for e in els)}
        finally:
            self._cancel_row_popover(hwnd, row, popover)
            self._wait(lambda: self._row_popover(hwnd, row) is None)

    @_ax_errors
    def react(self, hwnd, target, kind):
        """Put the reaction `kind` (a key of REACTION_KINDS) on the target message (see _message_row), or with kind
        None take yours off. Returns {"verified": bool}, from the message's who-reacted list.
        Adding is AX only: the menu's 리액션, then the picker's button for that kind. Picking a kind you already put
        there changes nothing; another kind is added beside it where KakaoTalk allows several.
        Removing is a real click on the reaction chip, which is drawn and not in AX, so it is done only when the list
        shows one kind with one person, you: then the one chip is yours and sits just left of the add button.
        Anything else raises react_remove_unavailable, because a click on someone else's chip would add a reaction."""
        if kind is not None and kind not in REACTION_KINDS:
            raise KakaoError("invalid_args", f"the reaction must be one of {', '.join(REACTION_KINDS)}")
        if kind is None and self._background is not None:
            raise KakaoError("background_unavailable", "removing a reaction requires the foreground")
        fronts = []
        try:
            return self._react_add(hwnd, target, kind, fronts) if kind else self._react_remove(hwnd, target, fronts)
        finally:
            for front in fronts[:1]:
                self._give_front(front, self._app())

    def _react_add(self, hwnd, target, kind, fronts):
        row, item = self._message_menu(hwnd, target, REACTION, "react_unavailable", "was changed", fronts)
        _quiet(item.perform, "AXPress")
        popover = self._wait(lambda: self._row_popover(hwnd, row), limit=PICKER_WAIT_S)
        if popover is None:
            self._cancel_row_popover(hwnd, row)
            raise KakaoError("react_unavailable", "the reaction picker could not be identified on this message "
                             "before timeout; nothing was changed")
        try:
            sections = [e for e in _walk(popover, 0, 8) if _str(e, "AXSubrole") == "AXSectionList"
                        and _str(e, "AXDescription") == PICKER_SECTION]
            wanted = [b for sec in sections[:1] for g in _kids(sec) for b in _kids(g)
                      if _str(b, "AXRole") == "AXButton" and _str(b, "AXDescription") == REACTION_KINDS[kind]]
            # Later cells repeat a name (several hearts are all 사랑); the kind meant is the first one.
            if len(sections) != 1 or not wanted:
                raise KakaoError("react_unavailable", f"the reaction picker offers no {REACTION_KINDS[kind]}; nothing "
                                 "was changed")
            if not self._same_row(hwnd, target, row, "was changed") or self._row_popover(hwnd, row) != popover:
                raise KakaoError("bubble_mismatch", "the chat changed while the picker was open; nothing was changed")
        except (KakaoError, AXFailure) as e:
            self._cancel_row_popover(hwnd, row, popover)
            if isinstance(e, AXFailure):
                raise KakaoError("control_not_found", f"the chat window did not answer ({e}); nothing was changed") from e
            raise
        _quiet(wanted[0].perform, "AXPress")
        try:
            self._wait(lambda: self._row_popover(hwnd, row) is None)
            self._cancel_row_popover(hwnd, row, popover)
            self.sleep(0.3)
            _, now = self._message_row(hwnd, target, "was changed")
            who = self._who(hwnd, now)
        except (KakaoError, AXFailure):
            who = None
        return {"verified": bool(who and who["me"])}

    def _react_remove(self, hwnd, target, fronts):
        parts, row = self._shown_row(hwnd, target, "was changed")
        who = self._who(hwnd, row)
        if who is None:
            raise KakaoError("react_remove_unavailable", "who reacted to this message could not be read; nothing was "
                             "changed")
        if not who["me"]:
            raise KakaoError("react_not_found", "you have no reaction on this message (among the first kind's "
                             "people); nothing was changed")
        if who["kinds"] != 1 or who["people"] != 1:
            raise KakaoError("react_remove_unavailable", "other people or several kinds of reactions are on this "
                             "message, so your chip cannot be told apart; take it off in KakaoTalk. Nothing was changed")
        parts, row = self._shown_row(hwnd, target, "was changed")
        buttons = self._reaction_buttons(row)
        add, cell = (_frame(buttons[0]) if buttons else None), _frame(row["cell"])
        if not add or not cell or not cell[2] or not cell[3]:
            raise KakaoError("control_not_found", "the reaction chip could not be placed; nothing was changed")
        where = ((add[0] - CHIP_DX - cell[0]) / cell[2], (add[1] + add[3] / 2 - cell[1]) / cell[3])
        if not (0 < where[0] < 1 and 0 < where[1] < 1):
            raise KakaoError("control_not_found", "the reaction chip lies outside its row; nothing was changed")
        if not self._same_row(hwnd, target, row, "was changed") or self._reaction_buttons(row) is None:
            raise KakaoError("bubble_mismatch", "the chat changed before the click; nothing was changed")
        app = self._app()
        fronts.append(self.front_pid())
        for attempt in range(2):
            # Nothing slow between coming to the front and the click: another app may take the front straight back.
            # The click itself refuses unless the point still hits this very cell, so a chat that moved is safe.
            self._activate(app, hwnd, "was changed")
            self.sleep(0.2)
            try:
                self.click(app, hwnd.element, row["cell"], count=1, where=where, locked=self.screen_locked)
                break
            except KakaoError as e:  # nothing was clicked: the front was lost or a window sits over the point
                if attempt or e.code not in ("focus_failed", "click_blocked"):
                    raise
        # The front goes back at once, not after the check below: while KakaoTalk is in front, what a person types
        # lands in this chat's input box.
        self._give_front(fronts.pop(), app)

        def gone():
            _, now = self._message_row(hwnd, target, "was changed")
            return self._reaction_buttons(now) is None
        return {"verified": bool(self._wait(gone))}

    def _target(self, rows):
        """The last row, which must be an own message with a known layout."""
        content = [r for r in rows if r["kind"] != "end"]
        if not any(r["kind"] == "message" and r["own"] for r in content):
            raise KakaoError("bubble_not_found", "no own message in the chat window")
        last = content[-1]
        if last["kind"] == "message" and last["own"] and last.get("reply"):
            raise KakaoError("bubble_is_reply", "your last message is a reply, which is never edited or deleted here "
                             "(the quoted message could be hit instead); nothing was changed")
        if last["kind"] != "message" or not last["own"] or last["areas"] != 1:
            raise KakaoError("bubble_not_last", "something is below your last message; nothing was changed")
        return last

    def _menu(self, area, wait=MENU_WAIT_S, required=True):
        """The AXMenu that AXShowMenu adds under this very element, or menu_not_found (None when not required). A
        menu already open under the element, or one that turns up only after the wait, is cancelled: it hangs under
        the very element this code targets, so cancelling it touches nothing else."""
        def menus():
            return [k for k in _kids(area) if _str(k, "AXRole") == "AXMenu"]
        if menus():
            for m in menus():
                self._cancel(m)
            self.sleep(0.2)
            if menus():
                raise KakaoError("menu_unexpected", "a menu stays open there; nothing was clicked")
        try:
            area.perform("AXShowMenu")
        except AXFailure:
            pass  # judged by whether the menu appears
        deadline = self.clock() + wait
        while True:
            found = menus()
            if found:
                return found[0]
            if self.clock() >= deadline:
                for m in menus():  # a late one: closed, so a retry starts clean
                    self._cancel(m)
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

    def _row_menu(self, app, title, main=None):
        """(table, row, menu) for the one chat-list row titled `title`. Before each try 창 > 채팅 is pressed, unless the
        main window is given (it shows search results, and what the press does to them is not known). The
        first try scans the whole list, scrolls the row into view and scans again: rows the list has not built yet
        read no title, and scrolling builds the ones around the target, so a namesake hidden before the scroll still
        gives room_ambiguous. A namesake far from the target among rows that stay unbuilt cannot be seen. The retry
        reads only that row again (cells are reused, so its title is checked), falling back to the full scans. The
        menu is always a child of the re-checked cell. One retry, then menu_not_found."""
        row = None
        for _ in range(2):
            table = self._list_table(self._main_window(app) if main is None else main)
            again = self._row_again(table, row) if row else None
            if again is None:
                row = self._find_row(table, title)
                self._scroll_into_view(table, row["row"])
                row = self._find_row(table, title)
            else:
                self._scroll_into_view(table, again["row"])
                row = self._row_again(table, again) or self._find_row(table, title)
            menu = self._menu(row["cell"], wait=LIST_MENU_WAIT_S, required=False)
            if menu is not None:
                return table, row, menu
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
        """Right before the press: the same text area is still the last row and says the same. Only the end of the
        chat is read: the open menu can go stale while a long chat is read whole."""
        try:
            parts = self._chat(hwnd)
            now = self._target(self._rows(hwnd.element, parts["table"], tail=True))
            same = now["el"] == target["el"] and _norm(now["body"]) == _norm(target["body"])
        except (KakaoError, AXFailure):
            same = False
        if not same:
            self._cancel(menu)
            raise KakaoError("bubble_not_last", "the chat changed while the menu was open; nothing was changed")

    def _press_mode_item(self, hwnd, target, title, entered, leave):
        """Press an item of the target's menu that only enters a mode (수정, 나에게서만 삭제). When the item went stale
        and entered() stays false, nothing was pressed: the menu is opened anew, once. Giving up after that first
        press calls leave(), for a mode that shows late after all."""
        for again in (False, True):
            try:
                menu = self._menu(target["el"])
                item = self._item(menu, title)
                self._still_last(hwnd, target, menu)
            except (KakaoError, AXFailure):
                if again:
                    leave()
                raise
            try:
                item.perform("AXPress")
                return
            except AXFailure as e:
                if e.code != ax.INVALID or self._wait(entered, limit=0.5):
                    return  # judged by whether the mode shows
            self._cancel(menu)
        leave()
        raise KakaoError("menu_not_found", "the menu closed before the press; nothing was changed")

    def _locate(self, hwnd, expected, what):
        parts = self._chat(hwnd)
        self._guard_input(parts)
        rows = self._rows(hwnd.element, parts["table"])
        target = dict(self._target(rows), messages=sum(r["kind"] == "message" for r in rows))
        if not same_text(expected, target["body"]):
            raise KakaoError("bubble_mismatch", f"your last message is not the one to change; nothing {what}")
        return target

    def _back_out(self, hwnd, ours):
        """Leave edit mode with 닫기, only while the edit banner shows and exactly one 닫기 is there, then empty the
        box when it still holds text this call put there."""
        try:
            parts = self._chat(hwnd)
            if parts["banner"] and len(parts["close"]) == 1:
                _quiet(parts["close"][0].perform, "AXPress")
                self.sleep(0.2)
                parts = self._chat(hwnd)
            if self._value(parts["input"]) in ours:
                _quiet(parts["input"].set, "AXValue", "")
        except (KakaoError, AXFailure):
            pass

    @_ax_errors
    def cancel_edit(self, hwnd, owned):
        """Leave edit mode and empty the input box, but only when the box holds text owned(text) says this tool put
        there (selftest's own message, #41); a person's draft or edit is never touched. True when it was ours and
        the box is now empty and out of edit mode."""
        parts = self._chat(hwnd)
        if not owned(self._value(parts["input"])):
            return False
        if parts["banner"]:
            if len(parts["close"]) != 1:
                return False
            _quiet(parts["close"][0].perform, "AXPress")

            def closed():
                now = self._chat(hwnd)
                return None if now["banner"] else now
            parts = self._wait(closed)
            if parts is None:
                return False
        value = self._value(parts["input"])
        if value and owned(value):
            _quiet(parts["input"].set, "AXValue", "")
            value = self._value(parts["input"])
        return not value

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
        self._encodable(text)
        target = self._locate(hwnd, original, "changed")
        body = _norm(target["body"])
        self._press_mode_item(hwnd, target, EDIT, lambda: self._chat(hwnd)["banner"],
                              lambda: self._back_out(hwnd, (body,)))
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
            def ready():
                now = self._chat(hwnd)
                if not now["banner"] or self._value(box) != text:
                    raise KakaoError("input_not_empty", "the input box changed while waiting; nothing changed")
                return self._one_enabled(now["buttons"], EDIT)
            # The button turns enabled a moment after the value is set, so wait for it rather than look once.
            button = self._wait(ready, stop=(KakaoError,))
            if button is None:
                raise KakaoError("control_not_found", "the 수정 button is missing or disabled; nothing changed")
            self._chat(hwnd)
            self._still_ours(box, text, "changed")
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
        if not everyone:
            self._press_mode_item(hwnd, target, ONLY_ME, lambda: self._selection(hwnd),
                                  lambda: self._leave_selection(hwnd))
            self._delete_for_me(hwnd, target)
            return
        menu = self._menu(target["el"])
        item = self._item(menu, EVERYONE, "unsend_unavailable")
        self._still_last(hwnd, target, menu)
        _quiet(item.perform, "AXPress")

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

    def _wait(self, probe, stop=(), limit=MODE_WAIT_S):
        """Poll probe until it returns something true or limit seconds pass. An exception of a type in stop ends the
        wait and propagates; other KakaoError and AXFailure count as "not yet"."""
        deadline = self.clock() + limit
        while True:
            try:
                got = probe()
            except stop:
                raise
            except (KakaoError, AXFailure):
                got = None
            if got or self.clock() >= deadline:
                return got
            self.sleep(0.1)

    def _leave_selection(self, hwnd, sheet=None):
        if sheet is not None:
            for button in ((_quiet(_scan, sheet) or {}).get("buttons") or {}).get(CANCEL, [])[:1]:
                _quiet(button.perform, "AXPress")  # a sheet that is already gone must not stop the mode's 취소
            self.sleep(0.2)
        mode = _quiet(self._selection, hwnd)
        if mode:
            _quiet(mode["cancel"].perform, "AXPress")

    def _delete_for_me(self, hwnd, target):
        mode = self._wait(lambda: self._selection(hwnd))
        if not mode:
            late = self._wait(lambda: self._selection(hwnd))  # once more: if it shows late, back out of it
            if late:
                _quiet(late["cancel"].perform, "AXPress")
            raise KakaoError("menu_unexpected", "selection mode did not appear in time; nothing deleted")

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
        _quiet(mode["ok"].perform, "AXPress")
        sheet = None
        try:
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
                raise KakaoError("menu_unexpected", "the delete confirmation did not read as expected; nothing deleted")
        except Exception as e:
            if sheet is None:  # a sheet that turns up late is backed out of too
                late = _quiet(self._wait, lambda: [k for k in _kids(hwnd.element) if _str(k, "AXRole") == "AXSheet"])
                sheet = late[0] if late else None
            self._leave_selection(hwnd, sheet)
            if isinstance(e, KakaoError):
                raise
            raise KakaoError("control_not_found", f"the chat window did not answer ({e}); nothing deleted") from e
        _quiet(deletes[0].perform, "AXPress")

    # --- not available on macOS yet ---

    def _unsupported(self, what):
        raise KakaoError("unsupported_on_macos", f"{what}: {UNSUPPORTED}")


    @_ax_errors
    def window_capture(self, hwnd):
        """(width, height, PNG bytes) of the chat window. The window server captures it by number, so it works while
        the window is covered or on another Space. Needs the Screen Recording grant."""
        self._chat(hwnd, act=False)
        return self._capture(hwnd.element, "the chat window")

    def _capture(self, window, what, among=None):
        """(width, height, PNG bytes) of any app window. Its window-server number comes from matching its AX frame
        against the app's windows (2 px tolerance; titles are not needed), restricted to the numbers in among when
        given. The file lives in a private temporary folder only for the moment of the capture."""
        frame = _frame(window)
        if frame is None:
            raise KakaoError("control_not_found", f"{what} has no frame; no screenshot was taken")
        if not self.capture_allowed():
            raise KakaoError("no_screen_recording", "allow Screen Recording for the app that runs agent-kakao "
                             "(System Settings > Privacy & Security), then try again")
        # The window server's bounds sit a pixel inside the frame AX reports.
        hits = [number for number, bounds in self.windows_of(self.pid)
                if (among is None or number in among) and all(abs(a - b) <= 2 for a, b in zip(bounds, frame))]
        if len(hits) != 1:
            raise KakaoError("control_not_found", f"could not tell which window is {what}; no screenshot was taken")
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

    # --- the one real click: bring KakaoTalk to the front, click through macinput, give the front back ---

    def _activate(self, app, hwnd, what):
        """Bring KakaoTalk to the front with this chat window focused, or focus_failed (nothing <what>)."""
        _quiet(app.set, "AXFrontmost", True)
        _quiet(hwnd.element.perform, "AXRaise")
        if not self._wait(lambda: _get(app, "AXFrontmost") is True and _get(app, "AXFocusedWindow") == hwnd.element,
                          limit=FRONT_WAIT_S):
            raise KakaoError("focus_failed", f"KakaoTalk did not come to the front with this chat; nothing {what}")

    def _give_front(self, front, app=None):
        """Give the front back to the app that had it (pure AX), only while KakaoTalk is still in front: a person who
        moved to a third app meanwhile keeps it. Never raises."""
        try:
            if app is not None and _get(app, "AXFrontmost") is not True:
                return
        except Exception:
            return
        if front and front != self.pid:
            _quiet(lambda: self.make_app(front).set("AXFrontmost", True))

    def _bottom_into_view(self, table, element):
        """Make element lie inside the message table's viewport, scrolling to the bottom once if needed."""
        area = _get(table, "AXParent")
        if area is None or not hasattr(area, "attr"):
            raise KakaoError("control_not_found", "the message list has no scroll area; no click was made")

        def inside(el):
            f, v = _frame(el), _frame(area)
            return bool(f and v and f[0] >= v[0] and f[1] >= v[1] and f[0] + f[2] <= v[0] + v[2]
                        and f[1] + f[3] <= v[1] + v[3])
        if inside(element):
            return True
        bars = [k for k in _kids(area) if _str(k, "AXRole") == "AXScrollBar"]
        bars = [b for b in bars if _str(b, "AXOrientation") == "AXVerticalOrientation"] or bars
        if len(bars) == 1:
            _quiet(bars[0].set, "AXValue", 1.0)
            self.sleep(0.3)
        return False

    def _last_block(self, hwnd, wanted):
        """(parts, last row) when the last non-empty row passes wanted(row), else bubble_not_found."""
        parts = self._chat(hwnd)
        content = [r for r in self._rows(hwnd.element, parts["table"]) if r["kind"] != "end"]
        if not content or not wanted(content[-1]):
            raise KakaoError("bubble_not_found", "the lowest block in the chat is not the one wanted; nothing clicked")
        return parts, content[-1]

    def _click_last(self, hwnd, wanted, element_of, count=2, where=macinput.CENTRE):
        """Activate KakaoTalk and post count clicks (2: a double click) on the last row's element. Returns
        (app, front, windows before, window numbers before); on refusal the front is given back and it raises."""
        parts, last = self._last_block(hwnd, wanted)
        element = element_of(last)
        if not self._bottom_into_view(parts["table"], element):
            parts, last = self._last_block(hwnd, wanted)
            element = element_of(last)
            if not self._bottom_into_view(parts["table"], element):
                raise KakaoError("control_not_found", "the lowest block is not fully in view; nothing clicked")
        front = self.front_pid()
        app = self._app()
        try:
            self._activate(app, hwnd, "clicked")
            # Coming to the front takes a moment: a message that arrived meanwhile makes this element an older one.
            if not element_of(self._last_block(hwnd, wanted)[1]) == element:
                raise KakaoError("bubble_not_found", "the chat changed before the click; nothing clicked")
            before = self._windows(app)  # in front, AXWindows lists every window
            numbers = {n for n, _ in self.windows_of(self.pid)}
            try:
                self.click(app, hwnd.element, element, count=count, where=where, locked=self.screen_locked)
            except KakaoError as e:
                if e.code != "click_blocked":
                    raise
                # Nothing was clicked. Another window (another chat window, a dialog coming up, an app that took the
                # front back) may sit over the point: bring this chat to the front again and try once more.
                self._activate(app, hwnd, "clicked")
                self.sleep(0.3)
                if not element_of(self._last_block(hwnd, wanted)[1]) == element:
                    raise KakaoError("bubble_not_found", "the chat changed before the click; nothing clicked") from e
                # Taken again: a window that came up meanwhile must not count as one this click opened.
                before = self._windows(app)
                numbers = {n for n, _ in self.windows_of(self.pid)}
                self.click(app, hwnd.element, element, count=count, where=where, locked=self.screen_locked)
        except BaseException:
            self._give_front(front, app)
            raise
        return app, front, before, numbers

    @_ax_errors
    def newest_photo(self, hwnd):
        """(width, height, PNG bytes) of KakaoTalk's photo viewer showing the chat's newest photo. The last row must
        be a photo (an image described 사진, so not an emoticon); KakaoTalk comes to the front for a moment and
        macinput posts one guarded double click on it,
        which opens the viewer as a new window. That window is captured, closed with its own close button, and the
        front goes back to the app that had it. A window this call did not identify as the viewer is never closed."""
        app, front, before, numbers = self._click_last(
            hwnd, lambda r: r["kind"] == "message" and r.get("photo") and not r["areas"], lambda r: r["el"])
        try:
            def new_windows():
                found = [w for w in self._windows(app) if not any(w == b for b in before)]
                return found or None
            new = self._wait(new_windows, limit=VIEWER_WAIT_S)
            if not new:
                raise KakaoError("viewer_not_found", "the photo viewer did not open")
            self.sleep(0.3)  # a second window can follow the first
            new = new_windows() or []
            if len(new) != 1 or not self._is_viewer(new[0]):
                raise KakaoError("viewer_not_found", "the window that opened is not the photo viewer; nothing was closed")
        except BaseException:
            self._give_front(front, app)
            raise
        viewer = new[0]
        try:
            self.sleep(VIEWER_DRAW_S)  # unverified tuning: the viewer may take a moment to draw the photo
            fresh = {n for n, _ in self.windows_of(self.pid)} - numbers
            return self._capture(viewer, "the photo viewer", among=fresh or None)
        finally:
            self._close_viewer(viewer)
            self._give_front(front, app)

    @staticmethod
    def _is_viewer(w):
        """The photo viewer: an ordinary window that is not a chat window or the main window, with its own close
        button, an image and a button described 더보기 among its children."""
        if _str(w, "AXRole") != "AXWindow" or _str(w, "AXIdentifier") == MAIN_ID or _parts(w) is not None:
            return False
        kids = _kids(w)
        return (hasattr(_get(w, "AXCloseButton"), "perform") and any(_str(k, "AXRole") == "AXImage" for k in kids)
                and any(_str(k, "AXRole") == "AXButton" and _str(k, "AXDescription") == VIEWER_MORE for k in kids))

    def _close_viewer(self, viewer):
        try:
            button = _get(viewer, "AXCloseButton")
            if hasattr(button, "perform"):
                _quiet(button.perform, "AXPress")
            deadline = self.clock() + CLOSE_WAIT_S
            while self.clock() < deadline:
                try:
                    viewer.attr("AXRole")
                except AXFailure:
                    return
                self.sleep(0.1)
        except Exception:
            pass

    def _click_full_strip(self, hwnd):
        """The last row must be a cut text message (own or incoming) with exactly one untitled, undescribed button
        (the "view all" strip) in its cell. KakaoTalk comes to the front and macinput clicks the strip once; the
        strip answers a hit-test 15% or 85% down, not at its centre, so those points follow the centre."""
        def strip_of(row):
            found = [k for k in _walk(row["cell"], limit=3) if _str(k, "AXRole") == "AXButton"
                     and not _str(k, "AXTitle") and not _str(k, "AXDescription")]
            if len(found) != 1:
                raise KakaoError("bubble_not_found", "no single view-all strip next to the last message; nothing clicked")
            return found[0]
        wanted = (lambda r: r["kind"] == "message" and (r["areas"] == 1 or (r.get("reply") and r.get("single_text")))
                  and truncated(r["body"]))
        return self._click_last(hwnd, wanted, strip_of, count=1, where=STRIP_POINTS)

    @_ax_errors
    def open_full(self, hwnd):
        """The full text of the last message, which the chat shows cut at about 500 characters with a "view all"
        strip. One guarded click on the strip opens a dialog window (subrole AXDialog) holding the whole text in a
        text area and `<name>님의 메시지`; the text is read, the dialog is closed with its own close button and the
        front goes back. A window this call did not identify as that dialog is never closed. If closing fails the
        text is still returned, as on Windows, whose open_full closes the viewer without checking; the dialog left
        open then makes later actions stop with control_not_found (a KakaoTalk dialog is in the way)."""
        app, front, before, _ = self._click_full_strip(hwnd)
        try:
            def new_windows():
                found = [w for w in self._windows(app) if not any(w == b for b in before)]
                return found or None
            new = self._wait(new_windows, limit=VIEWER_WAIT_S)
            if not new:
                raise KakaoError("viewer_not_found", "the full-text viewer did not open")
            self.sleep(0.3)
            new = new_windows() or []
            text = self._full_text(new[0]) if len(new) == 1 else None
            if text is None:
                raise KakaoError("viewer_not_found", "the window that opened is not the full-text viewer; nothing was "
                                 "closed")
        except BaseException:
            self._give_front(front, app)
            raise
        try:
            if not text.strip():
                raise KakaoError("empty_transcript", "the full-text viewer showed no text")
            return text
        finally:
            self._close_viewer(new[0])
            self._give_front(front, app)

    @staticmethod
    def _full_text(w):
        """The full text when w is the full-text viewer: an AXDialog window, not a chat window, with its own close
        button, exactly one text area inside a scroll area holding a string, and a static text ending 님의 메시지.
        None otherwise."""
        if (_str(w, "AXRole") != "AXWindow" or _str(w, "AXSubrole") != "AXDialog" or _parts(w) is not None
                or not hasattr(_get(w, "AXCloseButton"), "perform")):
            return None
        found = _scan(w)
        if len(found["areas"]) != 1 or not any(isinstance(t, str) and t.endswith(FULL_CAPTION) for t in found["texts"]):
            return None
        value = _get(found["areas"][0], "AXValue")
        return _norm(value) if isinstance(value, str) else None

    @_ax_errors
    def send_file(self, hwnd, path):
        """Send one file: put it on the pasteboard, bring KakaoTalk to the front for a moment (편집 > 붙여넣기 is
        disabled while it is in the background), press 붙여넣기 with the input focused, check the 파일 전송 sheet that
        opens on the chat window (one row, exactly this file name, 취소 and 1개 전송), give the pasteboard text and
        the front app back, then press 1개 전송. That press reports kAXErrorFailure while sending, so nothing raises
        after it; Bridge confirms by reading the chat for `파일: <name>` (or `사진`).

        Before the press every failure leaves the pasteboard text and the front app restored, the sheet cancelled
        with its 취소 and the input as it was found. Only the plain-text flavour of the pasteboard is kept; when it
        holds any flavour that is not text (an image, a copied file), even next to text, this stops with clipboard_has_non_text before
        touching it. A surface that is not the send sheet (an alert about the file, say) is never clicked: it stays
        open for the person and the call raises file_rejected."""
        self._encodable(str(path))
        if not pathlib.PurePosixPath(str(path)).is_absolute():
            raise KakaoError("invalid_args", "send_file takes an absolute path; nothing sent")
        name = pathlib.Path(path).name
        want = str(path)
        parts = self._chat(hwnd)
        self._guard_input(parts)
        box = parts["input"]
        board = self.board
        found = board.kinds()
        saved = board.text()
        if found is None or saved is None:
            raise KakaoError("clipboard_busy", "the pasteboard could not be read; nothing sent")
        if board.only_non_text(found):
            raise KakaoError("clipboard_has_non_text", "the pasteboard holds an image or a copied file; stopped so it "
                             "is not lost")
        front = self.front_pid()
        app = self._app()
        restored = []

        def restore():
            if restored:
                return
            restored.append(True)
            _quiet(board.put_text, saved)  # also when it was empty: the file reference must not stay on it
            self._give_front(front, app)

        sheet, button, done = None, None, False
        try:
            if not self._board_file(board, want, put=True):
                raise KakaoError("picker_unexpected", "the pasteboard did not take the file; nothing sent")
            self._activate(app, hwnd, "sent")
            _quiet(box.set, "AXFocused", True)
            if not self._wait(lambda: _get(app, "AXFocusedUIElement") == box, limit=FRONT_WAIT_S):
                raise KakaoError("focus_failed", "the input box did not take the focus; nothing sent")
            parts = self._chat(hwnd)
            if not parts["input"] == box:
                raise KakaoError("focus_failed", "the chat window changed; nothing sent")
            self._guard_input(parts)
            paste = self._paste_item(app)
            # The pasteboard read-back may wait a moment, so it comes first and the focus is checked last.
            if not self._board_file(board, want):
                raise KakaoError("picker_unexpected", "the pasteboard changed before the paste; nothing sent")
            # 붙여넣기 acts on whatever window is key, so everything is checked again right before the press.
            if not (_get(app, "AXFrontmost") is True and _get(app, "AXFocusedWindow") == hwnd.element
                    and _get(app, "AXFocusedUIElement") == box):
                raise KakaoError("focus_failed", "the focus moved before the paste; nothing sent")
            if self._value(box):
                raise KakaoError("input_not_empty", "the input box took text before the paste; nothing sent")
            _quiet(paste.perform, "AXPress")
            seen = []

            def ready():  # the sheet may appear before its text and rows do: only the last look is judged
                seen[:] = [self._file_sheet(hwnd, name)]
                return seen[0] if seen[0] and seen[0]["kind"] == "send" else None
            sheet = self._wait(ready, limit=FILE_SHEET_WAIT_S) or seen[0]
            if sheet is None:
                # The input was empty before the paste, so anything in it now came from this paste.
                try:
                    if self._value(box):
                        _quiet(box.set, "AXValue", "")
                except (KakaoError, AXFailure):
                    pass
                self._cancel_stray_sheet(app, hwnd, name)
                raise KakaoError("file_dialog_not_found", "KakaoTalk did not show its send sheet; nothing sent")
            self._check_sheet(sheet)
            restore()  # before the irreversible press; a failure here must not stop or undo the send
            again = self._file_sheet(hwnd, name)
            if again is None or again["kind"] != "send" or not again["sheet"] == sheet["sheet"]:
                raise KakaoError("file_dialog_not_found", "the send sheet changed before the press; nothing sent")
            button = again["send"]
            done = True
        finally:
            if not done:
                try:  # the sheet that is there now, which may not be the one read earlier
                    sheet = self._file_sheet(hwnd, name)
                except (KakaoError, AXFailure):
                    pass
                if sheet and sheet["kind"] in ("send", "wrong") and sheet["cancel"] is not None:
                    _quiet(sheet["cancel"].perform, "AXPress")
                restore()
        _quiet(button.perform, "AXPress")

    def _board_file(self, board, want, put=False):
        """True once the pasteboard holds exactly this file. Right after osascript sets it, a read can find the
        pasteboard empty for a moment (live: the first set of a run read back no flavour at all, the next one was
        fine), so the read-back is polled for BOARD_WAIT_S, and with put the file is put on it once more before giving
        up. Anything else on it (another file) is never taken for ours."""
        for _ in range(2 if put else 1):
            if put and not board.put_file(want):
                continue
            if self._wait(lambda: _same_name(board.file(), want), limit=BOARD_WAIT_S):
                return True
        return False

    def _cancel_stray_sheet(self, app, hwnd, name):
        """A paste that reached another KakaoTalk window opens its sheet there. When exactly one 파일 전송 sheet
        elsewhere lists exactly this file name, it is ours by content: press its 취소. Nothing else is touched."""
        found = []
        for w in self._windows(app):
            if w == hwnd.element:
                continue
            try:
                got = self._file_sheet(ChatWindow(w, None), name)
            except (KakaoError, AXFailure):
                continue
            if got and got["kind"] in ("send", "wrong"):
                found.append(got)
        ours = [g for g in found if g["kind"] == "send"]
        if len(found) == 1 and len(ours) == 1:
            _quiet(ours[0]["cancel"].perform, "AXPress")

    def _paste_item(self, app):
        """편집 > 붙여넣기 from the menu bar: exactly one, enabled (it turns enabled a moment after activation)."""
        found = self._wait(lambda: self._edit_item(app, PASTE_ITEM), limit=FRONT_WAIT_S)
        if found is None:
            raise KakaoError("picker_not_found", "편집 > 붙여넣기 is missing or disabled; nothing sent")
        return found

    @staticmethod
    def _edit_item(app, title):
        """The one enabled item of the menu bar's 편집 menu with this title, else None."""
        bar = _get(app, "AXMenuBar")
        menus = [k for m in _kids(bar) if _str(m, "AXTitle") == EDIT_MENU for k in _kids(m)
                 if _str(k, "AXRole") == "AXMenu"] if bar is not None else []
        found = [i for m in menus for i in _kids(m) if _str(i, "AXTitle") == title]
        return found[0] if len(found) == 1 and _get(found[0], "AXEnabled") is True else None

    @staticmethod
    def _file_sheet(hwnd, name):
        """The sheet on this chat window: {"kind": "send", ...} when it is exactly the one-file send sheet for
        `name`, {"kind": "wrong", ...} when it is the send sheet with other content (other files, another name),
        {"kind": "other", ...} for any other surface (never clicked), or None when there is no sheet."""
        sheets = [k for k in _kids(hwnd.element) if _str(k, "AXRole") == "AXSheet"]
        if not sheets:
            return None
        if len(sheets) > 1:
            return {"kind": "other", "sheet": sheets[0], "cancel": None}
        sheet = sheets[0]
        found = _scan(sheet)
        texts = [t for t in found["texts"] if t is not None]
        cancels, sends = found["buttons"].get(CANCEL, []), found["buttons"].get(SEND_ONE, [])
        if texts != FILE_SHEET_TEXTS or len(found["tables"]) != 1:
            return {"kind": "other", "sheet": sheet, "cancel": None}
        kids = _kids(found["tables"][0])
        if any(_str(k, "AXRole") not in ("AXRow", "AXColumn", "AXGroup") for k in kids):
            return {"kind": "wrong", "sheet": sheet, "cancel": cancels[0] if len(cancels) == 1 else None}
        rows = [r for r in kids if _str(r, "AXRole") == "AXRow"]
        names = []
        for row in rows:
            cells = [c for c in _kids(row) if _str(c, "AXRole") == "AXCell"]
            shown = [_str(k, "AXValue") for k in (_kids(cells[0]) if cells else []) if _str(k, "AXRole") == "AXStaticText"]
            names.append(_nfc(shown[0]) if shown else None)
        cancel = cancels[0] if len(cancels) == 1 else None
        if names != [_nfc(name)] or len(sends) != 1 or cancel is None:
            return {"kind": "wrong", "sheet": sheet, "cancel": cancel}
        return {"kind": "send", "sheet": sheet, "cancel": cancel, "send": sends[0]}

    @staticmethod
    def _check_sheet(sheet):
        if sheet["kind"] == "other":
            raise KakaoError("file_rejected", "KakaoTalk showed something other than its send sheet; it was left open "
                             "for you and nothing in it was clicked. Nothing sent")
        if sheet["kind"] == "wrong":
            raise KakaoError("file_dialog_not_found", "the send sheet did not list exactly this one file; it was "
                             "cancelled, nothing sent")

    @_ax_errors
    def unread_rooms(self, limit=8):
        """Rooms whose chat-list row shows `안읽음 N`: from the 안읽음 folder, shown for a moment and switched back
        (filter_reset), else from the rows the list has loaded under whatever filter is showing (filter_reset None).
        Nothing is opened or marked read. A row channel_row() calls a channel is
        counted in `channels`, not named; it cannot tell yet (channelsDetected false), so channel rooms are listed
        like any room for now."""
        from . import maclists
        main = self._main_window(self._app())
        if (out := maclists.unread_rooms(self, limit)) is not None:
            return out
        rows = self._list_rows(self._list_table(main))
        named = [(r, channel_row(r["texts"])) for r in rows if r["title"]]
        unread = [(r, k) for r, k in named if r["unread"]]
        rooms = [{"title": r["title"], "row": r["index"], "unread": r["unread"]} for r, k in unread if k is not True]
        return {"rooms": rooms[:limit], "left_out": len(rooms[limit:]), "channels": sum(1 for _, k in unread if k is True),
                "other_rows": sum(1 for r in rows if not r["title"]), "unnamed": 0, "filter_reset": None,
                "channelsDetected": any(k is not None for _, k in named)}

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
        """A chat-list row menu action (read, mute, pin, hide) on the one row with exactly this title. The result is
        the state read back from the row, never the press result, and nothing after the press raises: a mute retried
        on an error would toggle back. When the state cannot be read back the result carries a note instead.

        mute toggles, as on Windows: 알림 is one item for both directions. pin only turns the pin on: on a pinned
        room 채팅방 상단 고정 gains a submenu (move up, move down) and pressing it through AX no longer toggles, so
        unpinning is refused and left to the person. Pinning moves the row to the top, so the row is looked up again
        by title after the press. leave is not available: what 채팅방 나가기 asks is unverified, and this app acts at
        once elsewhere (모두에게서 삭제), so leaving is done in KakaoTalk.

        read on a room with nothing unread presses nothing: KakaoTalk disables 읽음 처리 then, so the menu is
        cancelled and the result says unread 0 and already_read.

        Pressed on the real app: pin, mute; read on an already-read room checked live (nothing pressed). Tested on
        fake trees only: read on an unread room, hide. hide presses 조용한 채팅방으로 보관; your own chat's row offers
        숨김 instead and is refused with menu_not_found."""
        if action not in LIST_ITEMS:
            raise KakaoError("not_supported", f"{action} is not a chat-list action")
        if action == "leave":
            raise KakaoError("unsupported_on_macos", f"leaving a room: {UNSUPPORTED}; leave it in KakaoTalk. "
                             "Nothing was done")
        self._encodable(title)
        if confirm and not confirm("room"):
            raise KakaoError("not_approved")
        app = self._app()
        table, row, menu = self._row_menu(app, title)
        if action == "pin" and row["pinned"]:
            self._cancel(menu)
            raise KakaoError("not_supported", "the room is pinned, and unpinning is not available on macOS: "
                             "do it in KakaoTalk; nothing was clicked")
        out = {"room": title, "action": action, "kind": "chat"}
        if action == "read" and self._nothing_unread(row, menu):
            self._cancel(menu)
            # 읽음 처리 is disabled: nothing was pressed. The row is read once more, so a message that came in while
            # the menu was open is not reported as read.
            again = self._row_again(table, row)
            if again is None or again["unread"]:
                raise KakaoError("menu_not_found", "the room changed while its menu was open (a new message?); "
                                 "nothing was clicked")
            return {**out, "unread": 0, "already_read": True}
        before = self._popups(app)
        self._press_row_item(row, menu, LIST_ITEMS[action])
        try:
            self.sleep(0.5)
            new = [p for p in self._popups(app) if not any(p == b for b in before)]
            try:
                still = [k for k in _kids(row["cell"]) if _str(k, "AXRole") == "AXMenu"]
            except AXFailure:
                still = []  # the row moved or was redrawn (a pinned room jumps to the top): its old cell is gone
            if new or still:
                for el in still + new:
                    _quiet(el.perform, "AXCancel")
                out["note"] = (f"pressed; {LIST_ITEMS[action]} opened something else, which was cancelled; "
                               "the state was not read back")
                return out
            after = self._row_again(table, row) or self._find_row(table, title, required=False)
            if action == "hide":
                out["hidden"] = after is None
            elif after is None:
                out["note"] = "pressed; the row moved out of the loaded list, so the state was not read back"
            else:
                key = {"read": "unread", "mute": "muted", "pin": "pinned"}[action]
                out[key] = after[key]
        except Exception:
            out = {"room": title, "action": action, "kind": "chat", "note": "pressed; the state was not read back"}
        return out

    def _nothing_unread(self, row, menu):
        """True when the room is already read: its row shows no 안읽음 count and the menu's one 읽음 처리 item is
        disabled, which is how KakaoTalk offers it then (live, 26.10.0). A disabled item next to an unread count is
        not this case and still fails as before."""
        found = [k for k in _kids(menu) if _str(k, "AXRole") == "AXMenuItem" and _str(k, "AXTitle") == LIST_ITEMS["read"]]
        return (not row["unread"] and len(found) == 1 and _get(found[0], "AXEnabled") is False
                and self._matches(self._cell_title(row["cell"]), row["want"]))

    def leave_channel(self, title, confirm, limit=10, auto=False):
        self._unsupported("leaving rooms")

    def leave_channels(self, wanted=None, keep=(), limit=30):
        self._unsupported("leaving rooms")

    def leave_old_channels(self, cutoff, keep=(), limit=40, unknown="stop", preview=False):
        self._unsupported("leaving rooms")

    # --- member list and chat-list folders (backends/maclists.py) ---

    def chat_list_window(self):
        return self._main_window(self._app())

    def chat_list_table(self, main):
        return self._list_table(main)

    @_ax_errors
    def member_list(self, hwnd):
        """A group room's members (name, isSelf, role), from its 대화상대 N명 list, closed again afterwards."""
        from . import maclists
        self._chat(hwnd)
        return maclists.members(self, hwnd.element)

    @_ax_errors
    def room_folders(self):
        """The chat list's folders with their unread counts and which one is showing. Switches no folder."""
        from . import maclists
        return maclists.list_folders(self)

    @_ax_errors
    def folder_rooms(self, folder, limit, unread_only=False):
        """The chat-list rows of one folder: switch to it through AXSelectedChildren (no mouse), read, switch back."""
        from . import maclists
        return maclists.in_folder(self, folder, limit, unread_only)


# --- doctor: works whether or not the backend can be constructed ---

def _bundle(exe):
    """The running app's bundle; /Applications/KakaoTalk.app only when it is not running. A running executable
    outside an .app bundle gives None, so doctor reports the check as failed instead of vouching for another copy."""
    if exe:
        return pathlib.Path(exe.split(".app/Contents/MacOS/")[0] + ".app") if ".app/Contents/MacOS/" in exe else None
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
