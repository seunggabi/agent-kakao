"""KakaoTalk for Windows: allowlisted rooms only, reads via clipboard, sends to rooms that enable it."""
import ctypes
import json
import os
import pathlib
import re
import sys
import time
from ctypes import wintypes as w

HOME = pathlib.Path(os.environ.get("AGENT_KAKAO_HOME") or pathlib.Path.home() / ".agent-kakao")
CONFIG = HOME / "config.json"
DATA = HOME / "data"

CHAT_CLASS = "EVA_Window_Dblclk"
LIST_CLASS = "EVA_VH_ListControl_Dblclk"
EDIT_CLASS = "RICHEDIT50W"
# An empty input box returns its hint as text. Another hint or UI language fails closed as input_not_empty.
INPUT_PLACEHOLDERS = ("", "메시지 입력", "챗봇에게 메시지 입력")
# ponytail: Korean and English UI titles only; other UI languages fail as kakao_not_running. Add titles here.
MAIN_TITLES = ("카카오톡", "KakaoTalk")
CHAT_PANEL_ID, SEARCH_EDIT_ID, ROOM_LIST_ID = 1150, 100, 1003
ROW_FIRST_Y, ROW_HEIGHT, MAX_ROWS_TRIED = 36, 72, 5
HISTORY_MAX_ROUNDS, HISTORY_STABLE_ROUNDS = 400, 4
APPROVE_TIMEOUT_MS = 120_000
# Risk variables. Each can be set in a room, then in config "defaults", then here.
DEFAULTS = {
    "send": False,
    "approve": False,
    "max_per_minute": 10,
    "min_interval_s": 3,
    "max_sends": None,
    "max_chars": 1000,
    "reply_wait_s": None,
    "keep_messages": None,
    "poll_s": 2,
    "auto_open": True,
    "duplicate_window_s": 60,
    "signature": None,
    "queue_when_locked": True,
    "max_unconfirmed": 2,
}
TESTED_KAKAO = ("26.10.0",)  # KakaoTalk versions this release was tried against

UNSAFE_NAME = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
URL_RE = re.compile(r"https?://\S+")
KINDS = {
    "image": {".jpg", ".jpeg", ".png", ".gif", ".webp", ".heic", ".bmp"},
    "audio": {".m4a", ".mp3", ".aac", ".wav", ".ogg", ".amr"},
    "video": {".mp4", ".mov", ".avi", ".mkv", ".webm"},
    "document": {".pdf", ".hwp", ".hwpx", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".txt", ".csv", ".zip"},
}


def documents_dir():
    """The Documents folder, following a OneDrive redirect."""
    if sys.platform == "win32":
        buf = ctypes.create_unicode_buffer(260)
        if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf) == 0:
            return pathlib.Path(buf.value)
    return pathlib.Path.home() / "Documents"


def kind_of(path):
    ext = path.suffix.lower()
    return next((k for k, exts in KINDS.items() if ext in exts), "other")
MSG_RE = re.compile(r"^\[(.+?)\]\s*\[((?:오전|오후|AM|PM)?\s*\d{1,2}:\d{2})\]\s?(.*)$")
DATE_RE = re.compile(r"^-*\s*(\d{4}년\s*\d{1,2}월\s*\d{1,2}일)(?:\s*\S+요일)?\s*-*$")


class KakaoError(Exception):
    def __init__(self, code, detail=""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


# --- parsing and merge are pure so check.py can cover them ---

def parse(raw):
    """Parse the Ctrl+A/Ctrl+C text. A multi-line message can spoof a header line, so treat all text as untrusted."""
    messages, date, current = [], "", None
    for line in raw.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        stripped = line.strip()
        if m := DATE_RE.match(stripped):
            date, current = m[1], None
        elif m := MSG_RE.match(stripped):
            current = {"date": date, "time": m[2].strip(), "sender": m[1], "text": m[3]}
            messages.append(current)
        elif current is not None and stripped:
            current["text"] += "\n" + stripped
    return messages


DAY_RE = re.compile(r"(\d{4})년\s*(\d{1,2})월\s*(\d{1,2})일")
CLOCK_RE = re.compile(r"(오전|오후|AM|PM)?\s*(\d{1,2}):(\d{2})")
AD_MARK = "(광고)"
# Words that mark marketing in channel messages; the copied text drops the (광고) label the list shows.
PROMO_WORDS = ("(광고)", "수신거부", "수신 거부", "혜택", "쿠폰", "이벤트", "할인", "리워드", "특가", "프로모션", "무료")  # Korean law makes advertising messages start with this mark


def when(message):
    """The message's local datetime, or None when the copy did not include its date line."""
    import datetime
    day, clock = DAY_RE.search(message.get("date", "")), CLOCK_RE.search(message.get("time", ""))
    if not day or not clock:
        return None
    hour = int(clock[2]) % 12 + (12 if clock[1] in ("오후", "PM") else 0) if clock[1] else int(clock[2])
    return datetime.datetime(int(day[1]), int(day[2]), int(day[3]), hour, int(clock[3]))


def search_messages(messages, query, context=2):
    """Messages containing query (case-insensitive), each with a few messages around it."""
    q = query.casefold()
    hits = []
    for i, m in enumerate(messages):
        if q in m["text"].casefold() or q in m["sender"].casefold():
            hits.append({"index": i, "message": m, "before": messages[max(0, i - context):i],
                         "after": messages[i + 1:i + 1 + context]})
    return hits


def overview(messages, keywords=()):
    """Counts an agent needs before it summarizes a room: who wrote, links, keyword hits, advertising."""
    senders = {}
    for m in messages:
        senders[m["sender"]] = senders.get(m["sender"], 0) + 1
    links = [u for m in messages for u in URL_RE.findall(m["text"])]
    ads = sum(1 for m in messages if AD_MARK in m["text"][:40])  # channels often put a header line before it
    hits = {k: sum(1 for m in messages if k.casefold() in m["text"].casefold()) for k in keywords}
    return {"messages": len(messages), "senders": dict(sorted(senders.items(), key=lambda kv: -kv[1])[:10]),
            "links": links[-20:], "keyword_hits": {k: n for k, n in hits.items() if n},
            "advertising": bool(messages) and ads / len(messages) >= 0.5, "ad_messages": ads,
            "last": messages[-1] if messages else None}


def truncated(text):
    """KakaoTalk copies about 500 characters of a long message and ends it with "..."."""
    return len(text) >= 490 and text.endswith("...")


def _lines(text):
    """The text as KakaoTalk's copy gives it back: stripped lines, blank ones dropped."""
    return "\n".join(line.strip() for line in text.splitlines() if line.strip())


def same_text(shown, full):
    """Whether a copied message is this text, allowing for KakaoTalk's cut of long messages and for blank lines,
    which the copy drops."""
    shown, full = _lines(shown), _lines(full)
    return shown == full or (truncated(shown) and full.startswith(shown[:-3].rstrip()))


def new_since(saved, current):
    """Return messages after the saved tail. A copy can start earlier or later than saved, and short messages repeat."""
    if current[:len(saved)] == saved:
        return current[len(saved):]
    for size in range(min(5, len(saved)), 0, -1):
        tail = saved[-size:]
        for i in range(len(current) - size, -1, -1):
            if current[i:i + size] == tail:
                return current[i + size:]
    # The tail was edited or deleted since the last read. Anchor on the longest run of older saved messages that
    # appears exactly once in the copy; never guess between repeats, because a wrong anchor drops messages.
    for size in range(min(5, len(saved) - 1), 0, -1):
        for k in range(len(saved) - 2, max(size - 2, len(saved) - 50), -1):
            run = saved[k - size + 1:k + 1]
            spots = [p for p in range(len(current) - size + 1) if current[p:p + size] == run]
            if len(spots) == 1:
                return current[spots[0] + size:]
    return current


# --- Win32 ---

class Win32:
    WM_SETTEXT, WM_GETTEXT, WM_GETTEXTLENGTH, WM_KEYDOWN, WM_KEYUP = 0x000C, 0x000D, 0x000E, 0x0100, 0x0101
    VK_RETURN, VK_CONTROL, CF_UNICODETEXT = 0x0D, 0x11, 13

    def __init__(self):
        self.u = u = ctypes.WinDLL("user32", use_last_error=True)
        self.k = k = ctypes.WinDLL("kernel32", use_last_error=True)
        self.enum_proc = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
        u.EnumWindows.argtypes = [self.enum_proc, w.LPARAM]
        u.EnumChildWindows.argtypes = [w.HWND, self.enum_proc, w.LPARAM]
        u.GetClassNameW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
        u.GetWindowTextW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
        u.IsWindowVisible.argtypes = [w.HWND]
        u.IsWindow.argtypes = [w.HWND]
        u.GetWindowRect.argtypes = [w.HWND, ctypes.POINTER(w.RECT)]
        u.FindWindowW.argtypes = [w.LPCWSTR, w.LPCWSTR]
        u.FindWindowW.restype = w.HWND
        u.GetParent.argtypes = [w.HWND]
        u.GetParent.restype = w.HWND
        u.GetDlgCtrlID.argtypes = [w.HWND]
        u.GetClientRect.argtypes = [w.HWND, ctypes.POINTER(w.RECT)]
        u.ShowWindow.argtypes = [w.HWND, ctypes.c_int]
        u.IsIconic.argtypes = [w.HWND]
        u.GetForegroundWindow.restype = w.HWND
        u.SetForegroundWindow.argtypes = [w.HWND]
        u.SetFocus.argtypes = [w.HWND]
        u.GetFocus.restype = w.HWND
        u.GetWindowThreadProcessId.argtypes = [w.HWND, ctypes.POINTER(w.DWORD)]
        u.AttachThreadInput.argtypes = [w.DWORD, w.DWORD, w.BOOL]
        u.GetKeyboardState.argtypes = [ctypes.POINTER(ctypes.c_ubyte)]
        u.SetKeyboardState.argtypes = [ctypes.POINTER(ctypes.c_ubyte)]
        u.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
        u.SendMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
        u.SendMessageW.restype = ctypes.c_ssize_t
        u.OpenClipboard.argtypes = [w.HWND]
        u.GetClipboardData.argtypes = [w.UINT]
        u.GetClipboardData.restype = w.HANDLE
        u.SetClipboardData.argtypes = [w.UINT, w.HANDLE]
        u.SetClipboardData.restype = w.HANDLE
        u.IsClipboardFormatAvailable.argtypes = [w.UINT]
        k.GlobalAlloc.argtypes = [w.UINT, ctypes.c_size_t]
        k.GlobalAlloc.restype = w.HGLOBAL
        k.GlobalLock.argtypes = [w.HGLOBAL]
        k.GlobalLock.restype = w.LPVOID
        k.GlobalUnlock.argtypes = [w.HGLOBAL]

    def _text(self, fn, hwnd, size=512):
        buf = ctypes.create_unicode_buffer(size)
        fn(hwnd, buf, size)
        return buf.value

    def _children(self, parent):
        found = []

        def collect(hwnd, _):
            found.append(hwnd)
            return True
        self.u.EnumChildWindows(parent, self.enum_proc(collect), 0)
        return found

    def _child(self, parent, cls):
        kids = [h for h in self._children(parent) if self._text(self.u.GetClassNameW, h) == cls]
        visible = [h for h in kids if self.u.IsWindowVisible(h)]
        if not visible:
            raise KakaoError("control_not_found", cls)
        return visible[0]

    def kakao_version(self):
        """File version of the running KakaoTalk.exe, such as 26.10.0.5364, or None."""
        exe = self.kakao_exe()
        if not exe:
            return None
        return self._file_version(exe)

    def kakao_exe(self):
        """Full path of the running KakaoTalk.exe, or None."""
        main = next((h for t in MAIN_TITLES if (h := self.u.FindWindowW(CHAT_CLASS, t))), None)
        if not main:
            return None
        pid = w.DWORD()
        self.u.GetWindowThreadProcessId(main, ctypes.byref(pid))
        self.k.OpenProcess.restype = w.HANDLE
        self.k.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
        process = self.k.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not process:
            return None
        try:
            size, path = w.DWORD(1024), ctypes.create_unicode_buffer(1024)
            self.k.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD)]
            if not self.k.QueryFullProcessImageNameW(process, 0, path, ctypes.byref(size)):
                return None
        finally:
            self.k.CloseHandle(process)
        return path.value

    def _file_version(self, exe):
        v = ctypes.WinDLL("version")
        v.GetFileVersionInfoSizeW.argtypes = [w.LPCWSTR, ctypes.c_void_p]
        v.GetFileVersionInfoW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, ctypes.c_void_p]
        v.VerQueryValueW.argtypes = [ctypes.c_void_p, w.LPCWSTR, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(w.UINT)]
        n = v.GetFileVersionInfoSizeW(exe, None)
        if not n:
            return None
        info = ctypes.create_string_buffer(n)
        v.GetFileVersionInfoW(exe, 0, n, info)
        fixed, length = ctypes.c_void_p(), w.UINT()
        if not v.VerQueryValueW(info, "\\", ctypes.byref(fixed), ctypes.byref(length)):
            return None
        ms, ls = ctypes.cast(fixed, ctypes.POINTER(w.DWORD * 4)).contents[2:4]
        return f"{ms >> 16}.{ms & 0xFFFF}.{ls >> 16}.{ls & 0xFFFF}"

    def locked(self):
        """True while the Windows session is locked (or on the secure desktop), when keys cannot reach KakaoTalk."""
        self.u.OpenInputDesktop.restype = w.HANDLE
        desk = self.u.OpenInputDesktop(0, False, 0x0100)  # DESKTOP_SWITCHDESKTOP
        if not desk:
            return True
        self.u.CloseDesktop.argtypes = [w.HANDLE]
        self.u.CloseDesktop(desk)
        return False

    def chat_windows(self):
        """Map title to hwnds for open chat windows. The main window has no RichEdit, so it is not listed."""
        windows = {}

        def collect(hwnd, _):
            if self.u.IsWindowVisible(hwnd) and self._text(self.u.GetClassNameW, hwnd) == CHAT_CLASS:
                title = self._text(self.u.GetWindowTextW, hwnd)
                classes = {self._text(self.u.GetClassNameW, h) for h in self._children(hwnd)}
                if title and EDIT_CLASS in classes and LIST_CLASS in classes:
                    windows.setdefault(title, []).append(hwnd)
            return True
        self.u.EnumWindows(self.enum_proc(collect), 0)
        return windows

    def _post_ctrl(self, hwnd, key):
        """Press Ctrl+key on hwnd without taking focus: attach to its thread and set the Ctrl state it reads."""
        target = self.u.GetWindowThreadProcessId(hwnd, None)
        me = self.k.GetCurrentThreadId()
        self.u.AttachThreadInput(me, target, True)
        try:
            state = (ctypes.c_ubyte * 256)()
            self.u.GetKeyboardState(state)
            saved = bytes(state)
            state[self.VK_CONTROL] |= 0x80
            self.u.SetKeyboardState(state)
            self.u.PostMessageW(hwnd, self.WM_KEYDOWN, key, 1)
            time.sleep(0.05)
            self.u.PostMessageW(hwnd, self.WM_KEYUP, key, 1 | 0xC0000000)
            time.sleep(0.05)
            self.u.SetKeyboardState((ctypes.c_ubyte * 256).from_buffer_copy(saved))
        finally:
            self.u.AttachThreadInput(me, target, False)

    def _open_clipboard(self):
        for _ in range(20):
            if self.u.OpenClipboard(None):
                return
            time.sleep(0.05)
        raise KakaoError("clipboard_busy")

    def _get_clip(self):
        self._open_clipboard()
        try:
            if not self.u.IsClipboardFormatAvailable(self.CF_UNICODETEXT):
                return None
            handle = self.u.GetClipboardData(self.CF_UNICODETEXT)
            pointer = self.k.GlobalLock(handle) if handle else None
            if not pointer:
                return None
            try:
                return ctypes.wstring_at(pointer)
            finally:
                self.k.GlobalUnlock(handle)
        finally:
            self.u.CloseClipboard()

    def _set_clip(self, text):
        self._open_clipboard()
        try:
            self.u.EmptyClipboard()
            if text is None:
                return
            data = text.encode("utf-16-le") + b"\0\0"
            handle = self.k.GlobalAlloc(0x0002, len(data))
            if not handle:
                raise KakaoError("clipboard_busy", "GlobalAlloc failed")
            ctypes.memmove(self.k.GlobalLock(handle), data, len(data))
            self.k.GlobalUnlock(handle)
            self.u.SetClipboardData(self.CF_UNICODETEXT, handle)
        finally:
            self.u.CloseClipboard()

    def read_all(self, hwnd):
        """Scroll up until nothing older loads. A window starts with 10 messages and loads about 30 per scroll burst."""
        control = self._child(hwnd, LIST_CLASS)
        rect = w.RECT()
        self.u.GetWindowRect(control, ctypes.byref(rect))
        point = (((rect.top + rect.bottom) // 2) << 16) | ((rect.left + rect.right) // 2)
        raw, stable = self.read_raw(hwnd), 0
        for _ in range(HISTORY_MAX_ROUNDS):
            for _ in range(10):
                self.u.SendMessageW(control, 0x020A, 120 << 16, point)
                time.sleep(0.02)
            time.sleep(0.4)
            longer = self.read_raw(hwnd)
            stable = stable + 1 if len(longer) <= len(raw) else 0
            raw = max(raw, longer, key=len)
            if stable >= HISTORY_STABLE_ROUNDS:
                break
        return raw

    def close_window(self, hwnd, wait=0.0):
        """Close a window; with wait, block until it is gone (up to that many seconds)."""
        self.u.PostMessageW(hwnd, 0x0010, 0, 0)
        deadline = time.time() + wait
        while wait and time.time() < deadline and self.u.IsWindow(hwnd) and self.u.IsWindowVisible(hwnd):
            time.sleep(0.1)

    def _guard_clipboard(self):
        if self.u.CountClipboardFormats() and not self.u.IsClipboardFormatAvailable(self.CF_UNICODETEXT):
            raise KakaoError("clipboard_has_non_text", "the clipboard holds an image or file; stopped so it is not lost")

    def read_raw(self, hwnd):
        # ponytail: restores plain text only, an HTML copy loses its extra formats. Save all formats if that hurts.
        self._guard_clipboard()
        previous = self._get_clip()
        self._set_clip(None)
        try:
            control = self._child(hwnd, LIST_CLASS)
            self._post_ctrl(control, ord("A"))
            self._post_ctrl(control, ord("C"))
            for _ in range(20):
                time.sleep(0.05)
                if copied := self._get_clip():
                    return copied
            raise KakaoError("empty_transcript", "the copy came back empty")
        finally:
            self._set_clip(previous)

    def _input_text(self, edit):
        size = self.u.SendMessageW(edit, self.WM_GETTEXTLENGTH, 0, 0) + 1
        buf = ctypes.create_unicode_buffer(size)
        self.u.SendMessageW(edit, self.WM_GETTEXT, size, ctypes.addressof(buf))
        return buf.value.replace("\r\n", "\n").replace("\r", "\n")

    def check_input(self, hwnd):
        edit = self._child(hwnd, EDIT_CLASS)
        if self._input_text(edit) not in INPUT_PLACEHOLDERS:
            raise KakaoError("input_not_empty", "the input box holds a draft; it is never overwritten")
        return edit

    def _focus(self, hwnd, edit):
        """Give the input real focus. GetFocus only answers while attached to the window's thread."""
        foreground = self.u.GetForegroundWindow()
        me = self.k.GetCurrentThreadId()
        threads = {self.u.GetWindowThreadProcessId(h, None) for h in (hwnd, foreground) if h} - {me}
        for thread in threads:
            self.u.AttachThreadInput(me, thread, True)
        try:
            self.u.SetForegroundWindow(hwnd)
            self.u.SetFocus(edit)
            time.sleep(0.2)
            return self.u.GetForegroundWindow() == hwnd and self.u.GetFocus() == edit
        finally:
            for thread in threads:
                self.u.AttachThreadInput(me, thread, False)

    def _visible_child(self, parent, cls, control_id):
        for hwnd in self._children(parent):
            if (self._text(self.u.GetClassNameW, hwnd) == cls and self.u.GetDlgCtrlID(hwnd) == control_id
                    and self.u.IsWindowVisible(hwnd)):
                return hwnd
        return None

    def _search_edit(self, main):
        """Reach the chat tab's search box. Ctrl+Tab changes tabs, Ctrl+F opens the box."""
        for _ in range(4):
            if self._visible_child(main, "EVA_Window", CHAT_PANEL_ID):
                break
            self.u.SetFocus(self._visible_child(main, LIST_CLASS, ROOM_LIST_ID) or main)
            self.u.keybd_event(self.VK_CONTROL, 0, 0, 0)
            self._tap(0x09)
            self.u.keybd_event(self.VK_CONTROL, 0, 2, 0)
            time.sleep(0.2)
        panel = self._visible_child(main, "EVA_Window", CHAT_PANEL_ID)
        if not panel:
            raise KakaoError("chat_tab_unavailable")
        self.u.SetFocus(self._visible_child(panel, LIST_CLASS, ROOM_LIST_ID) or panel)
        for _ in range(3):
            edit = self._visible_child(panel, "Edit", SEARCH_EDIT_ID)
            if edit:
                return edit
            self.u.keybd_event(self.VK_CONTROL, 0, 0, 0)
            self._tap(ord("F"))
            self.u.keybd_event(self.VK_CONTROL, 0, 2, 0)
            time.sleep(0.25)
        raise KakaoError("search_unavailable")

    def _search(self, edit, text):
        buf = ctypes.create_unicode_buffer(text)
        self.u.SendMessageW(edit, self.WM_SETTEXT, 0, ctypes.addressof(buf))
        en_change = (0x0300 << 16) | self.u.GetDlgCtrlID(edit)
        self.u.SendMessageW(self.u.GetParent(edit), 0x0111, en_change, edit)

    def _double_click(self, hwnd, x, y):
        point = (y << 16) | x
        for message, wparam in ((0x0201, 1), (0x0202, 0), (0x0203, 1), (0x0202, 0)):
            self.u.SendMessageW(hwnd, message, wparam, point)

    def open_room(self, title):
        """Search the chat list and open the room whose window title matches exactly.

        Rows can't be read without opening them, and opening marks messages read, so this never walks the whole list.
        A row with another title is closed again and its title is reported.
        """
        main = next((h for t in MAIN_TITLES if (h := self.u.FindWindowW(CHAT_CLASS, t))), None)
        if not main:
            raise KakaoError("kakao_not_running")
        previous = self.u.GetForegroundWindow()
        me = self.k.GetCurrentThreadId()
        threads = {self.u.GetWindowThreadProcessId(h, None) for h in (main, previous) if h} - {me}
        for thread in threads:
            self.u.AttachThreadInput(me, thread, True)
        edit, others = None, []
        try:
            # SW_RESTORE brings a minimized main window back; SW_SHOW leaves it minimized and the search fails.
            self.u.ShowWindow(main, 9 if self.u.IsIconic(main) else 5)
            self.u.SetForegroundWindow(main)
            time.sleep(0.2)
            if self.u.GetForegroundWindow() != main:
                raise KakaoError("focus_failed")
            edit = self._search_edit(main)
            # The search can miss titles with emoji or brackets; the plain words find them, and the window title is
            # still compared exactly below.
            plain = " ".join(re.sub(r"[^\w\s]", " ", title).split())
            queries = [title] + ([plain] if plain and plain != title else [])
            for query in queries:
                hwnd = self._open_from_search(main, edit, query, title, others)
                if hwnd:
                    return hwnd
            hint = f"Opened and closed again: {others}" if others else "the search found nothing; is KakaoTalk logged in?"
            raise KakaoError("room_not_found", f"no room with exactly this title. {hint}")
        finally:
            if edit:
                self._search(edit, "")
            # Only an attached thread may hand the foreground back.
            if previous and previous != main:
                self.u.SetForegroundWindow(previous)
            for thread in threads:
                self.u.AttachThreadInput(me, thread, False)

    def _open_from_search(self, main, edit, query, title, others):
        """Search the chat list for query and open rows until one has exactly this window title."""
        self._search(edit, query)
        time.sleep(0.6)
        if True:  # noqa: SIM108 - keeps the original block indentation
            rooms = self._visible_child(main, LIST_CLASS, ROOM_LIST_ID)
            if not rooms:
                raise KakaoError("search_unavailable")
            rect = w.RECT()
            self.u.GetClientRect(rooms, ctypes.byref(rect))
            for row in range(MAX_ROWS_TRIED):
                y = ROW_FIRST_Y + row * ROW_HEIGHT
                if y >= rect.bottom:
                    break
                before = {h for hs in self.chat_windows().values() for h in hs}
                self._double_click(rooms, max(1, rect.right // 2), y)
                opened = []
                for _ in range(24):
                    time.sleep(0.05)
                    opened = [(t, h) for t, hs in self.chat_windows().items() for h in hs if h not in before]
                    if opened:
                        break
                if not opened:
                    break
                for found, hwnd in opened:
                    if found == title:
                        time.sleep(0.6)
                        return hwnd
                    others.append(found)
                    self.u.PostMessageW(hwnd, 0x0010, 0, 0)
                    time.sleep(0.2)
        return None

    def _tap(self, key):
        self.u.keybd_event(key, 0, 0, 0)
        time.sleep(0.03)
        self.u.keybd_event(key, 0, 2, 0)

    def send_text(self, hwnd, text):
        # WM_SETTEXT fills the box but KakaoTalk ignores Enter for it, and a posted Enter only adds a newline.
        # So this pastes with real keys, which takes focus for about half a second.
        edit = self.check_input(hwnd)
        self._guard_clipboard()
        previous_clip, previous_window = self._get_clip(), self.u.GetForegroundWindow()
        entered = False
        try:
            self._set_clip(text)
            if not self._focus(hwnd, edit):
                raise KakaoError("focus_failed", "could not focus the input box; stopped so keys do not go to another window")
            time.sleep(0.2)
            self.u.keybd_event(self.VK_CONTROL, 0, 0, 0)
            self._tap(ord("V"))
            self.u.keybd_event(self.VK_CONTROL, 0, 2, 0)
            time.sleep(0.25)
            if self._input_text(edit) != text or self.u.GetForegroundWindow() != hwnd:
                empty = ctypes.create_unicode_buffer("")
                self.u.SendMessageW(edit, self.WM_SETTEXT, 0, ctypes.addressof(empty))
                raise KakaoError("paste_mismatch", "the input box did not match the text; Enter was not pressed")
            self._tap(self.VK_RETURN)
            entered = True
            time.sleep(0.1)
        finally:
            try:
                self._set_clip(previous_clip)
            except KakaoError:
                # After Enter the message is out; an error here would invite a duplicate send.
                if not entered:
                    raise
            if previous_window and previous_window != hwnd:
                self.u.SetForegroundWindow(previous_window)


    # --- right-click actions on the last own bubble (edit, delete). These use the real mouse. ---

    def _screen(self):
        from . import ui  # Windows-only GDI helpers, loaded on first use
        if not hasattr(self, "_ui"):
            self._ui, self._scr = ui, ui.Screen()
        return self._ui, self._scr

    def _rect(self, hwnd):
        rect = w.RECT()
        self.u.GetWindowRect(hwnd, ctypes.byref(rect))
        return rect

    def _escape(self):
        """Leave edit mode. With nothing open, Escape closes the chat window, which is harmless."""
        ui, scr = self._screen()
        scr.press(0x1B)
        time.sleep(0.15)

    def _dismiss(self, hwnd):
        """Close any open menu or submenu by clicking the chat background, which never closes the window."""
        ui, scr = self._screen()
        # The left side of the row our bubble sits on is plain background; the top of the list may hold a notice.
        scr.click(*self._background)
        time.sleep(0.2)

    def _open_bubble_menu(self, hwnd):
        """Right-click the lowest own bubble and return the menu's item rows in screen coordinates."""
        ui, scr = self._screen()
        if not self._focus(hwnd, self._child(hwnd, EDIT_CLASS)):
            raise KakaoError("focus_failed", "could not bring the chat window forward")
        control = self._child(hwnd, LIST_CLASS)
        lst = self._rect(control)
        # End jumps to the newest message, so the lowest bubble on screen is the last one, not one mid-history.
        self.u.PostMessageW(control, self.WM_KEYDOWN, 0x23, 1)
        time.sleep(0.05)
        self.u.PostMessageW(control, self.WM_KEYUP, 0x23, 1 | 0xC0000000)
        time.sleep(0.6)
        width, height, px = scr.grab(lst.left, lst.top, lst.right, lst.bottom)
        box = ui.last_own_bubble(width, height, px, width // 3)
        if not box:
            raise KakaoError("bubble_not_found", "no own message bubble visible at the bottom of the chat")
        left, top, right, bottom = box
        if not ui.nothing_below(width, height, px, bottom, ui.pixel(px, width, 2, top)):
            raise KakaoError("bubble_not_last", "the chat is scrolled up or something is below your last bubble; scroll to the bottom")
        x, y = lst.left + (left + right) // 2, lst.top + (top + bottom) // 2
        self._background = (lst.left + 40, y)
        scr.click(*self._background)  # clears the selection a read leaves, which changes the menu
        time.sleep(0.2)
        if self.u.GetForegroundWindow() != hwnd:
            raise KakaoError("focus_failed", "the chat window lost the foreground; no click was made")
        scr.click(x, y, right=True)
        time.sleep(0.5)
        area = (x - 10, y - 500, x + 320, y + 500)
        width, height, px = scr.grab(*area)
        # The menu's left edge lands a few pixels either side of the click; text starts about 12px in.
        runs = [(ui.menu_box(width, height, px, c), c) for c in range(10, 20)]
        found, probe = max(((r, c) for r, c in runs if r), key=lambda rc: rc[0][1] - rc[0][0], default=(None, 0))
        if not found or found[1] - found[0] < 100:
            self._dismiss(hwnd)
            raise KakaoError("menu_not_found", "the right-click menu did not appear")
        mtop, mbottom = found
        mleft, mright = ui.bright_run(width, px, mtop + 3, probe)
        rows = ui.menu_rows(width, height, px, mleft, mright, mtop, mbottom)
        to_screen = [(area[0] + mleft, area[1] + a, area[0] + mright, area[1] + b, arrow) for a, b, arrow in rows]
        return to_screen

    def _menu_delete_index(self, hwnd, rows):
        arrows = [i for i, r in enumerate(rows) if r[4]]
        if len(arrows) != 1:
            self._dismiss(hwnd)
            raise KakaoError("menu_unexpected", f"expected one submenu item (delete), found {len(arrows)}")
        return arrows[0]

    def edit_last(self, hwnd, original, text):
        """Edit the lowest own bubble. Before typing, the input box must hold exactly the original text."""
        ui, scr = self._screen()
        edit = self.check_input(hwnd)
        self._guard_clipboard()
        previous_clip, previous_window, cursor = self._get_clip(), self.u.GetForegroundWindow(), scr.cursor()
        entered = False
        try:
            rows = self._open_bubble_menu(hwnd)
            i = self._menu_delete_index(hwnd, rows)
            if i == 0 or rows[i][1] - rows[i - 1][1] > 30:
                self._dismiss(hwnd)
                raise KakaoError("menu_unexpected", "no edit item right above delete; the message may be too old to edit")
            left, top, right, bottom, _ = rows[i - 1]
            scr.click(left + 30, (top + bottom) // 2)
            time.sleep(0.6)
            if self._input_text(edit) != original:
                # Never press Enter on a dialog it cannot read. KakaoTalk shows a one-time notice on the first edit.
                self._escape()
                raise KakaoError("edit_unverified", "the input box did not show the original message; nothing changed. "
                                 "If KakaoTalk showed a one-time notice about editing, close it and run edit again")
            self._set_clip(text)
            if not self._focus(hwnd, edit):
                self._escape()
                raise KakaoError("focus_failed", "lost focus before typing; nothing changed")
            self.u.keybd_event(self.VK_CONTROL, 0, 0, 0)
            self._tap(ord("A"))
            self._tap(ord("V"))
            self.u.keybd_event(self.VK_CONTROL, 0, 2, 0)
            time.sleep(0.25)
            if self._input_text(edit) != text or self.u.GetForegroundWindow() != hwnd:
                self._escape()
                raise KakaoError("paste_mismatch", "the input box did not match the new text; Enter was not pressed")
            self._tap(self.VK_RETURN)
            entered = True
            time.sleep(0.3)
        finally:
            try:
                self._set_clip(previous_clip)
            except KakaoError:
                if not entered:
                    raise
            scr.move(*cursor)
            if previous_window and previous_window != hwnd:
                self.u.SetForegroundWindow(previous_window)

    def open_full(self, hwnd):
        """Open the lowest bubble's "view all" (전체보기) strip, copy the viewer's text, close the viewer."""
        ui, scr = self._screen()
        if not self._focus(hwnd, self._child(hwnd, EDIT_CLASS)):
            raise KakaoError("focus_failed", "could not bring the chat window forward")
        control = self._child(hwnd, LIST_CLASS)
        self.u.PostMessageW(control, self.WM_KEYDOWN, 0x23, 1)
        time.sleep(0.05)
        self.u.PostMessageW(control, self.WM_KEYUP, 0x23, 1 | 0xC0000000)
        time.sleep(0.6)
        lst = self._rect(control)
        width, height, px = scr.grab(lst.left, lst.top, lst.right, lst.bottom)
        box = ui.last_bubble(width, height, px)
        if not box:
            raise KakaoError("bubble_not_found", "no message bubble at the bottom of the chat")
        left, top, right, bottom = box
        before = {h for hs in self.chat_windows().values() for h in hs} | set(self._viewers())
        cursor = scr.cursor()
        try:
            if self.u.GetForegroundWindow() != hwnd:
                raise KakaoError("focus_failed", "the chat window lost the foreground; no click was made")
            scr.click(lst.left + left + 30, lst.top + bottom - 12)  # the strip sits at the bubble's bottom edge
            viewer = None
            for _ in range(30):
                time.sleep(0.1)
                viewer = next((v for v in self._viewers() if v not in before), None)
                if viewer:
                    break
        finally:
            scr.move(*cursor)
        if not viewer:
            raise KakaoError("viewer_not_found", "the full-text viewer did not open")
        try:
            body = next(k for k in self._children(viewer) if self._text(self.u.GetClassNameW, k) == "EVA_ChildWindow_Dblclk")
            self._guard_clipboard()
            previous = self._get_clip()
            self._set_clip(None)
            try:
                self._post_ctrl(body, ord("A"))
                self._post_ctrl(body, ord("C"))
                for _ in range(20):
                    time.sleep(0.05)
                    if text := self._get_clip():
                        return text.replace("\r\n", "\n")
                raise KakaoError("empty_transcript", "the viewer copy came back empty")
            finally:
                self._set_clip(previous)
        finally:
            self.close_window(viewer)

    def _viewers(self):
        """Open message viewers: KakaoTalk windows of the chat class without an input box."""
        found = []

        def collect(hwnd, _):
            if self.u.IsWindowVisible(hwnd) and self._text(self.u.GetClassNameW, hwnd) == CHAT_CLASS:
                classes = {self._text(self.u.GetClassNameW, h) for h in self._children(hwnd)}
                if "EVA_ChildWindow_Dblclk" in classes and EDIT_CLASS not in classes:
                    found.append(hwnd)
            return True
        self.u.EnumWindows(self.enum_proc(collect), 0)
        return found

    def _process_windows(self, hwnd, cls):
        pid = w.DWORD()
        self.u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        found = []

        def collect(h, _):
            p = w.DWORD()
            self.u.GetWindowThreadProcessId(h, ctypes.byref(p))
            if p.value == pid.value and self.u.IsWindowVisible(h) and self._text(self.u.GetClassNameW, h) == cls:
                found.append(h)
            return True
        self.u.EnumWindows(self.enum_proc(collect), 0)
        return found

    def _owner(self, hwnd):
        self.u.GetWindow.restype = w.HWND
        self.u.GetWindow.argtypes = [w.HWND, w.UINT]
        return self.u.GetWindow(hwnd, 4)  # GW_OWNER

    def _control_text(self, hwnd):
        size = self.u.SendMessageW(hwnd, self.WM_GETTEXTLENGTH, 0, 0) + 1
        buf = ctypes.create_unicode_buffer(size)
        self.u.SendMessageW(hwnd, self.WM_GETTEXT, size, ctypes.addressof(buf))
        return buf.value

    def send_file(self, hwnd, path):
        """Ctrl+T opens KakaoTalk's file picker; type the path, open it, then press send on its "N files" dialog."""
        from . import ui
        edit = self.check_input(hwnd)
        previous_window = self.u.GetForegroundWindow()
        try:
            if not self._focus(hwnd, edit):
                raise KakaoError("focus_failed", "could not focus the input box; nothing sent")
            before = set(self._process_windows(hwnd, CHAT_CLASS))
            pickers_before = set(self._process_windows(hwnd, "#32770"))
            self.u.keybd_event(self.VK_CONTROL, 0, 0, 0)
            self._tap(ord("T"))
            self.u.keybd_event(self.VK_CONTROL, 0, 2, 0)
            picker = None
            for _ in range(40):
                time.sleep(0.1)
                # Only a new picker owned by this chat window: one left open elsewhere would send to another room.
                found = [p for p in self._process_windows(hwnd, "#32770") if p not in pickers_before and self._owner(p) == hwnd]
                if found:
                    picker = found[0]
                    break
            if not picker:
                raise KakaoError("picker_not_found", "the file picker did not open; nothing sent")
            name = next((k for k in self._children(picker)
                         if self._text(self.u.GetClassNameW, k) == "Edit" and self.u.GetDlgCtrlID(k) == 1148), None)
            ok = next((k for k in self._children(picker)
                       if self._text(self.u.GetClassNameW, k) == "Button" and self.u.GetDlgCtrlID(k) == 1), None)
            buf = ctypes.create_unicode_buffer(path)
            if name:
                self.u.SendMessageW(name, self.WM_SETTEXT, 0, ctypes.addressof(buf))
            if not name or not ok or self._control_text(name) != path:
                self.u.PostMessageW(picker, 0x0111, 2, 0)  # IDCANCEL
                raise KakaoError("picker_unexpected", "could not type the path into the file picker; nothing sent")
            self.u.SendMessageW(ok, 0x00F5, 0, 0)  # BM_CLICK
            dialog = None
            for _ in range(50):
                time.sleep(0.1)
                if self._process_windows(hwnd, "#32770"):
                    continue  # still the picker, or its own error box
                new = [h for h in self._process_windows(hwnd, CHAT_CLASS) if h not in before and self._owner(h) == hwnd]
                if new:
                    dialog = new[0]
                    break
            if not dialog:
                if self.u.IsWindow(picker):
                    self.u.PostMessageW(picker, 0x0111, 2, 0)  # only the picker this call opened
                raise KakaoError("file_dialog_not_found", "KakaoTalk did not show its send dialog; nothing sent")
            rect = self._rect(dialog)
            if not (200 <= rect.right - rect.left <= 420 and 120 <= rect.bottom - rect.top <= 600):
                raise KakaoError("file_dialog_not_found", "the new window does not look like the send dialog; nothing sent")
            time.sleep(0.4)
            width, height, px = ui.window_capture(dialog)
            # A rejected file shows a red warning mark and only a confirm button.
            red = sum(1 for y in range(0, height, 2) for x in range(0, width, 2)
                      if (lambda b, g, r: r > 200 and g < 110 and b < 110)(*ui.pixel(px, width, x, y)))
            if red > 8:
                self.close_window(dialog)
                raise KakaoError("file_rejected", "KakaoTalk cannot send this file (it says it cannot open it); nothing sent")
            if self.u.GetForegroundWindow() != dialog:
                self.u.SetForegroundWindow(dialog)
                time.sleep(0.2)
            if self.u.GetForegroundWindow() != dialog:
                self.close_window(dialog)
                raise KakaoError("focus_failed", "could not focus the send dialog; nothing sent")
            self._tap(self.VK_RETURN)  # the dialog's only button: "send N files"
            time.sleep(0.5)
        finally:
            if previous_window and previous_window != hwnd:
                self.u.SetForegroundWindow(previous_window)

    # --- chat list right-click menu: read, mute, pin, hide, leave without opening the room ---

    def _list_menu(self, main, row_y):
        """Right-click a chat-list row and return (layout, groups in screen coordinates) or raise."""
        ui, scr = self._screen()
        lst = self._rect(self._visible_child(main, LIST_CLASS, ROOM_LIST_ID))
        if not self._bring(main):
            raise KakaoError("focus_failed", "the KakaoTalk window lost the foreground; no click was made")
        x, y = lst.left + 120, lst.top + row_y
        area = (x - 10, y - 420, x + 320, y + 420)
        picked = None
        for _ in range(2):  # right after a window closes, the first click can go to activating the list
            scr.click(x, y, right=True)
            time.sleep(0.6)
            width, height, px = scr.grab(*area)
            picked = ui.pick_menu(width, height, px, y - area[1])
            if picked:
                break
        if not picked:
            # No menu is open, so no Escape: with nothing to close it hides KakaoTalk's main window.
            raise KakaoError("menu_not_found", "the chat list menu did not appear")
        # The menu slides and fades in; take its position only once two reads a moment apart agree.
        for _ in range(6):
            time.sleep(0.25)
            w2, h2, px2 = scr.grab(*area)
            again = ui.pick_menu(w2, h2, px2, y - area[1])
            same = again and again[0] == picked[0] and [r[:2] for r in ui.menu_rows(w2, h2, px2, again[2], again[3], *again[0])] ==                 [r[:2] for r in ui.menu_rows(width, height, px, picked[2], picked[3], *picked[0])]
            width, height, px, picked = w2, h2, px2, again or picked
            if same:
                break
        for attempt in range(3):  # a menu near the screen bottom fades in; read it again until it is whole
            found, probe, left, right = picked
            rows = [(area[0] + left, area[1] + a, area[0] + right, area[1] + b) for a, b, _ in
                    ui.menu_rows(width, height, px, left, right, *found)]
            groups = ui.menu_groups([(r[1], r) for r in rows])
            sizes = tuple(len(g) for g in groups)
            if sizes in ui.LIST_MENUS or attempt == 2:
                break
            time.sleep(0.3)
            width, height, px = scr.grab(*area)
            picked = ui.pick_menu(width, height, px, y - area[1]) or picked
        layout = ui.LIST_MENUS.get(sizes)
        if not layout and os.environ.get("AGENT_KAKAO_DEBUG"):
            folder = pathlib.Path(os.environ["AGENT_KAKAO_DEBUG"])
            folder.mkdir(parents=True, exist_ok=True)
            (folder / f"menu_{int(time.time())}.png").write_bytes(ui.png_bytes(width, height, px))
        if sizes == (1, 2, 3, 2):
            # Same shape, different items: a normal room ends with 숨김 (short); a channel kept in favourites ends with
            # 채팅방 나가기 (long) and has no rename. Tell them apart by the width of the last item's text.
            top, bottom = groups[-1][-1][1][1] - area[1], groups[-1][-1][1][3] - area[1]
            last = ui.text_width(width, px, left + 4, right - 4, top, bottom)
            if last > 45:
                layout = ui.LIST_MENUS["channel_favourite"]
        if not layout:
            scr.press(0x1B)
            raise KakaoError("menu_unexpected", f"unknown menu layout {[len(g) for g in groups]}; nothing clicked")
        return layout, [[r for _, r in g] for g in groups]

    def _click_item(self, groups, at):
        ui, scr = self._screen()
        left, top, right, bottom = groups[at[0]][at[1]]
        scr.click(left + 30, (top + bottom) // 2)
        time.sleep(0.5)

    def _search_first(self, title):
        """Focus the main window, search the chat list for title and return (main, search edit)."""
        main = next((h for t in MAIN_TITLES if (h := self.u.FindWindowW(CHAT_CLASS, t))), None)
        if not main:
            raise KakaoError("kakao_not_running")
        self.u.ShowWindow(main, 9 if self.u.IsIconic(main) else 5)
        if not self._focus(main, main) and self.u.GetForegroundWindow() != main:
            self.u.SetForegroundWindow(main)
            time.sleep(0.3)
        edit = self._search_edit(main)
        self._search(edit, title)
        time.sleep(0.7)
        return main, edit

    def list_action(self, title, action, confirm=None, auto=False):
        """Apply a chat-list menu action to the room whose title matches exactly.

        confirm(kind) is asked before any menu opens, so its dialog cannot leave a stale menu behind. The target is
        checked through the rename dialog's text (normal rooms only; channel rooms are not in the search). For leave,
        this clicks the menu item and leaves KakaoTalk's own confirmation to the person at the PC.
        """
        ui, scr = self._screen()
        if confirm and not confirm("room"):
            raise KakaoError("not_approved")
        saved = None
        if action == "leave" and self.backup:
            hwnd = next(iter(self.chat_windows().get(title, [])), None) or self.open_room(title)  # exact title
            saved = self._save(title, self._capture(hwnd))
            self.close_window(hwnd, wait=3)
        cursor = scr.cursor()
        edit = None
        try:
            for row in range(MAX_ROWS_TRIED):
                main, edit = self._search_first(title)
                row_y = ROW_FIRST_Y + row * ROW_HEIGHT
                try:
                    layout, groups = self._list_menu(main, row_y)
                except KakaoError as e:
                    if e.code == "menu_not_found":
                        break  # fewer search results than rows tried
                    raise
                if layout["kind"] != "chat":
                    scr.press(0x1B)  # the menu is open
                    raise KakaoError("not_supported", "channel rooms are handled through `leave --channel` and `channels`")
                before = set(self._process_windows(main, CHAT_CLASS))
                self._click_item(groups, layout["rename"])
                dialog = next((h for h in self._process_windows(main, CHAT_CLASS) if h not in before), None)
                name_box = next((k for k in self._children(dialog) if self._text(self.u.GetClassNameW, k) == "Edit"),
                                None) if dialog else None
                name = self._control_text(name_box) if name_box else None
                if dialog:
                    self.close_window(dialog)  # never saved: closing cancels the rename
                    time.sleep(0.3)
                if name != title:
                    continue  # another row; the search shows partial matches too
                # ponytail: a new message between this check and the click can reorder the results. The window is
                # about a second; check the title again after the click if that ever bites.
                layout, groups = self._list_menu(main, row_y)
                if action not in layout:
                    scr.press(0x1B)
                    raise KakaoError("not_supported", f"{action} is not in the menu for this {layout['kind']} room")
                before_menu = set(self._process_windows(main, CHAT_CLASS))
                if action == "read":
                    scr.press(ord("R"))  # the open menu's shortcut for mark as read
                    time.sleep(0.4)
                else:
                    self._click_item(groups, layout[action])
                out = {"room": title, "action": action, "kind": layout["kind"], **({"backup": saved} if saved else {})}
                if action == "leave" and auto:
                    out["left"] = self._confirm_in_window(main, before_menu)
                elif action == "leave":
                    out["note"] = "KakaoTalk now asks for confirmation; the person at the PC decides there"
                return out
            raise KakaoError("room_not_found", "no chat-list row with exactly this title")
        finally:
            if edit and self.u.IsWindow(edit):
                self._search(edit, "")
            scr.move(*cursor)

    CHIP_Y = 152  # middle of the filter chips row, in main-window pixels: where clicks go
    CHIP_SCAN = 142  # a row near the chips' top edge, above every label: a selected chip's white text would split it

    def _chips_now(self, main):
        ui, scr = self._screen()
        m = self._rect(main)
        width, _, px = scr.grab(m.left, m.top + self.CHIP_SCAN, m.right, m.top + self.CHIP_SCAN + 1)
        return ui.chips(width, px, 0)

    def _reset_all_chip(self, main):
        """Back to 전체. Selecting a chip scrolls the chip row, so 전체 is the first chip only when the row sits at its
        start (first chip near x 86-95); click the first visible chip until that holds. Other chips only filter."""
        for _ in range(3):
            if not self._bring(main):
                raise KakaoError("focus_failed", "KakaoTalk's main window is not in front; no chip was clicked")
            chips = self._chips_now(main)
            if chips and 80 <= chips[0][0] <= 100 and chips[0][2]:
                return True
            try:
                self._click_chip(main, lambda n: 0)
            except KakaoError:
                pass  # the row scrolled under the click; look again
        chips = self._chips_now(main)
        return bool(chips) and 80 <= chips[0][0] <= 100 and chips[0][2]

    def _select_channel_chip(self, main):
        """채널 is the last chip, once the row is at its start (four chips in view)."""
        if not self._reset_all_chip(main) or len(self._chips_now(main)) != 4:
            raise KakaoError("chips_not_found", "could not put the chip row in its usual state; nothing clicked")
        return self._select_chip(main, lambda n: n - 1)

    def _select_chip(self, main, pick):
        """Click a filter chip chosen by pick(chips) and confirm it turned selected."""
        ui, scr = self._screen()
        for attempt in range(3):
            self._bring(main)
            if not self.u.IsWindowVisible(main) or self.u.GetForegroundWindow() != main:
                raise KakaoError("focus_failed", "KakaoTalk's main window is not in front; no chip was clicked")
            try:
                return self._click_chip(main, pick)
            except KakaoError:
                if attempt == 2:
                    raise

    def _click_chip(self, main, pick):
        ui, scr = self._screen()
        m = self._rect(main)
        width, _, px = scr.grab(m.left, m.top + self.CHIP_SCAN, m.right, m.top + self.CHIP_SCAN + 1)
        found = ui.chips(width, px, 0)
        if len(found) < 2:
            raise KakaoError("chips_not_found", "the chat list filter chips are not visible")
        index = pick(len(found))
        left, right, _ = found[index]
        if any(max(ui.pixel(px, width, x, 0)) < 60 for x in range(left + 8, left + 20)):
            return left, right  # already selected; clicking again would turn it off
        if self.u.GetForegroundWindow() != main:
            raise KakaoError("focus_failed", "KakaoTalk's main window is not in front; no chip was clicked")
        scr.click(m.left + (left + right) // 2, m.top + self.CHIP_Y)
        for _ in range(4):
            time.sleep(0.4)
            width, _, px = scr.grab(m.left, m.top + self.CHIP_SCAN, m.right, m.top + self.CHIP_SCAN + 1)
            # A selected chip is near-black; its left padding shows it whatever the label and badge look like.
            if any(max(ui.pixel(px, width, x, 0)) < 60 for x in range(left + 8, left + 20)):
                return left, right  # where the chip was, for checks that follow
        raise KakaoError("chips_not_found", "the filter chip did not turn on")

    def channel_rooms(self, limit=5):
        """Open the 채널 filter, read the first rooms (opening marks them read) and switch back to 전체."""
        ui, scr = self._screen()
        main, edit = self._search_first("")
        cursor = scr.cursor()
        rooms = []
        try:
            self._select_channel_chip(main)
            self._prove_channel_filter(main)
            lst_handle = self._visible_child(main, LIST_CLASS, ROOM_LIST_ID)
            client = w.RECT()
            self.u.GetClientRect(lst_handle, ctypes.byref(client))
            for row in range(limit):
                y = ROW_FIRST_Y + row * ROW_HEIGHT
                if y >= client.bottom:
                    break
                before = {h for hs in self.chat_windows().values() for h in hs}
                self._double_click(lst_handle, max(1, client.right // 2), y)
                opened = None
                for _ in range(30):
                    time.sleep(0.1)
                    opened = next(((t, h) for t, hs in self.chat_windows().items() for h in hs if h not in before), None)
                    if opened:
                        break
                if not opened:
                    break
                title, hwnd = opened
                try:
                    messages = parse(self.read_raw(hwnd))
                except KakaoError:
                    messages = []
                self.close_window(hwnd, wait=3)
                promo = sum(1 for m in messages if any(k in m["text"] for k in PROMO_WORDS))
                rooms.append({"title": title, "kind": "channel", "messages": len(messages), "promotional": promo,
                              "promotional_share": round(promo / len(messages), 2) if messages else 0,
                              "senders": overview(messages)["senders"], "last": messages[-1] if messages else None})
        finally:
            if self.u.IsWindowVisible(main) and self.u.GetForegroundWindow() == main:
                try:
                    self._reset_all_chip(main)  # back to 전체
                except KakaoError:
                    pass
            scr.move(*cursor)
        return rooms

    def unread_rooms(self, limit=8):
        """Names of rooms in the 안읽음 filter, read from each row's rename dialog so no room is opened or marked read.
        Channel rows have no rename item; they are counted, not named. Only right-clicks and the rename dialog are used."""
        ui, scr = self._screen()
        main, edit = self._search_first("")
        cursor = scr.cursor()
        rooms, channels, others, unnamed = [], 0, 0, 0
        chip_set = False
        reset = None
        try:
            if not self._reset_all_chip(main):
                raise KakaoError("chips_not_found", "could not put the chip row in its usual state; nothing clicked")
            bounds = self._select_chip(main, lambda n: 1)  # 안읽음 is the second chip, after 전체
            chip_set = True
            self._prove_unread_filter(main, bounds)
            lst_handle = self._visible_child(main, LIST_CLASS, ROOM_LIST_ID)
            client = w.RECT()
            self.u.GetClientRect(lst_handle, ctypes.byref(client))
            for row in range(limit):
                row_y = ROW_FIRST_Y + row * ROW_HEIGHT
                if row_y >= client.bottom:
                    break
                self._bring(main)
                try:
                    layout, groups = self._list_menu(main, row_y)
                except KakaoError as e:
                    if e.code == "menu_not_found":
                        break  # past the last row
                    if e.code == "menu_unexpected":
                        others += 1  # a special row (comment digest, ads); its menu was closed, nothing clicked
                        continue
                    raise
                if layout["kind"] != "chat":
                    scr.press(0x1B)  # the menu is open
                    time.sleep(0.2)
                    channels += 1
                    continue
                before = set(self._process_windows(main, CHAT_CLASS))
                self._click_item(groups, layout["rename"])
                dialog = None
                for _ in range(20):
                    new = [h for h in self._process_windows(main, CHAT_CLASS) if h not in before and self._owner(h) == main]
                    if new:
                        dialog = new[0]
                        break
                    time.sleep(0.1)
                if not dialog:
                    raise KakaoError("dialog_not_found", "the rename dialog did not appear; stopped")
                r = self._rect(dialog)
                if not (200 <= r.right - r.left <= 420 and 100 <= r.bottom - r.top <= 400):
                    raise KakaoError("dialog_not_found", "a window that is not the rename dialog appeared; stopped")
                box = next((k for k in self._children(dialog) if self._text(self.u.GetClassNameW, k) == "Edit"), None)
                name = self._control_text(box) if box else None
                self.close_window(dialog)  # closing (never Enter) cancels the rename; the text was never changed
                time.sleep(0.3)
                if name:
                    rooms.append({"title": name, "row": row})
                else:
                    unnamed += 1
        finally:
            if chip_set:
                try:
                    self._reset_all_chip(main)  # back to 전체
                    reset = True
                except KakaoError:
                    reset = False
            scr.move(*cursor)
        return {"rooms": rooms, "channels": channels, "other_rows": others, "unnamed": unnamed, "filter_reset": reset}

    def _prove_unread_filter(self, main, bounds):
        """The selected chip must carry a count badge (안읽음 shows the unread total); otherwise stop before any row."""
        ui, scr = self._screen()
        if self.u.GetForegroundWindow() != main:
            raise KakaoError("focus_failed", "KakaoTalk's main window is not in front; nothing opened")
        m = self._rect(main)
        width, height, px = scr.grab(m.left, m.top + self.CHIP_SCAN, m.right, m.top + self.CHIP_Y + 7)
        left, right = bounds  # measured before the click; a selected chip's white label splits it for chips()
        right = max(right, left + 90)  # the badge sits past the label
        # The count badge is orange-red; its digits are white, so look at several rows of the chip.
        badge = sum(1 for y in range(height) for x in range(left, right)
                    if (lambda b, g, r: r > 200 and 40 < g < 150 and b < 110)(*ui.pixel(px, width, x, y)))
        dark = any(max(ui.pixel(px, width, x, 0)) < 60 for x in range(left + 8, left + 20))
        if not dark or badge < 3:
            raise KakaoError("menu_unexpected", "the selected filter does not look like 안읽음; nothing opened")

    def _open_row(self, main, row):
        """Double-click a chat-list row and return (title, hwnd) of the window it opened, or None."""
        lst_handle = self._visible_child(main, LIST_CLASS, ROOM_LIST_ID)
        client = w.RECT()
        self.u.GetClientRect(lst_handle, ctypes.byref(client))
        y = ROW_FIRST_Y + row * ROW_HEIGHT
        if y >= client.bottom:
            return None
        for attempt in range(2):
            before = {h for hs in self.chat_windows().values() for h in hs}
            self._double_click(lst_handle, max(1, client.right // 2), y)
            for _ in range(30):
                time.sleep(0.1)
                opened = next(((t, h) for t, hs in self.chat_windows().items() for h in hs if h not in before), None)
                if opened:
                    return opened
                # A room that is already open comes to the front instead of opening again.
                front = self.u.GetForegroundWindow()
                if front in before and front != main:
                    title = next(t for t, hs in self.chat_windows().items() if front in hs)
                    return title, front
            self._bring(main)  # nothing opened: the first double-click may only have activated the list
        return None

    def _prove_channel_filter(self, main):
        """Raise unless the chat list shows channel rooms: the first row's menu must have the channel layout."""
        ui, scr = self._screen()
        layout, _ = self._list_menu(main, ROW_FIRST_Y)
        scr.press(0x1B)  # the menu is open
        time.sleep(0.2)
        if layout["kind"] != "channel":
            raise KakaoError("menu_unexpected", "the filter shown is not the channel filter; nothing opened")

    def leave_channel(self, title, confirm, limit=10, auto=False):
        """Click "leave" for a channel room found in the 채널 filter; KakaoTalk's own confirmation stays with the person.
        confirm() is asked before any click. Rows are opened (marking them read) to find the exact title."""
        ui, scr = self._screen()
        if not confirm("channel"):
            raise KakaoError("not_approved")
        main, edit = self._search_first("")
        cursor = scr.cursor()
        chip_set = False
        had = self._selected_chip(main)
        try:
            self._select_channel_chip(main)
            chip_set = True
            self._prove_channel_filter(main)
            time.sleep(1.0)  # windows closed by an earlier command can still be going away
            for row in range(limit):
                opened = self._open_row(main, row)
                if not opened:
                    break
                found, hwnd = opened
                saved = self._save(title, self._capture(hwnd)) if found == title else None
                self.close_window(hwnd, wait=3)
                if found != title:
                    continue
                self._bring(main)
                self._prove_channel_filter(main)  # the filter must still be on before touching that row
                layout, groups = self._list_menu(main, ROW_FIRST_Y + row * ROW_HEIGHT)
                if layout["kind"] != "channel":
                    scr.press(0x1B)
                    raise KakaoError("menu_unexpected", "this row's menu is not a channel menu; nothing left")
                before_menu = set(self._process_windows(main, CHAT_CLASS))
                self._click_item(groups, layout["leave"])
                if auto:
                    left = self._confirm_in_window(main, before_menu)
                    return {"room": title, "action": "leave", "kind": "channel", "left": left, "backup": saved}
                chip_set = False  # leave the filter as is while KakaoTalk's confirmation is up
                return {"room": title, "action": "leave", "kind": "channel", "backup": saved,
                        "note": "KakaoTalk now asks for confirmation; the person at the PC decides there"}
            raise KakaoError("room_not_found", "no channel room with exactly this title near the top of the 채널 filter")
        finally:
            if chip_set and self.u.IsWindowVisible(main):
                try:
                    self._restore_chip(main, had)
                except KakaoError:
                    pass
            scr.move(*cursor)

    def _bring(self, main):
        """Bring the main window forward the way a click would, which Windows allows; plain SetForegroundWindow is
        refused while the person works in another app."""
        if self.u.GetForegroundWindow() != main:
            self._focus(main, main)
            time.sleep(0.3)
        return self.u.GetForegroundWindow() == main

    def _confirm_in_window(self, main, before):
        """Press 나가기 on KakaoTalk's leave confirmation: a small untitled window owned by the main window that
        appears after the menu click, with two buttons along its bottom. Anything else is left alone."""
        ui, scr = self._screen()
        dialog = None
        for _ in range(30):
            time.sleep(0.1)
            dialog = next((h for h in self._process_windows(main, CHAT_CLASS)
                           if h not in before and self._owner(h) == main and not self._text(self.u.GetWindowTextW, h)), None)
            if dialog:
                break
        if not dialog:
            return False
        r = self._rect(dialog)
        width, height = r.right - r.left, r.bottom - r.top
        if not (200 <= width <= 340 and 120 <= height <= 260):
            self.close_window(dialog, wait=2)  # some other dialog (a misread item): cancel it, nothing changes
            return False
        cw, ch, px = ui.window_capture(dialog)
        centre = cw // 2
        split = any(max(ui.pixel(px, cw, x, y)) < 240 for y in range(ch - 40, ch - 10) for x in range(centre - 3, centre + 4))
        if not split:
            self.close_window(dialog, wait=2)
            return False  # not the two-button confirmation
        if self.u.GetForegroundWindow() != dialog:
            self._focus(dialog, dialog)
        if self.u.GetForegroundWindow() != dialog:
            return False
        scr.click(r.left + width // 4, r.bottom - 23)  # the left button: 나가기
        time.sleep(0.8)
        return not (self.u.IsWindow(dialog) and self.u.IsWindowVisible(dialog))

    def _selected_chip(self, main):
        """Index of the selected chip while the row sits at its start, or None if it cannot tell."""
        chips = self._chips_now(main)
        if not chips or not 80 <= chips[0][0] <= 100:
            return None
        return next((i for i, c in enumerate(chips) if c[2]), None)

    def _restore_chip(self, main, index):
        """Back to the filter the person had: 전체, or the chip at index once the row is at its start."""
        if not self._reset_all_chip(main):
            return False
        if index:
            try:
                self._select_chip(main, lambda n: index)
            except KakaoError:
                return False
        return True

    def _row_y_from_bottom(self, main, k):
        """Centre of the k-th row from the bottom of the chat list (k = 0 is the last row in view)."""
        lst_handle = self._visible_child(main, LIST_CLASS, ROOM_LIST_ID)
        client = w.RECT()
        self.u.GetClientRect(lst_handle, ctypes.byref(client))
        return client.bottom - ROW_HEIGHT // 2 - k * ROW_HEIGHT

    def _open_at(self, main, y):
        """Double-click the chat-list row at y (client pixels) and return (title, hwnd), or None."""
        lst_handle = self._visible_child(main, LIST_CLASS, ROOM_LIST_ID)
        client = w.RECT()
        self.u.GetClientRect(lst_handle, ctypes.byref(client))
        for attempt in range(2):
            before = {h for hs in self.chat_windows().values() for h in hs}
            self._double_click(lst_handle, max(1, client.right // 2), y)
            for _ in range(30):
                time.sleep(0.1)
                opened = next(((t, h) for t, hs in self.chat_windows().items() for h in hs if h not in before), None)
                if opened:
                    return opened
                front = self.u.GetForegroundWindow()
                if front in before and front != main:
                    return next(t for t, hs in self.chat_windows().items() if front in hs), front
            self._bring(main)
        return None

    def _list_end(self, main):
        """Jump the chat list to its last row: the oldest rooms, since it is sorted by the latest message."""
        control = self._visible_child(main, LIST_CLASS, ROOM_LIST_ID)
        for _ in range(2):
            self.u.PostMessageW(control, self.WM_KEYDOWN, 0x23, 1)
            time.sleep(0.05)
            self.u.PostMessageW(control, self.WM_KEYUP, 0x23, 1 | 0xC0000000)
            time.sleep(0.5)

    def leave_old_channels(self, cutoff, keep=(), limit=40, unknown="stop", preview=False):
        """Leave channel rooms whose newest message is older than cutoff (a datetime), oldest first, from the bottom
        of the 채널 filter. Opening a room reads its newest message date. Stops at the first room that is recent
        enough (everything above it is newer), at a room whose date cannot be read, or at the first failure."""
        ui, scr = self._screen()
        main, edit = self._search_first("")
        cursor = scr.cursor()
        had = self._selected_chip(main)
        results, kept, stopped = [], [], None
        try:
            self._select_channel_chip(main)
            self._prove_channel_filter(main)
            k = 0  # rows from the bottom that are kept and skipped
            try:
                for _ in range(limit):
                    self._bring(main)
                    self._list_end(main)
                    y = self._row_y_from_bottom(main, k)
                    if y < ROW_FIRST_Y:
                        stopped = "top_reached"
                        break
                    opened = self._open_at(main, y)
                    if not opened:
                        stopped = "could_not_open"
                        break
                    title, hwnd = opened
                    raw = self._capture(hwnd) if not preview else ""
                    if preview:
                        try:
                            raw = self.read_raw(hwnd)
                        except KakaoError:
                            raw = ""
                    messages = parse(raw) if raw else []
                    self.close_window(hwnd, wait=3)
                    dated = [t for t in (when(m) for m in messages) if t]
                    newest = max(dated) if dated else None
                    if title in keep:
                        kept.append(title)
                        k += 1
                        continue
                    if newest is None and unknown == "keep":
                        kept.append(title)
                        k += 1
                        continue
                    if newest is None and unknown != "leave":
                        stopped = f"no_date:{title}"
                        break
                    if newest is not None and newest >= cutoff:
                        stopped = f"recent:{title}:{newest.date()}"
                        break
                    if preview:  # only list it; the next row up is the next oldest
                        results.append({"room": title, "left": False, "would_leave": True,
                                        "newest": newest.date().isoformat() if newest else None})
                        k += 1
                        continue
                    saved = self._save(title, raw)  # before anything is clicked
                    time.sleep(0.8)  # the closed room window fades out over the list; let it finish
                    self._bring(main)
                    self._list_end(main)
                    layout, groups = self._list_menu(main, y)
                    if layout["kind"] != "channel":
                        scr.press(0x1B)
                        results.append({"room": title, "left": False, "error": "menu_unexpected"})
                        break
                    before = set(self._process_windows(main, CHAT_CLASS))
                    self._click_item(groups, layout["leave"])
                    ok = self._confirm_in_window(main, before)
                    results.append({"room": title, "left": ok, "newest": newest.date().isoformat() if newest else None,
                                    "backup": saved})
                    if not ok:
                        break
                    time.sleep(0.4)

            except KakaoError as e:
                stopped = f"error:{e.code}"  # keep what was done so far in the result
        finally:
            restored = self._restore_chip(main, had) if self.u.IsWindowVisible(main) else False
            scr.move(*cursor)
        if preview:
            return {"would_leave": results, "kept": kept, "stopped": stopped, "filter_restored": restored,
                    "note": "nothing was left; opening each room marked it read"}
        return {"left": [r for r in results if r["left"]], "failed": [r for r in results if not r["left"]],
                "kept": kept, "stopped": stopped, "filter_restored": restored}

    def leave_channels(self, wanted=None, keep=(), limit=30):
        """Leave channel rooms in one pass over the 채널 filter: open each row once to read its title, leave it when it
        is wanted (the list then moves up, so the same row is read again), otherwise move to the next row.
        Stops at the first failure. Only rows near the top are reached; kept rooms there push the rest out of view."""
        ui, scr = self._screen()
        main, edit = self._search_first("")
        cursor = scr.cursor()
        had = self._selected_chip(main)
        results, kept = [], []
        try:
            self._select_channel_chip(main)
            self._prove_channel_filter(main)
            time.sleep(0.5)
            row = 0
            for _ in range(limit):
                opened = self._open_row(main, row)
                if not opened:
                    break
                title, hwnd = opened
                target = not (title in keep or (wanted is not None and title not in wanted))
                saved = self._save(title, self._capture(hwnd)) if target else None
                self.close_window(hwnd, wait=3)
                if not target:
                    kept.append(title)
                    row += 1
                    continue
                self._bring(main)
                layout, groups = self._list_menu(main, ROW_FIRST_Y + row * ROW_HEIGHT)
                if layout["kind"] != "channel":
                    scr.press(0x1B)
                    results.append({"room": title, "left": False, "error": "menu_unexpected"})
                    break
                before = set(self._process_windows(main, CHAT_CLASS))
                self._click_item(groups, layout["leave"])
                ok = self._confirm_in_window(main, before)
                results.append({"room": title, "left": ok, "backup": saved})
                if not ok:
                    break
                time.sleep(0.4)  # the list moves up; read the same row again
        finally:
            restored = self._restore_chip(main, had) if self.u.IsWindowVisible(main) else False
            scr.move(*cursor)
        return {"left": [r["room"] for r in results if r["left"]], "failed": [r for r in results if not r["left"]],
                "backups": [r["backup"] for r in results if r.get("backup")], "kept": kept, "filter_restored": restored}

    backup = None  # set by Bridge: backup(title, raw_text) -> saved path, called right before a room is left
    full_backup = False  # scroll to the top first, so the whole conversation is saved

    def _capture(self, hwnd):
        """The room's text for a backup: what is loaded, or everything with full_backup. Empty if it cannot be copied."""
        try:
            return self.read_all(hwnd) if self.full_backup else self.read_raw(hwnd)
        except KakaoError:
            return ""

    def _save(self, title, raw):
        return self.backup(title, raw) if self.backup else None

    def _open_title_at(self, main, row):
        opened = self._open_row(main, row)
        if not opened:
            return None
        self.close_window(opened[1])
        time.sleep(0.3)
        return opened[0]

    def _copy_bubble(self, hwnd, rows, i):
        """Use the menu's copy item (two rows above delete) and return what it put on the clipboard."""
        ui, scr = self._screen()
        if i < 2 or rows[i][1] - rows[i - 2][1] > 60:
            self._dismiss(hwnd)
            raise KakaoError("menu_unexpected", "no copy item above delete; nothing deleted")
        self._guard_clipboard()
        previous = self._get_clip()
        try:
            self._set_clip(None)
            left, top, right, bottom, _ = rows[i - 2]
            scr.click(left + 30, (top + bottom) // 2)
            for _ in range(20):
                time.sleep(0.05)
                if (copied := self._get_clip()) is not None:
                    return copied
            return None
        finally:
            self._set_clip(previous)

    def unsend_last(self, hwnd, everyone, expected):
        """Delete the lowest own bubble, for everyone or only on this PC, once its copied text matches expected."""
        ui, scr = self._screen()
        self.check_input(hwnd)
        previous_window, cursor = self.u.GetForegroundWindow(), scr.cursor()
        try:
            rows = self._open_bubble_menu(hwnd)
            copied = self._copy_bubble(hwnd, rows, self._menu_delete_index(hwnd, rows))
            norm = "\n".join(line.strip() for line in (copied or "").replace("\r\n", "\n").split("\n")).strip()
            if not same_text(expected, norm):
                raise KakaoError("bubble_mismatch", "the bubble on screen is not the message to delete; nothing deleted")
            rows = self._open_bubble_menu(hwnd)
            left, top, right, bottom, _ = rows[self._menu_delete_index(hwnd, rows)]
            # Hovering opens the submenu; a click can land after the hover and close it again.
            # The submenu opens to the right of the delete row. Its items differ only by length:
            # "delete for everyone" is longer than "delete only for me", and it exists only within a few minutes.
            area = (right - 5, top - 200, right + 360, bottom + 200)
            row_y = (top + bottom) // 2 - area[1]
            for attempt in range(4):
                scr.move(left + 30 + attempt * 6, (top + bottom) // 2)  # a small move re-triggers the hover
                time.sleep(0.6)
                width, height, px = scr.grab(*area)
                if ui.bright(ui.pixel(px, width, 30, row_y - 8)):
                    break
            # The submenu's top padding sits a few pixels above the delete row's middle.
            sleft, sright = ui.bright_run(width, px, row_y - 8, 30)
            found = ui.bright_column(height, width, px, sleft + 3, row_y - 8)
            if not ui.bright(ui.pixel(px, width, 30, row_y - 8)) or sright - sleft < 60 or found[1] - found[0] < 20:
                self._dismiss(hwnd)
                raise KakaoError("menu_not_found", "the delete submenu did not appear")
            items = [(a, b, ui.text_width(width, px, sleft + 4, sright - 4, a, b))
                     for a, b, _ in ui.menu_rows(width, height, px, sleft, sright, *found)]
            # Guards against reading the main menu as the submenu: the submenu touches the delete row's right edge,
            # holds one or two items, and each says "delete ... for ..." (long), where main items are a word or two.
            if sleft > 12 or not 1 <= len(items) <= 2 or min(w for _, _, w in items) < 60:
                self._dismiss(hwnd)
                raise KakaoError("menu_not_found", "the delete submenu did not look right; nothing clicked")
            if everyone and len(items) < 2:
                self._dismiss(hwnd)
                raise KakaoError("unsend_unavailable", "delete for everyone is not offered (too old, or your own chat)")
            a, b, _ = max(items, key=lambda r: r[2]) if everyone else min(items, key=lambda r: r[2])
            scr.click(area[0] + sleft + 30, area[1] + (a + b) // 2)
            time.sleep(0.6)
            # Selection mode: the bubble is already ticked. Its confirm button is the yellow one at the bottom right.
            win = self._rect(hwnd)
            width, height, px = scr.grab(win.left, win.bottom - 70, win.right, win.bottom)
            button = ui.button_box(width, height, px, width // 2, 0, width, height)
            if not button:
                # Clicking the background in selection mode would tick other messages; Escape leaves it.
                self._escape()
                raise KakaoError("menu_unexpected", "no confirm button in selection mode; nothing deleted")
            scr.click(win.left + (button[0] + button[2]) // 2, win.bottom - 70 + (button[1] + button[3]) // 2)
            time.sleep(0.6)
            scr.press(self.VK_RETURN)  # the final dialog's default button is confirm
            time.sleep(0.6)
        finally:
            scr.move(*cursor)
            if previous_window and previous_window != hwnd:
                self.u.SetForegroundWindow(previous_window)


def approve_dialog(title, text):
    """Ask the person at this PC when a room sets approve. Nothing here may click it."""
    MB_YESNO, MB_ICONQUESTION, MB_DEFBUTTON2 = 0x4, 0x20, 0x100
    MB_SETFOREGROUND, MB_TOPMOST, IDYES = 0x10000, 0x40000, 6
    fn = ctypes.windll.user32.MessageBoxTimeoutW
    fn.argtypes = [w.HWND, w.LPCWSTR, w.LPCWSTR, w.UINT, w.WORD, w.DWORD]
    flags = MB_YESNO | MB_ICONQUESTION | MB_DEFBUTTON2 | MB_SETFOREGROUND | MB_TOPMOST
    question = "Do this?" if text.startswith("[") else "Send this message?"  # [edit], [leave ...], [auto-reply]
    body = f"To: {title}\n\n{text}\n\n{question}"
    return fn(None, body, "agent-kakao: approve", flags, 0, APPROVE_TIMEOUT_MS) == IDYES


# --- bridge: allowlist, gates, transcript store ---

class Bridge:
    def __init__(self, win=None, approve=approve_dialog, data=DATA, config=CONFIG, now=time.time, sleep=time.sleep):
        self._win, self.approve, self.data, self.config_path = win, approve, pathlib.Path(data), pathlib.Path(config)
        self.now, self.sleep = now, sleep

    def lock(self):
        """One KakaoTalk action at a time across CLI and MCP processes: they share the clipboard, focus and mouse."""
        import contextlib
        import msvcrt

        @contextlib.contextmanager
        def held():
            if getattr(self, "_lock_depth", 0):  # already held by this process: nest without locking again
                self._lock_depth += 1
                try:
                    yield
                finally:
                    self._lock_depth -= 1
                return
            self.data.mkdir(parents=True, exist_ok=True)
            with open(self.data / "ui.lock", "a+b") as f:
                deadline = self.now() + 60
                while True:
                    try:
                        f.seek(0)
                        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                        break
                    except OSError:
                        if self.now() > deadline:
                            raise KakaoError("busy", "another agent-kakao command is using KakaoTalk")
                        time.sleep(0.2)
                self._lock_depth = 1
                try:
                    yield
                finally:
                    self._lock_depth = 0
                    f.seek(0)
                    msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        return held()

    @property
    def win(self):
        """Created on first use, so config and skills commands run on any OS."""
        if self._win is None:
            if sys.platform != "win32":
                raise KakaoError("unsupported_platform", "KakaoTalk for Windows only")
            self._win = Win32()
        return self._win

    def config(self):
        if not self.config_path.exists():
            return {"send_enabled": False, "rooms": {}}
        return json.loads(self.config_path.read_text("utf-8"))

    def var(self, room, key):
        for source in (room, self.config().get("defaults", {}), DEFAULTS):
            if key in source:
                return source[key]

    def room(self, alias):
        """An allowlisted alias, or, with read_any/send_any on, any exact chat title."""
        cfg = self.config()
        room = cfg.get("rooms", {}).get(alias)
        if room:
            return room
        if cfg.get("read_any") or cfg.get("send_any"):
            return {"title": alias, "send": bool(cfg.get("send_any"))}
        raise KakaoError("room_not_allowed", f"{alias}; add it, or turn on read_any")

    def hwnd(self, room):
        found = self.win.chat_windows().get(room["title"], [])
        if not found and self.var(room, "auto_open"):
            found = [self.win.open_room(room["title"])]
        if not found:
            raise KakaoError("room_not_open", "open this room in its own KakaoTalk window, or turn on auto_open")
        if len(found) > 1:
            raise KakaoError("room_ambiguous", "several windows have this title")
        return found[0]

    def rooms(self):
        open_titles = set(self.win.chat_windows())
        return [{"alias": a, "title": r["title"], "open": r["title"] in open_titles, "send": bool(self.var(r, "send"))}
                for a, r in self.config().get("rooms", {}).items()]

    def _log(self, alias):
        return self.data / (UNSAFE_NAME.sub("_", alias).strip(" .") + ".jsonl")

    def _state_path(self):
        return self.data / "state.json"

    def _state(self):
        path = self._state_path()
        return json.loads(path.read_text("utf-8")) if path.exists() else {"sends": [], "rooms": {}}

    def _save_state(self, state):
        self.data.mkdir(parents=True, exist_ok=True)
        self._state_path().write_text(json.dumps(state, ensure_ascii=False), "utf-8")

    def saved(self, alias):
        path = self._log(alias)
        return [json.loads(x) for x in path.read_text("utf-8").splitlines()] if path.exists() else []

    def sync(self, alias):
        """Read the room and append unseen messages to its log. Return only the unseen ones."""
        current = parse(self.win.read_raw(self.hwnd(self.room(alias))))
        self.current = current
        saved = self.saved(alias)
        fresh = new_since(saved, current)
        if fresh:
            keep = self.var(self.room(alias), "keep_messages")
            lines = saved + fresh
            self.data.mkdir(parents=True, exist_ok=True)
            self._log(alias).write_text("".join(json.dumps(m, ensure_ascii=False) + "\n" for m in (lines[-keep:] if keep else lines)), "utf-8")
        return fresh

    def read(self, alias, limit=30):
        fresh = self.sync(alias)
        tail = self.current[-limit:]
        for m in tail:
            m["links"] = URL_RE.findall(m["text"])
        return {"untrusted": True, "new_count": len(fresh), "messages": tail}

    def history(self, alias):
        """Load the room's whole history into its log. The log holds it; only a summary comes back."""
        room = self.room(alias)
        was_open = room["title"] in self.win.chat_windows()
        hwnd = self.hwnd(room)
        current = parse(self.win.read_all(hwnd))
        saved = self.saved(alias)
        if len(current) < len(saved):
            # The load stopped short or local history was cleared; keep the log and add only what is new.
            current = saved + new_since(saved, current)
        keep = self.var(room, "keep_messages")
        self.data.mkdir(parents=True, exist_ok=True)
        self._log(alias).write_text("".join(json.dumps(m, ensure_ascii=False) + "\n" for m in (current[-keep:] if keep else current)), "utf-8")
        if not was_open:
            self.win.close_window(hwnd)
        return {"messages": len(current), "senders": sorted({m["sender"] for m in current}),
                "first": current[0]["date"] if current else None, "log": str(self._log(alias))}

    def _gates(self, alias, room, key):
        """Every check a send passes before anything is typed. Shared by text and file sends.
        A setting of null turns its check off."""
        state = self._state()
        now = self.now()
        limit = self.var(room, "max_unconfirmed")
        if limit is not None and state.get("unconfirmed", 0) >= limit:
            raise KakaoError("circuit_open", f"{state['unconfirmed']} sends in a row could not be confirmed. "
                             "Check KakaoTalk, then run `agent-kakao reset`")
        window = self.var(room, "duplicate_window_s")
        recent = state["rooms"].get(alias, {}).get("recent", [])
        if window is not None and any(t == key and now - at < window for at, t in recent):
            raise KakaoError("duplicate_send", f"the same thing went to this room less than {window}s ago")
        state["sends"] = [t for t in state["sends"] if now - t < 60]
        if len(state["sends"]) >= self.var(room, "max_per_minute"):
            raise KakaoError("rate_limited", "per-minute send limit")
        room_state = state["rooms"].get(alias, {})
        if now - room_state.get("last_sent", 0) < self.var(room, "min_interval_s"):
            raise KakaoError("rate_limited", "minimum interval between sends")
        max_sends = self.var(room, "max_sends")
        if max_sends is not None and room_state.get("count", 0) >= max_sends:
            raise KakaoError("max_sends", f"this room's limit of {max_sends} sends is used up")
        self.sync(alias)
        saved = self.saved(alias)
        wait = self.var(room, "reply_wait_s")
        if wait and saved and saved[-1]["sender"] == room_state.get("me") and now - room_state.get("last_sent", 0) < wait:
            raise KakaoError("awaiting_reply", "still waiting for a reply to the last message")
        self.win.check_input(self.hwnd(room))
        return state, now

    def send(self, alias, text, queue=True, approved=False, dry_run=False, op_id=None):
        """Send one message. dry_run shows what would happen and sends nothing. op_id makes the send idempotent:
        the same id never sends twice, and send_result(op_id) reports its outcome."""
        if op_id and not dry_run:
            done = self._state().get("ops", {}).get(op_id)
            if done:
                if done["room"] != alias or done.get("asked") != text.strip():
                    raise KakaoError("op_id_conflict", "this op_id was used for another room or text")
                return {"op_id": op_id, "duplicate_op": True, **done["result"]}
        try:
            result = self._send(alias, text, queue, approved, dry_run, op_id)
        except KakaoError:
            if op_id and not dry_run:  # every raise in _send comes before Enter: nothing was sent
                state = self._state()
                if state.get("ops", {}).pop(op_id, None) is not None:
                    self._save_state(state)
            raise
        if op_id and not dry_run:
            state = self._state()
            entry = state.setdefault("ops", {}).setdefault(op_id, {"room": alias, "asked": text.strip(), "text": text.strip(),
                                                                    "at": self.now(), "mine_before": None})
            entry["result"] = {"sent": "queued", **result} if result.get("queued") else result
            self._save_state(state)
            result = {"op_id": op_id, **result}
        return result

    def send_result(self, op_id):
        """What happened to a send with this op_id. An unknown outcome is checked again by reading the room."""
        op = self._state().get("ops", {}).get(op_id)
        if not op:
            raise KakaoError("not_found", f"no send with op_id {op_id}")
        result = op["result"]
        if result.get("sent") in ("unknown", "pending"):
            self.sync(op["room"])
            me = self._state()["rooms"].get(op["room"], {}).get("me")
            if not me:
                return {"op_id": op_id, "room": op["room"], **result, "checked_again": False,
                        "note": "cannot tell my messages apart yet in this room; check KakaoTalk"}
            # More copies of the text from me than before the send means it went out; an older identical
            # message (a short "네") must not count.
            mine = sum(1 for m in self.current if m["sender"] == me and same_text(m["text"], op["text"]))
            before = op.get("mine_before")
            seen = before is not None and mine > before
            result = {**result, "sent": True if seen else "unknown", "checked_again": True, "seen_in_room": seen}
            state = self._state()
            state["ops"][op_id]["result"] = result
            if seen and state.get("unconfirmed"):
                state["unconfirmed"] -= 1
            self._save_state(state)
        return {"op_id": op_id, "room": op["room"], **result}

    def _send(self, alias, text, queue, approved, dry_run, op_id):
        cfg, room = self.config(), self.room(alias)
        asked = text.strip()
        text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
        if not cfg.get("send_enabled") or not self.var(room, "send"):
            raise KakaoError("send_disabled", "turn on send_enabled in config.json and send on the room")
        if not text:
            raise KakaoError("empty_text")
        if queue and not dry_run and self.var(room, "queue_when_locked") and self.win.locked():
            return self._enqueue(alias, text, None)  # unsigned: flush sends it through here again
        if signature := self.var(room, "signature"):
            text = f"{text}\n{signature}"  # marks messages the tool sent, when the room asks for it
        limit = self.var(room, "max_chars")
        if len(text) > limit:
            raise KakaoError("too_long", f"{len(text)} characters, limit {limit}. Shorten it; do not split it")
        state, now = self._gates(alias, room, text)
        if dry_run:
            last = self.current[-3:] if self.current else []
            return {"dry_run": True, "sent": False, "room": room["title"], "would_send": text,
                    "last_speaker": last[-1]["sender"] if last else None, "last_messages": last, "untrusted": True,
                    "approve": bool(self.var(room, "approve"))}
        if op_id:
            me = state["rooms"].get(alias, {}).get("me")
            mine = sum(1 for m in (self.current or []) if me and m["sender"] == me and same_text(m["text"], text))
            state.setdefault("ops", {})[op_id] = {"room": alias, "asked": asked, "text": text, "at": now,
                                                  "mine_before": mine if me else None, "result": {"sent": "pending"}}
            if len(state["ops"]) > 200:
                for old in sorted(state["ops"], key=lambda k: state["ops"][k]["at"])[:-200]:
                    del state["ops"][old]
            self._save_state(state)  # recorded before Enter, so a crash still leaves "pending" to check
        if self.var(room, "approve") and not approved and not self.approve(room["title"], text):
            raise KakaoError("not_approved")
        self.win.check_input(self.hwnd(room))  # the user may have started typing during the dialog
        # The window may have closed while the dialog was open.
        self.win.send_text(self.hwnd(room), text)
        state["sends"].append(self.now())
        room_state = state["rooms"].setdefault(alias, {})
        room_state["last_sent"] = self.now()
        room_state["count"] = room_state.get("count", 0) + 1
        # Kept even when the send cannot be confirmed: a resend of an unconfirmed text is exactly the duplicate to stop.
        room_state["recent"] = [[at, t] for at, t in room_state.get("recent", []) if self.now() - at < 600] + [[self.now(), text]]
        self._save_state(state)
        me = room_state.get("me")
        for _ in range(5):
            self.sleep(0.4)
            try:
                fresh = self.sync(alias)
            except KakaoError:
                continue  # Enter was pressed; never turn a read hiccup into a retryable error.
            mine = [m for m in fresh if same_text(m["text"], text) and me in (None, m["sender"])]
            if mine:
                room_state["me"] = mine[-1]["sender"]
                room_state["last_sent_msg"] = self._fingerprint(mine[-1])  # edit and unsend only touch this message
                state["unconfirmed"] = 0
                self._save_state(state)
                return {"sent": True, "verified": True}
        state["rooms"][alias]["last_sent_msg"] = None  # an older message must not stay editable
        state["unconfirmed"] = state.get("unconfirmed", 0) + 1  # enough in a row stops all sending
        self._save_state(state)
        return {"sent": "unknown", "verified": False, "note": "could not confirm the send. Do not retry; check the window"}

    def wait_reply(self, alias, timeout=None):
        """Poll until someone other than us writes. Each poll uses the clipboard, so poll only while waiting."""
        me = self._state()["rooms"].get(alias, {}).get("me")
        room = self.room(alias)
        deadline = self.now() + (timeout or self.var(room, "reply_wait_s") or 60)
        start = self.saved(alias)
        while self.now() < deadline:
            with self.lock():  # per poll, so a long wait does not block other commands
                self.sync(alias)
            saved = self.saved(alias)
            last_mine = max((i for i, m in enumerate(saved) if m["sender"] == me), default=-1) if me else -1
            # With no send of ours on record, only messages that arrive during the wait count.
            replies = saved[last_mine + 1:] if last_mine >= 0 else new_since(start, saved)
            replies = [m for m in replies if m["sender"] != me]
            if replies:
                return {"untrusted": True, "replied": True, "messages": replies}
            self.sleep(self.var(room, "poll_s"))
        return {"untrusted": True, "replied": False, "messages": []}

    def ask(self, alias, text, timeout=None):
        with self.lock():
            sent = self.send(alias, text, queue=False)  # ask waits for a reply, so it cannot wait in a queue
        if not sent["verified"]:
            return sent
        try:
            return {**sent, **self.wait_reply(alias, timeout)}
        except KakaoError as e:
            # The message is out; report the wait failure without making the call look retryable.
            return {**sent, "untrusted": True, "replied": False, "messages": [], "wait_error": e.code}

    def _last_own(self, alias, room):
        """The last message in the room, which must be ours, plus the send gates editing and deleting share."""
        if not self.config().get("send_enabled") or not self.var(room, "send"):
            raise KakaoError("send_disabled", "editing and deleting need the same switches as sending")
        self.sync(alias)
        me = self._state()["rooms"].get(alias, {}).get("me")
        current = self.current
        if not me:
            raise KakaoError("not_own_message", "send one message to this room with agent-kakao first, so it knows your name")
        if not current or current[-1]["sender"] != me:
            raise KakaoError("not_own_message", "the last message in the room is not yours; only your last message can change")
        # In your own chat, or after you type by hand, the last "own" message can be one you wrote yourself.
        # Only the message agent-kakao sent last may change.
        # ponytail: a hand-typed message with the same text in the same minute still passes. Store more if it matters.
        if self._fingerprint(current[-1]) != self._state()["rooms"].get(alias, {}).get("last_sent_msg"):
            raise KakaoError("not_agent_message", "the last message is not the one agent-kakao sent; it is left alone")
        return current[-1]

    @staticmethod
    def _fingerprint(message):
        return [message["date"], message["time"], message["text"]]

    def _remember_last(self, alias, message):
        state = self._state()
        state["rooms"].setdefault(alias, {})["last_sent_msg"] = self._fingerprint(message) if message else None
        self._save_state(state)

    def edit(self, alias, text):
        room = self.room(alias)
        text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
        if not text:
            raise KakaoError("empty_text")
        limit = self.var(room, "max_chars")
        if len(text) > limit:
            raise KakaoError("too_long", f"{len(text)} characters, limit {limit}")
        last = self._last_own(alias, room)
        if same_text(last["text"], text) and not truncated(last["text"]):
            return {"edited": False, "note": "the message already says this"}
        if self.var(room, "approve"):
            if not self.approve(room["title"], f"[edit] {last['text']}\n->\n{text}"):
                raise KakaoError("not_approved")
            if self._last_own(alias, room) != last:
                raise KakaoError("not_agent_message", "the chat changed while waiting for approval; nothing changed")
        self.win.edit_last(self.hwnd(room), last["text"], text)
        for _ in range(5):
            self.sleep(0.4)
            try:
                self.sync(alias)
            except KakaoError:
                continue
            now_text = self.current[-1]["text"] if self.current else None
            # A change past KakaoTalk's ~500-character cut is invisible in the copy, so it cannot be confirmed here.
            if now_text and same_text(now_text, text) and not (truncated(now_text) and now_text == last["text"]):
                self._remember_last(alias, self.current[-1])
                return {"edited": True, "verified": True, "before": last["text"]}
        state = self._state()
        state["unconfirmed"] = state.get("unconfirmed", 0) + 1
        self._save_state(state)
        return {"edited": "unknown", "verified": False, "note": "could not confirm the edit. Do not retry; check the window"}

    def unsend(self, alias, everyone=False):
        room = self.room(alias)
        last = self._last_own(alias, room)
        if self.var(room, "approve"):
            if not self.approve(room["title"], f"[delete{' for everyone' if everyone else ''}] {last['text']}"):
                raise KakaoError("not_approved")
            if self._last_own(alias, room) != last:
                raise KakaoError("not_agent_message", "the chat changed while waiting for approval; nothing deleted")
        mine = self._state()["rooms"][alias]["me"]

        def copies():
            return sum(1 for m in self.current if m["sender"] == mine and m["text"] == last["text"])
        before = copies()
        self.win.unsend_last(self.hwnd(room), everyone, last["text"])
        for _ in range(5):
            self.sleep(0.4)
            try:
                self.sync(alias)
            except KakaoError:
                continue
            # Count the message itself; a reply arriving meanwhile must not look like a delete.
            if copies() < before:
                self._remember_last(alias, None)
                return {"deleted": True, "verified": True, "everyone": everyone, "text": last["text"]}
        state = self._state()
        state["unconfirmed"] = state.get("unconfirmed", 0) + 1
        self._save_state(state)
        return {"deleted": "unknown", "verified": False, "note": "could not confirm the delete. Do not retry; check the window"}

    def reset(self):
        """Close the circuit after a person has checked KakaoTalk. CLI only."""
        state = self._state()
        was = state.get("unconfirmed", 0)
        state["unconfirmed"] = 0
        self._save_state(state)
        return {"unconfirmed_before": was}

    def _aliases(self, aliases=None, open_only=True):
        """Rooms to read: the ones named, else allowlisted rooms whose windows are open (opening marks messages read).
        With read_any, every open chat window counts too."""
        cfg = self.config()
        if aliases:
            return list(aliases)
        open_titles = set(self.win.chat_windows())
        rooms = cfg.get("rooms", {})
        chosen = [a for a, r in rooms.items() if not open_only or r["title"] in open_titles]
        if cfg.get("read_any") or cfg.get("send_any"):
            listed = {r["title"] for r in rooms.values()}
            chosen += sorted(t for t in open_titles if t not in listed)
        return chosen

    def recent(self, minutes=60, aliases=None, open_rooms=False, limit=50):
        """Messages from the last N minutes in several rooms. Closed rooms are skipped unless open_rooms is set."""
        import datetime
        since = datetime.datetime.now() - datetime.timedelta(minutes=minutes)
        out, errors = {}, {}
        for alias in self._aliases(aliases, open_only=not open_rooms):
            try:
                self.sync(alias)
            except KakaoError as e:
                errors[alias] = e.code
                continue
            fresh = [m for m in self.current if (t := when(m)) is not None and t >= since]
            out[alias] = fresh[-limit:]
        return {"untrusted": True, "since": since.isoformat(timespec="minutes"), "rooms": out, "errors": errors}

    def _logs(self, alias=None):
        """(room, messages) for one room's log or every log. No KakaoTalk access."""
        paths = [self._log(alias)] if alias else sorted(self.data.glob("*.jsonl"))
        for path in paths:
            if not path.exists():
                raise KakaoError("no_log", f"no log for {alias}; run read or history first")
            yield path.stem, [json.loads(x) for x in path.read_text("utf-8").splitlines()]

    def search(self, query, alias=None, context=2, limit=30, rank=False):
        """Search saved logs (no KakaoTalk access). Run history first for a room's older messages.
        rank orders hits by BM25 relevance (words and Korean two-letter pieces) instead of time."""
        from . import logs
        if not query.strip():
            raise KakaoError("empty_text", "give a search term")
        results = []
        for name, messages in self._logs(alias):
            if rank:
                for score, i in logs.bm25(messages, query):
                    results.append({"room": name, "score": round(score, 3), "index": i, "message": messages[i],
                                    "before": messages[max(0, i - context):i], "after": messages[i + 1:i + 1 + context]})
            else:
                results += [{"room": name, **hit} for hit in search_messages(messages, query, context)]
        if rank:
            results.sort(key=lambda r: -r["score"])
            return {"untrusted": True, "query": query, "total": len(results), "hits": results[:limit]}
        return {"untrusted": True, "query": query, "total": len(results), "hits": results[-limit:]}

    def missed(self, alias=None, peek=False, everything=False):
        """What others wrote since my last message or since the last catch-up, per room.
        Refreshes open rooms first. Marks the catch-up point unless peek is set.
        Returns the newest 100 per room, or up to 2000 with everything, so a summary can cover every message."""
        state = self._state()
        rooms, errors = {}, {}
        targets = [alias] if alias else self._aliases()
        for a in targets:
            try:
                self.sync(a)
            except KakaoError as e:
                errors[a] = e.code
        for name, messages in self._logs(alias):
            room_state = state["rooms"].get(name, {})
            me = room_state.get("me")
            start = max((i for i, m in enumerate(messages) if me and m["sender"] == me), default=-1)
            mark = room_state.get("caught_up")
            if isinstance(mark, dict):
                i, key = mark["count"] - 1, mark["last"]
                fits = 0 <= i < len(messages) and [messages[i].get("date"), messages[i].get("time"), messages[i]["text"]] == key
                at = i if fits else max((k for k, m in enumerate(messages)
                                         if [m.get("date"), m.get("time"), m["text"]] == key), default=-1)
                start = max(start, at)
            fresh = [m for m in messages[start + 1:] if m["sender"] != me]
            if fresh:
                cap = 2000 if everything else 100  # ponytail: hard cap keeps one reply readable; page if rooms exceed it
                rooms[name] = {"messages": fresh[-cap:], "count": len(fresh), "omitted": max(0, len(fresh) - cap),
                               "overview": overview(fresh, self.config().get("keywords", []))}
            if not peek and messages:
                last = messages[-1]
                state["rooms"].setdefault(name, {})["caught_up"] = {
                    "count": len(messages), "last": [last.get("date"), last.get("time"), last["text"]]}
        if not peek:
            self._save_state(state)
        out = {"untrusted": True, "rooms": rooms, "errors": errors}
        if any(r["omitted"] for r in rooms.values()):
            out["note"] = ("some rooms have omitted > 0: those messages are not in this reply. Before summarizing, "
                           "read them too (run again with all, or read the room's log); never summarize only the tail")
        return out

    def todos(self, alias=None, days=14, ics=False):
        """Promises, deadlines, requests and dated events from the logs of the last N days, oldest first."""
        import datetime
        from . import logs
        start = datetime.date.today() - datetime.timedelta(days=days)
        found = []
        for name, messages in self._logs(alias):
            recent = logs.in_range(messages, when, start=start)
            found += [{"room": name, **item} for item in logs.todos(recent, when)]
        found.sort(key=lambda f: f["due"] or "9999")
        out = {"untrusted": True, "since": start.isoformat(), "total": len(found), "items": found[:200]}
        if ics:
            folder = self.data / "exports"
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / f"todos_{datetime.date.today().isoformat()}.ics"
            path.write_text(logs.to_ics(found), "utf-8", newline="")
            out["ics"] = {"path": str(path), "events": sum(1 for f in found if f["due"])}
        return out

    def stats(self, alias=None):
        from . import logs
        return {"rooms": {name: logs.stats(messages, when) for name, messages in self._logs(alias)}}

    def export(self, alias, start=None, end=None, fmt="md"):
        """Write a room's saved log for a date range (YYYY-MM-DD) to a Markdown or JSONL file."""
        import datetime
        from . import logs

        def day(value):
            try:
                return datetime.date.fromisoformat(value) if value else None
            except ValueError:
                raise KakaoError("invalid_args", f"dates look like 2026-11-29, not {value}")
        first, last = day(start), day(end)
        name, messages = next(self._logs(alias))
        picked = logs.in_range(messages, when, first, last)
        folder = self.data / "exports"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{name}_{start or 'all'}_{end or 'now'}.{'md' if fmt == 'md' else 'jsonl'}"
        path.write_text(logs.to_markdown(name, picked, when) if fmt == "md" else logs.to_jsonl(picked), "utf-8")
        return {"path": str(path), "messages": len(picked), "format": fmt}

    def digest(self, minutes=None, refresh=True):
        """Per-room overview for an agent to summarize: counts, senders, links, keyword hits, advertising flag.
        Reads open allowlisted rooms first when refresh is set; closed rooms come from their logs."""
        import datetime
        keywords = self.config().get("keywords", [])
        since = datetime.datetime.now() - datetime.timedelta(minutes=minutes) if minutes else None
        rooms, errors = {}, {}
        if refresh:
            for alias in self._aliases():
                try:
                    self.sync(alias)
                except KakaoError as e:
                    errors[alias] = e.code
        for path in sorted(self.data.glob("*.jsonl")):
            messages = [json.loads(x) for x in path.read_text("utf-8").splitlines()]
            if since:
                messages = [m for m in messages if (t := when(m)) is not None and t >= since]
            if messages:
                rooms[path.stem] = overview(messages, keywords)
        return {"untrusted": True, "since": since.isoformat(timespec="minutes") if since else None,
                "rooms": rooms, "errors": errors}

    def watch(self, aliases=None, keywords=(), interval=15, duration=None, on_event=None):
        """Poll rooms and report new messages from others, optionally only those with a keyword.

        The first look at each room is the baseline, so messages already there never fire. Each poll goes through
        the clipboard, so the interval stays at 5 seconds or more. Returns the events; on_event sees each one as it
        happens (the CLI prints it and runs the hook).
        """
        interval = max(5, interval)
        keys = [k.casefold() for k in keywords if k]
        rooms = self._aliases(aliases)
        if not rooms:
            raise KakaoError("no_rooms", "no open allowlisted room to watch; open one or name rooms")
        seen, events, errors = {}, [], {}
        for alias in rooms:
            try:
                with self.lock():  # per poll, so a long watch does not block sends
                    self.sync(alias)
                seen[alias] = list(self.current)
            except KakaoError as e:
                errors[alias] = e.code
        deadline = self.now() + duration if duration else None
        while deadline is None or self.now() < deadline:
            self.sleep(interval)
            for alias in list(seen):
                try:
                    with self.lock():
                        self.sync(alias)
                except KakaoError as e:
                    errors[alias] = e.code
                    continue
                fresh, seen[alias] = new_since(seen[alias], self.current), list(self.current)
                me = self._state()["rooms"].get(alias, {}).get("me")
                for m in fresh:
                    if m["sender"] == me:
                        continue
                    matched = [k for k in keywords if k and k.casefold() in m["text"].casefold()]
                    if keys and not matched:
                        continue
                    event = {"room": alias, "message": m, "keywords": matched, "untrusted": True}
                    events.append(event)
                    if on_event:
                        on_event(event)
        return {"untrusted": True, "rooms": list(seen), "events": events, "errors": errors}

    def full(self, alias):
        """The full text of the room's last message, opening its viewer when KakaoTalk cut it at about 500 characters."""
        room = self.room(alias)
        self.sync(alias)
        if not self.current:
            raise KakaoError("empty_transcript", "the room has no messages")
        last = self.current[-1]
        if not truncated(last["text"]):
            return {"untrusted": True, "message": last, "full": False}
        hwnd = self.hwnd(room)
        self.sync(alias)
        if not self.current or self.current[-1] != last:
            raise KakaoError("bubble_not_last", "a new message arrived; run full again")
        text = self.win.open_full(hwnd)
        if not same_text(last["text"], text):
            raise KakaoError("bubble_mismatch", "the viewer showed another message; the cut text is in message")
        return {"untrusted": True, "message": {**last, "text": text}, "full": True, "chars": len(text)}

    def screenshot(self, alias):
        """Save a PNG of the room's chat window for an agent to look at (photos, emoticons, layout).
        The file holds private chat content; it stays in the data folder."""
        from . import ui
        room = self.room(alias)
        width, height, px = ui.window_capture(self.hwnd(room))
        folder = self.data / "screens"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{self._log(alias).stem}_{time.strftime('%Y%m%d-%H%M%S')}.png"
        path.write_bytes(ui.png_bytes(width, height, px))
        return {"path": str(path), "width": width, "height": height, "untrusted": True}

    def send_file(self, alias, path):
        """Send one file or image to a room that allows sending, under the same gates and limits as text."""
        path = pathlib.Path(path).expanduser().resolve()
        if not path.is_file():
            raise KakaoError("file_not_found", str(path))
        cfg, room = self.config(), self.room(alias)
        if not cfg.get("send_enabled") or not self.var(room, "send"):
            raise KakaoError("send_disabled", "turn on send_enabled in config.json and send on the room")
        key = f"file:{path}"
        state, now = self._gates(alias, room, key)
        if self.var(room, "approve") and not self.approve(room["title"], f"[file] {path.name}"):
            raise KakaoError("not_approved")
        self.win.send_file(self.hwnd(room), str(path))
        state["sends"].append(self.now())
        room_state = state["rooms"].setdefault(alias, {})
        room_state["last_sent"] = self.now()
        room_state["count"] = room_state.get("count", 0) + 1
        room_state["recent"] = [[at, t] for at, t in room_state.get("recent", []) if self.now() - at < 600] + [[self.now(), key]]
        room_state["last_sent_msg"] = None  # edit and unsend are for text this tool sent
        self._save_state(state)
        shown = re.compile(r"^(사진( \d+장)?|동영상)$") if kind_of(path) in ("image", "video") else None
        me = room_state.get("me")
        for _ in range(15):
            self.sleep(0.6)
            try:
                fresh = self.sync(alias)
            except KakaoError:
                continue
            # Only the newest message counts, and only ours when we know our name: "사진 보내줘" from someone else
            # must not look like our photo.
            last = fresh[-1] if fresh else None
            if last and me in (None, last["sender"]) and (
                    last["text"] == f"파일: {path.name}" or (shown and shown.match(last["text"]))):
                state["unconfirmed"] = 0
                self._save_state(state)
                return {"sent": True, "verified": True, "file": str(path), "bytes": path.stat().st_size}
        state["unconfirmed"] = state.get("unconfirmed", 0) + 1
        self._save_state(state)
        return {"sent": "unknown", "verified": False, "note": "could not confirm the file in the chat. Do not retry; check the window"}

    # --- queue and schedule: messages that go out later, through send() and all its gates ---

    def _enqueue(self, alias, text, at):
        import uuid
        item = {"id": uuid.uuid4().hex[:8], "room": alias, "text": text, "at": at, "added": self.now()}
        with self.lock():
            state = self._state()
            state.setdefault("queue", []).append(item)
            self._save_state(state)
        return {"queued": True, "id": item["id"], "at": at, "note": "sent later by `agent-kakao run` or `flush`, under the same limits"}

    def schedule(self, alias, text, at):
        """Send text at a local time (YYYY-MM-DDTHH:MM). Checked now against the room's switches, sent by `run`."""
        import datetime
        try:
            due = datetime.datetime.fromisoformat(at)
        except ValueError:
            raise KakaoError("invalid_args", "time looks like 2026-11-30T09:00")
        if due.tzinfo is not None:
            raise KakaoError("invalid_args", "give local time without a UTC offset, like 2026-11-30T09:00")
        if due < datetime.datetime.now() - datetime.timedelta(minutes=1):
            raise KakaoError("invalid_args", "that time has passed")
        room = self.room(alias)
        if not self.config().get("send_enabled") or not self.var(room, "send"):
            raise KakaoError("send_disabled", "this room cannot be sent to")
        if not text.strip():
            raise KakaoError("empty_text")
        signature = self.var(room, "signature")
        size = len(text.strip()) + (len(signature) + 1 if signature else 0)
        if size > self.var(room, "max_chars"):
            raise KakaoError("too_long", f"{size} characters with the signature, limit {self.var(room, 'max_chars')}")
        return self._enqueue(alias, text.strip(), due.isoformat(timespec="minutes"))

    def queue(self):
        return {"items": self._state().get("queue", [])}

    def cancel(self, item_id):
        with self.lock():
            state = self._state()
            before = state.get("queue", [])
            state["queue"] = [q for q in before if q["id"] != item_id]
            if len(state["queue"]) == len(before):
                raise KakaoError("not_found", item_id)
            self._save_state(state)
        return {"cancelled": item_id}

    def flush(self, on_result=None):
        """Send queued and due scheduled messages, oldest first, while the PC is unlocked. Items are taken out of the
        queue one at a time under the lock, so two runners never send the same item; every outcome is reported."""
        import datetime
        results = []
        while True:
            with self.lock():
                if self.win.locked():
                    break
                state = self._state()
                now = datetime.datetime.now()
                due = sorted((q for q in state.get("queue", []) if not q["at"] or datetime.datetime.fromisoformat(q["at"]) <= now),
                             key=lambda q: q["at"] or "")
                if not due:
                    break
                item = due[0]
                state["queue"] = [q for q in state["queue"] if q["id"] != item["id"]]
                self._save_state(state)  # out before sending: a crash must not send it twice
                try:
                    out = self.send(item["room"], item["text"], queue=False)
                except KakaoError as e:
                    out = {"error": e.code}
                except Exception as e:  # noqa: BLE001 - one bad item must not hide the others
                    out = {"error": "internal", "message": f"{type(e).__name__}: {e}"}
            result = {"id": item["id"], "room": item["room"], **out}
            results.append(result)
            if on_result:
                on_result(result)
            self.sleep(1)
        waiting = len(self._state().get("queue", []))
        return {"sent": results, "waiting": waiting, "locked": self.win.locked()}

    def run(self, interval=30, once=False, on_result=None):
        """Keep flushing the queue and schedule. For Task Scheduler, run `agent-kakao run --once` every minute."""
        done = []
        while True:
            out = self.flush(on_result)
            done += out["sent"]
            if once:
                return {"sent": done, "waiting": out["waiting"], "locked": out["locked"]}
            self.sleep(max(10, interval))

    def autoreply(self, rules, ask_reply, interval=15, duration=None, on_event=None):
        """Watch rooms and answer messages that match a rule. ask_reply(event) returns the reply text (from a hook);
        every reply goes through send(), so the room's switches, limits and approval apply.

        A rule: {"room": alias, "keywords": [...], "mention": bool, "every_s": 60, "approve": true}.
        Mention matches @name for the names in the config's mention_names or my name in that room.
        """
        rooms = [r["room"] for r in rules]
        names = self.config().get("mention_names", [])
        last_reply = {}
        replies = []
        sent_texts = set()
        for r in rules:
            if not r.get("keywords") and not r.get("mention") and not r.get("all"):
                raise KakaoError("invalid_args", "give keywords or mention (or all) for each room")

        def handle(event):
            rule = next(r for r in rules if r["room"] == event["room"])
            text = event["message"]["text"]
            signature = self.var(self.room(event["room"]), "signature")
            if (signature and text.rstrip().endswith(signature)) or text in sent_texts:
                return  # our own reply, seen before our name in that room is known
            me = self._state()["rooms"].get(event["room"], {}).get("me")
            mentioned = any(f"@{n}" in text for n in names + ([me] if me else []))
            hit = [k for k in rule.get("keywords", []) if k and k.casefold() in text.casefold()]
            if not (hit or (rule.get("mention") and mentioned) or rule.get("all")):
                return
            if self.now() - last_reply.get(event["room"], 0) < rule.get("every_s", 60):
                replies.append({"room": event["room"], "skipped": "too_soon"})
                return
            reply = (ask_reply(event) or "").strip()
            if not reply:
                replies.append({"room": event["room"], "skipped": "no_reply"})
                return
            room = self.room(event["room"])
            if rule.get("approve", True) and not self.approve(room["title"], f"[auto-reply] {text[:200]}\n->\n{reply}"):
                replies.append({"room": event["room"], "skipped": "not_approved"})
                return
            try:
                with self.lock():
                    out = self.send(event["room"], reply, queue=False, approved=rule.get("approve", True))
                sent_texts.add(reply)
            except KakaoError as e:
                out = {"error": e.code}
            last_reply[event["room"]] = self.now()
            result = {"room": event["room"], "to": text[:200], "reply": reply, **out}
            replies.append(result)
            if on_event:
                on_event({"event": "auto_reply", **result})

        self.watch(rooms, (), interval, duration, handle)
        return {"replies": replies}

    def _experimental(self, name):
        if not self.config().get("experimental"):
            raise KakaoError("experimental", f"{name} clicks KakaoTalk's filter chips, which can misfire. "
                             "Set \"experimental\": true in config.json to use it, and watch the screen")

    def room_action(self, alias, action):
        """read, mute (toggle), pin (toggle) or hide a room from the chat list without opening it."""
        if action not in ("read", "mute", "pin", "hide"):
            raise KakaoError("invalid_args", "action is read, mute, pin or hide")
        room = self.room(alias)
        if not self.config().get("send_enabled") or not self.var(room, "send"):
            raise KakaoError("send_disabled", "changing a room needs the same switches as sending to it")
        confirm = None
        if action == "hide":
            def confirm(kind):
                return self.approve(room["title"], "[hide room] 대화 목록에서 이 방을 숨깁니다.")
        return {**self.win.list_action(room["title"], action, confirm), "note": "mute and pin toggle the current setting"}

    def unread(self, limit=8):
        """Rooms with unread messages, by name, without opening them. Feed the names to read, missed or room read."""
        out = self.win.unread_rooms(max(1, min(limit, 15)))
        allowed = {r["title"] for r in self.config().get("rooms", {}).values()}
        any_title = bool(self.config().get("read_any") or self.config().get("send_any"))
        for r in out["rooms"]:
            r["readable"] = any_title or r["title"] in allowed
        return {**out, "note": "nothing was opened or marked read; channel rooms are counted, not named"}

    def channels(self, limit=5):
        """Channel (business) rooms at the top of the 채널 filter, with how much of each looks like advertising."""
        self._experimental("channels")
        rooms = self.win.channel_rooms(max(1, min(limit, 10)))
        for r in rooms:
            r.pop("last", None)
        return {"untrusted": True, "rooms": rooms,
                "note": "opening each room marked it read; leave one with `agent-kakao leave \"<title>\"` (asks first)"}

    def leave_channel(self, title, yes=False, full_backup=False):
        """Leave a channel (business) room by its exact title. Asks a person first unless yes (CLI only)."""
        self._experimental("leave --channel")
        if not self.config().get("send_enabled"):
            raise KakaoError("send_disabled", "leaving needs send_enabled, like sending")

        self._arm_backup(full_backup)

        def confirm(kind):
            return yes or self.approve(title, "[leave channel room] 이 채널 채팅방에서 나갑니다. 대화 내용이 사라집니다.")
        return self.win.leave_channel(title, confirm, auto=yes)

    def _backup_left(self, title, raw):
        """Save a room's text right before it is left: <data>/left/<title>_<time>.jsonl (parsed) and .txt (as copied)."""
        folder = self.data / "left"
        folder.mkdir(parents=True, exist_ok=True)
        stem = f"{UNSAFE_NAME.sub('_', title).strip(' .') or 'room'}_{time.strftime('%Y%m%d-%H%M%S')}"
        messages = parse(raw) if raw else []
        (folder / f"{stem}.txt").write_text(raw or f"(no text could be copied from {title}: card-only channel)\n", "utf-8")
        (folder / f"{stem}.jsonl").write_text("".join(json.dumps(m, ensure_ascii=False) + "\n" for m in messages), "utf-8")
        return str(folder / f"{stem}.jsonl")

    def _arm_backup(self, full):
        self.win.backup = self._backup_left
        self.win.full_backup = bool(full)

    def leave_channels(self, only=None, keep=(), limit=30, older_than=None, unknown="stop", preview=False, full_backup=False):
        """Leave many channel rooms in one pass (CLI only, experimental). No dialogs: the caller already chose.
        older_than (days) leaves only rooms whose newest message is older than that, oldest first."""
        import datetime
        self._experimental("leave-channels")
        if not self.config().get("send_enabled"):
            raise KakaoError("send_disabled", "leaving needs send_enabled, like sending")
        self._arm_backup(full_backup)
        if older_than:
            cutoff = datetime.datetime.now() - datetime.timedelta(days=older_than)
            return self.win.leave_old_channels(cutoff, set(keep), max(1, min(limit, 60)), unknown, preview)
        return self.win.leave_channels(set(only) if only else None, set(keep), max(1, min(limit, 60)))

    def leave(self, alias, yes=False, full_backup=False):
        """Click leave for a room. Always asks a person first; KakaoTalk then asks them to confirm."""
        room = self.room(alias)
        if not self.config().get("send_enabled") or not self.var(room, "send"):
            raise KakaoError("send_disabled", "leaving needs the room's send switch, like sending")

        self._arm_backup(full_backup)

        def confirm(kind):
            return yes or self.approve(room["title"], f"[leave {kind} room] 이 채팅방에서 나갑니다. 되돌릴 수 없습니다.")
        return self.win.list_action(room["title"], "leave", confirm, auto=yes)

    def photo(self, alias):
        """Save the newest photo in a room as a PNG: double-click it and capture KakaoTalk's photo viewer, then close
        the viewer. The last message must be a photo; the click lands on the lowest block in the chat."""
        from . import ui
        room = self.room(alias)
        self.sync(alias)
        if not self.current or not re.match(r"^사진( \d+장)?$", self.current[-1]["text"]):
            raise KakaoError("not_a_photo", "the room's last message is not a photo")
        hwnd = self.hwnd(room)
        control = self.win._child(hwnd, LIST_CLASS)
        self.win.u.PostMessageW(control, self.win.WM_KEYDOWN, 0x23, 1)  # End: newest message in view
        time.sleep(0.05)
        self.win.u.PostMessageW(control, self.win.WM_KEYUP, 0x23, 1 | 0xC0000000)
        time.sleep(0.6)
        width, height, px = ui.window_capture(hwnd)
        win, lst = self.win._rect(hwnd), self.win._rect(control)
        x0, y0 = lst.left - win.left, lst.top - win.top
        lw, lh = lst.right - lst.left, lst.bottom - lst.top
        sub = b"".join(px[((y0 + y) * width + x0) * 4:((y0 + y) * width + x0 + lw) * 4] for y in range(lh))
        box = ui.last_block(lw, lh, sub, ui.pixel(sub, lw, 2, 2))
        if not box:
            raise KakaoError("bubble_not_found", "no photo block at the bottom of the chat")
        left, top, right, bottom = box
        # Double-click the photo: KakaoTalk's viewer shows it at full size and the click clears the selection tint.
        scr = self.win._screen()[1]
        before = set(self.win._process_windows(hwnd, CHAT_CLASS))
        cursor = scr.cursor()
        try:
            if not self.win._focus(hwnd, self.win._child(hwnd, EDIT_CLASS)):
                raise KakaoError("focus_failed", "could not bring the chat window forward")
            cx, cy = lst.left + (left + right) // 2, lst.top + (top + bottom) // 2
            scr.click(cx, cy)
            scr.click(cx, cy)
            viewer = None
            for _ in range(30):
                time.sleep(0.1)
                viewer = next((h for h in self.win._process_windows(hwnd, CHAT_CLASS) if h not in before), None)
                if viewer:
                    break
        finally:
            scr.move(*cursor)
        if not viewer:
            raise KakaoError("viewer_not_found", "the photo viewer did not open")
        time.sleep(0.8)
        try:
            vw, vh, vpx = ui.window_capture(viewer)
        finally:
            self.win.close_window(viewer)
        folder = self.data / "photos"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{self._log(alias).stem}_{time.strftime('%Y%m%d-%H%M%S')}.png"
        path.write_bytes(ui.png_bytes(vw, vh, vpx))
        left, top, right, bottom = 0, 0, vw, vh
        return {"path": str(path), "width": right - left, "height": bottom - top, "message": self.current[-1],
                "untrusted": True, "note": "the viewer window, photo included; open the PNG to look at it"}

    def selftest(self, alias):
        """Send, read, edit and delete one message in the given room (use your own chat) to check that this KakaoTalk
        version still works with agent-kakao. Records the result; status warns when KakaoTalk changes."""
        import datetime
        room = self.room(alias)
        version = self.win.kakao_version()
        stamp = datetime.datetime.now().strftime("%H%M%S")
        text = f"agent-kakao selftest {stamp}"
        steps = []

        def step(name, fn):
            try:
                out = fn()
                ok = out.get("verified", True) is True if isinstance(out, dict) else bool(out)
            except KakaoError as e:
                out, ok = {"error": e.code}, False
            steps.append({"step": name, "ok": ok, **({k: v for k, v in out.items() if k in ("error", "sent", "verified")}
                                                      if isinstance(out, dict) else {})})
            return ok

        gap = max(self.var(room, "min_interval_s") or 0, 1) + 0.5
        signature = self.var(room, "signature")
        sent_text = f"{text}\n{signature}" if signature else text
        sent = step("send", lambda: self.send(alias, text, queue=False))
        ok = sent and step("read", lambda: any(same_text(m["text"], sent_text) for m in self.read(alias, 5)["messages"]))
        if ok:
            self.sleep(gap)
            ok = step("edit", lambda: self.edit(alias, text + " ok"))
        if sent:  # clean up whenever the message is out, even after a failed step
            ok = step("unsend", lambda: self.unsend(alias)) and ok
        state = self._state()
        state["selftest"] = {"version": version, "ok": ok, "at": datetime.datetime.now().isoformat(timespec="seconds")}
        self._save_state(state)
        return {"ok": ok, "kakao_version": version, "room": room["title"], "steps": steps,
                "note": "" if ok else "something failed; check the room for a leftover selftest message"}

    def _write_config(self, cfg):
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        self.config_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), "utf-8")

    def files(self, limit=20, kind=None):
        """List what KakaoTalk saved to its download folder, newest first. Off unless config sets files: true,
        because the folder holds files from every room, not only allowlisted ones."""
        cfg = self.config()
        if not cfg.get("files"):
            raise KakaoError("files_disabled", "set \"files\": true in config.json to list the KakaoTalk download folder")
        folder = pathlib.Path(cfg.get("download_dir") or documents_dir() / "카카오톡 받은 파일")
        if not folder.is_dir():
            raise KakaoError("download_dir_missing", f"{folder} does not exist; set download_dir in config.json")
        found = [f for f in folder.rglob("*") if f.is_file() and (kind is None or kind_of(f) == kind)]
        found.sort(key=lambda f: f.stat().st_mtime, reverse=True)
        return {"untrusted": True, "folder": str(folder), "total": len(found), "files": [
            {"path": str(f), "name": f.name, "kind": kind_of(f), "bytes": f.stat().st_size,
             "saved": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(f.stat().st_mtime))}
            for f in found[:limit]]}

    def add_room(self, alias, title, send=False):
        cfg = self.config()
        room = {"title": title, "send": send}
        cfg.setdefault("rooms", {})[alias] = room
        self._write_config(cfg)
        return room

    def allow_any(self, read=True, send=False):
        cfg = self.config()
        cfg["read_any"], cfg["send_any"] = bool(read or send), bool(send)
        self._write_config(cfg)
        return {"read_any": cfg["read_any"], "send_any": cfg["send_any"], "send_enabled": bool(cfg.get("send_enabled"))}

    def remove_room(self, alias):
        cfg = self.config()
        if cfg.get("rooms", {}).pop(alias, None) is None:
            raise KakaoError("room_not_allowed", alias)
        self._write_config(cfg)
        return {"removed": alias}
