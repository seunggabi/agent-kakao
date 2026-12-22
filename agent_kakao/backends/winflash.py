"""Experimental arrival signal for Windows: which KakaoTalk windows flashed their taskbar button.

Nothing is sent to KakaoTalk and no app is launched. One message-only window of this process is registered with
RegisterShellHookWindow. That registration is desktop-wide: Windows then posts shell notifications (a code and a
window handle) about every app's top-level windows to it. Only HSHELL_FLASH is used, and only for a window of a
verified KakaoTalk.exe; everything else is dropped without a look at the window. No window text, class or size is
read here. This is not the per-process hook of winsignals.py, which `listen` keeps as it is. A flash is a hint that
a window is worth reading, not evidence of a message.
"""

import ctypes
from ctypes import wintypes as w
import math
import sys
import time

from ..errors import KakaoError
from .winsignals import _MAX_EVENTS, _POLL, _Native


HSHELL_FLASH = 0x8006
HWND_MESSAGE = -3  # parent of a message-only window: not enumerated, and no broadcast reaches it
_MAX_PENDING = 256
_UNSUPPORTED = "this Windows cannot report window flashes"


class _Shell:
    """The ctypes seam: one message-only window that hears shell notifications. Kept lazy so mocks run anywhere."""

    hwnd, message, registered, receive = None, 0, False, None  # so a bare instance can be closed

    def __init__(self):
        if sys.platform != "win32":
            raise KakaoError("signal_unsupported", _UNSUPPORTED)
        try:
            native = _Native()
            self.u, self.identity = native.u, native.identity
            for name, args, result in (
                ("CreateWindowExW", [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, ctypes.c_int, ctypes.c_int,
                                     ctypes.c_int, ctypes.c_int, w.HWND, w.HANDLE, w.HANDLE, w.LPVOID], w.HWND),
                ("DestroyWindow", [w.HWND], w.BOOL),
                ("RegisterShellHookWindow", [w.HWND], w.BOOL),
                ("DeregisterShellHookWindow", [w.HWND], w.BOOL),
                ("RegisterWindowMessageW", [w.LPCWSTR], w.UINT),
            ):
                fn = getattr(self.u, name)
                fn.argtypes, fn.restype = args, result
        except (AttributeError, KakaoError):
            raise KakaoError("signal_unsupported", _UNSUPPORTED) from None

    def open(self, receive):
        """Create the window and register it; receive(code, hwnd) then gets every shell notification from pump()."""
        self.receive = receive
        self.hwnd = self.u.CreateWindowExW(0, "Static", None, 0, 0, 0, 0, 0, HWND_MESSAGE, None, None, None)
        if self.hwnd:
            self.message = self.u.RegisterWindowMessageW("SHELLHOOK")
        if self.hwnd and self.message:
            self.registered = bool(self.u.RegisterShellHookWindow(self.hwnd))
        if not self.registered:
            self.close()
            raise KakaoError("signal_hook_failed", "Cannot register for window flash notifications")

    def close(self):
        if self.registered:
            self.u.DeregisterShellHookWindow(self.hwnd)
            self.registered = False
        if self.hwnd:
            self.u.DestroyWindow(self.hwnd)
            self.hwnd = None

    def pump(self, seconds):
        """Wait up to `seconds` for messages and handle what is queued. False when the thread was asked to quit."""
        milliseconds = max(0, math.ceil(seconds * 1000))
        if self.u.MsgWaitForMultipleObjectsEx(0, None, milliseconds, 0x04FF, 0x0004) == 0xFFFFFFFF:
            raise KakaoError("signal_pump_failed", "Cannot wait for window flash notifications")
        message, pointer_bits = w.MSG(), 8 * ctypes.sizeof(ctypes.c_void_p)
        for _ in range(_MAX_EVENTS):
            if not self.u.PeekMessageW(ctypes.byref(message), None, 0, 0, 1):
                break
            if message.message == 0x0012:  # WM_QUIT
                return False
            if message.hWnd == self.hwnd and message.message == self.message:  # posted, so no window procedure
                self.receive(int(message.wParam), int(message.lParam) & ((1 << pointer_bits) - 1))
                continue
            self.u.TranslateMessage(ctypes.byref(message))
            self.u.DispatchMessageW(ctypes.byref(message))
        return True

    def owner(self, hwnd):
        pid = w.DWORD()
        if not self.u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid)):
            return 0
        return pid.value


class Flashes:
    """with Flashes() as signals: signals.wait(seconds) -> handles of KakaoTalk windows that flashed, else []."""

    def __init__(self):
        self._shell, self._pending = None, []

    def __enter__(self):
        self._shell = _Shell()
        self._shell.open(self._receive)
        return self

    def __exit__(self, *exc):
        self._shell.close()

    def _receive(self, code, hwnd):
        if code == HSHELL_FLASH and hwnd not in self._pending and len(self._pending) < _MAX_PENDING:
            self._pending.append(hwnd)

    def wait(self, seconds):
        """Wait up to `seconds`; return as soon as a window of a running KakaoTalk has flashed. A flash of anything
        else is dropped after one look at the process that owns it."""
        deadline = time.monotonic() + seconds
        while True:
            if not self._shell.pump(min(_POLL, max(0, deadline - time.monotonic()))):
                raise KeyboardInterrupt
            pending, self._pending, kakao, found = self._pending, [], {}, []
            for hwnd in pending:
                pid = self._shell.owner(hwnd)
                if pid and pid not in kakao:
                    kakao[pid] = self._shell.identity(pid) is not None  # asked afresh each time: never pinned
                if pid and kakao[pid]:
                    found.append(hwnd)
            if found or time.monotonic() >= deadline:
                return found
