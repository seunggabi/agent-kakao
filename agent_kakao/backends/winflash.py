"""Experimental arrival signal for Windows: which KakaoTalk windows flashed their taskbar button.

Nothing is sent to KakaoTalk and no app is launched. One message-only window of this process is registered with
RegisterShellHookWindow. That registration is desktop-wide: Windows then sends it shell notifications (a code and a
window handle) about every app's top-level windows. Only HSHELL_FLASH is used, and only for a window of a verified
KakaoTalk.exe; everything else is dropped without a look at the window. No window text, class or size is read here.
This is not the per-process hook of winsignals.py, which `listen` keeps as it is. A flash is a hint that a window is
worth reading, not evidence of a message.

The window has a thread of its own that only takes its messages. A flash is posted and could wait in the queue, but
one notification is a question: whenever any window on the desktop is minimized or restored, Windows asks each
registered window in turn (HSHELL_GETMINRECT) and gives one whose thread is busy about 0.1 s (measured). The thread
that calls wait() is busy for as long as it reads a room or runs a hook command.
"""

import ctypes
from ctypes import wintypes as w
import sys
import threading
import time

from ..errors import KakaoError
from .winsignals import _POLL, _Native


HSHELL_FLASH = 0x8006
HWND_MESSAGE = -3  # parent of a message-only window: not enumerated, and no broadcast reaches it
_MAX_PENDING = 256
_LET_GO = 2.0  # seconds to wait for the signal thread to end; it takes a few milliseconds
_UNSUPPORTED = "this Windows cannot report window flashes"


class _Shell:
    """The ctypes seam: one message-only window that hears shell notifications. Kept lazy so mocks run anywhere.
    The thread that calls open() owns the window, so listen() and close() are its to call; the rest is for any."""

    hwnd, message, registered, receive, thread = None, 0, False, None, 0  # so a bare instance can be closed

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
                ("GetMessageW", [ctypes.POINTER(w.MSG), w.HWND, w.UINT, w.UINT], w.BOOL),
                ("PostThreadMessageW", [w.DWORD, w.UINT, w.WPARAM, w.LPARAM], w.BOOL),
            ):
                fn = getattr(self.u, name)
                fn.argtypes, fn.restype = args, result
        except (AttributeError, KakaoError):
            raise KakaoError("signal_unsupported", _UNSUPPORTED) from None

    def open(self, receive):
        """Create the window and register it; receive(code, hwnd) then gets every shell notification from listen()."""
        self.receive, self.thread = receive, threading.get_native_id()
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

    def listen(self):
        """Take this thread's messages until it is asked to quit. What Windows asks the window (a sent message) is
        answered inside GetMessageW by the window class itself, without Python; what is posted comes out, and it takes
        a turn of Python to go back in."""
        message, pointer_bits = w.MSG(), 8 * ctypes.sizeof(ctypes.c_void_p)
        while (got := self.u.GetMessageW(ctypes.byref(message), None, 0, 0)) > 0:
            if message.hWnd == self.hwnd and message.message == self.message:
                self.receive(int(message.wParam), int(message.lParam) & ((1 << pointer_bits) - 1))
                continue
            self.u.TranslateMessage(ctypes.byref(message))
            self.u.DispatchMessageW(ctypes.byref(message))
        if got < 0:
            raise KakaoError("signal_pump_failed", "Cannot wait for window flash notifications")

    def quit(self):
        """Make listen() come back. Only while that thread is known to run: its id can be reused after it."""
        self.u.PostThreadMessageW(self.thread, 0x0012, 0, 0)  # WM_QUIT

    def owner(self, hwnd):
        pid = w.DWORD()
        if not self.u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid)):
            return 0
        return pid.value


class Flashes:
    """with Flashes() as signals: signals.wait(seconds) -> handles of KakaoTalk windows that flashed, else []."""

    def __init__(self):
        self._shell, self._thread = None, None
        self._changed = threading.Condition()  # guards what follows: the signal thread writes it, wait() reads it
        self._registered, self._ended, self._pending = False, None, []

    def __enter__(self):
        self._shell = _Shell()
        self._thread = threading.Thread(target=self._listen, name="agent-kakao-flashes", daemon=True)
        try:
            self._thread.start()
            with self._changed:
                while not self._registered and self._ended is None:
                    self._changed.wait(_POLL)
                if self._ended is not None:
                    raise self._ended
        except BaseException:
            self.__exit__()
            raise
        return self

    def __exit__(self, *exc):
        with self._changed:
            # Before it has registered it has no queue to post to; once it has ended its id may be another thread's.
            self._changed.wait_for(lambda: self._registered or self._ended is not None, _LET_GO)
            if self._ended is None:
                self._shell.quit()
        if self._thread.is_alive():  # not when it could not even be started: that error is the one to tell
            self._thread.join(_LET_GO)

    def _listen(self):
        """The signal thread. However it ends, the caller's thread is told: it must not go on waiting for a signal
        that can no longer come."""
        ended = KeyboardInterrupt()  # listen() came back: asked to quit, which is a stop
        try:
            self._shell.open(self._receive)
            try:
                with self._changed:
                    self._registered = True
                    self._changed.notify_all()
                self._shell.listen()
            finally:
                self._shell.close()
        except BaseException as error:
            ended = error
        with self._changed:
            self._ended = ended
            self._changed.notify_all()

    def _receive(self, code, hwnd):
        if code == HSHELL_FLASH:
            with self._changed:
                if hwnd not in self._pending and len(self._pending) < _MAX_PENDING:
                    self._pending.append(hwnd)
                    self._changed.notify_all()

    def wait(self, seconds):
        """Wait up to `seconds`; return as soon as a window of a running KakaoTalk has flashed, also if that was
        before this call. A flash of anything else is dropped after one look at the process that owns it."""
        deadline = time.monotonic() + seconds
        while True:
            with self._changed:
                if not self._pending and self._ended is None:  # in short steps: Ctrl+C is heard only between them
                    self._changed.wait(min(_POLL, max(0, deadline - time.monotonic())))
                if self._ended is not None:
                    raise self._ended
                pending, self._pending = self._pending, []
            kakao, found = {}, []
            for hwnd in pending:
                pid = self._shell.owner(hwnd)
                if pid and pid not in kakao:
                    kakao[pid] = self._shell.identity(pid) is not None  # asked afresh each time: never pinned
                if pid and kakao[pid]:
                    found.append(hwnd)
            if found or time.monotonic() >= deadline:
                return found
