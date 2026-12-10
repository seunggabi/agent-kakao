"""KakaoTalk for Windows automation: windows, clipboard, keys, clicks and pixel checks. Knows nothing of allowlists or limits."""
import contextlib
import ctypes
import os
import pathlib
import re
import time
import uuid
from ctypes import wintypes as w
from ..errors import KakaoError
from ..messages import PROMO_WORDS, overview, parse, same_text, when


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
# KakaoTalk's own save of a chat (Ctrl+S, export_all). Seen on 26.10.0.5364: the dialog opened in 0.5 to 4 s, the
# file was whole 0.4 s after Save, and a 300x227 progress window stays until closed.
SAVE_NAME_ID, SAVE_TRIES, SAVE_WAIT_S, FOCUS_TRIES = 1001, 3, 6, 5
EXPORT_TIMEOUT_S, EXPORT_STABLE_S, EXPORT_PREFIX = 120, 1.0, "agent-kakao-export-"
PROGRESS_SIZE = ((250, 360), (180, 280))  # (width, height) ranges of the progress window
APPROVE_TIMEOUT_MS = 120_000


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

    def _focus_failed(self, detail):
        """The error for a window that did not take (or keep) the foreground. A locked session (or the secure desktop)
        refuses the foreground to every window, so it is told apart as screen_locked (wait and run again once unlocked).
        The lock check fails open: if it cannot run, the error stays focus_failed."""
        try:
            locked = self.locked()
        except Exception:  # fail open: a broken lock check never turns a normal focus_failed into a wait
            locked = False
        if locked:
            return KakaoError("screen_locked", "the Windows session is locked (or the secure desktop is up), so "
                              f"KakaoTalk cannot come to the front: unlock it, then run it again; nothing was sent or "
                              f"changed ({detail})")
        return KakaoError("focus_failed", detail)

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
        self.last_load = {"stop_reason": "limit"}  # why loading stopped, for Bridge; never proof the history is whole
        for _ in range(HISTORY_MAX_ROUNDS):
            for _ in range(10):
                self.u.SendMessageW(control, 0x020A, 120 << 16, point)
                time.sleep(0.02)
            time.sleep(0.4)
            longer = self.read_raw(hwnd)
            stable = stable + 1 if len(longer) <= len(raw) else 0
            raw = max(raw, longer, key=len)
            if stable >= HISTORY_STABLE_ROUNDS:
                self.last_load = {"stop_reason": "no_new_rows"}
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
                raise self._focus_failed("could not bring KakaoTalk's main window forward; nothing opened")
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
                raise self._focus_failed("could not focus the input box; stopped so keys do not go to another window")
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
        from .. import ui  # Windows-only GDI helpers, loaded on first use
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
            raise self._focus_failed("could not bring the chat window forward")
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
            raise self._focus_failed("the chat window lost the foreground; no click was made")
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
                raise self._focus_failed("lost focus before typing; nothing changed")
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
            raise self._focus_failed("could not bring the chat window forward")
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
                raise self._focus_failed("the chat window lost the foreground; no click was made")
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
        from .. import ui
        edit = self.check_input(hwnd)
        previous_window = self.u.GetForegroundWindow()
        try:
            if not self._focus(hwnd, edit):
                raise self._focus_failed("could not focus the input box; nothing sent")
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
                if set(self._process_windows(hwnd, "#32770")) - pickers_before:
                    continue  # still the picker, or its own error box; one left open elsewhere does not count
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
                raise self._focus_failed("could not focus the send dialog; nothing sent")
            self._tap(self.VK_RETURN)  # the dialog's only button: "send N files"
            time.sleep(0.5)
        finally:
            if previous_window and previous_window != hwnd:
                self.u.SetForegroundWindow(previous_window)

    def export_all(self, hwnd, folder):
        """The room's whole history through KakaoTalk's own save (Ctrl+S): the same text a copy gives, after a header
        line. It is saved to a new file of its own in folder, read, then deleted; nothing else in folder is touched.
        Only a save dialog this chat window owns and this call opened is used, and the progress window the save
        leaves is closed (WM_CLOSE), never pressed."""
        edit = self.check_input(hwnd)
        previous_window = self.u.GetForegroundWindow()
        target = pathlib.Path(folder) / f"{EXPORT_PREFIX}{uuid.uuid4().hex}.txt"
        dialog = progress = None
        ours = False  # only a file this call asked KakaoTalk to write is ever deleted
        before = set(self._process_windows(hwnd, "#32770"))

        def alive(h):
            return h and self.u.IsWindow(h) and self.u.IsWindowVisible(h)

        def new_dialogs():  # owned by this chat window and opened since this call began; one elsewhere saves another room
            return [d for d in self._process_windows(hwnd, "#32770") if d not in before and self._owner(d) == hwnd]

        def size():
            try:
                return target.stat().st_size
            except OSError:
                return -1

        def is_progress(h):  # the save's own window: owned by this chat, about the size it was seen at
            rect = self._rect(h)
            (w_lo, w_hi), (h_lo, h_hi) = PROGRESS_SIZE
            return (h != hwnd and self._owner(h) == hwnd and w_lo <= rect.right - rect.left <= w_hi
                    and h_lo <= rect.bottom - rect.top <= h_hi)
        try:
            for _ in range(FOCUS_TRIES):
                if self._focus(hwnd, edit):
                    break
                time.sleep(0.5)
            else:
                raise self._focus_failed("could not focus the chat window; nothing saved")
            for _ in range(SAVE_TRIES):
                dialog = next(iter(new_dialogs()), None)  # the last press's dialog, a moment late
                if dialog:
                    break
                if self.u.GetForegroundWindow() != hwnd:  # every press goes to the chat window, checked just before
                    raise self._focus_failed("the chat window lost the foreground; nothing saved")
                self.u.keybd_event(self.VK_CONTROL, 0, 0, 0)
                self._tap(ord("S"))
                self.u.keybd_event(self.VK_CONTROL, 0, 2, 0)
                deadline = time.time() + SAVE_WAIT_S
                while not dialog and time.time() < deadline:
                    time.sleep(0.1)
                    dialog = next(iter(new_dialogs()), None)
                if dialog:
                    break
            if not dialog:
                raise KakaoError("save_dialog_not_found", "KakaoTalk did not open its save dialog; nothing saved")
            time.sleep(0.6)
            name = next((k for k in self._children(dialog) if self._text(self.u.GetClassNameW, k) == "Edit"
                         and self.u.GetDlgCtrlID(k) == SAVE_NAME_ID and self.u.IsWindowVisible(k)), None)
            save = next((k for k in self._children(dialog)
                         if self._text(self.u.GetClassNameW, k) == "Button" and self.u.GetDlgCtrlID(k) == 1), None)
            buf = ctypes.create_unicode_buffer(str(target))
            if name:
                self.u.SendMessageW(name, self.WM_SETTEXT, 0, ctypes.addressof(buf))
            if not name or not save or self._control_text(name) != str(target) or target.exists():
                raise KakaoError("save_dialog_unexpected", "could not type a new file name into the save dialog; "
                                 "nothing saved")
            others = set(self._process_windows(hwnd, CHAT_CLASS))
            ours = True
            self.u.SendMessageW(save, 0x00F5, 0, 0)  # BM_CLICK
            deadline, last, since = time.time() + EXPORT_TIMEOUT_S, -1, time.time()
            while True:
                time.sleep(0.1)
                if progress is None:
                    progress = next((h for h in self._process_windows(hwnd, CHAT_CLASS)
                                     if h not in others and is_progress(h)), None)
                now = size()
                if now != last:
                    last, since = now, time.time()
                elif last > 0 and time.time() - since >= EXPORT_STABLE_S and not alive(dialog):
                    break
                if time.time() > deadline:
                    raise KakaoError("export_timeout", f"KakaoTalk's save did not finish in {EXPORT_TIMEOUT_S}s")
            try:
                text = target.read_bytes().decode("utf-8-sig")
            except (OSError, UnicodeDecodeError):
                raise KakaoError("export_unreadable", "KakaoTalk's saved chat could not be read as UTF-8 text") from None
            self.last_load = {"stop_reason": "exported"}  # why loading stopped, as read_all reports it
            return text
        finally:
            for d in {dialog, *new_dialogs()}:  # a slow press can open a second one after ours
                if alive(d):
                    self.u.PostMessageW(d, 0x0111, 2, 0)  # IDCANCEL, only dialogs this call's presses opened
            if alive(progress):
                self.u.PostMessageW(progress, 0x0010, 0, 0)  # WM_CLOSE: its buttons open a folder or confirm
            if ours:
                with contextlib.suppress(OSError):
                    target.unlink(missing_ok=True)
            if previous_window and previous_window != hwnd:
                self.u.SetForegroundWindow(previous_window)

    # --- chat list right-click menu: read, mute, pin, hide, leave without opening the room ---

    def _list_menu(self, main, row_y):
        """Right-click a chat-list row and return (layout, groups in screen coordinates) or raise."""
        ui, scr = self._screen()
        if not self._bring(main):
            raise self._focus_failed("the KakaoTalk window lost the foreground; no click was made")
        handle = self._visible_child(main, LIST_CLASS, ROOM_LIST_ID)  # after _bring: a restored window shows it again
        if not handle:  # an empty rect would put the right-click at the screen's top-left corner
            raise KakaoError("chat_tab_unavailable", "the chat list is not showing; no click was made")
        lst = self._rect(handle)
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
                raise self._focus_failed("KakaoTalk's main window is not in front; no chip was clicked")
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
                raise self._focus_failed("KakaoTalk's main window is not in front; no chip was clicked")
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
        if not 0 <= index < len(found):  # a chip remembered from a longer row; IndexError would escape the cleanup
            raise KakaoError("chips_not_found", "that filter chip is not visible")
        left, right, _ = found[index]
        if any(max(ui.pixel(px, width, x, 0)) < 60 for x in range(left + 8, left + 20)):
            return left, right  # already selected; clicking again would turn it off
        if self.u.GetForegroundWindow() != main:
            raise self._focus_failed("KakaoTalk's main window is not in front; no chip was clicked")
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
                    reset = self._reset_all_chip(main)  # back to 전체
                except KakaoError:
                    reset = False
            scr.move(*cursor)
        return {"rooms": rooms, "channels": channels, "other_rows": others, "unnamed": unnamed, "filter_reset": reset}

    def _prove_unread_filter(self, main, bounds):
        """The selected chip must carry a count badge (안읽음 shows the unread total); otherwise stop before any row."""
        ui, scr = self._screen()
        if self.u.GetForegroundWindow() != main:
            raise self._focus_failed("KakaoTalk's main window is not in front; nothing opened")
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
        """Back to the filter the person had: 전체, or the chip at index once the row is at its start. Never raises: it
        runs in finally blocks after rooms may already be left, and an error there would hide that result."""
        try:
            if not self._reset_all_chip(main):
                return False
            if index:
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
        results, kept, stopped = [], [], None
        try:
            self._select_channel_chip(main)
            self._prove_channel_filter(main)
            time.sleep(0.5)
            row = 0
            try:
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
            except KakaoError as e:
                stopped = f"error:{e.code}"  # rooms already left stay in the result
        finally:
            restored = self._restore_chip(main, had) if self.u.IsWindowVisible(main) else False
            scr.move(*cursor)
        return {"left": [r["room"] for r in results if r["left"]], "failed": [r for r in results if not r["left"]],
                "backups": [r["backup"] for r in results if r.get("backup")], "kept": kept, "stopped": stopped,
                "filter_restored": restored}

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

    def newest_photo(self, hwnd):
        """Open the lowest block in a chat (the newest photo) in KakaoTalk's viewer and capture the viewer.
        Returns (width, height, bgra). The viewer is closed again; the mouse goes back where it was."""
        from .. import ui
        control = self._child(hwnd, LIST_CLASS)
        self.u.PostMessageW(control, self.WM_KEYDOWN, 0x23, 1)  # End: newest message in view
        time.sleep(0.05)
        self.u.PostMessageW(control, self.WM_KEYUP, 0x23, 1 | 0xC0000000)
        time.sleep(0.6)
        width, height, px = ui.window_capture(hwnd)
        win, lst = self._rect(hwnd), self._rect(control)
        x0, y0 = lst.left - win.left, lst.top - win.top
        lw, lh = lst.right - lst.left, lst.bottom - lst.top
        sub = b"".join(px[((y0 + y) * width + x0) * 4:((y0 + y) * width + x0 + lw) * 4] for y in range(lh))
        box = ui.last_block(lw, lh, sub, ui.pixel(sub, lw, 2, 2))
        if not box:
            raise KakaoError("bubble_not_found", "no photo block at the bottom of the chat")
        left, top, right, bottom = box
        # Double-click the photo: KakaoTalk's viewer shows it at full size and the click clears the selection tint.
        scr = self._screen()[1]
        before = set(self._process_windows(hwnd, CHAT_CLASS))
        cursor = scr.cursor()
        try:
            if not self._focus(hwnd, self._child(hwnd, EDIT_CLASS)):
                raise self._focus_failed("could not bring the chat window forward")
            cx, cy = lst.left + (left + right) // 2, lst.top + (top + bottom) // 2
            scr.click(cx, cy)
            scr.click(cx, cy)
            viewer = None
            for _ in range(30):
                time.sleep(0.1)
                viewer = next((h for h in self._process_windows(hwnd, CHAT_CLASS) if h not in before), None)
                if viewer:
                    break
        finally:
            scr.move(*cursor)
        if not viewer:
            raise KakaoError("viewer_not_found", "the photo viewer did not open")
        time.sleep(0.8)
        try:
            return ui.window_capture(viewer)
        finally:
            self.close_window(viewer)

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

    # The member list and chat-list folders are read through macOS accessibility; the Windows client exposes neither
    # to Win32 (owner-drawn lists, no text). Not implemented yet.
    member_list_supported = False  # Bridge checks this before opening the room

    def member_list(self, hwnd):
        raise KakaoError("member_list_unsupported", "the member list is read on macOS only for now")

    def room_folders(self):
        raise KakaoError("folder_unsupported", "chat-list folders are read on macOS only for now")

    def folder_rooms(self, folder, limit, unread_only=False):
        raise KakaoError("folder_unsupported", "chat-list folders are read on macOS only for now")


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
