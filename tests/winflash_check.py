"""Run with PYTHONPATH=. python tests/winflash_check.py on Linux, macOS or Windows.

Only made-up window handles and process ids are used; no desktop is touched.
"""
import ctypes
from pathlib import Path
import types
import unittest
from unittest.mock import patch

from agent_kakao.backends import winflash as flash
from agent_kakao.errors import KakaoError

KAKAO, OTHER = 42, 99                              # process ids
CHAT, MAIN, FOREIGN, GONE = 100, 101, 200, 300     # window handles
FLASH = flash.HSHELL_FLASH


class Clock:
    now = 0.0

    def __call__(self):
        return self.now


class Shell:
    """Stands in for winflash._Shell: scripted shell hook messages, and a record of what was asked about windows."""

    def __init__(self, clock):
        self.clock, self.receive, self.scheduled = clock, None, []
        self.owners, self.kakao = {CHAT: KAKAO, MAIN: KAKAO, FOREIGN: OTHER}, {KAKAO: 123}
        self.opened = self.closed = 0
        self.asked, self.pumps = [], []
        self.open_error = self.pump_error = None
        self.quit = False

    def open(self, receive):
        if self.open_error:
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

    def at(self, when, code, hwnd):
        self.scheduled.append((when, len(self.scheduled), code, hwnd))
        self.scheduled.sort()

    def pump(self, seconds):
        self.pumps.append(seconds)
        if self.pump_error:
            raise self.pump_error
        self.clock.now += seconds
        while self.scheduled and self.scheduled[0][0] <= self.clock.now + 1e-9:
            _, _, code, hwnd = self.scheduled.pop(0)
            self.receive(code, hwnd)
        return not self.quit


class Signals(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.shell = Shell(self.clock)
        for patcher in (patch.object(flash, "_Shell", return_value=self.shell),
                        patch.object(flash.time, "monotonic", self.clock)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_a_flash_of_a_kakaotalk_window_comes_up_at_once(self):
        self.shell.at(0.05, FLASH, CHAT)
        with flash.Flashes() as signals:
            self.assertEqual(signals.wait(10), [CHAT])
        self.assertLessEqual(self.clock.now, 0.050001)
        self.assertEqual((self.shell.opened, self.shell.closed), (1, 1))

    def test_other_codes_are_dropped_without_a_look_at_the_window(self):
        for code in (1, 2, 4, 6, 0x8004, 16):  # created, destroyed, activated, redraw, rude activation, monitor changed
            self.shell.at(0.05, code, CHAT)
        with flash.Flashes() as signals:
            self.assertEqual(signals.wait(0.3), [])
        self.assertEqual(self.shell.asked, [])

    def test_another_apps_window_is_dropped_after_the_process_check_alone(self):
        self.shell.at(0.05, FLASH, FOREIGN)
        self.shell.at(0.05, FLASH, GONE)
        with flash.Flashes() as signals:
            self.assertEqual(signals.wait(0.3), [])
        self.assertEqual(self.shell.asked, [("owner", FOREIGN), ("identity", OTHER), ("owner", GONE)])

    def test_a_burst_is_one_handle_and_two_windows_keep_their_order(self):
        for i in range(11):
            self.shell.at(0.010 + i * 0.001, FLASH, CHAT)
        self.shell.at(0.030, FLASH, MAIN)
        with flash.Flashes() as signals:
            self.assertEqual(signals.wait(1), [CHAT, MAIN])
        self.assertEqual(self.shell.asked.count(("identity", KAKAO)), 1)

    def test_what_piles_up_between_two_waits_is_bounded(self):
        for hwnd in range(1000, 1000 + flash._MAX_PENDING + 50):
            self.shell.owners[hwnd] = KAKAO
            self.shell.at(0.01, FLASH, hwnd)
        with flash.Flashes() as signals:
            self.assertEqual(len(signals.wait(1)), flash._MAX_PENDING)

    def test_a_wait_ends_on_time_and_zero_seconds_still_looks_once(self):
        with flash.Flashes() as signals:
            self.assertEqual(signals.wait(0.127), [])
            self.assertGreaterEqual(self.clock.now, 0.127)    # Bridge.watch counts an empty wait as all of its time
            self.assertLessEqual(self.clock.now, 0.127001)
            before = len(self.shell.pumps)
            self.shell.at(self.clock.now, FLASH, CHAT)
            self.assertEqual(signals.wait(0), [CHAT])
            self.assertEqual(self.shell.pumps[before:], [0])

    def test_kakaotalk_that_started_again_is_still_heard(self):        # Review Focus 4
        with flash.Flashes() as signals:
            self.shell.kakao = {}                                       # KakaoTalk exited
            self.shell.at(0.05, FLASH, CHAT)
            self.assertEqual(signals.wait(0.1), [])
            self.shell.owners[500], self.shell.kakao = 77, {77: 456}    # a new process with a new window
            self.shell.at(self.clock.now + 0.05, FLASH, 500)
            self.assertEqual(signals.wait(0.1), [500])

    def test_a_quit_request_is_a_stop_and_a_failed_wait_an_error_and_both_let_go(self):
        self.shell.quit = True
        with self.assertRaises(KeyboardInterrupt), flash.Flashes() as signals:
            signals.wait(1)
        self.shell.quit, self.shell.pump_error = False, KakaoError("signal_pump_failed", "synthetic")
        with self.assertRaises(KakaoError) as caught, flash.Flashes() as signals:
            signals.wait(1)
        self.assertEqual(caught.exception.code, "signal_pump_failed")
        self.assertEqual((self.shell.opened, self.shell.closed), (2, 2))

    def test_a_refused_registration_is_an_error_before_any_wait(self):
        self.shell.open_error = KakaoError("signal_hook_failed", "synthetic")
        with self.assertRaises(KakaoError) as caught:
            with flash.Flashes():
                self.fail("entered")
        self.assertEqual(caught.exception.code, "signal_hook_failed")
        self.assertEqual(self.shell.pumps, [])


def bare(**results):
    """A _Shell with no DLL behind it: user32 is a namespace that records each call and answers from `results`."""
    native, calls = object.__new__(flash._Shell), []
    answers = {"CreateWindowExW": 555, "RegisterWindowMessageW": 0xC0DE, "RegisterShellHookWindow": 1,
               "DeregisterShellHookWindow": 1, "DestroyWindow": 1, **results}

    def recorded(name):
        return lambda *args: calls.append((name, *args)) or answers[name]
    native.u = types.SimpleNamespace(**{name: recorded(name) for name in answers})
    return native, calls


def queued(native, *messages):
    """Let pump() see these (hwnd, message, wParam, lParam) once; returns what it dispatched instead of handing over."""
    pending, dispatched = list(messages), []

    def peek(pointer, *_):
        if not pending:
            return 0
        pointer._obj.hWnd, pointer._obj.message, pointer._obj.wParam, pointer._obj.lParam = pending.pop(0)
        return 1
    native.u.MsgWaitForMultipleObjectsEx = lambda *_: 0
    native.u.PeekMessageW, native.u.TranslateMessage = peek, lambda *_: 0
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

    def test_pump_hands_over_this_windows_shell_messages_and_dispatches_everything_else(self):
        native, _ = bare()
        got = []
        native.open(lambda code, hwnd: got.append((code, hwnd)))
        dispatched = queued(native, (555, 0xC0DE, FLASH, CHAT), (555, 0xC0DE, 6, CHAT), (777, 0xC0DE, FLASH, CHAT),
                            (555, 0x0113, 1, 2))
        self.assertTrue(native.pump(0.05))
        self.assertEqual(got, [(FLASH, CHAT), (6, CHAT)])
        self.assertEqual(dispatched, [(777, 0xC0DE), (555, 0x0113)])

    def test_pump_reports_a_quit_request_and_a_failed_wait(self):
        native, _ = bare()
        native.open(lambda *_: None)
        queued(native, (0, 0x0012, 0, 0))                               # WM_QUIT
        self.assertFalse(native.pump(0.05))
        native.u.MsgWaitForMultipleObjectsEx = lambda *_: 0xFFFFFFFF    # WAIT_FAILED
        with self.assertRaises(KakaoError) as caught:
            native.pump(0.05)
        self.assertEqual(caught.exception.code, "signal_pump_failed")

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
