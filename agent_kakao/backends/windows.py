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
EDIT_CLASSES = ("RICHEDIT50W", "Edit")  # 26.11 renamed the search/input edit class to plain Edit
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
EXPORT_TIMEOUT_S, EXPORT_STABLE_S, EXPORT_NO_FILE_S, EXPORT_PREFIX = 120, 1.0, 10, "agent-kakao-export-"
PROGRESS_SIZE = ((250, 360), (180, 280))  # (width, height) ranges of the progress window
APPROVE_TIMEOUT_MS = 120_000
SEND_TIMEOUT_MS = 15_000  # a slow PC may take seconds to open a room; a window that answers takes milliseconds


def signer(exe):
    """(Authenticode status, signer subject) of a file, through PowerShell. The path goes in an environment variable
    (arguments after -Command are appended to the script text, not passed as $args) and the script goes base64-encoded,
    so no quoting of the command line can change it."""
    import base64
    import subprocess
    script = ("$s = Get-AuthenticodeSignature -LiteralPath $env:AGENT_KAKAO_EXE; "
              "[Console]::Out.Write([string]$s.Status + '|' + [string]$s.SignerCertificate.Subject)")
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    # Started from PowerShell 7, the inherited PSModulePath points Windows PowerShell 5.1 at modules it cannot load
    # (Get-AuthenticodeSignature then fails); without it, powershell.exe uses its own default.
    env = {k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"}
    powershell = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "WindowsPowerShell",
                              "v1.0", "powershell.exe")
    try:
        out = subprocess.run([powershell, "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
                             capture_output=True, timeout=30, env={**env, "AGENT_KAKAO_EXE": str(exe)})
    except (OSError, subprocess.TimeoutExpired):
        return "", ""
    status, _, subject = out.stdout.decode("utf-8", "replace").strip().partition("|")
    return status, subject


def is_console(stream):
    """True when a stream really reads a console. isatty() is also true for NUL, the usual stdin of a program started
    by an agent or a script, where getpass would wait forever for a key nobody can press."""
    import msvcrt
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.GetConsoleMode.argtypes = [w.HANDLE, ctypes.POINTER(w.DWORD)]
    try:
        return bool(k.GetConsoleMode(msvcrt.get_osfhandle(stream.fileno()), ctypes.byref(w.DWORD())))
    except (OSError, ValueError):  # no descriptor, or a closed one
        return False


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
        u.SendMessageTimeoutW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM, w.UINT, w.UINT, ctypes.POINTER(ctypes.c_size_t)]
        u.SendMessageTimeoutW.restype = ctypes.c_ssize_t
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
        self._bg = None  # set by background_chat: {"hwnd", "title", "guard", "screen"}
        self.background_restore_failed = False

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
        wanted = cls if isinstance(cls, tuple) else (cls,)
        kids = [h for h in self._children(parent) if self._text(self.u.GetClassNameW, h) in wanted]
        visible = [h for h in kids if self.u.IsWindowVisible(h)]
        if not visible:
            raise KakaoError("control_not_found", str(cls))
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
        return self.process_exe(self.window_pid(main)) if main else None

    def window_pid(self, hwnd):
        pid = w.DWORD()
        self.u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return pid.value

    def process_exe(self, pid):
        self.k.OpenProcess.restype = w.HANDLE
        self.k.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
        process = self.k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not process:
            return None
        try:
            size, path = w.DWORD(1024), ctypes.create_unicode_buffer(1024)
            self.k.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD)]
            if not self.k.QueryFullProcessImageNameW(process, 0, path, ctypes.byref(size)):
                return None
        finally:
            self.k.CloseHandle.argtypes = [w.HANDLE]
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
        """Map title to hwnds for open chat windows. The main window is not one: its only edit control is the
        chat-list search box (control id SEARCH_EDIT_ID), which is an Edit like a 26.11 chat input."""
        windows = {}

        def collect(hwnd, _):
            if self.u.IsWindowVisible(hwnd) and self._text(self.u.GetClassNameW, hwnd) == CHAT_CLASS:
                title = self._text(self.u.GetWindowTextW, hwnd)
                kids = [(self._text(self.u.GetClassNameW, h), self.u.GetDlgCtrlID(h)) for h in self._children(hwnd)]
                has_input = any(cls in EDIT_CLASSES and ctrl != SEARCH_EDIT_ID for cls, ctrl in kids)
                if title and has_input and any(cls == LIST_CLASS for cls, _ in kids):
                    windows.setdefault(title, []).append(hwnd)
            return True
        self.u.EnumWindows(self.enum_proc(collect), 0)
        return windows

    def attention(self):
        """Experimental: `with win.attention() as signals:` and then signals.wait(seconds) waits up to that long and
        returns the handles (as chat_windows() gives them) of KakaoTalk windows whose taskbar button flashed, or [].
        Nothing is sent to KakaoTalk and the clipboard is not used; see winflash.py for what it registers."""
        from . import winflash
        return winflash.Flashes()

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
                self._send(control, 0x020A, 120 << 16, point)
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

    def _send(self, hwnd, message, wparam, lparam, required=True):
        """SendMessage that gives up after SEND_TIMEOUT_MS, so a KakaoTalk that hangs cannot hold the UI lock for good.
        Then it raises kakao_not_responding, or returns None when not required: the caller checks the outcome itself.
        Never used after the Enter that sends, so the error always means nothing was sent."""
        result = ctypes.c_size_t()
        if self.u.SendMessageTimeoutW(hwnd, message, wparam, lparam, 0, SEND_TIMEOUT_MS, ctypes.byref(result)):
            return result.value
        if required:
            raise KakaoError("kakao_not_responding", f"KakaoTalk did not answer in {SEND_TIMEOUT_MS // 1000}s; stopped")
        return None

    def _input_text(self, edit):
        size = self._send(edit, self.WM_GETTEXTLENGTH, 0, 0) + 1
        buf = ctypes.create_unicode_buffer(size)
        self._send(edit, self.WM_GETTEXT, size, ctypes.addressof(buf))
        return buf.value.replace("\r\n", "\n").replace("\r", "\n")

    def check_input(self, hwnd):
        edit = self._child(hwnd, EDIT_CLASSES)
        if self._input_text(edit) not in INPUT_PLACEHOLDERS:
            raise KakaoError("input_not_empty", "the input box holds a draft; it is never overwritten")
        return edit

    def _focus(self, hwnd, edit):
        """Give the input real focus. GetFocus only answers while attached to the window's thread. In background
        mode nothing takes focus: every key and click is posted to its control instead."""
        if self._bg is not None:
            return True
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

    def _search(self, edit, text, required=True):
        buf = ctypes.create_unicode_buffer(text)
        self._send(edit, self.WM_SETTEXT, 0, ctypes.addressof(buf), required)
        en_change = (0x0300 << 16) | self.u.GetDlgCtrlID(edit)
        self._send(self.u.GetParent(edit), 0x0111, en_change, edit, required)

    def _double_click(self, hwnd, x, y):
        point = (y << 16) | x
        for message, wparam in ((0x0201, 1), (0x0202, 0), (0x0203, 1), (0x0202, 0)):
            self._send(hwnd, message, wparam, point)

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
                self._search(edit, "", required=False)  # the rest of this cleanup must run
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
        if self._bg is not None:
            return self._type_and_enter(hwnd, edit, text)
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
                self._send(edit, self.WM_SETTEXT, 0, ctypes.addressof(empty))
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

    # --- opt-in background sends, replies and reactions (#92) ---
    # Nothing is brought forward: text goes in with EM_REPLACESEL, which KakaoTalk takes as typing (WM_SETTEXT it
    # does not), Enter is posted to the input box, and clicks and pixels go through Posted. Measured on KakaoTalk
    # 26.10: the foreground window never changes, and the clipboard is not used for the text.

    def _type_and_enter(self, hwnd, edit, text, reply=False):
        """Put text in the (empty) input box and post Enter, only when the box holds exactly text (and, for a reply,
        the reply bar still shows). Every error comes before Enter."""
        buf = ctypes.create_unicode_buffer(text.replace("\n", "\r"))  # RichEdit keeps paragraphs as \r
        self._send(edit, 0x00C2, 1, ctypes.addressof(buf))  # EM_REPLACESEL, undoable
        time.sleep(0.25)
        try:
            if self._input_text(edit) != text or (reply and not self._replying(hwnd)):
                raise KakaoError("paste_mismatch", "the input box did not match the text; Enter was not pressed")
            self._check_background(hwnd)
        except BaseException:
            empty = ctypes.create_unicode_buffer("")
            self._send(edit, self.WM_SETTEXT, 0, ctypes.addressof(empty), required=False)  # keep the first error
            raise
        self._key_to(edit, self.VK_RETURN)
        time.sleep(0.3)

    def _check_background(self, hwnd):
        """Recheck the pinned window, the session and the configuration right before a click or Enter."""
        if self._bg is None:
            return
        if (hwnd != self._bg["hwnd"] or self.chat_windows().get(self._bg["title"]) != [hwnd]
                or self.u.IsIconic(hwnd)):
            raise KakaoError("background_unavailable", "the background chat changed")
        if self.u.GetForegroundWindow() == hwnd:  # what the person types there would mix with the text
            raise KakaoError("background_unavailable", "this chat is the window in front; nothing was sent or changed")
        if self.locked():
            raise KakaoError("screen_locked", "the session is locked")
        if self._bg["guard"] is not None:
            self._bg["guard"]()  # settings may have changed while waiting for a menu

    def _same_process(self, a, b):
        return self.window_pid(a) == self.window_pid(b)

    @contextlib.contextmanager
    def background_chat(self, title, guard=None):
        """Pin one already open, not minimized chat window, without opening a room or bringing anything forward.
        If KakaoTalk took the foreground anyway, it is handed back to the window that had it; when that fails,
        background_restore_failed is set."""
        if self._bg is not None:
            raise KakaoError("background_unavailable", "another background chat is in use")
        self.background_restore_failed = False
        if self.locked():
            raise KakaoError("screen_locked", "the session is locked")
        found = self.chat_windows().get(title, [])
        if not found:
            raise KakaoError("room_not_open", "the chat must already be open in its own window")
        if len(found) > 1:
            raise KakaoError("room_ambiguous", "several windows have this title")
        hwnd = found[0]
        if self.u.IsIconic(hwnd):
            raise KakaoError("background_unavailable", "the chat window is minimized; restore it, it may stay behind")
        front = self.u.GetForegroundWindow()
        self._bg = {"hwnd": hwnd, "title": title, "guard": guard, "screen": Posted(self, hwnd)}
        try:
            self._check_background(hwnd)
            yield hwnd
        finally:
            self._bg = None
            try:
                now = self.u.GetForegroundWindow()
                if now != front and now and self._same_process(now, hwnd):
                    me = self.k.GetCurrentThreadId()
                    threads = {self.u.GetWindowThreadProcessId(h, None) for h in (now, front) if h} - {me}
                    for thread in threads:
                        self.u.AttachThreadInput(me, thread, True)
                    try:
                        self.u.SetForegroundWindow(front)
                    finally:
                        for thread in threads:
                            self.u.AttachThreadInput(me, thread, False)
                    if self.u.GetForegroundWindow() != front:
                        self.background_restore_failed = True
            except Exception:
                # A failure giving the foreground back must never turn a completed send into a retry.
                self.background_restore_failed = True

    # --- right-click actions on the last own bubble (edit, delete). These use the real mouse. ---

    def _screen(self):
        from .. import ui  # Windows-only GDI helpers, loaded on first use
        if not hasattr(self, "_ui"):
            self._ui, self._scr = ui, ui.Screen()
        return self._ui, (self._bg["screen"] if self._bg is not None else self._scr)

    def _front(self, hwnd):
        """True when hwnd may take a click or key now: it is the foreground window, or background mode posts to it."""
        return self._bg is not None or self.u.GetForegroundWindow() == hwnd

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
        if not self._focus(hwnd, self._child(hwnd, EDIT_CLASSES)):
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
        if ui.has_divider(width, height, px, box):
            raise KakaoError("bubble_is_reply", "your last message is a reply (or a long message), which is never "
                             "edited or deleted here; nothing changed")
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
        if not self._focus(hwnd, self._child(hwnd, EDIT_CLASSES)):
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
                if "EVA_ChildWindow_Dblclk" in classes and not any(c in classes for c in EDIT_CLASSES):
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
        """A dialog control's text, or "" when it does not answer: callers then close the dialog as not theirs."""
        size = (self._send(hwnd, self.WM_GETTEXTLENGTH, 0, 0, required=False) or 0) + 1
        buf = ctypes.create_unicode_buffer(size)
        self._send(hwnd, self.WM_GETTEXT, size, ctypes.addressof(buf), required=False)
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
                self._send(name, self.WM_SETTEXT, 0, ctypes.addressof(buf), required=False)
            if not name or not ok or self._control_text(name) != path:
                self.u.PostMessageW(picker, 0x0111, 2, 0)  # IDCANCEL
                raise KakaoError("picker_unexpected", "could not type the path into the file picker; nothing sent")
            self._send(ok, 0x00F5, 0, 0, required=False)  # BM_CLICK; an error box holds it until closed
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
                raise KakaoError("file_dialog_not_found", "KakaoTalk did not show its send dialog; nothing sent. If that "
                                 "dialog still appears, close it: Enter would send the file")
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

    def _dialog_default(self, dialog, name):
        """(file, where) a save dialog writes to if it ignores a new name: its suggested name in the folder its address
        bar shows. file is None when the bar shows no path (it names Documents, say) or the file is already there
        (then it is the person's); where says the place in words either way."""
        address = next((t for k in self._children(dialog) if self._text(self.u.GetClassNameW, k) == "ToolbarWindow32"
                        and ": " in (t := self._control_text(k))), "")
        suggested, folder = self._control_text(name), pathlib.Path(address.partition(": ")[2])
        suggested = suggested if suggested.lower().endswith(".txt") else suggested + ".txt"
        f = folder / suggested
        return f if address and folder.is_absolute() and not f.exists() else None, f"{suggested} ({address or '?'})"

    def export_all(self, hwnd, folder):
        """The room's whole history through KakaoTalk's own save (Ctrl+S): the same text a copy gives, after a header
        line. It is saved to a new file of its own in folder, read, then deleted; nothing else in folder is touched.
        Only a save dialog this chat window owns and this call opened is used, and the progress window the save
        leaves is closed (WM_CLOSE), never pressed. export_lost then says where a saved chat may be left that this call
        could not read or delete, or is None."""
        self.export_lost = None
        edit = self.check_input(hwnd)
        previous_window = self.u.GetForegroundWindow()
        target = pathlib.Path(folder) / f"{EXPORT_PREFIX}{uuid.uuid4().hex}.txt"
        dialog = progress = stray = where = text = None
        ours = False  # only a file this call asked KakaoTalk to write is ever deleted
        before = set(self._process_windows(hwnd, "#32770"))

        def alive(h):
            return h and self.u.IsWindow(h) and self.u.IsWindowVisible(h)

        def new_dialogs():  # owned by this chat window and opened since this call began; one elsewhere saves another room
            return [d for d in self._process_windows(hwnd, "#32770") if d not in before and self._owner(d) == hwnd]

        def saved():  # stray: the dialog's own name in its own folder, should it save there after all
            return stray if stray and stray.exists() and not target.exists() else target

        def size():
            try:
                return saved().stat().st_size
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
                stray, where = self._dialog_default(dialog, name)
                # Not WM_SETTEXT: the box then shows the new path, but the dialog is not told and saves under its own
                # name in its last folder. Replacing the selection tells it, as typing does.
                self._send(name, 0x00B1, 0, -1, required=False)  # EM_SETSEL, all
                self._send(name, 0x00C2, 0, ctypes.addressof(buf), required=False)  # EM_REPLACESEL
            if not name or not save or self._control_text(name) != str(target) or target.exists():
                raise KakaoError("save_dialog_unexpected", "could not type a new file name into the save dialog; "
                                 "nothing saved")
            others = set(self._process_windows(hwnd, CHAT_CLASS))
            ours = True
            self._send(save, 0x00F5, 0, 0, required=False)  # BM_CLICK; an error box holds it until closed
            deadline, last, since = time.time() + EXPORT_TIMEOUT_S, -1, time.time()
            while True:
                time.sleep(0.1)
                if progress is None:
                    progress = next((h for h in self._process_windows(hwnd, CHAT_CLASS)
                                     if h not in others and is_progress(h)), None)
                now = size()
                # No file yet, but a dialog or the progress window is up: a long chat may still be on its way.
                if now != last or (now < 0 and (alive(dialog) or alive(progress))):
                    last, since = now, time.time()
                elif now < 0 and time.time() - since >= EXPORT_NO_FILE_S:
                    raise KakaoError("export_timeout", "KakaoTalk closed its save dialog, but no file came")
                elif last > 0 and time.time() - since >= EXPORT_STABLE_S and not alive(dialog):
                    break
                if time.time() > deadline:
                    raise KakaoError("export_timeout", f"KakaoTalk's save did not finish in {EXPORT_TIMEOUT_S}s")
            try:
                text = saved().read_bytes().decode("utf-8-sig")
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
                f = saved()  # stray only when nothing is at target: else a file there is not this call's
                with contextlib.suppress(OSError):
                    f.unlink(missing_ok=True)
                if f == stray and f.exists():
                    self.export_lost = str(f)
                elif text is None:  # it may have gone elsewhere, or still be on its way
                    self.export_lost = where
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
                self._search(edit, "", required=False)  # the rest of this cleanup must run
            scr.move(*cursor)

    CHIP_Y = 152  # fallback: middle of the filter chips row, in main-window pixels
    CHIP_SCAN = 142  # fallback: a row near the chips' top edge, above every label

    def _chip_rows(self, main):
        """(scan, click) rows for the filter chips, from the chip bar window itself (id 1020).
        26.11 moves the bar up when the search box is closed, so fixed rows miss it."""
        bar = self._visible_child(main, CHAT_CLASS, 1020)
        if bar:
            top = self._rect(bar).top - self._rect(main).top
            return top + 10, top + 20
        return self.CHIP_SCAN, self.CHIP_Y

    def _chips_now(self, main):
        ui, scr = self._screen()
        m = self._rect(main)
        scan, _click = self._chip_rows(main)
        width, _, px = scr.grab(m.left, m.top + scan, m.right, m.top + scan + 1)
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
        scan, click = self._chip_rows(main)
        width, _, px = scr.grab(m.left, m.top + scan, m.right, m.top + scan + 1)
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
        scr.click(m.left + (left + right) // 2, m.top + click)
        for _ in range(4):
            time.sleep(0.4)
            scan, _click = self._chip_rows(main)
            width, _, px = scr.grab(m.left, m.top + scan, m.right, m.top + scan + 1)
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
        scan, click = self._chip_rows(main)
        width, height, px = scr.grab(m.left, m.top + scan, m.right, m.top + click + 7)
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
            if not self._focus(hwnd, self._child(hwnd, EDIT_CLASSES)):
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

    # --- replying to one message and reacting to it (see docs/BACKEND.md, "Windows: reply and react") ---
    # The message list is owner-drawn: no text, no rows in UIA. A message is found by its bubble's colour and read
    # back by right-clicking its row, closing the menu and copying the row KakaoTalk then has selected. Menu items are
    # read with Windows OCR, and each step is checked by what it opens (reply mode, the picker), never assumed.

    REACTIONS = PICKER_KINDS = ("heart", "like", "check", "smile", "wow", "sad")
    SCAN_PAGES = 6  # PageUp steps searched for the target above the newest message
    REPLY_PLACEHOLDER = "답장 메시지 입력"

    def _key_to(self, control, vk):
        self.u.PostMessageW(control, self.WM_KEYDOWN, vk, 1)
        time.sleep(0.05)
        self.u.PostMessageW(control, self.WM_KEYUP, vk, 1 | 0xC0000000)

    def _replying(self, hwnd):
        """Reply mode moves the input box right of a reply arrow (14 -> 34 px from the list's left edge), typed text
        or not, so a reply bar a person opened is seen even when the box holds their draft."""
        return self._rect(self._child(hwnd, EDIT_CLASSES)).left - self._rect(self._child(hwnd, LIST_CLASS)).left >= 25

    def _menu(self, hwnd):
        found = self._process_windows(hwnd, "EVA_Menu")
        return found[0] if len(found) == 1 else None

    def _popups(self, hwnd):
        """Windows this chat window owns: the reaction picker (it holds a search Edit) or the who-reacted list."""
        return [h for h in self._process_windows(hwnd, "EVA_Window") if self._owner(h) == hwnd]

    def _has_edit(self, hwnd):
        return any(self._text(self.u.GetClassNameW, h) == "Edit" for h in self._children(hwnd))

    def _wait_for(self, fn, limit=2.0):
        deadline = time.time() + limit
        while True:
            if found := fn():
                return found
            if time.time() > deadline:
                return None
            time.sleep(0.1)

    def _close_menu(self, hwnd):
        """Escape closes an open menu. With nothing open Escape closes the chat window, so it is pressed only then."""
        if self._menu(hwnd):
            self._screen()[1].press(0x1B)
            self._wait_for(lambda: not self._menu(hwnd), 1.0)

    def _open_menu(self, hwnd, x, y):
        """Right-click (x, y) and return the menu when it is a message's menu. Off a message's row the list opens a
        one-item menu (전체 선택) instead, which selects nothing: it is closed and None returned, so a copy after it
        cannot hand back an older selection."""
        ui, scr = self._screen()
        if not self._front(hwnd):
            raise self._focus_failed("the chat window lost the foreground; no click was made")
        scr.click(x, y, right=True)
        menu = self._wait_for(lambda: self._menu(hwnd), 1.0)
        if menu:
            rect = self._rect(menu)
            if rect.bottom - rect.top < 100:
                self._close_menu(hwnd)
                return None
        return menu

    def _copy_row(self, hwnd, x, y):
        """The text of the message whose row holds (x, y): right-click selects that row, Escape closes the menu,
        Ctrl+C copies the row. None when no menu opened (a date line, a notice) or nothing was copied."""
        if not self._open_menu(hwnd, x, y):
            return None
        self._close_menu(hwnd)
        self._set_clip(None)
        self._post_ctrl(self._child(hwnd, LIST_CLASS), ord("C"))
        for _ in range(10):
            time.sleep(0.05)
            if (copied := self._get_clip()) is not None:
                return "\n".join(line.strip() for line in copied.replace("\r\n", "\n").split("\n")).strip()
        return None

    def _find_message(self, hwnd, target, what):
        """Where the target message (Bridge's {date, sender, text, nth, of}) sits on screen: (x, y, box, list rect,
        snap), with (x, y) a spot on its row beside the bubble, box its bubble in screen pixels and snap the list's
        pixels right after its row was copied, to tell later whether anything moved.
        The chat is read again first: the count of loaded messages with that sender, date and text must still be
        `of` (else bubble_mismatch). A copied row carries only the text, so the text has to appear once in the whole
        loaded chat, whoever sent it; a repeated text is refused rather than told apart by position.
        ponytail: unique text only, and the target must lie within SCAN_PAGES pages of the bottom."""
        messages = parse(self.read_raw(hwnd))
        same = [m for m in messages if (m["sender"], m["date"]) == (target["sender"], target["date"])
                and same_text(m["text"], target["text"])]
        if len(same) != target["of"] or not 1 <= target["nth"] <= len(same):
            raise KakaoError("bubble_mismatch", f"the chat changed since it was read; nothing {what}. Read it again")
        if sum(1 for m in messages if same_text(m["text"], target["text"])) != 1:
            raise KakaoError("bubble_mismatch", f"this text appears more than once in the chat, and on Windows a "
                             f"message is told apart only by its text; nothing {what}")
        ui, scr = self._screen()
        if not self._focus(hwnd, self._child(hwnd, EDIT_CLASSES)):
            raise self._focus_failed(f"could not bring the chat window forward; nothing {what}")
        control = self._child(hwnd, LIST_CLASS)
        self._key_to(control, 0x23)  # End: start from the newest message
        time.sleep(0.6)
        lst = self._rect(control)
        scr.click(lst.left + 6, (lst.top + lst.bottom) // 2)  # clears the select-all the read left; no avatar there
        time.sleep(0.2)
        for _ in range(self.SCAN_PAGES):
            width, height, px = scr.grab(lst.left, lst.top, lst.right, lst.bottom)
            found = ui.bubbles(width, height, px)
            for kind, left, top, right, bottom in found:
                if bottom - top < 26 and any(0 <= top - b <= 12 for _, _, t, _, b in found):
                    continue  # a reaction strip's white chip right under its bubble, not a message
                # Beside the bubble, where its time is drawn: still its row, never the bubble itself (a link, a
                # photo, a chip). Far from the bubble the click falls outside the row.
                x = lst.left + (left - 8 if kind == "own" else min(right + 12, width - 20))
                y = lst.top + (top + bottom) // 2
                if same_text(self._copy_row(hwnd, x, y) or "", target["text"]):
                    # The scan took a while: a message that came in since could repeat the text or move the rows.
                    # The chat is read again and the bubble found again on a fresh capture, at the same row.
                    again = parse(self.read_raw(hwnd))
                    if sum(1 for m in again if same_text(m["text"], target["text"])) != 1:
                        raise KakaoError("bubble_mismatch", f"the chat changed while the message was looked for; "
                                         f"nothing {what}")
                    scr.click(lst.left + 6, (lst.top + lst.bottom) // 2)
                    time.sleep(0.2)
                    snap = scr.grab(lst.left, lst.top, lst.right, lst.bottom)
                    if (kind, left, top, right, bottom) not in ui.bubbles(*snap):
                        raise KakaoError("bubble_mismatch", f"the chat moved while the message was looked for; "
                                         f"nothing {what}")
                    return x, y, (lst.left + left, lst.top + top, lst.left + right, lst.top + bottom), lst, snap
            self._key_to(control, 0x21)  # PageUp
            time.sleep(0.6)
        raise KakaoError("bubble_not_found", f"the message was not found within {self.SCAN_PAGES} pages of the "
                         f"newest; nothing {what}")

    def _menu_item(self, hwnd, words, what):
        """The screen point of the open menu's item whose OCR'd label holds one of `words` (spaces ignored), or None.
        The menu is drawn, so its labels are read at 4x; a misread label is a refusal, not a guess."""
        from . import ocr
        import tempfile
        menu = self._menu(hwnd)
        if not menu:
            return None
        rect, (ui, scr) = self._rect(menu), self._screen()
        width, height, px = scr.grab(rect.left, rect.top, rect.right, rect.bottom, 4)
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "menu.png")
            pathlib.Path(path).write_bytes(ui.png_bytes(width, height, px))
            try:
                lines = ocr.recognize(path)["lines"]
            except KakaoError as e:
                self._close_menu(hwnd)
                raise KakaoError(e.code, f"the menu could not be read ({e}); nothing {what}") from e
        hits = [line for line in lines if line.get("box") and any(word in line["text"].replace(" ", "") for word in words)]
        if len(hits) != 1:
            return None
        x, y, _, h = hits[0]["box"]
        return rect.left + 30, rect.top + int((y + h / 2) / 4)

    def _menu_on(self, hwnd, found, words, unavailable, what):
        """Open the target's menu and return the point of its item labelled with one of `words`. The list must look
        exactly as it did when the row was copied (so the click lands on that row), and the same again after the
        labels were read (so nothing moved while the menu was open); else bubble_mismatch, with the menu closed."""
        x, y, box, lst, snap = found
        scr = self._screen()[1]
        area = (lst.left, lst.top, lst.right, lst.bottom)
        if scr.grab(*area) != snap:
            raise KakaoError("bubble_mismatch", f"the chat moved after the message was found; nothing {what}")
        if not self._open_menu(hwnd, x, y):
            raise KakaoError("menu_not_found", f"the message menu did not open; nothing {what}")
        opened = scr.grab(*area)
        spot = self._menu_item(hwnd, words, what)
        if not spot:
            self._close_menu(hwnd)
            raise KakaoError(unavailable[0], f"{unavailable[1]}; nothing {what}")
        if scr.grab(*area) != opened:
            self._close_menu(hwnd)
            raise KakaoError("bubble_mismatch", f"the chat moved while the menu was open; nothing {what}")
        if not self._menu(hwnd):  # a click with the menu gone would land on the list (a link, a photo)
            raise KakaoError("menu_not_found", f"the message menu closed before its item was clicked; nothing {what}")
        return spot

    def _leave_reply(self, hwnd):
        """Leave reply mode with Escape (it keeps typed text), pressed only while reply mode shows (at most twice: a
        popup may take the first), then empty the box: it was empty when the call began, so anything in it now is
        this call's. A reply bar left behind would turn the next send into a reply."""
        try:
            for _ in range(2):
                if self._replying(hwnd) and self._focus(hwnd, self._child(hwnd, EDIT_CLASSES)):
                    self._escape()
                    time.sleep(0.2)
            edit = self._child(hwnd, EDIT_CLASSES)
            if self._input_text(edit) not in INPUT_PLACEHOLDERS + (self.REPLY_PLACEHOLDER,):
                empty = ctypes.create_unicode_buffer("")
                self._send(edit, self.WM_SETTEXT, 0, ctypes.addressof(empty))
        except KakaoError:
            pass

    def _restore(self, hwnd, previous_clip, previous_window, cursor, done):
        try:
            self._set_clip(previous_clip)
        except KakaoError:
            if not done:  # after Enter or a reaction click an error would invite a repeat
                raise
        finally:
            if self._bg is None:  # background mode moved neither the cursor nor the foreground
                self._screen()[1].move(*cursor)
                if previous_window and previous_window != hwnd:
                    self.u.SetForegroundWindow(previous_window)

    def reply_text(self, hwnd, target, text):
        """Send text as a reply (인용 답장) to the target message. The menu's 답장 only opens the reply bar, which
        Escape undoes; Enter is pressed only while reply mode shows and the box holds exactly text. The bar's quote is
        drawn and cannot be read exactly, so the target is pinned before: its row is copied and matched, the menu is
        opened on that same row, and the bubble's pixels must not have moved in between."""
        edit = self.check_input(hwnd)  # also refuses a reply bar a person opened: its empty box reads the placeholder
        if self._replying(hwnd):
            raise KakaoError("input_not_empty", "a reply bar is open in this chat; it is never overwritten")
        self._guard_clipboard()
        ui, scr = self._screen()
        previous_clip, previous_window, cursor = self._get_clip(), self.u.GetForegroundWindow(), scr.cursor()
        entered = False
        try:
            found = self._find_message(hwnd, target, "was sent")
            spot = self._menu_on(hwnd, found, ("답장",), ("reply_unavailable", "this message's menu has no 답장 (an "
                                 "open chat offers 댓글 instead)"), "was sent")
            scr.click(*spot)
            try:
                if not self._wait_for(lambda: self._replying(hwnd) and self._input_text(edit) == self.REPLY_PLACEHOLDER):
                    raise KakaoError("reply_unverified", "reply mode did not open; nothing was sent")
                if self._bg is not None:
                    self._type_and_enter(hwnd, edit, text, reply=True)
                    entered = True
                    return
                self._set_clip(text)
                if not self._focus(hwnd, edit):
                    raise self._focus_failed("could not focus the input box; nothing was sent")
                self.u.keybd_event(self.VK_CONTROL, 0, 0, 0)
                self._tap(ord("V"))
                self.u.keybd_event(self.VK_CONTROL, 0, 2, 0)
                time.sleep(0.25)
                if self._input_text(edit) != text or self.u.GetForegroundWindow() != hwnd or not self._replying(hwnd):
                    raise KakaoError("paste_mismatch", "the input box or the reply bar did not match; nothing was sent")
                self._tap(self.VK_RETURN)
                entered = True
                time.sleep(0.3)
            except BaseException:
                if not entered:
                    self._leave_reply(hwnd)
                raise
        finally:
            self._restore(hwnd, previous_clip, previous_window, cursor, entered)

    def _chips(self, hwnd, box, lst):
        """The reaction strip under a bubble: ([(left, right)] in screen x, y) or None when it has no reactions."""
        ui, scr = self._screen()
        left, bottom = lst.left, box[3]
        width, height, px = scr.grab(left, bottom, lst.right, min(bottom + 40, lst.bottom))
        background = ui.pixel(px, width, 4, height // 2)
        rows = [(y, found) for y in range(2, height) if (found := ui.reaction_chips(width, px, y, background))]
        if not rows:
            return None
        y, found = rows[len(rows) // 2]
        return [(left + a, left + b) for a, b in found], bottom + y

    def _who(self, hwnd, chips):
        """Open the who-reacted list from the strip's last button, read it and close it again. None if unreadable."""
        ui, scr = self._screen()
        (a, b), y = chips[0][-1], chips[1]
        before = set(self._popups(hwnd))
        scr.click((a + b) // 2, y)
        who = self._wait_for(lambda: next((h for h in self._popups(hwnd) if h not in before), None))
        if not who:
            return None
        time.sleep(0.4)
        try:
            if self._has_edit(who):
                return None  # the picker, not the list
            return ui.who_reacted(*ui.window_capture(who))
        finally:
            if self._front(who):
                scr.press(0x1B)
            self._wait_for(lambda: not self.u.IsWindowVisible(who), 1.0)

    def react(self, hwnd, target, kind):
        """Put the reaction `kind` on the target message, or with kind None take yours off. Returns {"verified":
        bool}, read from the who-reacted list (adding) or from the reaction strip going away (removing).
        Adding: the menu's 리액션 must open the picker, whose 기본 row is found by its colours and clicked at the
        kind's column. Removing is a click on the reaction chip, done only when the strip holds one kind and the list
        shows one person, you; a click on someone else's chip would add a reaction instead."""
        if kind is not None and kind not in self.PICKER_KINDS:
            raise KakaoError("invalid_args", f"the reaction must be one of {', '.join(self.PICKER_KINDS)}")
        self.check_input(hwnd)
        if self._replying(hwnd):
            raise KakaoError("input_not_empty", "a reply bar is open in this chat; nothing was changed")
        self._guard_clipboard()
        ui, scr = self._screen()
        previous_clip, previous_window, cursor = self._get_clip(), self.u.GetForegroundWindow(), scr.cursor()
        clicked = False
        try:
            found = self._find_message(hwnd, target, "was changed")
            box, lst = found[2], found[3]
            if kind is None:
                if scr.grab(lst.left, lst.top, lst.right, lst.bottom) != found[4]:
                    raise KakaoError("bubble_mismatch", "the chat moved after the message was found; nothing was changed")
                chips = self._chips(hwnd, box, lst)
                if not chips:
                    raise KakaoError("react_not_found", "this message has no reactions; nothing was changed")
                pinned = scr.grab(*box)
                who = self._who(hwnd, chips)
                if who is None:
                    raise KakaoError("react_remove_unavailable", "who reacted could not be read; nothing was changed")
                if not who["me"]:
                    raise KakaoError("react_not_found", "your reaction is not on this message; nothing was changed")
                if who["kinds"] != 1 or who["people"] != 1 or len(chips[0]) != 3:
                    raise KakaoError("react_remove_unavailable", "other people or several kinds of reactions are on "
                                     "this message, so your chip cannot be told apart; take it off in KakaoTalk. "
                                     "Nothing was changed")
                # The who-reacted window came and went: the strip must still be where it was read, or the click
                # would land on another message's chip and add a reaction there.
                if scr.grab(*box) != pinned or self._chips(hwnd, box, lst) != chips:
                    raise KakaoError("bubble_mismatch", "the chat moved before the click; nothing was changed")
                (a, b), cy = chips[0][0], chips[1]
                scr.click((a + b) // 2, cy)
                clicked = True
                time.sleep(0.8)
                try:
                    _, _, box, lst, _ = self._find_message(hwnd, target, "was changed")
                    return {"verified": self._chips(hwnd, box, lst) is None}
                except Exception:  # after the click an error would invite a repeat, which puts it back
                    return {"verified": False}
            # 리액션: OCR often misreads its 리, never its 액션
            spot = self._menu_on(hwnd, found, ("액션",), ("react_unavailable", "this message's menu has no 리액션 "
                                 "(your own chat has none)"), "was changed")
            opened = set(self._popups(hwnd))
            scr.click(*spot)
            picker = self._wait_for(lambda: next((h for h in self._popups(hwnd) if h not in opened
                                                  and self._has_edit(h)), None))
            if not picker:
                raise KakaoError("react_unavailable", "the reaction picker did not appear; nothing was changed")
            time.sleep(0.4)
            rect = self._rect(picker)
            width, height, px = scr.grab(rect.left, rect.top, rect.right, rect.bottom)
            row = ui.picker_row(width, height, px)
            if row is None or not self._front(picker):
                if self._front(picker):
                    scr.press(0x1B)
                raise KakaoError("react_unavailable", "the picker's 기본 row was not where expected; nothing was changed")
            scr.click(rect.left + ui.PICKER_X0 + self.PICKER_KINDS.index(kind) * ui.PICKER_STEP, rect.top + row)
            clicked = True
            self._wait_for(lambda: not self.u.IsWindowVisible(picker), 1.5)
            time.sleep(0.5)
            try:
                _, _, box, lst, _ = self._find_message(hwnd, target, "was changed")
                chips = self._chips(hwnd, box, lst)
                who = self._who(hwnd, chips) if chips else None
            except Exception:  # after the click an error would invite a repeat, which toggles it
                who = None
            return {"verified": bool(who and who["me"])}
        finally:
            self._restore(hwnd, previous_clip, previous_window, cursor, clicked)

    def member_list(self, hwnd):
        raise KakaoError("member_list_unsupported", "the member list is read on macOS only for now")

    def room_folders(self):
        raise KakaoError("folder_unsupported", "chat-list folders are read on macOS only for now")

    def folder_rooms(self, folder, limit, unread_only=False):
        raise KakaoError("folder_unsupported", "chat-list folders are read on macOS only for now")


class Posted:
    """ui.Screen's interface for background mode (#92): pixels come from PrintWindow and clicks and keys are posted
    to KakaoTalk's own windows, so the cursor, the real keyboard and the foreground are never touched. A screen point
    belongs to the topmost visible KakaoTalk window that holds it, as if no other app covered KakaoTalk. A menu
    still pops up where the real cursor is: KakaoTalk places it there."""

    def __init__(self, win, hwnd):
        self.win, self.hwnd = win, hwnd
        win.u.ScreenToClient.argtypes = [w.HWND, ctypes.POINTER(w.POINT)]

    def _window_at(self, x, y, right=None, bottom=None):
        """The topmost of the pinned chat, its menu and its popups holding the screen point, or the whole rectangle
        from it to (right, bottom): a menu over part of the chat list does not hide the list (EnumWindows goes top
        down). Another KakaoTalk window (another chat, the main list) is never chosen, even when it lies on top: a
        posted message reaches only the window it is posted to."""
        right, bottom = (x + 1, y + 1) if right is None else (right, bottom)
        win, found = self.win, []
        menu = win._menu(self.hwnd)
        ours = {self.hwnd, *win._popups(self.hwnd), *([menu] if menu else [])}

        def collect(h, _):
            if h in ours:
                r = win._rect(h)
                if r.left <= x and right <= r.right and r.top <= y and bottom <= r.bottom:
                    found.append(h)
                    return False
            return True
        win.u.EnumWindows(win.enum_proc(collect), 0)
        if not found:
            raise KakaoError("background_unavailable", "the point to click or read is outside the chat window")
        return found[0]

    def grab(self, left, top, right, bottom, scale=1):
        from .. import ui
        h = self._window_at(left, top, right, bottom)
        r = self.win._rect(h)
        full_w, _, px = ui.window_capture(h)
        width, height, x0 = right - left, bottom - top, left - r.left
        rows = []
        for y in range(top - r.top, bottom - r.top):
            row = px[(y * full_w + x0) * 4:(y * full_w + x0 + width) * 4]
            if scale > 1:
                row = b"".join(row[i:i + 4] * scale for i in range(0, len(row), 4))
            rows += [row] * scale
        return width * scale, height * scale, b"".join(rows)

    def cursor(self):
        return None

    def move(self, x, y):
        pass

    def click(self, x, y, right=False):
        """Post a click to the deepest visible control under the point, after the background checks."""
        win = self.win
        win._check_background(self.hwnd)
        target = self._window_at(x, y)
        while True:
            inner = [k for k in win._children(target) if win.u.IsWindowVisible(k) and win.u.GetParent(k) == target
                     and (r := win._rect(k)).left <= x < r.right and r.top <= y < r.bottom]
            if not inner:
                break
            target = inner[0]
        point = w.POINT(x, y)
        win.u.ScreenToClient(target, ctypes.byref(point))
        at = ((point.y & 0xFFFF) << 16) | (point.x & 0xFFFF)
        down, up, button = (0x0204, 0x0205, 2) if right else (0x0201, 0x0202, 1)
        win.u.PostMessageW(target, 0x0200, 0, at)  # WM_MOUSEMOVE
        time.sleep(0.05)
        win.u.PostMessageW(target, down, button, at)
        time.sleep(0.05)
        win.u.PostMessageW(target, up, 0, at)
        time.sleep(0.05)

    def press(self, key):
        """Post a key to what it is meant for: an open menu, else a popup of the chat (the reaction picker, the
        who-reacted list), else the input box while the reply bar shows. With none of them nothing is posted:
        Escape posted to an idle input box closes the chat window (measured on KakaoTalk 26.10)."""
        win = self.win
        target = win._menu(self.hwnd) or next(iter(win._popups(self.hwnd)), None)
        if target is None and win._replying(self.hwnd):
            target = win._child(self.hwnd, EDIT_CLASSES)
        if target is not None:
            win._key_to(target, key)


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
