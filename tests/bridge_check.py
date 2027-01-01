"""Run: python tests/bridge_check.py. The bridge around the gates: the lock shared by CLI and MCP, the untrusted flag on
everything that carries other people's text, reading, waiting, watching, logs and room tools. Fakes only."""
import datetime
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unicodedata

from fakes import ROOM, Clock, FakeWin, code, make, room, run_all

from agent_kakao.core import Bridge
from agent_kakao.errors import KakaoError

NOW = datetime.datetime.now()
TODAY = f"{NOW.year}년 {NOW.month}월 {NOW.day}일"


def today_line():
    return f"{TODAY} {'월화수목금토일'[NOW.weekday()]}요일"


def at(minutes_ago, sender="상대", text="안녕"):
    """A message from N minutes ago, after its own date line, so a check run just after midnight still dates it right."""
    t = NOW - datetime.timedelta(minutes=minutes_ago)
    return f"{t.year}년 {t.month}월 {t.day}일 {'월화수목금토일'[t.weekday()]}요일\n[{sender}] [{t:%H:%M}] {text}"


# --- the lock between CLI and MCP processes ---

HOLDER = """
import sys
from agent_kakao.core import Bridge
with Bridge(win=object(), data=sys.argv[1]).lock():
    print("held", flush=True)
    sys.stdin.readline()
"""


def test_lock_held_by_another_process_reports_busy_then_frees():
    with tempfile.TemporaryDirectory() as tmp:
        data = pathlib.Path(tmp) / "d"
        env = {**os.environ, "PYTHONPATH": str(pathlib.Path(__file__).resolve().parents[1])}
        child = subprocess.Popen([sys.executable, "-c", HOLDER, str(data)], stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, env=env)
        try:
            assert child.stdout.readline().strip() == b"held"
            clock = Clock()

            def racing():  # time moves 30 s per look, so the 60 s wait runs out after a few real 0.2 s sleeps
                clock.t += 30
                return clock.t
            b = Bridge(win=FakeWin(), approve=lambda t, x: True, data=data, config=pathlib.Path(tmp) / "c.json",
                       now=racing)

            def take():
                with b.lock():
                    pass
            assert code(take) == "busy"
            child.stdin.write(b"\n")
            child.stdin.flush()
            child.wait(timeout=30)
            take()  # free again once the other process ends
            assert (data / "ui.lock").exists()
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()
            child.stdout.close()
            child.stdin.close()


WAITER = """
import sys
from agent_kakao.core import Bridge
print("waiting", flush=True)
with Bridge(win=object(), data=sys.argv[1]).lock():
    print("got", flush=True)
    sys.stdin.readline()
"""


def test_lock_is_first_come_first_served():
    """A command that locks again right after letting go (a watch moving to its next room) waits behind one that
    was already waiting, instead of taking the lock back before the waiter's next look."""
    import time
    with tempfile.TemporaryDirectory() as tmp:
        data = pathlib.Path(tmp) / "d"
        env = {**os.environ, "PYTHONPATH": str(pathlib.Path(__file__).resolve().parents[1])}
        clock = Clock()
        b = Bridge(win=FakeWin(), approve=lambda t, x: True, data=data, config=pathlib.Path(tmp) / "c.json")
        b.lock_label = "watch"
        held = b.lock()
        held.__enter__()
        child = subprocess.Popen([sys.executable, "-c", WAITER, str(data)], stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, env=env)
        try:
            assert child.stdout.readline().strip() == b"waiting"
            for _ in range(200):  # its ticket is in the queue
                if any((data / "ui.queue").iterdir()):
                    break
                time.sleep(0.05)
            else:
                raise AssertionError("the waiter never joined the line")
            held.__exit__(None, None, None)

            def racing():
                clock.t += 30
                return clock.t
            b.now = racing

            def take():
                with b.lock():
                    pass
            e = None
            try:
                take()
            except KakaoError as err:
                e = err
            assert e is not None and e.code == "busy", "the waiter that came first goes first"
            assert child.stdout.readline().strip() == b"got"
            child.stdin.write(b"\n")
            child.stdin.flush()
            child.wait(timeout=30)
            # A real clock: on Windows the waiter's ticket can outlive it by a moment (our probe had it open when it
            # tried to remove it); such a new ticket is kept for TICKET_GRACE_S, then removed by the next look.
            b.now = time.time
            take()  # free again once it is done
            assert not list((data / "ui.queue").iterdir()), "no ticket is left behind"
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()
            child.stdout.close()
            child.stdin.close()


TICKET = """
import sys
f = open(sys.argv[1], "a+b")
if sys.platform == "win32":
    import msvcrt
    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
else:
    import fcntl
    fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
print("queued", flush=True)
sys.stdin.readline()
"""


def test_a_dead_waiters_ticket_does_not_block_the_line():
    import time
    with tempfile.TemporaryDirectory() as tmp:
        data = pathlib.Path(tmp) / "d"
        (data / "ui.queue").mkdir(parents=True)
        ticket = data / "ui.queue" / ("0" * 20 + "-00000001-aaaaaa")  # older than any real ticket
        child = subprocess.Popen([sys.executable, "-c", TICKET, str(ticket)], stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE)
        try:
            assert child.stdout.readline().strip() == b"queued"
            clock = Clock()

            def racing():
                clock.t += 30
                return clock.t
            b = Bridge(win=FakeWin(), approve=lambda t, x: True, data=data, config=pathlib.Path(tmp) / "c.json",
                       now=racing)

            def take():
                with b.lock():
                    pass
            assert code(take) == "busy", "a live waiter ahead keeps its place"
            child.kill()
            child.wait()
            b.now = time.time  # a real clock: Windows may free a killed process's lock a moment late
            take()  # its owner is gone: the ticket is removed and the line moves
            assert not ticket.exists()
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()
            child.stdout.close()
            child.stdin.close()


def test_busy_names_the_command_holding_the_lock():
    with tempfile.TemporaryDirectory() as tmp:
        data = pathlib.Path(tmp) / "d"
        env = {**os.environ, "PYTHONPATH": str(pathlib.Path(__file__).resolve().parents[1])}
        labelled = HOLDER.replace("with Bridge(win=object(), data=sys.argv[1]).lock():",
                                  "b = Bridge(win=object(), data=sys.argv[1])\nb.lock_label = 'watch'\nwith b.lock():")
        child = subprocess.Popen([sys.executable, "-c", labelled, str(data)], stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, env=env)
        try:
            assert child.stdout.readline().strip() == b"held"
            clock = Clock()

            def racing():
                clock.t += 30
                return clock.t
            b = Bridge(win=FakeWin(), approve=lambda t, x: True, data=data, config=pathlib.Path(tmp) / "c.json",
                       now=racing)
            e = None
            try:
                with b.lock():
                    pass
            except KakaoError as err:
                e = err
            assert e is not None and e.code == "busy" and "behind watch" in str(e), e
        finally:
            child.stdin.write(b"\n")
            child.stdin.flush()
            child.wait(timeout=30)
            child.stdout.close()
            child.stdin.close()


def test_lock_wait_s_sets_how_long_a_command_waits():
    """The clock moves 30 s per look: with the default 60 s a waiter looks three times, with 100 s five."""
    with tempfile.TemporaryDirectory() as tmp:
        data = pathlib.Path(tmp) / "d"
        cfg = pathlib.Path(tmp) / "c.json"
        env = {**os.environ, "PYTHONPATH": str(pathlib.Path(__file__).resolve().parents[1])}
        child = subprocess.Popen([sys.executable, "-c", HOLDER, str(data)], stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, env=env)
        try:
            assert child.stdout.readline().strip() == b"held"

            def looks(setting):
                cfg.write_text(json.dumps({"rooms": {}, **({"defaults": {"lock_wait_s": setting}}
                                                           if setting != "unset" else {})}))
                clock = Clock()
                calls = []

                def racing():
                    clock.t += 30
                    calls.append(clock.t)
                    return clock.t
                b = Bridge(win=FakeWin(), approve=lambda t, x: True, data=data, config=cfg, now=racing)

                def take():
                    with b.lock():
                        pass
                assert code(take) == "busy"
                return len(calls)
            default = looks("unset")
            assert looks(100) > default, "a longer lock_wait_s waits longer"
            assert looks(0) < default, "0 gives up at the first look"
            assert looks(None) == default and looks("nan") == default, "null or NaN means the default"
        finally:
            child.stdin.write(b"\n")
            child.stdin.flush()
            child.wait(timeout=30)
            child.stdout.close()
            child.stdin.close()


def test_a_stopped_waiter_is_passed_over():
    """A waiter that stopped (Ctrl-Z, a debugger) keeps its ticket locked but no longer touches it: after
    TICKET_STALE_S the line goes on without it, and its ticket stays for when it resumes."""
    import time
    from agent_kakao import bridge as bridge_mod
    with tempfile.TemporaryDirectory() as tmp:
        data = pathlib.Path(tmp) / "d"
        (data / "ui.queue").mkdir(parents=True)
        ticket = data / "ui.queue" / ("0" * 20 + "-00000001-aaaaaa")
        child = subprocess.Popen([sys.executable, "-c", TICKET, str(ticket)], stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE)
        try:
            assert child.stdout.readline().strip() == b"queued"
            old = time.time() - bridge_mod.TICKET_STALE_S - 5
            os.utime(ticket, (old, old))
            b = Bridge(win=FakeWin(), approve=lambda t, x: True, data=data, config=pathlib.Path(tmp) / "c.json")
            with b.lock():
                pass
            assert ticket.exists(), "a stopped waiter keeps its place for when it resumes"
        finally:
            child.stdin.write(b"\n")
            child.stdin.flush()
            child.wait(timeout=30)
            child.stdout.close()
            child.stdin.close()


def test_lock_nests_inside_one_process():
    with room({"a": ROOM}) as c:
        with c.b.lock():
            with c.b.lock():
                assert c.b._lock_depth == 2
            assert c.b._lock_depth == 1
        assert c.b._lock_depth == 0
        with c.b.lock():  # and can be taken again
            pass


def test_ask_holds_the_lock_while_it_sends():
    with room({"a": ROOM}) as c:
        depths = []
        real = c.win.send_text
        c.win.send_text = lambda hwnd, text: (depths.append(c.b._lock_depth), real(hwnd, text))
        c.win.reply = "답"
        c.b.ask("a", "질문", timeout=5)
        assert depths == [1]


# --- untrusted: every output that carries other people's text says so ---

def test_every_message_bearing_output_is_marked_untrusted():
    with room({"a": ROOM}, files=True, experimental=True) as c:
        folder = c.tmp / "받은 파일"
        folder.mkdir()
        (folder / "a.pdf").write_bytes(b"x")
        c.config(download_dir=str(folder))
        c.win.lines = [today_line(), at(5, text="회의 내일 3시까지 제출"), at(1, text="사진")]
        c.win.full_text = "사진"
        c.b.send("a", "x")
        c.win.reply = "답"
        outputs = {
            "read": c.b.read("a"),
            "send dry-run": c.b.send("a", "y", dry_run=True),
            "ask": (c.clock.sleep(5), c.b.ask("a", "질문", timeout=5))[1],
            "wait": c.b.wait_reply("a", timeout=1),
            "recent": c.b.recent(),
            "search": c.b.search("회의"),
            "search rank": c.b.search("회의", rank=True),
            "missed": c.b.missed(peek=True),
            "digest": c.b.digest(refresh=False),
            "todos": c.b.todos(),
            "watch": c.b.watch(["a"], duration=1),
            "full": c.b.full("a"),
            "screenshot": c.b.screenshot("a"),
            "files": c.b.files(),
            "channels": c.b.channels(),
        }
        for name, out in outputs.items():
            assert out.get("untrusted") is True, name


def test_watch_events_are_each_marked_untrusted():
    with room({"a": ROOM}) as c:
        real_sleep = c.clock.sleep

        def tick(s):
            real_sleep(s)
            c.win.lines.append("[상대] [09:01] 새 글")
        c.b.sleep = tick
        r = c.b.watch(["a"], interval=5, duration=5)
        assert r["events"] and all(e["untrusted"] is True for e in r["events"])


# --- finding the window ---

def test_two_windows_with_one_title_is_ambiguous():
    with room({"a": ROOM}) as c:
        c.win.chat_windows = lambda: {"방": [1, 2]}
        assert code(lambda: c.b.read("a")) == "room_ambiguous"


def test_offline_rooms_read_config_once_without_window_access():
    with room({"a": ROOM, "b": {"title": "다른 방"}}) as c:
        c.config(defaults={"send": False})
        calls = []
        original = c.b.config
        c.b.config = lambda: calls.append(1) or original()
        c.win.chat_windows = lambda: 1 / 0
        rows = c.b.rooms(offline=True)
        assert calls == [1] and [r["open"] for r in rows] == [None, None]
        assert [r["send"] for r in rows] == [True, False]


def test_failed_state_replace_preserves_previous_state():
    from unittest.mock import patch
    with room({}) as c:
        c.b.mark_state("first")
        with patch("os.replace", side_effect=OSError("write failed")):
            try:
                c.b.mark_state("second")
            except OSError:
                pass
            else:
                raise AssertionError("expected write failure")
        assert c.b.state()["first"] and "second" not in c.b.state()
        assert not list(c.b.data.glob("state.json.*.tmp"))


def test_state_replace_waits_for_a_reader_on_windows():
    from unittest.mock import patch
    real, calls = os.replace, []

    def busy_twice(src, dst):
        calls.append(dst)
        if len(calls) < 3:
            raise PermissionError("in use")
        real(src, dst)
    with room({}) as c:
        with patch("os.replace", side_effect=busy_twice), patch("time.sleep"):
            c.b.mark_state("sent")
        assert c.b.state()["sent"] and len(calls) == 3 and not list(c.b.data.glob("state.json.*.tmp"))


def test_rooms_lists_open_state_and_send_switch():
    with room({"a": ROOM, "b": {"title": "닫힌 방", "send": False}}) as c:
        assert c.b.rooms() == [{"alias": "a", "title": "방", "open": True, "send": True},
                               {"alias": "b", "title": "닫힌 방", "open": False, "send": False}]


def test_backend_own_sender_is_used_without_a_first_send():
    class MacLike(FakeWin):
        own_sender = "나"
    with room({"a": ROOM}, win=MacLike()) as c:
        c.win.lines = ["[나] [09:00] 내 글", "[상대] [09:01] 답"]
        c.b.read("a")
        assert [m["text"] for m in c.b.missed(peek=True)["rooms"]["a"]["messages"]] == ["답"]


# --- reading, history, waiting ---

def test_read_returns_at_most_limit_messages():
    with room({"a": ROOM}) as c:
        c.win.lines = [f"[상대] [09:{i:02d}] m{i}" for i in range(40)]
        r = c.b.read("a", limit=5)
        assert [m["text"] for m in r["messages"]] == ["m35", "m36", "m37", "m38", "m39"] and r["new_count"] == 40


def test_history_keeps_only_the_tail_when_asked():
    with room({"a": {**ROOM, "keep_messages": 2}}) as c:
        c.win.older = ["[상대] [08:00] 하나", "[상대] [08:01] 둘"]
        c.win.lines = ["[상대] [09:00] 셋"]
        r = c.b.history("a")
        assert r["messages"] == 3 and [m["text"] for m in c.b.saved("a")] == ["둘", "셋"]


def test_history_of_an_empty_room():
    with room({"a": ROOM}) as c:
        assert c.b.history("a")["first"] is None


def test_wait_reply_returns_what_arrives_after_my_message():
    with room({"a": ROOM}) as c:
        c.b.send("a", "질문")
        real_sleep = c.clock.sleep
        c.b.sleep = lambda s: (real_sleep(s), c.win.lines.append("[상대] [10:01] 대답"))
        r = c.b.wait_reply("a", timeout=10)
        assert r["replied"] and [m["text"] for m in r["messages"]] == ["대답"]


def test_wait_reply_gives_up_at_the_timeout():
    with room({"a": {**ROOM, "poll_s": 4}}) as c:
        start = c.clock.t
        r = c.b.wait_reply("a", timeout=10)
        assert r == {"untrusted": True, "replied": False, "messages": []} and 10 <= c.clock.t - start <= 14


def test_ask_does_not_wait_when_the_send_is_unconfirmed():
    with room({"a": ROOM}) as c:
        c.win.send_text = lambda hwnd, text: None
        r = c.b.ask("a", "질문")
        assert r["sent"] == "unknown" and "replied" not in r


def test_recent_skips_closed_rooms_and_old_messages():
    with room({"a": ROOM, "b": {"title": "닫힘"}}) as c:
        c.win.lines = [today_line(), at(120, text="옛날"), at(5, text="방금")]
        r = c.b.recent(minutes=60)
        assert list(r["rooms"]) == ["a"] and [m["text"] for m in r["rooms"]["a"]] == ["방금"]


def test_recent_reports_a_room_it_cannot_open():
    with room({"a": ROOM, "b": {"title": "닫힘"}}) as c:
        r = c.b.recent(open_rooms=True)
        assert r["errors"] == {"b": "room_not_found"}


def test_read_any_adds_every_open_window_to_recent():
    with room({"a": ROOM}, read_any=True) as c:
        c.win.extra_windows = {"남의 방": [2]}
        assert c.b._aliases() == ["a", "남의 방"]


# --- logs: search, todos, export, digest, style ---

def test_search_needs_a_term():
    with room({"a": ROOM}) as c:
        assert code(lambda: c.b.search("  ")) == "empty_text"


def test_search_returns_the_newest_hits_up_to_limit():
    with room({"a": ROOM}) as c:
        c.win.lines = [f"[상대] [09:{i:02d}] 회의 {i}" for i in range(10)]
        c.b.read("a")
        r = c.b.search("회의", limit=3)
        assert r["total"] == 10 and [h["message"]["text"] for h in r["hits"]] == ["회의 7", "회의 8", "회의 9"]


def test_todos_writes_an_ics_file():
    with room({"a": ROOM}) as c:
        c.win.lines = [today_line(), at(5, text="내일 3시 회의 잊지마")]
        c.b.read("a")
        r = c.b.todos(ics=True)
        assert r["total"] == 1 and r["ics"]["events"] == 1
        assert pathlib.Path(r["ics"]["path"]).read_text("utf-8").startswith("BEGIN:VCALENDAR")


def test_export_rejects_a_bad_date_and_writes_jsonl():
    with room({"a": ROOM}) as c:
        c.win.lines = [today_line(), at(5, text="남길 글")]
        c.b.read("a")
        assert code(lambda: c.b.export("a", "어제")) == "invalid_args"
        out = c.b.export("a", fmt="jsonl")
        assert out["messages"] == 1 and json.loads(pathlib.Path(out["path"]).read_text("utf-8"))["text"] == "남길 글"
        assert code(lambda: c.b.export("없음")) == "no_log"


def test_digest_by_minutes_keeps_only_recent_rooms():
    with room({"a": ROOM}) as c:
        c.win.lines = [today_line(), at(300, text="옛날")]
        c.b.read("a")
        assert c.b.digest(minutes=60, refresh=False)["rooms"] == {}
        assert c.b.digest(refresh=True)["rooms"]["a"]["messages"] == 1


def test_a_spoofed_impossible_date_does_not_break_the_log_tools():
    """A message body can hold lines that look like a date line or a header; one with an impossible date or time
    must not turn every later stats, todos, export, recent or digest call into an internal error."""
    with room({"a": ROOM}) as c:
        c.win.lines = [today_line(), at(5, text="정상"), at(4, text="첫 줄"), "2026년 13월 40일", "[x] [25:99] 가짜"]
        c.b.read("a")
        assert c.b.stats()["rooms"]["a"]["messages"] == 3
        assert c.b.todos()["total"] >= 0
        assert c.b.export("a", "2026-01-01")["messages"] >= 0
        assert c.b.recent()["rooms"]["a"]
        assert c.b.digest(minutes=60, refresh=False)["rooms"]["a"]["messages"] == 2


def test_style_learns_from_my_messages_in_a_room():
    with room({"a": ROOM}) as c:
        c.b.send("a", "넵 알겠습니다")
        c.win.lines.append("[상대] [10:01] 안녕")
        r = c.b.style("a")
        assert r["messages"] == 1 and r["polite"] == 1.0 and r["examples"] == ["넵 알겠습니다"]


def test_missed_finds_the_catch_up_point_after_the_log_was_trimmed():
    with room({"a": {**ROOM, "keep_messages": 3}}) as c:
        c.win.lines = ["[상대] [09:00] 하나", "[상대] [09:01] 둘"]
        c.b.read("a")
        c.b.missed()
        c.win.lines += ["[상대] [09:02] 셋", "[상대] [09:03] 넷"]
        c.b.read("a")  # the log now holds 둘 셋 넷: the mark's index no longer fits
        assert [m["text"] for m in c.b.missed()["rooms"]["a"]["messages"]] == ["셋", "넷"]


# --- logs: whose they are and how they are read ---

def log_line(text, sender="상대", time="09:00"):
    return json.dumps({"date": "", "time": time, "sender": sender, "text": text}, ensure_ascii=False)


def v1_9_0(c, name, texts, newline="\n"):
    """A log as v1.9.0 wrote it: U+2028 and the like stand in the JSON as they are."""
    (c.tmp / "d").mkdir(exist_ok=True)
    (c.tmp / "d" / f"{name}.jsonl").write_bytes("".join(log_line(t) + newline for t in texts).encode("utf-8"))


ODD = ["줄\u2028바꿈", "문단\u2029바꿈", "다음\x85줄", "끝"]


def odd_log(c):
    for newline in ("\n", "\r\n"):
        v1_9_0(c, "a", ODD, newline)
        yield


def test_a_line_separator_in_a_message_does_not_break_reading_its_log():
    with room({"a": ROOM}) as c:
        for _ in odd_log(c):
            assert [m["text"] for m in c.b.saved("a")] == ODD
            c.win.lines = [f"[상대] [09:00] {t}" for t in ODD] + ["[상대] [09:01] 새 글"]
            assert c.b.read("a")["new_count"] == 1, "the log already written lines up with the window"


def test_a_line_separator_in_a_message_does_not_break_search():
    with room({"a": ROOM}) as c:
        for _ in odd_log(c):
            assert c.b.search("바꿈")["total"] == 2


def test_a_line_separator_in_a_message_does_not_break_digest():
    with room({"a": ROOM}) as c:
        for _ in odd_log(c):
            assert c.b.digest(refresh=False)["rooms"]["a"]["messages"] == 4


def test_a_lone_surrogate_in_a_message_does_not_break_its_room():
    for bad in ("\ud83d", "\ude00", "\\\ud83d"):
        text = f"깨진 {bad} 글자"
        with room({"a": ROOM}) as c:
            c.win.lines = [f"[상대] [09:00] {text}"]
            assert c.b.read("a")["new_count"] == 1 and c.b.saved("a")[0]["text"] == text
            assert c.b.read("a")["new_count"] == 0, "the log reads back as the same text"
            assert c.b._saved_from("a", c.b.saved("a")) is not None, "and its time_from still fits it"
            assert c.b.search("깨진")["total"] == 1
            assert c.b.send("a", "답")["verified"]
            c.b.missed()  # state.json keeps the last message's text
            assert c.b.send("a", "또")["verified"]


def test_exports_of_a_message_with_a_lone_surrogate_are_written():
    with room({"a": ROOM}) as c:
        text = "깨진 \ud83d 글자, 내일 3시 회의 잊지마"
        c.win.lines = [today_line(), at(5, text=text)]
        c.b.read("a")

        def written(path):
            return pathlib.Path(path).read_text("utf-8")
        assert json.loads(written(c.b.export("a", fmt="jsonl")["path"]))["text"] == text
        assert "깨진 ? 글자" in written(c.b.export("a")["path"])
        assert "깨진 ? 글자" in written(c.b.todos(ics=True)["ics"]["path"])


def kept(c):
    """Everything in the data folder that an alias could carry over."""
    return {str(f.relative_to(c.tmp)): f.read_bytes() for f in (c.tmp / "d").rglob("*") if f.is_file() and f.name != "ui.lock"}


def refused(c, alias, title):
    """add says invalid_args, without the old title, and changes nothing."""
    before, cfg = kept(c), c.b.config()
    try:
        c.b.add_room(alias, title)
    except KakaoError as e:
        assert e.code == "invalid_args" and "--renamed" in str(e) and ROOM["title"] not in str(e), e
    else:
        raise AssertionError("expected KakaoError")
    assert kept(c) == before and c.b.config() == cfg


def used(c):
    c.win.lines = ["[상대] [09:00] 비밀"]
    c.b.send("a", "보낸 글")
    c.b.missed()


def test_an_alias_is_not_given_to_another_room():
    with room({"a": ROOM}) as c:
        used(c)
        refused(c, "a", "다른")
        c.b.remove_room("a")
        refused(c, "a", "다른")


def test_an_alias_of_an_unknown_room_is_not_given_to_another_one():
    with room({}) as c:
        v1_9_0(c, "a", ["비밀"])  # a log whose alias v1.9.0 removed
        refused(c, "a", "다른")
        assert c.b.add_room("a", "a")["title"] == "a", "the chat titled like it may have it"
    with room({}) as c:
        c.b._save_state({"sends": [], "rooms": {"a": {"last_sent": 900.0, "count": 1, "recent": [], "me": "나"}}})
        refused(c, "a", "다른")
    with room({}) as c:
        c.b._save_state({"sends": [], "rooms": {}, "queue": [{"id": "s1", "room": "a", "text": "옛", "at": None, "added": 0}]})
        refused(c, "a", "다른")
        assert code(lambda: c.b.add_room("a", "a")) == "invalid_args", "the old item may be for another room"
        assert c.b.add_room("a", "a", renamed=True)["title"] == "a"
    with room({"a": ROOM}) as c:
        c.b._save_state({"sends": [], "rooms": {}, "queue": [{"id": "s1", "room": "a", "text": "옛", "at": None, "added": 0}]})
        c.b.remove_room("a")
        assert c.b.add_room("a", "방")["title"] == "방", "remove recorded that it is the same room"


def test_an_alias_added_again_for_the_same_room_keeps_everything():
    with room({"a": ROOM}) as c:
        used(c)
        before, entry = kept(c), c.state()["rooms"]["a"]
        c.b.add_room("a", "방", send=False)
        assert kept(c) == before
        c.b.remove_room("a")
        c.b.add_room("a", "방")
        assert c.state()["rooms"]["a"] == {**entry, "title": "방"}
        assert {k: v for k, v in kept(c).items() if "state" not in k} == {k: v for k, v in before.items() if "state" not in k}


def test_a_renamed_room_keeps_its_log_and_state_under_its_alias():
    for remove in (False, True):
        with room({"a": ROOM}, defaults={"max_sends": 1}) as c:
            used(c)
            if remove:
                c.b.remove_room("a")
            before = kept(c)
            assert c.b.add_room("a", "새 이름", renamed=True) == {"title": "새 이름", "send": True}
            assert kept(c) == before
            c.win.title = "새 이름"
            assert c.b.read("a")["new_count"] == 0 and code(lambda: c.b.send("a", "둘")) == "max_sends"


def test_an_alias_that_would_share_a_log_file_is_refused():
    nfc, nfd = unicodedata.normalize("NFC", "가족"), unicodedata.normalize("NFD", "가족")
    with room({"a_b": ROOM, "Fam": ROOM, nfc: ROOM}) as c:
        for alias in ("a/b", "A_B", "fam", "Fam.", nfd):
            for renamed in (False, True):
                assert code(lambda: c.b.add_room(alias, "방", renamed=renamed)) == "invalid_args", alias
        assert set(c.b.config()["rooms"]) == {"a_b", "Fam", nfc}
        c.b.remove_room("a_b")
        refused(c, "a/b", "다른")
        assert c.b.add_room("a/b", "방")["title"] == "방", "free again, for the same room"


def test_aliases_that_already_share_a_log_file_keep_working():
    with room({"a/b": ROOM, "a_b": {"title": "다른", "send": True}}) as c:
        c.win.lines = ["[상대] [09:00] 안녕"]
        assert c.b.read("a/b")["messages"] and c.b.add_room("a/b", "방", send=False)["send"] is False


def test_add_and_remove_wait_for_the_ui_lock():
    with room({"a": ROOM}) as c:
        held, save = [], c.b.write_config
        c.b.write_config = lambda cfg: (held.append(getattr(c.b, "_lock_depth", 0)), save(cfg))
        c.b.add_room("b", "다른")
        c.b.remove_room("b")
        assert held == [1, 1]


# --- watch ---

def test_watch_with_no_open_room_is_an_error():
    with room({"a": {"title": "닫힘"}}) as c:
        assert code(lambda: c.b.watch()) == "no_rooms"


def test_watch_polls_no_faster_than_every_five_seconds():
    with room({"a": ROOM}) as c:
        sleeps = []
        c.b.sleep = lambda s: (sleeps.append(s), c.clock.sleep(s))
        c.b.watch(["a"], interval=1, duration=10)
        assert sleeps and set(sleeps) == {5}


def test_watch_records_a_room_that_fails_and_skips_my_messages():
    with room({"a": ROOM, "b": {"title": "닫힘"}}) as c:
        c.b.send("a", "내 글")
        real_sleep = c.clock.sleep
        c.b.sleep = lambda s: (real_sleep(s), c.win.lines.append("[나] [10:01] 또 내 글"))
        r = c.b.watch(["a", "b"], interval=5, duration=5)
        assert r["errors"] == {"b": "room_not_found"} and r["events"] == []


# --- full, screenshot, photo ---

def test_full_returns_a_short_last_message_as_is():
    with room({"a": ROOM}) as c:
        c.win.lines = ["[상대] [09:00] 짧은 글"]
        assert c.b.full("a")["full"] is False


def test_full_of_an_empty_room_is_an_error():
    with room({"a": ROOM}) as c:
        assert code(lambda: c.b.full("a")) == "empty_transcript"


def test_full_refuses_a_viewer_that_shows_another_message():
    with room({"a": ROOM}) as c:
        c.win.lines = ["[상대] [09:00] " + "가" * 500 + "..."]
        c.win.full_text = "나" * 700
        assert code(lambda: c.b.full("a")) == "bubble_mismatch"


def test_full_refuses_when_a_new_message_arrives_first():
    with room({"a": ROOM}) as c:
        c.win.lines = ["[상대] [09:00] " + "가" * 500 + "..."]
        real, calls = c.b.hwnd, []

        def arrives_on_second_look(r):
            calls.append(1)
            if len(calls) == 2:  # after the first read saw the long message, before the second read
                c.win.lines.append("[상대] [09:01] 새 글")
            return real(r)
        c.b.hwnd = arrives_on_second_look
        assert code(lambda: c.b.full("a")) == "bubble_not_last"


def test_screenshot_writes_a_png_with_a_safe_name():
    with room({"a/b": {**ROOM}}) as c:
        r = c.b.screenshot("a/b")
        path = pathlib.Path(r["path"])
        assert path.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n" and "/" not in path.name and path.parent.name == "screens"


def test_photo_needs_a_photo_as_the_last_message():
    with room({"a": ROOM}) as c:
        c.win.lines = ["[상대] [09:00] 글"]
        assert code(lambda: c.b.photo("a")) == "not_a_photo"
        c.win.lines.append("[상대] [09:01] 사진 3장")
        r = c.b.photo("a")
        assert pathlib.Path(r["path"]).read_bytes().startswith(b"\x89PNG") and r["untrusted"]


def test_send_file_confirms_a_photo_album_and_rejects_a_missing_file():
    with room({"a": ROOM}) as c:
        pic = c.tmp / "a.jpg"
        pic.write_bytes(b"x")
        c.win.send_file = lambda hwnd, path: c.win.lines.append("[나] [10:00] 사진 2장")
        r = c.b.send_file("a", str(pic))
        assert r["verified"] and r["file"] == str(pic.resolve()) and r["bytes"] == 1
        assert code(lambda: c.b.send_file("a", str(c.tmp / "없음.jpg"))) == "file_not_found"


def test_send_file_confirms_a_photo_identical_to_the_ones_before_it():
    """Live: a png, then a jpg. The png read 10:05 when it was confirmed, later as 10:00 (the chat carries the time
    over), so the log and the chat disagree and the jpg, the same 사진 again, was never new to the log: unknown."""
    with room({"a": ROOM}) as c:
        c.win.lines = ["[상대] [09:00] 글", "[나] [10:00] 사진", "[나] [10:05] 사진"]
        c.b.sync("a")
        c.win.lines[-1] = "[나] [10:00] 사진"
        pic = c.tmp / "b.jpg"
        pic.write_bytes(b"x")
        c.win.send_file = lambda hwnd, path: c.win.lines.append("[나] [10:00] 사진")
        r = c.b.send_file("a", str(pic))
        assert r["sent"] is True and r["verified"] is True, r
        c.win.send_file = lambda hwnd, path: None  # nothing arrives: one more 사진 is still needed
        other = c.tmp / "c.jpg"
        other.write_bytes(b"x")
        assert c.b.send_file("a", str(other))["sent"] == "unknown"


def test_send_file_does_not_take_one_more_loaded_photo_for_the_sent_one():
    """Every loaded row is our photo and the next read loads one older row: the run grows, but nothing arrived."""
    with room({"a": ROOM}) as c:
        c.win.lines = ["[상대] [09:00] 글", "[나] [10:00] 사진", "[나] [10:00] 사진"]
        c.b.sync("a")
        c.win.lines.pop(0)  # the window now holds only our photos
        pic = c.tmp / "d.jpg"
        pic.write_bytes(b"x")
        c.win.send_file = lambda hwnd, path: c.win.lines.insert(0, "[나] [10:00] 사진")
        assert c.b.send_file("a", str(pic))["sent"] == "unknown", "an older photo loaded was taken as the sent one"


# --- #53: a hovered row hides its time label and takes an earlier time (time_from previous) ---

class ClockWin(FakeWin):
    """A macOS-like window: froms says where each line's time came from, reported as last_meta like read_raw."""
    def __init__(self):
        super().__init__()
        self.froms, self.send_at = [], ("10:00", "own")

    def read_raw(self, hwnd):
        self.last_meta = {"time_from": list(self.froms), "skipped": 0, "older_hidden": False, "split": False}
        return super().read_raw(hwnd)

    def send_text(self, hwnd, text):
        self.sent.append(text)
        self.lines.append(f"[나] [{self.send_at[0]}] {text}")
        self.froms.append(self.send_at[1])

    def unsend_last(self, hwnd, everyone, expected=None):
        super().unsend_last(hwnd, everyone, expected)
        self.froms.pop()


def logged(c, alias="a"):
    return [(m["time"], m["text"]) for m in c.b.saved(alias)]


def test_a_photo_read_while_hovered_is_logged_once_with_its_own_time():
    """Live: the newest photo was read as 7:29 (the pointer hid its 7:30 label) and logged; once the label showed,
    the next read anchored on an older identical 사진 and logged the photo again."""
    win = ClockWin()
    with room({"a": ROOM}, win=win) as c:
        win.lines = ["[상대] [09:00] 글", "[나] [10:00] 사진", "[나] [10:00] 사진"]
        win.froms = ["own", "own", "previous"]  # the newest photo, hovered, took the time before it
        c.b.sync("a")
        win.lines[-1], win.froms[-1] = "[나] [10:05] 사진", "own"  # the pointer left: its own label shows
        r = c.b.read("a", 5)
        assert r["new_count"] == 0, r
        assert logged(c) == [("09:00", "글"), ("10:00", "사진"), ("10:05", "사진")], "the log takes the exact time"
        assert [m["time"] for m in r["messages"]] == ["09:00", "10:00", "10:05"]
        assert c.b.sync("a") == [] and len(c.b.saved("a")) == 3, "and stays settled"


def test_a_photo_hovered_after_it_was_logged_keeps_its_logged_time():
    win = ClockWin()
    with room({"a": ROOM}, win=win) as c:
        win.lines = ["[상대] [09:00] 글", "[나] [10:00] 사진", "[나] [10:05] 사진"]
        win.froms = ["own", "own", "own"]
        c.b.sync("a")
        win.lines[-1], win.froms[-1] = "[나] [10:00] 사진", "previous"  # now hovered
        r = c.b.read("a", 5)
        assert r["new_count"] == 0 and [m["time"] for m in r["messages"]] == ["09:00", "10:00", "10:05"], r
        assert logged(c)[-1] == ("10:05", "사진")


def test_a_new_identical_photo_after_a_hovered_one_is_still_new():
    win = ClockWin()
    with room({"a": ROOM}, win=win) as c:
        win.lines = ["[상대] [09:00] 글", "[나] [10:00] 사진", "[나] [10:00] 사진"]
        win.froms = ["own", "own", "previous"]  # really 10:05
        c.b.sync("a")
        # Another photo at 10:05: only the last of a minute shows the time, so the hovered one now takes the next.
        win.lines = ["[상대] [09:00] 글", "[나] [10:00] 사진", "[나] [10:05] 사진", "[나] [10:05] 사진"]
        win.froms = ["own", "own", "next", "own"]
        fresh = c.b.sync("a")
        assert [(m["time"], m["text"]) for m in fresh] == [("10:05", "사진")], fresh
        assert len(c.b.saved("a")) == 4


def test_an_exact_time_is_never_loosened_so_a_real_repeat_stays_new():
    win = ClockWin()
    with room({"a": ROOM}, win=win) as c:
        win.lines, win.froms = ["[상대] [09:00] 글", "[나] [10:00] 네"], ["own", "own"]
        c.b.sync("a")
        win.lines, win.froms = ["[상대] [09:00] 글", "[나] [10:00] 네", "[나] [10:02] 네"], ["own", "own", "own"]
        assert [m["time"] for m in c.b.sync("a")] == ["10:02"]


def test_unsend_finds_the_sent_message_when_its_time_was_read_while_hovered():
    """The send was confirmed while the pointer hid the time (09:58 from the message before); later it reads 10:00.
    The fingerprint must still name it, or edit and unsend refuse with not_agent_message."""
    win = ClockWin()
    with room({"a": ROOM}, win=win) as c:
        win.lines, win.froms = ["[나] [09:58] 앞"], ["own"]
        c.b.sync("a")
        win.send_at = ("09:58", "previous")
        assert c.b.send("a", "확인")["verified"] is True
        win.lines[-1], win.froms[-1] = "[나] [10:00] 확인", "own"
        r = c.b.unsend("a")
        assert r["deleted"] is True, r
    win = ClockWin()
    with room({"a": ROOM}, win=win) as c:  # an identical text sent later (by hand) must not pass for the sent one
        win.lines, win.froms = ["[나] [09:58] 앞"], ["own"]
        c.b.sync("a")
        win.send_at = ("09:58", "previous")
        assert c.b.send("a", "확인")["verified"] is True
        win.lines[-1], win.froms[-1] = "[나] [09:59] 확인", "own"
        win.lines.append("[나] [09:59] 확인")
        win.froms.append("own")
        assert code(lambda: c.b.unsend("a")) == "not_agent_message", "one more copy than at the send: ambiguous"
        win.lines[-1], win.froms[-1] = "[나] [10:00] 확인", "previous"  # still a second copy, now inexact too
        assert code(lambda: c.b.unsend("a")) == "not_agent_message"
        assert win.lines[-1].endswith("확인") and len(win.lines) == 3, "nothing was deleted"
    win = ClockWin()
    with room({"a": ROOM}, win=win) as c:  # an inherited time far from the sent one is refused
        win.lines, win.froms = ["[나] [09:50] 앞"], ["own"]
        c.b.sync("a")
        win.send_at = ("09:50", "previous")
        assert c.b.send("a", "확인")["verified"] is True
        win.lines[-1], win.froms[-1] = "[나] [09:53] 확인", "own"
        assert code(lambda: c.b.unsend("a")) == "not_agent_message", "3 minutes apart is more than a hover explains"
    win = ClockWin()
    with room({"a": ROOM}, win=win) as c:  # an exact time that differs is another message: refused as before
        win.lines, win.froms = ["[나] [09:58] 앞"], ["own"]
        c.b.sync("a")
        assert c.b.send("a", "확인")["verified"] is True
        win.lines[-1] = "[나] [10:03] 확인"
        assert code(lambda: c.b.unsend("a")) == "not_agent_message"



def test_review_58_an_edited_tail_then_a_late_repeat_is_new_and_nothing_is_settled():
    win = ClockWin()
    with room({"a": ROOM}, win=win) as c:
        win.lines = ["[상대] [09:00] x", "[나] [09:59] M", "[나] [09:59] A"]
        win.froms = ["own", "own", "previous"]
        c.b.sync("a")
        win.lines = ["[상대] [09:00] x", "[나] [09:59] M2", "[나] [10:00] A", "[나] [10:30] A"]
        win.froms = ["own", "own", "own", "own"]
        fresh = [(m["time"], m["text"]) for m in c.b.sync("a")]
        assert ("10:30", "A") in fresh, fresh


def test_review_58_a_stale_time_source_file_is_ignored():
    win = ClockWin()
    with room({"a": ROOM}, win=win) as c:
        win.lines, win.froms = ["[상대] [09:00] 글", "[나] [10:00] 사진"], ["own", "previous"]
        c.b.sync("a")
        log = c.b._log("a")
        log.write_text(log.read_text("utf-8").replace("사진", "다른 것"), "utf-8")  # same count, other lines
        assert c.b._saved_from("a", c.b.saved("a")) is None
        win.lines[-1], win.froms[-1] = "[나] [10:05] 사진", "own"
        assert [m["text"] for m in c.b.sync("a")] == ["사진"], "no loose match on a sidecar for another log"


def test_review_58_an_exact_fingerprint_on_an_inexact_row_needs_the_same_copy_count():
    """A later identical message whose hovered row inherited our time reads exactly like ours: refused."""
    win = ClockWin()
    with room({"a": ROOM}, win=win) as c:
        win.lines, win.froms = ["[나] [09:58] 앞"], ["own"]
        c.b.sync("a")
        assert c.b.send("a", "확인")["verified"] is True  # 10:00, own
        win.lines.append("[나] [10:00] 확인")
        win.froms.append("previous")
        assert code(lambda: c.b.unsend("a")) == "not_agent_message" and len(win.lines) == 3
        win.froms.pop()  # the time sources no longer line up with the read: none is trusted (None)
        assert code(lambda: c.b.unsend("a")) == "not_agent_message" and len(win.lines) == 3, "fails closed too"


# --- unread, selftest ---

def test_unread_marks_which_rooms_may_be_read_and_clamps_the_count():
    with room({"a": ROOM}) as c:
        r = c.b.unread(limit=99)
        assert [x["readable"] for x in r["rooms"]] == [True, False] and c.win.calls[-1] == ("unread_rooms", 15)
        c.config(read_any=True)
        assert all(x["readable"] for x in c.b.unread()["rooms"])


def test_selftest_sends_reads_edits_and_deletes_then_records_the_version():
    with room({"a": ROOM}) as c:
        r = c.b.selftest("a")
        assert r["ok"] and [s["step"] for s in r["steps"]] == ["send", "read", "edit", "unsend"], r
        assert c.win.lines == [] and c.state()["selftest"]["version"] == "26.10.0"


def test_selftest_cleans_up_even_when_a_step_fails():
    with room({"a": ROOM}) as c:
        c.win.edit_last = lambda hwnd, original, text: None
        r = c.b.selftest("a")
        assert r["ok"] is False and r["steps"][-1]["step"] == "unsend" and r["steps"][-1]["ok"] and r["note"]
        assert c.state()["selftest"]["ok"] is False


def test_selftest_reports_a_refused_send():
    with room({"a": {"title": "방", "send": False}}) as c:
        r = c.b.selftest("a")
        assert r["ok"] is False and [(s["step"], s["ok"], s["error"]) for s in r["steps"]] == [
            ("send", False, "send_disabled")]
        assert r["steps"][0]["detail"].startswith("send_disabled: "), "the detail says which check failed"
        assert "composer" not in r, "the box was checked and is empty"


def test_selftest_holds_the_ui_lock_for_every_step():
    """#41: two selftests on one AGENT_KAKAO_HOME must never interleave, also when called past the CLI."""
    with room({"a": ROOM}) as c:
        depths, send = [], c.win.send_text
        c.win.send_text = lambda hwnd, text: (depths.append(getattr(c.b, "_lock_depth", 0)), send(hwnd, text))
        edit = c.win.edit_last
        c.win.edit_last = lambda *a: (depths.append(getattr(c.b, "_lock_depth", 0)), edit(*a))
        assert c.b.selftest("a")["ok"] and depths == [1, 1], depths
        assert (c.b.data / "ui.lock").exists() and c.b._lock_depth == 0


class EditModeWin(FakeWin):
    """edit_last opens edit mode on the message (the box holds its text) and then fails, as in #41."""
    def __init__(self):
        super().__init__()
        self.box, self.edit_mode, self.cancelled = "", False, []

    def check_input(self, hwnd):
        if self.edit_mode or self.box:
            raise KakaoError("input_not_empty", "the window is editing a message; it is never typed over")

    def edit_last(self, hwnd, original, text):
        self.box, self.edit_mode = original, True
        raise KakaoError("control_not_found", "the 수정 button is missing or disabled; nothing changed")

    def unsend_last(self, hwnd, everyone, expected=None):
        self.lines.pop()

    def cancel_edit(self, hwnd, owned):
        self.cancelled.append(self.box)
        if not owned(self.box):
            return False
        self.box, self.edit_mode = "", False
        return True


def test_selftest_clears_edit_mode_it_left_after_a_failed_step():
    win = EditModeWin()
    with room({"a": ROOM}, win=win) as c:
        r = c.b.selftest("a")
        assert r["ok"] is False and [(s["step"], s["ok"]) for s in r["steps"]] == [
            ("send", True), ("read", True), ("edit", False), ("unsend", True)], r
        assert r["steps"][2]["detail"].startswith("control_not_found: the 수정 button"), r["steps"][2]
        assert r["composer"]["state"] == "cleared" and not win.edit_mode and win.box == "", r["composer"]
        assert c.b.send("a", "다음")["verified"], "the next send is not refused with input_not_empty"


def test_selftest_leaves_a_persons_draft_and_says_so():
    win = EditModeWin()
    with room({"a": ROOM}, win=win) as c:
        win.box = "사람이 쓰던 글"
        r = c.b.selftest("a")
        assert r["ok"] is False and r["steps"][0]["error"] == "input_not_empty", r
        assert r["composer"]["state"] == "not_empty" and win.box == "사람이 쓰던 글" and win.sent == []
        assert win.cancelled == ["사람이 쓰던 글"]


def test_selftest_clears_an_earlier_selftests_leftover_but_nothing_like_it():
    win = EditModeWin()
    with room({"a": ROOM}, win=win) as c:
        win.box, win.edit_mode = "agent-kakao selftest 071702", True  # left by an earlier run
        r = c.b.selftest("a")
        assert r["steps"][0]["error"] == "input_not_empty" and r["composer"]["state"] == "cleared", r
        win.box, win.edit_mode = "agent-kakao selftest 071702 그리고 내 말", True
        assert c.b.selftest("a")["composer"]["state"] == "not_empty" and win.edit_mode


run_all(globals(), "bridge")
