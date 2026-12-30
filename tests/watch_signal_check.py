"""Run: python tests/watch_signal_check.py. watch --on-signal on a scripted fake: when each room is read and why,
that no room is ever opened, and what the CLI prints. No KakaoTalk and no real clock."""
import errno
import io
import json
import os
import sys
import time

from fakes import capture, code, json_values, room, run_all, signal_room

from agent_kakao import cli, stream
from agent_kakao.errors import KakaoError

A = {"a": {"title": "방"}}
AB = {"a": {"title": "방"}, "b": {"title": "다른방"}}
OLD = "[상대] [09:00] 먼저 있던 글"


def say(c, when, hwnd, text):
    """A message that shows up in that window's transcript at `when`, with no signal of its own."""
    c.win.at(when, lambda: c.win.room_lines[hwnd].append(f"[상대] [09:01] {text}"))


def watch(c, *aliases, **kw):
    """An on-signal watch with the CLI's backup interval unless the check gives one: (its result, what on_error got)."""
    notes = []
    kw.setdefault("interval", 60)
    return c.b.watch(list(aliases) or ["a"], on_signal=True, on_error=notes.append, **kw), notes


def texts(result):
    return [(e["room"], e["message"]["text"]) for e in result["events"] if "message" in e]


def counts(start=0, signal=0, opened=0, backup=0):
    return {"start": start, "signal": signal, "opened": opened, "backup": backup}


def summary(notes):
    assert [n["type"] for n in notes].count("summary") == 1 and notes[-1]["type"] == "summary", notes
    return notes[-1]["reads"], notes[-1]["stopped"]


def set_back(c, when, seconds):
    """The system clock is set back by `seconds` at `when`. c.clock goes on as the time that really passes (the script
    and the signal wait run on it); only the Bridge's own clock shows the step."""
    back = []
    c.b.now = lambda: c.clock.t - sum(back)
    c.win.at(when, lambda: back.append(seconds))


# --- when nothing flashes ---

def test_without_a_flash_a_room_is_read_only_every_interval():
    with signal_room(A, {1: "방"}) as c:
        c.win.room_lines[1] = [OLD]
        say(c, 1030, 1, "신호 없이 온 글")
        r, notes = watch(c, interval=60, duration=130)
        assert c.win.reads == [(1000.0, 1), (1060.0, 1), (1120.0, 1)]
        assert texts(r) == [("a", "신호 없이 온 글")] and r["errors"] == {}
        assert summary(notes) == (counts(start=1, backup=2), "duration")
        assert c.clock.t == 1130 and max(c.win.waits) <= 60 and (c.win.attached, c.win.detached) == (1, 1)
    with signal_room(A, {1: "방"}) as c:
        watch(c, interval=1, duration=11)
        assert [t for t, _ in c.win.reads] == [1000.0, 1005.0, 1010.0], "the backup interval is 5 seconds or more"


def test_when_the_signal_cannot_be_attached_nothing_is_read():
    with signal_room(A, {1: "방"}) as c:
        c.win.attach_error = KakaoError("signal_hook_failed", "synthetic")
        assert code(lambda: c.b.watch(["a"], on_signal=True, duration=5)) == "signal_hook_failed"
        assert c.win.attempts == [] and c.clock.t == 1000


def test_a_backend_without_the_signal_is_refused_before_anything_is_read():
    with room(A) as c:                                   # a plain FakeWin has no attention()
        read = []
        c.win.read_raw = lambda hwnd: read.append(hwnd) or ""
        assert code(lambda: c.b.watch(["a"], on_signal=True, duration=5)) == "signal_unsupported"
        assert read == [] and c.win.calls == []


def test_a_closed_room_is_never_opened_and_is_read_within_five_seconds_of_opening():
    with signal_room(AB, {1: "방"}) as c:
        c.win.openable = {"다른방"}                       # auto_open is on by default: opening it would work
        c.win.room_lines[2] = [OLD]
        c.win.at(1012, lambda: c.win.windows.update({2: "다른방"}))
        say(c, 1030, 2, "열린 뒤에 온 글")
        r, notes = watch(c, "a", "b", interval=20, duration=45)
        assert c.win.calls == [], "open_room is never called"
        assert notes[:2] == [{"type": "error", "room": "b", "code": "room_not_open"}, {"type": "recovered", "room": "b"}]
        assert [t for t, hwnd in c.win.reads if hwnd == 2] == [1015.0, 1035.0], "looked for at 1005, 1010 and 1015"
        assert texts(r) == [("b", "열린 뒤에 온 글")], "its first read is the baseline"
        assert r["errors"] == {} and summary(notes) == (counts(start=1, opened=1, backup=3), "duration")


def test_a_room_closed_and_opened_again_reports_what_came_meanwhile():
    with signal_room(A, {1: "방"}) as c:
        c.win.room_lines[1] = [OLD]
        c.win.at(1002, lambda: c.win.windows.pop(1))
        say(c, 1010, 1, "닫혀 있던 동안 온 글")
        c.win.at(1021, lambda: (c.win.windows.update({7: "방"}), c.win.room_lines.update({7: c.win.room_lines[1]})))
        r, notes = watch(c, interval=5, duration=30)
        assert c.win.reads == [(1000.0, 1), (1025.0, 7)] and c.win.calls == []
        assert texts(r) == [("a", "닫혀 있던 동안 온 글")]
        assert [n["type"] for n in notes] == ["error", "recovered", "summary"]


def test_a_room_that_keeps_failing_is_tried_less_often_on_its_backup_turns():
    with signal_room(AB, {1: "방", 2: "다른방"}) as c:
        c.win.read_error[2] = KakaoError("clipboard_busy", "stuck")
        r, notes = watch(c, "a", "b", interval=5, duration=96)
        assert [t for t, hwnd in c.win.attempts if hwnd == 2] == [1000.0, 1005.0, 1015.0, 1035.0, 1075.0]
        assert [n for n in notes if n["type"] == "error"] == [{"type": "error", "room": "b", "code": "clipboard_busy"}]
        assert r["errors"] == {"b": "clipboard_busy"} and summary(notes) == (counts(start=1, backup=19), "duration")


def test_nothing_open_is_no_rooms_but_a_named_closed_room_is_waited_for():
    with signal_room(A, {}) as c:
        assert code(lambda: c.b.watch(on_signal=True, duration=5)) == "no_rooms" and c.win.attached == 0
        r, notes = watch(c, "a", duration=12)
        assert r["errors"] == {"a": "room_not_open"} and c.win.attempts == [] and c.win.calls == []
        assert c.clock.t == 1012 and max(c.win.waits) <= 5


def test_ctrl_c_and_an_unexpected_failure_both_detach_and_still_hand_over_the_summary():
    for failure, stopped in ((KeyboardInterrupt, "signal"), (RuntimeError, "error")):
        with signal_room(A, {1: "방"}) as c:
            def fail(failure=failure):
                raise failure
            c.win.at(1030, fail)
            notes = []
            try:
                c.b.watch(["a"], interval=60, on_signal=True, on_error=notes.append)
            except failure:
                pass
            else:
                raise AssertionError("the failure must reach the caller")
            assert summary(notes) == (counts(start=1), stopped) and (c.win.attached, c.win.detached) == (1, 1)


def test_since_last_resumes_here_as_in_the_polling_watch():
    with signal_room(A, {1: "방"}) as c:
        c.win.room_lines[1] = [OLD]
        assert texts(watch(c, duration=6, since_last=True)[0]) == [], "the first look is the baseline"
        c.win.room_lines[1].append("[상대] [09:01] 꺼져 있던 동안 온 글")
        assert texts(watch(c, duration=6, since_last=True)[0]) == [("a", "꺼져 있던 동안 온 글")]
        assert texts(watch(c, duration=6, since_last=True)[0]) == [], "a restart never replays"
        assert texts(c.b.watch(["a"], (), duration=6, since_last=True)) == [], "the polling watch shares that cursor"


def test_the_polling_watch_is_untouched():
    with signal_room(AB, {1: "방"}) as c:
        c.win.openable = {"다른방"}
        c.b.watch(["a", "b"], interval=5, duration=5)
        assert c.win.attached == 0 and ("open_room", "다른방") in c.win.calls, "auto_open still opens a closed room there"


def test_after_an_on_signal_watch_the_same_bridge_opens_rooms_again():
    with signal_room(AB, {1: "방"}) as c:
        c.win.openable = {"다른방"}
        watch(c, "a", "b", duration=6)
        assert c.win.calls == []
        c.b.watch(["a", "b"], interval=5, duration=5)
        assert ("open_room", "다른방") in c.win.calls, "never opening a room is for the on-signal watch only"


# --- when a window flashes ---

def test_a_flash_reads_only_that_room_a_second_and_a_half_later():
    with signal_room(AB, {1: "방", 2: "다른방"}) as c:
        c.win.room_lines[1] = [OLD]
        c.win.flash(1010, 1)
        say(c, 1010, 1, "깜빡이며 온 글")
        r, notes = watch(c, "a", "b", duration=20)
        assert c.win.reads == [(1000.0, 1), (1000.0, 2), (1011.5, 1)]
        assert texts(r) == [("a", "깜빡이며 온 글")] and summary(notes) == (counts(start=2, signal=1), "duration")


def test_one_message_costs_two_reads_and_the_second_catches_what_the_first_could_not():
    with signal_room(A, {1: "방"}) as c:
        c.win.room_lines[1] = [OLD]
        c.win.flash(1010, 1, times=11)                       # one arrival: 1010 to 1020.6, 1.06 s apart
        say(c, 1012, 1, "첫 읽기보다 늦게 보인 글")
        say(c, 1018, 1, "깜빡이는 중에 온 글")
        r, notes = watch(c, duration=60)
        assert c.win.reads == [(1000.0, 1), (1011.5, 1), (1026.5, 1)]
        assert texts(r) == [("a", "첫 읽기보다 늦게 보인 글"), ("a", "깜빡이는 중에 온 글")]
        assert summary(notes) == (counts(start=1, signal=2), "duration")


def test_flashing_that_never_stops_is_read_once_every_fifteen_seconds():
    with signal_room(A, {1: "방"}) as c:
        c.win.flash(1010, 1, times=57)                       # a minute of it
        watch(c, duration=75)
        assert [t for t, _ in c.win.reads] == [1000.0, 1011.5, 1026.5, 1041.5, 1056.5, 1071.5]


def test_two_reads_of_a_room_are_never_closer_than_five_seconds():
    with signal_room(A, {1: "방"}) as c:
        c.win.flash(1001, 1)                                 # one second after the first read
        watch(c, duration=20)
        assert [t for t, _ in c.win.reads] == [1000.0, 1005.0]
    with signal_room(A, {1: "방"}) as c:
        c.win.flash(1059.5, 1)                               # half a second before a backup read
        r, notes = watch(c, interval=60, duration=80)
        assert [t for t, _ in c.win.reads] == [1000.0, 1060.0, 1065.0], "the flash keeps its own read, 5 s on"
        assert summary(notes) == (counts(start=1, signal=1, backup=1), "duration")


def test_a_slow_read_does_not_turn_one_burst_into_several():           # Review Focus 1
    with signal_room(A, {1: "방"}) as c:
        c.win.read_takes = 4                                 # another command holds the UI lock, or the copy is slow
        c.win.flash(1010, 1, times=57)
        watch(c, duration=75)
        assert [t for t, _ in c.win.attempts] == [1000.0, 1011.5, 1030.5, 1049.5, 1068.5], "15 s after each read ends"


def test_a_flash_after_three_quiet_seconds_starts_a_new_burst():
    with signal_room(A, {1: "방"}) as c:
        c.win.flash(1010, 1, times=11)                       # ends at 1020.6
        c.win.flash(1024, 1, times=3)                        # 3.4 s later
        watch(c, duration=60)
        assert [t for t, _ in c.win.reads] == [1000.0, 1011.5, 1025.5, 1040.5]


def test_other_windows_and_a_flash_at_the_very_end_cause_no_read():
    with signal_room(AB, {1: "방", 2: "다른방"}) as c:
        c.win.flash(1010, 99, times=11)                      # the main window: no chat window has this handle
        c.win.flash(1012, 2, times=11)                       # an open room that is not being watched
        c.win.flash(1029, 1)                                 # its read would be due at 1030.5
        watch(c, "a", duration=30)
        assert c.win.reads == [(1000.0, 1)] and c.clock.t == 1030


def test_two_rooms_that_flash_together_are_both_read():      # Review Focus 3
    with signal_room(AB, {1: "방", 2: "다른방"}) as c:
        c.win.flash(1010, 1)
        c.win.flash(1010, 2)
        watch(c, "a", "b", duration=20)
        assert c.win.reads == [(1000.0, 1), (1000.0, 2), (1011.5, 1), (1011.5, 2)]


def test_a_window_closed_before_its_read_is_not_opened_and_is_heard_again_under_a_new_handle():   # Review Focus 4
    with signal_room(A, {1: "방"}) as c:
        c.win.openable = {"방"}
        c.win.room_lines[1] = [OLD]
        c.win.flash(1010, 1)
        c.win.at(1011, lambda: c.win.windows.pop(1))
        c.win.at(1013, lambda: (c.win.windows.update({7: "방"}),
                                c.win.room_lines.update({7: [OLD, "[상대] [09:01] 닫혀 있던 동안 온 글"]})))
        c.win.flash(1030, 7)
        say(c, 1030, 7, "다시 열린 뒤 온 글")
        r, notes = watch(c, duration=45)
        assert c.win.calls == [] and c.win.reads == [(1000.0, 1), (1016.5, 7), (1031.5, 7)]
        assert texts(r) == [("a", "닫혀 있던 동안 온 글"), ("a", "다시 열린 뒤 온 글")]
        assert [n["type"] for n in notes] == ["error", "recovered", "summary"]


def test_a_room_that_cannot_be_read_gets_one_retry_and_then_only_its_backup_turns():           # Review Focus 2
    for times in (11, 1):                                    # a whole arrival, and a single flash
        with signal_room(A, {1: "방"}) as c:
            c.win.room_lines[1] = [OLD]
            c.win.at(1005, lambda: c.win.read_error.update({1: KakaoError("clipboard_has_non_text", "an image")}))
            c.win.flash(1010, 1, times=times)
            say(c, 1010, 1, "클립보드에 그림이 있을 때 온 글")
            c.win.at(1100, lambda: c.win.read_error.clear())
            r, notes = watch(c, interval=60, duration=200)
            assert [t for t, _ in c.win.attempts] == [1000.0, 1011.5, 1026.5, 1146.5], "no retry storm while it flashes"
            assert [n for n in notes if n["type"] != "summary"] == [
                {"type": "error", "room": "a", "code": "clipboard_has_non_text"}, {"type": "recovered", "room": "a"}]
            assert texts(r) == [("a", "클립보드에 그림이 있을 때 온 글")] and r["errors"] == {}


def test_a_system_clock_set_back_does_not_put_off_the_reads():
    with signal_room(A, {1: "방"}) as c:                          # set back during a quiet wait
        c.win.room_lines[1] = [OLD]
        set_back(c, 1020, 600)
        c.win.flash(1070, 1)
        say(c, 1070, 1, "시계가 뒤로 간 뒤 온 글")
        r, notes = watch(c, interval=60, duration=190)
        assert c.win.reads == [(1000.0, 1), (1060.0, 1), (1071.5, 1), (1131.5, 1)], c.win.reads
        assert texts(r) == [("a", "시계가 뒤로 간 뒤 온 글")] and c.clock.t == 1190
        assert summary(notes) == (counts(start=1, signal=1, backup=2), "duration")
    with signal_room(A, {1: "방"}) as c:                          # after it a burst, a failed read and its retry keep time
        c.win.room_lines[1] = [OLD]
        set_back(c, 1020, 600)
        c.win.at(1065, lambda: c.win.read_error.update({1: KakaoError("clipboard_has_non_text", "an image")}))
        c.win.flash(1070, 1, times=11)
        c.win.at(1080, lambda: c.win.read_error.clear())
        c.win.flash(1110, 1)
        watch(c, interval=60, duration=130)
        assert [t for t, _ in c.win.attempts] == [1000.0, 1060.0, 1071.5, 1086.5, 1111.5], c.win.attempts
    with signal_room(A, {1: "방"}) as c:                          # set back during the very wait that a flash ends
        c.win.room_lines[1] = [OLD]
        set_back(c, 1020, 600)
        c.win.flash(1025, 1)
        watch(c, interval=60, duration=100)
        assert c.win.reads[1][0] <= 1025 + 5, f"the flash was read at {c.win.reads[1][0]}"
        assert c.clock.t <= 1100 + 60, f"a watch of 100 seconds ended at {c.clock.t}"


# --- the CLI ---

def run_cli(c, *argv, stderr_encoding="utf-8"):
    """cli.main() on the fake bridge with both streams captured: (exit code, envelope, stderr lines as JSON)."""
    old_stderr, old_bridge = sys.stderr, cli.Bridge
    sys.stderr = err = io.TextIOWrapper(io.BytesIO(), encoding=stderr_encoding)
    cli.Bridge = lambda data, config: c.b
    try:
        exit_code, out = capture(lambda: cli.main(list(argv)))
    finally:
        sys.stderr, cli.Bridge = old_stderr, old_bridge
    err.flush()
    notes = [json.loads(line) for line in err.buffer.getvalue().decode("utf-8").splitlines()]
    return exit_code, json_values(out)[-1], notes


def test_the_flag_reaches_the_bridge_and_the_backup_interval_defaults_to_sixty():
    with signal_room(A, {1: "방"}) as c:
        seen = []
        c.b.watch = lambda *args, **kw: seen.append((args[2], len(args), kw)) or {"untrusted": True, "events": []}
        run_cli(c, "watch", "--rooms", "a", "--on-signal", "--duration", "5")
        run_cli(c, "watch", "--rooms", "a", "--on-signal", "--interval", "7", "--duration", "5")
        run_cli(c, "watch", "--rooms", "a", "--duration", "5")
        assert seen == [(60, 9, {"on_signal": True}), (7, 9, {"on_signal": True}), (15, 9, {})]


def test_the_flag_is_cli_only():
    flags = {flag for flag, _, _ in cli.COMMANDS["watch"][2]}
    options = cli.parser()._subparsers._group_actions[0].choices["watch"]._option_string_actions
    assert "--on-signal" not in flags and "--on-signal" in options


def test_the_settings_file_is_left_alone_and_only_auto_open_acts_as_if_it_were_off():
    def run(auto_open):
        rooms = {alias: {**r, "auto_open": auto_open} for alias, r in AB.items()}
        with signal_room(rooms, {1: "방"}, defaults={"auto_open": auto_open, "keep_messages": 1}) as c:
            settings = c.b.config_path
            os.utime(settings, (1, 1))                       # any write would show, also one that is undone later
            before = settings.read_bytes()
            c.win.openable = {"다른방"}                       # opening the closed room would work
            c.win.room_lines.update({1: [OLD], 2: [OLD]})
            c.win.flash(1010, 1)
            say(c, 1010, 1, "깜빡이며 온 글")
            c.win.at(1022, lambda: c.win.windows.update({2: "다른방"}))
            say(c, 1030, 2, "열린 뒤에 온 글")
            told = run_cli(c, "watch", "--rooms", "a,b", "--on-signal", "--interval", "20", "--duration", "60")
            assert settings.read_bytes() == before and settings.stat().st_mtime == 1, "nothing writes the settings"
            return told, c.win.reads, c.win.calls, [c.b.saved(alias) for alias in rooms]
    on, off = run(True), run(False)
    assert on == off, "with auto_open on, in the room and in the defaults, it does what it does with auto_open off"
    (exit_code, envelope, _), _, calls, logs = on
    assert exit_code == 0 and texts(envelope["data"]) == [("a", "깜빡이며 온 글"), ("b", "열린 뒤에 온 글")]
    assert calls == [] and [len(log) for log in logs] == [1, 1], "no room is opened; keep_messages still counts"


def test_a_closed_room_and_the_summary_reach_stderr_without_ndjson():
    with signal_room(AB, {1: "방"}) as c:
        exit_code, envelope, notes = run_cli(c, "watch", "--rooms", "a,b", "--on-signal", "--duration", "6")
        assert exit_code == 0 and envelope["data"]["errors"] == {"b": "room_not_open"}
        assert notes == [{"type": "error", "room": "b", "code": "room_not_open"},
                         {"type": "summary", "reads": counts(start=1), "stopped": "duration"}]


def test_ctrl_c_ends_with_the_summary_and_exit_code_zero():
    with signal_room(A, {1: "방"}) as c:
        def interrupt():
            raise KeyboardInterrupt
        c.win.at(1030, interrupt)
        exit_code, envelope, notes = run_cli(c, "watch", "--rooms", "a", "--on-signal")
        assert exit_code == 0 and envelope["data"]["stopped"] == "signal"
        assert notes == [{"type": "summary", "reads": counts(start=1), "stopped": "signal"}]


def test_a_failed_signal_ends_the_watch_with_its_error_after_the_summary():
    with signal_room(A, {1: "방"}) as c:
        def fail():
            raise KakaoError("signal_pump_failed", "synthetic")
        c.win.at(1030, fail)
        exit_code, envelope, notes = run_cli(c, "watch", "--rooms", "a", "--on-signal")
        assert exit_code == 1 and envelope["error"]["code"] == "signal_pump_failed"
        assert notes == [{"type": "summary", "reads": counts(start=1), "stopped": "error"}]


def test_the_summary_agrees_with_the_result_when_the_reader_of_stdout_is_gone():      # ... --on-signal | head -1
    class Gone(io.StringIO):
        def write(self, text):
            raise BrokenPipeError(32, "Broken pipe")

        def fileno(self):
            return write_end
    read_end, write_end = os.pipe()
    old = sys.stdout, sys.stderr
    try:
        with signal_room(A, {1: "방"}) as c:
            c.win.room_lines[1] = [OLD]
            c.win.flash(1010, 1)
            say(c, 1010, 1, "받을 곳이 없는 글")
            sys.stdout, sys.stderr = Gone(), io.StringIO()
            result = cli.run_watch(c.b, {"rooms": "a", "on_signal": True})
            notes = [json.loads(line) for line in sys.stderr.getvalue().splitlines()]
    finally:
        sys.stdout, sys.stderr = old
        os.close(read_end)
        os.close(write_end)
    assert result["stopped"] == "stdout_closed"
    assert notes == [{"type": "summary", "reads": counts(start=1), "stopped": "stdout_closed"}], notes


def test_a_stderr_nobody_reads_loses_no_webhook_event():     # ... --on-signal --webhook URL 2>&1 | tee log, then Ctrl+C
    class Gone(io.StringIO):
        def write(self, text):
            raise OSError(errno.EINVAL, "Invalid argument")  # what Windows says of a pipe whose reader is gone

    def interrupt():
        raise KeyboardInterrupt

    def slowly(self, body, *args, **kw):                      # still on its way when the watch ends: close() waits for it
        time.sleep(0.2)
        return sent.append(json.loads(body)["text"]) or True
    sent, results, deliver, old = [], [], stream.Webhook._deliver, sys.stderr
    with signal_room(A, {1: "방"}) as c:
        c.win.room_lines[1] = [OLD]
        c.win.flash(1010, 1)
        say(c, 1010, 1, "웹훅으로 갈 글")
        c.win.at(1030, interrupt)
        stream.Webhook._deliver, sys.stderr = slowly, Gone()
        try:
            capture(lambda: results.append(cli.run_watch(c.b, {"rooms": "a", "on_signal": True,
                                                               "webhook": "http://127.0.0.1/unused"})))
        finally:
            sys.stderr, stream.Webhook._deliver = old, deliver
    assert sent == ["웹훅으로 갈 글"] and results[0]["stopped"] == "signal" and results[0]["webhook"]["pending"] == 0


def test_the_summary_agrees_with_the_result_when_ctrl_c_comes_at_the_very_end():
    with signal_room(A, {1: "방"}) as c:
        watched = c.b.watch

        def interrupted(*args, **kw):
            watched(*args, **kw)
            raise KeyboardInterrupt
        c.b.watch = interrupted
        _, envelope, notes = run_cli(c, "watch", "--rooms", "a", "--on-signal", "--duration", "6")
        assert (envelope["data"]["stopped"], notes[-1]["stopped"]) == ("signal", "signal"), (envelope, notes)


def test_without_the_flag_nothing_new_is_printed():
    with signal_room(AB, {1: "방"}) as c:
        exit_code, envelope, notes = run_cli(c, "watch", "--rooms", "a,b", "--duration", "6")
        assert exit_code == 0 and notes == [] and c.win.attached == 0
        assert set(envelope["data"]) == {"untrusted", "rooms", "events", "errors"}

        def interrupted(*args, **kw):
            raise KeyboardInterrupt
        c.b.watch = interrupted
        _, envelope, notes = run_cli(c, "watch", "--rooms", "a,b")
        assert envelope["data"] == {"untrusted": True, "stopped": "signal"} and notes == [], (envelope, notes)


def test_an_alias_the_console_cannot_encode_does_not_end_the_watch():       # Review Focus 5
    with signal_room({"a": {"title": "방"}, "가족🙂": {"title": "다른방"}}, {1: "방"}) as c:
        exit_code, _, notes = run_cli(c, "watch", "--rooms", "a,가족🙂", "--on-signal", "--duration", "6",
                                      stderr_encoding="ascii")
        assert exit_code == 0 and notes[0] == {"type": "error", "room": "가족🙂", "code": "room_not_open"}


run_all(globals(), "watch signal")
