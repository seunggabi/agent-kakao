"""Run: python tests/followups_check.py. Follow-ups from the v1.1.0 reviews (#34): a queued --op-id send reports its
real outcome once flush delivers it, impossible hours give no due time, aliases that sanitise alike keep their own
watch cursors (v1.1.0 cursors still read), temp files never outlive a failed write, and pre-release tags never bump
the Homebrew tap. Fake window, fake clock, temp config: no KakaoTalk."""
import datetime
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

from fakes import ROOM, FakeWin, code, room, run_all

from agent_kakao import bridge, logs, stream
from agent_kakao.errors import KakaoError


# --- send-result after flush ---

def queued(c, text, op_id):
    c.win.is_locked = True
    q = c.b.send("a", text, op_id=op_id)
    assert q["queued"] and c.b.send_result(op_id)["sent"] == "queued"
    c.win.is_locked = False
    return q


def test_send_result_reports_a_queued_send_once_flush_delivers_it():
    with room({"a": {**ROOM, "queue_when_locked": True}}) as c:
        queued(c, "잠금 중", "op")
        out = c.b.flush()
        assert out["sent"][0]["verified"] and c.win.sent == ["잠금 중"]
        got = c.b.send_result("op")
        assert got["sent"] is True and got["verified"], got
        again = c.b.send("a", "잠금 중", op_id="op")
        assert again["duplicate_op"] and again["verified"] and c.win.sent == ["잠금 중"], "still never sent twice"


def test_send_result_reports_a_queued_send_that_flush_could_not_send():
    with room({"a": {**ROOM, "queue_when_locked": True, "approve": True}}, approve=False) as c:
        queued(c, "확인 필요", "op")
        assert c.b.flush()["sent"][0]["error"] == "not_approved" and c.win.sent == []
        got = c.b.send_result("op")
        assert got["sent"] is False and got["error"] == "not_approved" and "checked_again" not in got, got


def test_a_queued_send_that_crashes_before_enter_is_not_left_queued():
    with room({"a": {**ROOM, "queue_when_locked": True}}) as c:
        queued(c, "깨짐", "op")

        def broken(hwnd):
            raise RuntimeError("window gone")
        c.win.check_input = broken
        assert c.b.flush()["sent"][0]["error"] == "internal" and c.win.sent == []
        got = c.b.send_result("op")
        assert got["sent"] is False and got["error"] == "internal", got


def test_a_held_queued_send_stays_queued_until_it_goes_out():
    with room({"a": {**ROOM, "queue_when_locked": True}}, defaults={"min_interval_s": 60}) as c:
        c.b.send("a", "먼저")
        queued(c, "다음", "op")
        assert c.b.flush()["sent"][0]["held"] == "rate_limited"
        assert c.b.send_result("op")["sent"] == "queued"
        c.clock.t += 61
        assert c.b.flush()["sent"][0]["verified"] and c.b.send_result("op")["sent"] is True


def test_a_queued_op_keeps_the_text_it_was_asked_with():
    with room({"a": {**ROOM, "queue_when_locked": True}}) as c:
        queued(c, "  줄\r\n바꿈  ", "op")
        c.b.flush()
        again = c.b.send("a", "  줄\r\n바꿈  ", op_id="op")
        assert again["duplicate_op"] and len(c.win.sent) == 1, "the same request is a duplicate, not a conflict"


def test_strict_turned_on_mid_pass_holds_a_queued_op_send():
    with room({"a": {**ROOM, "queue_when_locked": True}}) as c:
        queued(c, "보류", "op")
        save = c.b._save_state

        def save_then_strict(state):  # strict comes on right after flush took the item out of the queue
            save(state)
            if not state.get("queue") and c.b.config().get("safe_mode") != "strict":
                c.config(safe_mode="strict")
        c.b._save_state = save_then_strict
        assert c.b.flush()["sent"][0]["held"] == "safe_mode" and c.win.sent == []
        c.b._save_state = save
        assert [q.get("op_id") for q in c.b.queue()["items"]] == ["op"] and c.b.send_result("op")["sent"] == "queued"
        c.config(safe_mode=None)
        assert c.b.flush()["sent"][0]["verified"] and c.b.send_result("op")["sent"] is True and c.win.sent == ["보류"]


def test_the_op_record_of_a_queued_send_is_never_evicted():
    with room({"a": {**ROOM, "queue_when_locked": True}}) as c:
        queued(c, "대기", "op")
        state = c.state()
        state["ops"]["op"]["at"] = -1  # the oldest record
        state["ops"].update({f"old{i}": {"room": "a", "asked": "x", "text": "x", "at": 0, "result": {"sent": True}}
                             for i in range(200)})
        c.b._save_state(state)
        c.b.send("a", "새 글", op_id="new")
        ops = c.state()["ops"]
        assert len(ops) == 200 and "op" in ops and "new" in ops, len(ops)
        c.b.flush()
        assert c.b.send_result("op")["sent"] is True


# --- due dates ---

def test_impossible_hours_give_no_due_time():
    sent = datetime.datetime(2026, 11, 27, 9, 0)
    assert logs.due_date("25시에 봐요", sent) is None
    assert logs.due_date("내일 25시", sent) == "2026-11-28", "the day stays; the impossible hour is dropped"
    assert logs.due_date("3시 75분", sent) == "2026-11-27", "an impossible minute keeps the day, as before"
    assert logs.due_date("내일 3시", sent) == "2026-11-28T15:00", "a real hour still counts"


# --- watch cursors ---

def watch(c, alias):
    return [e["message"]["text"] for e in c.b.watch([alias], (), duration=6, since_last=True)["events"]
            if "message" in e]


def test_aliases_that_sanitise_alike_keep_their_own_cursors():
    rooms = {"a/b": {"title": "방"}, "a_b": {"title": "방"}}
    with room(rooms) as c:
        c.win.lines = ["[갑] [09:00] 하나"]
        assert watch(c, "a/b") == [] and watch(c, "a_b") == []
        c.win.lines += ["[갑] [09:01] 둘"]
        assert watch(c, "a/b") == ["둘"]
        assert watch(c, "a_b") == ["둘"], "a_b's cursor did not move with a/b's"
        names = sorted(p.name for p in (c.tmp / "d" / "watch_cursor" / "default").iterdir())
        assert len(names) == 2 and "a_b.json" in names, names


def test_cursors_written_by_v1_1_0_are_still_read():
    with room({"a": {"title": "방"}, "x:y": {"title": "방"}}) as c:
        folder = c.tmp / "d" / "watch_cursor" / "default"
        c.win.lines = ["[갑] [09:00] 하나"]
        for old in ("a.json", "x_y.json"):  # how v1.1.0 named them
            stream.save_cursor(folder / old, [{"date": "", "time": "09:00", "sender": "갑", "text": "하나"}])
        c.win.lines += ["[갑] [09:01] 둘"]
        assert watch(c, "a") == ["둘"] and watch(c, "x:y") == ["둘"], "the old cursors were picked up"
        assert watch(c, "x:y") == [], "and moved to the new name"


def named(c, cursor):
    return [e["message"]["text"] for e in c.b.watch(["a"], (), duration=6, cursor=cursor)["events"] if "message" in e]


def test_cursor_names_that_sanitise_alike_keep_their_own_folders():
    with room({"a": {"title": "방"}}) as c:
        c.win.lines = ["[갑] [09:00] 하나"]
        assert named(c, "q/r") == [] and named(c, "q_r") == []
        c.win.lines += ["[갑] [09:01] 둘"]
        assert named(c, "q/r") == ["둘"] and named(c, "q_r") == ["둘"], "q_r's cursor did not move with q/r's"


def test_cursor_folders_written_by_v1_1_0_are_still_read():
    with room({"a": {"title": "방"}}) as c:
        c.win.lines = ["[갑] [09:00] 하나"]
        stream.save_cursor(c.tmp / "d" / "watch_cursor" / "x_y" / "a.json",  # v1.1.0's folder for --cursor x:y
                           [{"date": "", "time": "09:00", "sender": "갑", "text": "하나"}])
        c.win.lines += ["[갑] [09:01] 둘"]
        assert named(c, "x:y") == ["둘"] and named(c, "x:y") == []


def test_an_alias_given_to_another_room_starts_a_new_cursor():
    with room({"a": ROOM}) as c:
        c.win.extra_windows = {"다른": [2]}
        c.win.lines = ["[갑] [09:00] 하나"]
        assert watch(c, "a") == [] and named(c, "q/r") == []
        c.b.add_room("a", "다른")
        c.win.lines = ["[을] [09:00] 옛 글"]
        assert watch(c, "a") == [] and named(c, "q/r") == [], "the first look at the new room is the baseline"
        c.win.lines += ["[을] [09:01] 새 글"]
        assert watch(c, "a") == ["새 글"] and named(c, "q/r") == ["새 글"]
        assert len(list((c.tmp / "d" / "watch_cursor").glob("*/a.json.old-1"))) == 2


# --- temp files ---

def failing_replace(*args):
    raise OSError("disk full")


def test_a_failed_config_write_leaves_no_temp_file():
    with room({"a": ROOM}) as c:
        before = c.b.config_path.read_text("utf-8")
        real, os.replace = os.replace, failing_replace
        try:
            try:
                c.b.write_config({"rooms": {}})
                raise AssertionError("expected OSError")
            except OSError:
                pass
        finally:
            os.replace = real
        assert not list(c.b.config_path.parent.glob("*.tmp")) and c.b.config_path.read_text("utf-8") == before


def test_a_failed_cursor_write_leaves_no_temp_file():
    with tempfile.TemporaryDirectory() as tmp:
        path = pathlib.Path(tmp) / "a.json"
        stream.save_cursor(path, [{"text": "1"}])
        real, os.replace = os.replace, failing_replace
        try:
            try:
                stream.save_cursor(path, [{"text": "2"}])
                raise AssertionError("expected OSError")
            except OSError:
                pass
        finally:
            os.replace = real
        assert not list(pathlib.Path(tmp).glob("*.tmp")) and stream.load_cursor(path) == [{"text": "1"}]


# --- #34 safety and correctness ---

def test_the_unread_note_says_whether_channel_rooms_were_told_apart():
    with room({"a": ROOM}) as c:
        assert "counted, not named" in c.b.unread()["note"], "Windows: channel rows are counted"
        c.win.unread_rooms = lambda limit: {"rooms": [], "channels": 0, "channelsDetected": False}
        assert "listed like any room" in c.b.unread()["note"], "macOS until channel_row() can tell"
        c.win.folder_rooms = lambda folder, limit, unread_only: {"rooms": [], "channelsDetected": False}
        assert "listed like any room" in c.b.folder_rooms("전체")["note"]
        c.win.folder_rooms = lambda folder, limit, unread_only: {"rooms": [], "channelsDetected": True}
        assert "counted, not named" in c.b.folder_rooms("전체")["note"]


def test_history_stats_and_unread_mark_what_others_control():
    """Sender names and room titles are other people's text: the Bridge results say untrusted themselves, as read,
    folders and members do, not only once the CLI/MCP envelope adds it."""
    with room({"a": ROOM}) as c:
        c.win.lines = ["[갑] [09:00] 하나"]
        assert c.b.history("a")["untrusted"] is True
        assert c.b.stats()["untrusted"] is True
        assert c.b.unread()["untrusted"] is True


def test_cancelling_a_queued_op_id_send_settles_it():
    with room({"a": {**ROOM, "queue_when_locked": True}}) as c:
        q = queued(c, "취소", "op")
        c.b.cancel(q["id"])
        got = c.b.send_result("op")
        assert got["sent"] is False and got["cancelled"] is True, got
        again = c.b.send("a", "취소", op_id="op")
        assert again["duplicate_op"] and c.win.sent == [], "never sent after a cancel"


def test_a_v1_1_0_fallback_never_takes_another_alias_cursor():
    """a/b falls back to v1.1.0's a_b.json, which is also a_b's own cursor now: written by a_b, it is not a/b's."""
    with room({"a_b": {"title": "방"}, "a/b": {"title": "방"}}) as c:
        c.win.lines = ["[갑] [09:00] 하나"]
        assert watch(c, "a_b") == []
        c.win.lines += ["[갑] [09:01] 둘"]
        assert watch(c, "a/b") == [], "a baseline, not a_b's cursor"
        c.win.lines += ["[갑] [09:02] 셋"]
        assert watch(c, "a_b") == ["둘", "셋"] and watch(c, "a/b") == ["셋"]


def test_a_v1_1_0_cursor_folder_is_not_taken_from_a_cursor_named_alike():
    with room({"a": {"title": "방"}}) as c:
        c.win.lines = ["[갑] [09:00] 하나"]
        assert named(c, "q_r") == []
        c.win.lines += ["[갑] [09:01] 둘"]
        assert named(c, "q/r") == [], "a baseline, not q_r's cursor"
        assert named(c, "q_r") == ["둘"]


class TwoRooms(FakeWin):
    """Room 방 (hwnd 1) and 다른방 (hwnd 2); 다른방 cannot be read the first `fail` times."""

    def __init__(self, fail):
        super().__init__()
        self.extra_windows, self.other, self.fail = {"다른방": [2]}, ["[을] [09:00] 처음"], fail

    def read_raw(self, hwnd):
        if hwnd == 2:
            if self.fail:
                self.fail -= 1
                raise KakaoError("read_failed", "stuck")
            return "\n".join(self.other)
        return super().read_raw(hwnd)


def test_a_room_that_could_not_be_read_is_tried_again_and_never_holds_up_the_others():
    win = TwoRooms(fail=2)
    with room({"a": {"title": "방"}, "b": {"title": "다른방"}}, win=win) as c:
        c.win.lines = ["[갑] [09:00] 하나"]
        errors = []
        real_sleep = c.b.sleep

        def step(s):
            real_sleep(s)
            win.lines.append(f"[갑] [09:0{len(win.lines)}] a{len(win.lines)}")
            if not win.fail:
                win.other.append(f"[을] [09:1{len(win.other)}] b{len(win.other)}")
        c.b.sleep = step
        r = c.b.watch(["a", "b"], (), interval=5, duration=21, on_error=errors.append)
        got = [(e["room"], e["message"]["text"]) for e in r["events"]]
        a_news, b_news = [t for room_, t in got if room_ == "a"], [t for room_, t in got if room_ == "b"]
        assert a_news and a_news == sorted(a_news, key=lambda t: int(t[1:])), got
        assert b_news and "b1" not in b_news, ("b was read again: a baseline once it answered, then its news", got)
        assert errors == [{"type": "error", "room": "b", "code": "read_failed"}], "reported once, not every poll"
        assert sorted(r["rooms"]) == ["a", "b"]


def test_a_room_that_fails_again_after_recovering_is_reported_again():
    win = TwoRooms(fail=0)
    with room({"a": {"title": "방"}, "b": {"title": "다른방"}}, win=win) as c:
        c.win.lines = ["[갑] [09:00] 하나"]
        errors, polls = [], []
        real_read = win.read_raw

        def read(hwnd):  # b: fails, answers, then fails on
            if hwnd == 2:
                polls.append(1)
                if len(polls) != 2:
                    raise KakaoError("read_failed", "stuck")
            return real_read(hwnd)
        win.read_raw = read
        r = c.b.watch(["a", "b"], (), interval=5, duration=11, on_error=errors.append)
        assert [e["room"] for e in errors] == ["b", "b"], errors
        assert r["errors"] == {"b": "read_failed"}, "failing at the end: still listed"
        polls.clear()
        win.read_raw = lambda hwnd: (polls.append(1) or (_ for _ in ()).throw(KakaoError("read_failed", "x"))
                                     if hwnd == 2 and not polls else real_read(hwnd))
        r = c.b.watch(["a", "b"], (), interval=5, duration=6)
        assert r["errors"] == {}, "a room that recovered is no longer an error"


def test_a_room_that_keeps_failing_is_tried_less_often_and_named_rooms_poll_once():
    win = TwoRooms(fail=10 ** 6)
    with room({"a": {"title": "방"}, "b": {"title": "다른방"}}, win=win) as c:
        c.win.lines = ["[갑] [09:00] 하나"]
        reads = []
        real_read = win.read_raw

        def read(hwnd):
            reads.append(hwnd)
            return real_read(hwnd)
        win.read_raw = read
        c.b.watch(["a", "a", "b"], (), interval=5, duration=96)  # 20 polls after the first
        assert reads.count(1) == 21, "a,a polls a once per pass"
        # b: the first pass, the next, then after 1, 3 and 7 skipped passes: passes 0, 1, 3, 7, 15, not all 21.
        assert reads.count(2) == 5, reads.count(2)


def test_a_broad_download_dir_is_read_at_its_top_level_when_opted_in():
    home = pathlib.Path.home()
    if (home / "Downloads").is_dir() and pathlib.Path(str(home).swapcase()).exists():  # a case-insensitive disk
        assert bridge.broad_folder(pathlib.Path(str(home / "Downloads").swapcase())), "~/downloads is ~/Downloads"
    for broad in (home, home / "Downloads", home / "Documents", home.parent, pathlib.Path(home.anchor)):
        assert bridge.download_folder({"download_dir": str(broad)}) == (broad, False), "subfolders by default"
        assert bridge.download_folder({"download_dir": str(broad), "download_top_only": True}) == (broad, True), broad
    for narrow in (home / "Downloads" / "KakaoTalk", home / "Documents" / "카카오톡 받은 파일"):
        assert bridge.download_folder({"download_dir": str(narrow), "download_top_only": True})[1] is False, narrow
    assert bridge.download_folder({}, "darwin") == (home / "Downloads", True), "the macOS default stays top level"
    with room({"a": ROOM}, files=True) as c:
        folder = c.tmp / "받은 파일"
        (folder / "하위").mkdir(parents=True)
        (folder / "top.pdf").write_bytes(b"x")
        (folder / "하위" / "deep.pdf").write_bytes(b"x")
        c.config(download_dir=str(folder))
        out = c.b.files()
        assert sorted(f["name"] for f in out["files"]) == ["deep.pdf", "top.pdf"] and out["subfolders"] is True
        real = bridge.broad_folder
        bridge.broad_folder = lambda f: True  # as if download_dir were ~/Documents
        try:
            assert len(c.b.files()["files"]) == 2, "subfolders by default, as before"
            c.config(download_dir=str(folder), download_top_only=True)
            out = c.b.files()
            assert [f["name"] for f in out["files"]] == ["top.pdf"] and out["subfolders"] is False
        finally:
            bridge.broad_folder = real


# --- release workflow ---

def step_scripts(name):
    """The run: | scripts of every release.yml step with this name, in order."""
    text = (pathlib.Path(__file__).parent.parent / ".github" / "workflows" / "release.yml").read_text("utf-8")
    scripts = []
    for part in text.split(f"- name: {name}\n")[1:]:
        lines = []
        for line in part.split("run: |\n", 1)[1].splitlines():
            if line.strip() and not line.startswith(" " * 10):
                break
            lines.append(line[10:])
        scripts.append("\n".join(lines))
    return scripts


def test_pre_release_tags_never_bump_package_managers():
    if sys.platform == "win32" or not shutil.which("bash"):
        return  # the workflow runs it on Linux
    def run(script, **env):
        with tempfile.TemporaryDirectory() as tmp:
            out = pathlib.Path(tmp) / "out"
            subprocess.run(["bash", "-c", script], env={**os.environ, **env, "GITHUB_OUTPUT": str(out)}, check=True,
                           capture_output=True)
            return dict(line.split("=", 1) for line in out.read_text().splitlines())
    # One rule, in the build job: only a plain vX.Y.Z tag is stable.
    [kind] = step_scripts("stable or pre-release")
    for tag in ("v1.1.0", "v1.2.0", "v1.10.3", "v10.0.12"):
        assert run(kind, GITHUB_REF_NAME=tag) == {"version": tag[1:], "stable": "true"}, tag
    for tag in ("v1.1.0rc1", "v1.1.0a1", "v1.1.0b2", "v1.1.0.dev3", "v1.1.0-rc1", "v1.1.0-dev", "v1.1.0.rc1",
                "v1.1.0-beta", "v2.0.0.post1", "v1.2"):
        assert run(kind, GITHUB_REF_NAME=tag)["stable"] == "false", tag
    # Homebrew and Scoop both follow the build job's "newest" (stable and the highest vX.Y.Z tag, see
    # tests/release_check.py), so neither a pre-release nor a backport bumps them, and skip without their deploy key.
    decide = step_scripts("decide whether to bump")
    assert len(decide) == 2, "the Homebrew and Scoop jobs"
    for script, token in zip(decide, ("HOMEBREW_TAP_DEPLOY_KEY", "SCOOP_BUCKET_DEPLOY_KEY")):
        assert run(script, TAG="v1.2.0", NEWEST="true", **{token: "x"})["go"] == "true", token
        assert run(script, TAG="v1.2.0rc1", NEWEST="false", **{token: "x"})["go"] == "false", token
        assert run(script, TAG="v1.1.1", NEWEST="false", **{token: "x"})["go"] == "false", token
        assert run(script, TAG="v1.2.0", NEWEST="true", **{token: ""})["go"] == "false", token


def test_live_suite_self_check_passes_here():
    """The manual live suite's --self-check (#33, #34) on macOS and Windows alike: static checks and fakes only. It
    starts no agent-kakao CLI and touches no KakaoTalk; the suite itself never runs here."""
    suite = pathlib.Path(__file__).resolve().parent / "live" / "live_check.py"
    env = {k: v for k, v in os.environ.items() if k not in ("AGENT_KAKAO_LIVE", "COVERAGE_PROCESS_START")}
    out = subprocess.run([sys.executable, str(suite), "--self-check"], capture_output=True, timeout=300,
                         env={**env, "PYTHONUTF8": "1"})
    text = (out.stdout + out.stderr).decode("utf-8", "replace")
    assert out.returncode == 0 and "live suite self-check ok" in text, text[-3000:]


run_all(globals(), "followups")
