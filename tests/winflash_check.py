"""Run with PYTHONPATH=. python tests/winflash_check.py on Linux, macOS or Windows.

Only made-up window handles and process ids are used; no desktop is touched.
"""
import _thread
import ctypes
from pathlib import Path
import queue
import signal
import threading
import time
import types
import unittest
from unittest.mock import patch

from agent_kakao.backends import winflash as flash
from agent_kakao.errors import KakaoError

KAKAO, OTHER = 42, 99                              # process ids
CHAT, MAIN, FOREIGN, GONE = 100, 101, 200, 300     # window handles
FLASH = flash.HSHELL_FLASH
LONG, SOON = 30, 10                                # seconds: a wait nobody should sit out, and "well before its end"


class Shell:
    """Stands in for winflash._Shell: a message queue with no window behind it, and a record of what was asked about
    windows. As on Windows, what is posted stays in the queue until some thread is in listen()."""

    def __init__(self):
        self.messages, self.receive = queue.Queue(), None
        self.owners, self.kakao = {CHAT: KAKAO, MAIN: KAKAO, FOREIGN: OTHER}, {KAKAO: 123}
        self.opened = self.closed = 0
        self.asked, self.open_error = [], None

    def open(self, receive):
        if self.open_error:
            time.sleep(0.1)                         # by then a caller that does not wait for it would be reading rooms
            raise self.open_error
        self.opened, self.receive = self.opened + 1, receive

    def close(self):
        self.closed += 1

    def owner(self, hwnd):
        self.asked.append(("owner", hwnd))
        return self.owners.get(hwnd, 0)

    def identity(self, pid):
        self.asked.append(("identity", pid))
        return self.kakao.get(pid)

    def post(self, *messages):
        """(code, hwnd) is a shell notification, None a quit request, an exception a wait that fails with it."""
        for message in messages:
            self.messages.put(message)

    def quit(self):
        if self.opened:                             # a thread has no queue before it has made a window
            self.post(None)

    def listen(self):
        while (message := self.messages.get()) is not None:
            if isinstance(message, threading.Event):
                message.set()
            elif isinstance(message, Exception):
                raise message
            else:
                self.receive(*message)

    def handled(self):
        """True once everything posted so far has been taken from the queue; False when nobody takes it."""
        reached = threading.Event()
        self.post(reached)
        return reached.wait(SOON)


def later(seconds, do, *args):
    timer = threading.Timer(seconds, do, args)
    timer.daemon = True
    timer.start()


class Signals(unittest.TestCase):
    def setUp(self):
        self.shell, self.before = Shell(), set(threading.enumerate())
        for patcher in (patch.object(flash, "_Shell", return_value=self.shell), patch.object(flash, "_LET_GO", LONG)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(signal.signal, signal.SIGINT, signal.signal(signal.SIGINT, signal.default_int_handler))

    def left(self):
        """The threads that a Flashes started and that are still there."""
        return [t for t in threading.enumerate() if t not in self.before and not isinstance(t, threading.Timer)]

    def flashed(self, signals, *hwnds):
        """What the next wait() gives when these windows flashed while the caller did something else."""
        self.shell.post(*((FLASH, hwnd) for hwnd in hwnds))
        self.assertTrue(self.shell.handled(), "nobody took the window's messages")
        return signals.wait(0)

    def test_the_windows_messages_are_taken_while_the_caller_is_busy(self):
        with flash.Flashes() as signals:                                # no wait() yet: a read, or a --hook command
            self.assertEqual(self.flashed(signals, CHAT, MAIN, CHAT), [CHAT, MAIN])  # none lost, each window once
            self.assertEqual(signals.wait(0), [], "handed over a second time")

    def test_a_flash_of_a_kakaotalk_window_ends_the_wait_at_once(self):
        with flash.Flashes() as signals:
            later(0.1, self.shell.post, (FLASH, CHAT))
            began = time.monotonic()
            self.assertEqual(signals.wait(LONG), [CHAT])
            self.assertLess(time.monotonic() - began, SOON)
        self.assertEqual((self.shell.opened, self.shell.closed, self.left()), (1, 1, []))

    def test_other_codes_are_dropped_without_a_look_at_the_window(self):
        with flash.Flashes() as signals:
            for code in (1, 2, 4, 6, 0x8004, 16):   # created, destroyed, activated, redraw, rude activation, monitor
                self.shell.post((code, CHAT))
            self.assertEqual(self.flashed(signals), [])
        self.assertEqual(self.shell.asked, [])

    def test_another_apps_window_is_dropped_after_the_process_check_alone(self):
        with flash.Flashes() as signals:
            self.assertEqual(self.flashed(signals, FOREIGN, GONE), [])
        self.assertEqual(self.shell.asked, [("owner", FOREIGN), ("identity", OTHER), ("owner", GONE)])

    def test_a_burst_is_one_handle_and_its_process_is_checked_once(self):
        with flash.Flashes() as signals:
            self.assertEqual(self.flashed(signals, *[CHAT] * 11, MAIN), [CHAT, MAIN])
        self.assertEqual(self.shell.asked, [("owner", CHAT), ("identity", KAKAO), ("owner", MAIN)])

    def test_what_piles_up_between_two_waits_is_bounded(self):
        many = range(1000, 1000 + flash._MAX_PENDING + 50)
        self.shell.owners.update(dict.fromkeys(many, KAKAO))
        with flash.Flashes() as signals:
            self.assertEqual(len(self.flashed(signals, *many)), flash._MAX_PENDING)

    def test_an_empty_wait_takes_all_of_its_time(self):                 # Bridge.watch counts on it
        with flash.Flashes() as signals:
            for seconds in (0, 0.127):
                began = time.monotonic()
                self.assertEqual(signals.wait(seconds), [])
                self.assertGreaterEqual(time.monotonic() - began, seconds)

    def test_a_process_is_asked_about_again_on_every_wait(self):        # Review Focus 4: KakaoTalk starts again
        with flash.Flashes() as signals:
            self.assertEqual(self.flashed(signals, FOREIGN, CHAT), [CHAT])
            self.shell.kakao = {OTHER: 456}                             # and pids are used again, the other way round
            self.assertEqual(self.flashed(signals, FOREIGN, CHAT), [FOREIGN])

    def test_a_quit_request_is_a_stop_and_a_failure_an_error_whenever_it_comes(self):
        failure = KakaoError("signal_pump_failed", "synthetic")
        for message, raised in ((None, KeyboardInterrupt), (failure, KakaoError)):
            for delay in (0, 0.15):                                     # before the wait, and in the middle of it
                with self.subTest(raised=raised, delay=delay):
                    with self.assertRaises(raised), flash.Flashes() as signals:
                        later(delay, self.shell.post, message)
                        time.sleep(0.05)
                        began = time.monotonic()
                        try:
                            signals.wait(LONG)
                        finally:
                            self.assertLess(time.monotonic() - began, SOON)
                    self.assertEqual(self.left(), [])
                    self.assertTrue(self.shell.messages.empty(), "WM_QUIT for a thread that is gone")
        self.assertEqual((self.shell.opened, self.shell.closed), (4, 4))

    def test_a_refused_registration_is_an_error_on_entering_and_leaves_no_thread(self):
        self.shell.open_error = KakaoError("signal_hook_failed", "synthetic")
        with self.assertRaises(KakaoError) as caught, flash.Flashes():
            self.fail("entered")
        self.assertEqual((caught.exception.code, self.left()), ("signal_hook_failed", []))

    def test_ctrl_c_is_heard_in_the_middle_of_a_long_wait(self):
        with self.assertRaises(KeyboardInterrupt), flash.Flashes() as signals:
            later(0.1, _thread.interrupt_main)
            began = time.monotonic()
            try:
                signals.wait(LONG)
            finally:
                self.assertLess(time.monotonic() - began, SOON)
        self.assertEqual(self.shell.closed, 1)

    def test_ctrl_c_while_it_starts_lets_go_too(self):
        opened = self.shell.open

        def slow(receive):
            _thread.interrupt_main()
            time.sleep(0.2)
            opened(receive)
        self.shell.open = slow
        with self.assertRaises(KeyboardInterrupt), flash.Flashes():
            self.fail("entered")
        self.assertEqual((self.shell.opened, self.shell.closed, self.left()), (1, 1, []))

    def test_a_thread_that_cannot_start_is_told_as_it_is(self):         # no threads left, or Ctrl+C at that very moment
        for reason in (RuntimeError("can't start new thread"), KeyboardInterrupt()):
            with self.subTest(reason=reason), patch.object(flash, "_LET_GO", 0.05), \
                    patch.object(threading.Thread, "start", side_effect=reason):
                with self.assertRaises(type(reason)) as caught, flash.Flashes():
                    self.fail("entered")
                self.assertIs(caught.exception, reason)

    def test_a_thread_that_does_not_stop_does_not_keep_the_program(self):
        with patch.object(flash, "_LET_GO", 0.05), patch.object(self.shell, "quit", lambda: None):
            began = time.monotonic()
            with flash.Flashes():
                pass
            self.assertLess(time.monotonic() - began, SOON)
        stuck = self.left()
        self.shell.quit()
        for thread in stuck:
            thread.join(SOON)
        self.assertEqual([thread.daemon for thread in stuck], [True], "only a daemon thread lets the process end")


def bare(**results):
    """A _Shell with no DLL behind it: user32 is a namespace that records each call and answers from `results`."""
    native, calls = object.__new__(flash._Shell), []
    answers = {"CreateWindowExW": 555, "RegisterWindowMessageW": 0xC0DE, "RegisterShellHookWindow": 1,
               "DeregisterShellHookWindow": 1, "DestroyWindow": 1, "PostThreadMessageW": 1, **results}

    def recorded(name):
        return lambda *args: calls.append((name, *args)) or answers[name]
    native.u = types.SimpleNamespace(**{name: recorded(name) for name in answers})
    return native, calls


def queued(native, *messages, end=0):
    """Let listen() get these (hwnd, message, wParam, lParam) and then `end`: 0 is WM_QUIT, -1 a failure.
    Returns what it dispatched instead of handing over."""
    pending, dispatched = list(messages), []

    def get(pointer, *_):
        if not pending:
            return end
        pointer._obj.hWnd, pointer._obj.message, pointer._obj.wParam, pointer._obj.lParam = pending.pop(0)
        return 1
    native.u.GetMessageW, native.u.TranslateMessage = get, lambda *_: 0
    native.u.DispatchMessageW = lambda pointer: dispatched.append((pointer._obj.hWnd, pointer._obj.message))
    return dispatched


class Native(unittest.TestCase):
    def test_the_window_is_message_only_registered_and_then_undone_in_reverse(self):
        native, calls = bare()
        native.open(lambda *_: None)
        self.assertEqual((calls[0][0], calls[0][2], calls[0][4], calls[0][9]),
                         ("CreateWindowExW", "Static", 0, flash.HWND_MESSAGE))  # class, style, parent
        self.assertEqual(calls[1:], [("RegisterWindowMessageW", "SHELLHOOK"), ("RegisterShellHookWindow", 555)])
        native.close()
        native.close()
        self.assertEqual(calls[3:], [("DeregisterShellHookWindow", 555), ("DestroyWindow", 555)])

    def test_a_half_done_open_leaves_nothing_behind(self):
        for failing, undone in (("CreateWindowExW", []), ("RegisterWindowMessageW", ["DestroyWindow"]),
                                ("RegisterShellHookWindow", ["DestroyWindow"])):
            with self.subTest(failing=failing):
                native, calls = bare(**{failing: 0})
                with self.assertRaises(KakaoError) as caught:
                    native.open(lambda *_: None)
                native.close()
                self.assertEqual(caught.exception.code, "signal_hook_failed")
                self.assertEqual([c[0] for c in calls if c[0].startswith(("Deregister", "Destroy"))], undone)

    def test_listen_hands_over_this_windows_shell_messages_and_dispatches_everything_else(self):
        native, _ = bare()
        got = []
        native.open(lambda code, hwnd: got.append((code, hwnd)))
        dispatched = queued(native, (555, 0xC0DE, FLASH, CHAT), (555, 0xC0DE, 6, CHAT), (777, 0xC0DE, FLASH, CHAT),
                            (555, 0x0113, 1, 2))
        native.listen()                                                 # comes back at WM_QUIT
        self.assertEqual(got, [(FLASH, CHAT), (6, CHAT)])
        self.assertEqual(dispatched, [(777, 0xC0DE), (555, 0x0113)])

    def test_a_handle_with_the_top_bit_set_comes_out_as_enumwindows_gives_it(self):
        native, _ = bare()
        got = []
        native.open(lambda code, hwnd: got.append(hwnd))
        queued(native, (555, 0xC0DE, FLASH, -8))                        # sign-extended, as LPARAM carries it
        native.listen()
        self.assertEqual(got, [ctypes.c_void_p(-8).value])

    def test_a_failed_wait_for_messages_is_an_error(self):
        native, _ = bare()
        native.open(lambda *_: None)
        queued(native, end=-1)
        with self.assertRaises(KakaoError) as caught:
            native.listen()
        self.assertEqual(caught.exception.code, "signal_pump_failed")

    def test_quit_goes_to_the_thread_that_opened_the_window(self):
        native, calls = bare()
        opener = threading.Thread(target=native.open, args=(lambda *_: None,))
        opener.start()
        opener.join()
        native.quit()                                                   # from this thread
        self.assertEqual(calls[-1], ("PostThreadMessageW", opener.native_id, 0x0012, 0, 0))  # WM_QUIT

    def test_owner_is_the_windows_process_or_zero(self):
        native, _ = bare()

        def thread_of(hwnd, pointer):
            pointer._obj.value = KAKAO
            return 7 if hwnd == CHAT else 0
        native.u.GetWindowThreadProcessId = thread_of
        self.assertEqual((native.owner(CHAT), native.owner(GONE)), (KAKAO, 0))


class Module(unittest.TestCase):
    def test_no_window_text_or_hook_api_exists_in_the_module(self):
        source = Path(flash.__file__).read_text("utf-8")
        for name in ("GetWindowText", "SendMessage", "GETTEXT", "GetDlgItemText", "OpenClipboard", "GetClassName",
                     "SetWindowsHookEx", "SetWinEventHook"):
            self.assertNotIn(name, source)

    def test_off_windows_the_import_is_safe_and_entering_says_unsupported(self):
        with patch.object(flash.sys, "platform", "linux"), self.assertRaises(KakaoError) as caught:
            with flash.Flashes():
                self.fail("entered")
        self.assertEqual(caught.exception.code, "signal_unsupported")

    def test_win32_attention_is_this_signal_and_nothing_native_runs_before_the_with(self):
        from agent_kakao.backends import windows
        with patch.object(flash, "_Shell", side_effect=AssertionError("native code before the with block")):
            signals = object.__new__(windows.Win32).attention()
        self.assertIsInstance(signals, flash.Flashes)


if __name__ == "__main__":
    unittest.main(verbosity=2)
