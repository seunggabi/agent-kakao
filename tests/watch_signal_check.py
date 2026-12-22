"""Run: python tests/watch_signal_check.py. watch --on-signal on a scripted fake: when each room is read and why,
that no room is ever opened, and what the CLI prints. No KakaoTalk and no real clock."""
import io
import json
import sys

from fakes import capture, code, json_values, room, run_all, signal_room

from agent_kakao import cli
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


run_all(globals(), "watch signal")
