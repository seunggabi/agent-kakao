"""Run: python tests/coverage_check.py. How much a read covers: coverage, paging over a snapshot, sender_source and
text_exact, on a fake window (and the macOS transcript builder on synthetic rows). Never reaches KakaoTalk."""
import datetime
import json
import pathlib

from fakes import ROOM, FakeWin, code, room, run_all  # noqa: F401  (fakes first: it fixes HOME)
from agent_kakao import bridge, cli
from agent_kakao.backends import macos as mac
from agent_kakao.errors import KakaoError
from agent_kakao.messages import parse

DAY = "--------------- 2026년 11월 29일 토요일 ---------------"


def lines(n, start=0):
    return [DAY] + [f"[상대] [오후 2:{i:02d}] 글{i}" for i in range(start, start + n)]


class MetaWin(FakeWin):
    """A FakeWin that reports what the macOS backend reports: sender sources, skipped rows, a not-loaded gap."""
    last_meta = None
    last_load = None

    def read_raw(self, hwnd):
        raw = super().read_raw(hwnd)
        n = len(parse(raw))
        self.last_meta = {"sender_source": self.sources[:n] if self.sources else ["grouped"] * n,
                          "skipped": self.skipped, "older_hidden": self.older_hidden, "split": self.split,
                          "unreadable": self.unreadable, "time_from": (self.time_from or ["own"] * n)[:n]}
        return raw

    def read_all(self, hwnd):
        raw = super().read_all(hwnd)
        self.last_meta = {"sender_source": ["explicit"] * len(parse(raw)), "skipped": self.skipped,
                          "older_hidden": False, "split": False, "time_from": ["own"] * len(parse(raw))}
        self.last_load = {"stop_reason": self.stop_reason}
        return raw

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.sources, self.skipped, self.older_hidden, self.stop_reason = None, 0, True, "end_of_list"
        self.split, self.unreadable, self.time_from = False, 0, None


def test_read_keeps_its_fields_and_adds_coverage():
    with room({"a": ROOM}) as c:
        c.win.lines = lines(5)
        out = c.b.read("a", 3)
        assert {"untrusted", "new_count", "messages"} <= set(out) and out["untrusted"] is True and out["new_count"] == 5
        assert [m["text"] for m in out["messages"]] == ["글2", "글3", "글4"]
        m = out["messages"][0]
        assert {k: m[k] for k in ("date", "time", "sender", "text", "links")} == {
            "date": "2026년 11월 29일", "time": "오후 2:02", "sender": "상대", "text": "글2", "links": []}
        assert m["sender_source"] == "explicit" and m["text_exact"] is True, "a Windows copy names every sender"
        cov = out["coverage"]
        assert cov["rows"] == 3 and cov["loaded"] == 5 and cov["stop_reason"] == "limit" and cov["complete"] is False
        assert cov["oldest"] == {"date": "2026년 11월 29일", "time": "오후 2:02"} == cov["truncated_before"]
        assert cov["newest"] == {"date": "2026년 11월 29일", "time": "오후 2:04"}
        assert out["has_more"] and out["next_offset"] == 3 and out["offset"] == 0 and len(out["snapshot"]) == 16
        whole = c.b.read("a", 30)
        assert whole["coverage"]["truncated_before"] is None and not whole["has_more"] and whole["next_offset"] is None
        assert whole["coverage"]["stop_reason"] == "loaded_window" and whole["coverage"]["complete"] is False, \
            "a Windows window cannot show whether older history exists: never complete"


def test_stored_messages_never_hold_the_new_keys():
    with room({"a": ROOM}) as c:
        c.win.lines = lines(3)
        c.b.read("a")
        saved = c.b.saved("a")
        assert all(set(m) == {"date", "time", "sender", "text"} for m in saved), saved
        assert all("sender_source" not in m and "text_exact" not in m for m in c.b.current)
        c.win.lines.append("[상대] [오후 2:10] 새 글")
        assert c.b.read("a")["new_count"] == 1, "an old log still anchors: nothing appended twice"
        assert len(c.b.saved("a")) == 4


def test_paging_over_a_snapshot():
    with room({"a": ROOM}) as c:
        c.win.lines = lines(7)
        first = c.b.read("a", 3)
        second = c.b.read("a", 3, offset=first["next_offset"], snapshot=first["snapshot"])
        assert [m["text"] for m in second["messages"]] == ["글1", "글2", "글3"] and second["next_offset"] == 6
        assert second["coverage"]["truncated_before"]["time"] == "오후 2:01"
        third = c.b.read("a", 3, offset=6, snapshot=first["snapshot"])
        assert [m["text"] for m in third["messages"]] == ["글0"] and not third["has_more"] and third["next_offset"] is None
        assert third["coverage"]["complete"] is False, "a page after offset 0 never claims the whole history"
        assert c.b.read("a", 3, offset=50, snapshot=first["snapshot"])["messages"] == []
        c.win.lines.append("[상대] [오후 2:30] 끼어든 글")
        assert code(lambda: c.b.read("a", 3, offset=3, snapshot=first["snapshot"])) == "snapshot_changed"
        assert cli.RETRY["snapshot_changed"] == "safe"
        assert code(lambda: c.b.read("a", 3, offset=3)) == "invalid_args", "an offset needs its snapshot"
        assert code(lambda: c.b.read("a", 3, offset=-1, snapshot="x")) == "invalid_args"
        fresh = c.b.read("a", 3)["snapshot"]
        for n in (0, -1):  # nothing per page would page forever
            assert code(lambda: c.b.read("a", n, offset=3, snapshot=fresh)) == "invalid_args"
            assert code(lambda: c.b.read("a", n, snapshot=fresh)) == "invalid_args"
        assert c.b.read("a", -1)["messages"], "without paging, -n keeps its old meaning"


def test_macos_meta_gives_sources_and_completeness():
    with room({"a": ROOM}, win=MetaWin()) as c:
        c.win.lines = lines(3)
        c.win.sources = ["explicit", "grouped", "self_position"]
        out = c.b.read("a")
        assert [m["sender_source"] for m in out["messages"]] == ["explicit", "grouped", "self_position"]
        assert out["coverage"]["complete"] is False and out["coverage"]["stop_reason"] == "loaded_window", \
            "a 지난 대화 보기 row shows: older history is not loaded"
        assert out["coverage"]["older_hidden"] is True
        c.win.older_hidden = False
        out = c.b.read("a")
        assert out["coverage"]["stop_reason"] == "end_of_list" and out["coverage"]["older_hidden"] is False
        assert out["coverage"]["complete"] is False, "no 지난 대화 보기 row is not proof of the room's start"
        assert c.b.read("a", 2)["coverage"]["stop_reason"] == "limit"
        c.win.skipped = 1
        assert c.b.read("a")["coverage"]["stop_reason"] == "loaded_window" and c.b.read("a")["coverage"]["skipped"] == 1
        c.win.skipped, c.win.sources = 0, ["explicit"]  # does not line up with the parsed messages
        assert [m["sender_source"] for m in c.b.read("a")["messages"]] == [None, None, None], "never misattributed"


def test_history_coverage_and_stop_reason():
    with room({"a": ROOM}, win=MetaWin()) as c:
        c.win.older, c.win.lines = lines(3), lines(2, 10)[1:]
        out = c.b.history("a")
        assert out["messages"] == 5 and out["first"] == "2026년 11월 29일" and out["log"].endswith(".jsonl")
        cov = out["coverage"]
        assert cov["complete"] is False and cov["stop_reason"] == "end_of_list" and cov["rows"] == 5
        assert cov["truncated_before"] is None and cov["merged_with_log"] is False
        c.win.stop_reason = "timeout"
        assert c.b.history("a")["coverage"]["complete"] is False
        assert c.b.history("a")["coverage"]["stop_reason"] == "timeout"
        c.win.stop_reason = "end_of_list"
        c.config(defaults={"min_interval_s": 0, "max_per_minute": 100, "keep_messages": 2})
        cov = c.b.history("a")["coverage"]
        assert cov["rows"] == 2 and cov["complete"] is False and cov["stop_reason"] == "limit"
        assert cov["truncated_before"] == {"date": "2026년 11월 29일", "time": "오후 2:10"}


def test_history_without_backend_reason_is_unknown():
    with room({"a": ROOM}) as c:
        c.win.lines = lines(2)
        cov = c.b.history("a")["coverage"]
        assert cov["stop_reason"] == "unknown" and cov["complete"] is False


# --- history through KakaoTalk's own save (history_export) ---

class ExportWin(FakeWin):
    """A FakeWin with KakaoTalk's own save: the header, then the whole history (or export_lines)."""
    head = export_error = export_lines = None

    def export_all(self, hwnd, folder):
        self.calls.append(("export_all", folder))
        if self.export_error:
            raise KakaoError(self.export_error)
        self.last_load = {"stop_reason": "exported"}
        head = self.head if self.head is not None else f"{self.title} 님과 카카오톡 대화"
        body = self.export_lines if self.export_lines is not None else self.older + self.lines
        return "\r\n".join([head, "저장한 날짜 : 2026-11-29 10:00:00", ""] + body)

    def read_all(self, hwnd):
        self.last_load = {"stop_reason": "no_new_rows"}
        return super().read_all(hwnd)


def texts(c):
    return [m["text"] for m in c.b.saved("a")]


def test_history_export_is_off_by_default():
    with room({"a": ROOM}, win=ExportWin()) as c:
        c.win.older, c.win.lines = lines(3), lines(2, 10)  # the window's copy starts with its date line too
        out = c.b.history("a")
        assert out["source"] == "scroll" and "export_error" not in out and not c.win.calls


def test_history_export_reads_the_save_when_switched_on():
    with room({"a": ROOM}, win=ExportWin(), history_export=True) as c:
        c.win.older, c.win.lines = lines(3), lines(2, 10)
        out = c.b.history("a")
        assert out["messages"] == 5 and out["source"] == "export" and "export_error" not in out
        assert out["coverage"]["stop_reason"] == "exported" and out["coverage"]["complete"] is False
        assert c.win.calls == [("export_all", c.tmp / "saved-chats")] and (c.tmp / "saved-chats").is_dir()


def test_history_export_falls_back_to_scrolling():
    for failure in ("save_dialog_not_found", "focus_failed", "input_not_empty", "export_timeout"):
        with room({"a": ROOM}, win=ExportWin(), history_export=True) as c:
            c.win.older, c.win.lines, c.win.export_error = lines(3), lines(2, 10), failure
            out = c.b.history("a")
            assert (out["source"], out["export_error"]) == ("scroll", failure) and out["messages"] == 5
            assert out["coverage"]["stop_reason"] == "no_new_rows"


def test_history_export_of_a_window_without_an_input_box_scrolls():
    with room({"a": ROOM}, win=ExportWin(), history_export=True) as c:
        c.win.lines, c.win.export_error = lines(2), "control_not_found"  # a room you cannot write in
        out = c.b.history("a")
        assert (out["source"], out["export_error"], out["messages"]) == ("scroll", "control_not_found", 2)


def test_history_export_passes_other_errors_on():
    with room({"a": ROOM}, win=ExportWin(), history_export=True) as c:
        c.win.lines, c.win.export_error = lines(2), "kakao_not_running"
        assert code(lambda: c.b.history("a")) == "kakao_not_running" and c.b.saved("a") == []


def test_history_export_of_another_room_is_not_logged():
    for head, failure in (("다른 방 님과 카카오톡 대화", "export_room_mismatch"), ("Talk with 방", "export_unreadable")):
        with room({"a": ROOM}, win=ExportWin(), history_export=True) as c:
            c.win.lines, c.win.head = lines(2), head
            c.win.export_lines = [DAY, "[상대] [오후 1:00] 다른 방 글"] + lines(2)[1:]
            out = c.b.history("a")
            assert out["export_error"] == failure and "다른 방 글" not in texts(c)


def test_history_export_keeps_full_text_but_ends_like_the_window():
    old_full, new_full = "나" * 600, "가" * 600
    new_cut = new_full[:500] + "..."
    with room({"a": ROOM}, win=ExportWin(), history_export=True) as c:
        c.win.export_lines = [DAY, f"[상대] [오후 1:00] {old_full}", f"[상대] [오후 1:01] {new_full}"]
        c.win.lines = [DAY, f"[상대] [오후 1:01] {new_cut}"]
        assert c.b.history("a")["source"] == "export" and texts(c) == [old_full, new_cut]
        c.win.lines.append("[상대] [오후 1:02] 새 글")
        assert c.b.read("a")["new_count"] == 1 and texts(c) == [old_full, new_cut, "새 글"]


def test_history_export_merged_into_a_longer_log_adds_no_message_twice():
    full = "가" * 600
    with room({"a": ROOM}, win=ExportWin(), history_export=True) as c:
        c.win.lines = [*lines(6), f"[상대] [오후 1:30] {full[:497]}..."]
        c.b.read("a")
        before = texts(c)
        c.win.export_lines = [DAY, f"[상대] [오후 1:30] {full}", "[상대] [오후 1:31] 새 글"]  # older ones cleared on the PC
        c.win.lines = [DAY, "[상대] [오후 1:31] 새 글"]
        out = c.b.history("a")
        assert out["source"] == "export" and out["coverage"]["merged_with_log"]
        assert texts(c) == before + ["새 글"]


def test_history_sweeps_saved_chats_a_killed_run_left():
    for switch in (True, False):
        with room({"a": ROOM}, win=ExportWin(), history_export=switch) as c:
            folder = c.tmp / "saved-chats"
            folder.mkdir()
            mine, theirs = folder / f"agent-kakao-export-{'0a' * 16}.txt", folder / "agent-kakao-export-내것.txt"
            mine.write_text("대화", "utf-8")
            theirs.write_text("남의 파일", "utf-8")
            c.win.lines = lines(2)
            assert "export_leftover" not in c.b.history("a")
            assert list(folder.iterdir()) == [theirs]


def test_history_tells_of_a_saved_chat_it_could_not_delete():
    for failure in (None, "export_timeout"):
        with room({"a": ROOM}, win=ExportWin(), history_export=True) as c:
            stuck = c.tmp / "saved-chats" / f"agent-kakao-export-{'0a' * 16}.txt"
            stuck.mkdir(parents=True)  # unlink fails on a folder, as it does on a file KakaoTalk still holds
            c.win.lines, c.win.export_error = lines(2), failure
            out = c.b.history("a")
            assert out["export_leftover"] == [str(stuck)] and out["messages"] == 2


def test_history_tells_where_a_failed_save_may_have_gone():
    with room({"a": ROOM}, win=ExportWin(), history_export=True) as c:
        c.win.lines, c.win.export_error, c.win.export_lost = lines(2), "export_timeout", "KakaoTalk_방.txt (주소: 문서)"
        assert c.b.history("a")["export_leftover"] == ["KakaoTalk_방.txt (주소: 문서)"]


def test_history_export_that_stops_short_falls_back():
    with room({"a": ROOM}, win=ExportWin(), history_export=True) as c:
        c.win.lines = lines(6)
        c.win.export_lines = lines(1)
        out = c.b.history("a")
        assert out["export_error"] == "export_incomplete" and out["messages"] == 6


def test_history_export_without_backend_support_scrolls():
    with room({"a": ROOM}, history_export=True) as c:
        c.win.lines = lines(2)
        out = c.b.history("a")
        assert out["source"] == "scroll" and "export_error" not in out


def test_history_export_closes_a_room_it_opened():
    with room({"a": ROOM}, win=ExportWin(), history_export=True) as c:
        c.win.title, c.win.openable, c.win.lines = None, {"방"}, lines(2)
        assert c.b.history("a")["source"] == "export" and c.win.closed == [1]


def test_history_export_of_an_empty_room():
    with room({"a": ROOM}, win=ExportWin(), history_export=True) as c:
        out = c.b.history("a")
        assert out["source"] == "export" and out["messages"] == 0 and out["first"] is None


def test_doctor_shows_history_export():
    with room({}) as c:
        detail = lambda: next(x for x in cli.doctor(c.b)["checks"] if x["check"] == "config")["detail"]  # noqa: E731
        assert "history_export=False" in detail()
        c.config(history_export=True)
        assert "history_export=True" in detail()


def test_room_search_reaches_a_backend_that_has_it():
    class SearchWin(FakeWin):
        room_search = None

        def open_room(self, title):
            self.calls.append(("search", self.room_search))
            return super().open_room(title)
    for switch in ({}, {"room_search": True}):
        win = SearchWin("다른 방")
        win.openable = {ROOM["title"]}
        with room({"a": ROOM}, win=win, **switch) as c:
            c.b.read("a")
            assert ("search", bool(switch)) in win.calls
            config = next(x for x in cli.doctor(c.b)["checks"] if x["check"] == "config")
            assert f"room_search={bool(switch)}" in config["detail"]


def test_recent_coverage_per_room():
    now = datetime.datetime.now()

    def at(minutes_ago, text):
        t = now - datetime.timedelta(minutes=minutes_ago)
        clock = f"{'오후' if t.hour >= 12 else '오전'} {t.hour % 12 or 12}:{t.minute:02d}"
        return [f"--------------- {t.year}년 {t.month}월 {t.day}일 ---------------", f"[상대] [{clock}] {text}"]

    with room({"a": ROOM}) as c:
        c.win.lines = at(200, "옛날") + at(5, "방금")
        out = c.b.recent(60, ["a"])
        assert [m["text"] for m in out["rooms"]["a"]] == ["방금"] and out["rooms"]["a"][0]["text_exact"] is True
        cov = out["coverage"]["a"]
        assert cov["complete"] is True and cov["stop_reason"] == "since_reached", "the window reaches back past since"
        c.win.lines = at(5, "방금")
        cov = c.b.recent(60, ["a"])["coverage"]["a"]
        assert cov["complete"] is False and cov["stop_reason"] == "loaded_window"
        c.win.lines = at(200, "옛날") + at(9, "하나") + at(5, "둘")
        cov = c.b.recent(60, ["a"], limit=1)["coverage"]["a"]
        assert cov["complete"] is False and cov["stop_reason"] == "limit" and cov["truncated_before"] is not None
        c.win.lines = ["[상대] [오후 2:00] 날짜 없음"] + at(200, "옛날") + at(5, "방금")
        cov = c.b.recent(60, ["a"])["coverage"]["a"]
        assert cov["undated"] == 1 and cov["complete"] is False
    with room({"a": ROOM}, win=MetaWin()) as c:
        c.win.lines = at(200, "옛날") + at(5, "방금")
        assert c.b.recent(60, ["a"])["coverage"]["a"]["complete"] is True, "a gap above everything does not matter"
        c.win.split = True
        assert c.b.recent(60, ["a"])["coverage"]["a"]["complete"] is False, \
            "a 지난 대화 보기 row between messages: the range may have a hole"
        c.win.split, c.win.unreadable = False, 1
        assert c.b.recent(60, ["a"])["coverage"]["a"]["complete"] is False, "an unreadable bubble between messages"
        c.win.unreadable = 0
        c.win.time_from = ["previous", "own"]  # 옛날's time came from an earlier message: it may be newer
        cov = c.b.recent(60, ["a"])["coverage"]["a"]
        assert cov["complete"] is False and cov["undated"] == 1
        c.win.time_from = ["own", "previous"]  # inside the range already: it is returned, nothing is missing
        assert c.b.recent(60, ["a"])["coverage"]["a"]["complete"] is True
        c.win.time_from = ["next", "own"]  # a later bound is safe: the message is no newer than its time
        assert c.b.recent(60, ["a"])["coverage"]["a"]["complete"] is True


def test_search_coverage_is_never_complete():
    with room({"a": ROOM}) as c:
        c.win.lines = lines(5)
        c.b.read("a")
        out = c.b.search("글", "a", limit=2)
        assert out["total"] == 5 and len(out["hits"]) == 2
        cov = out["coverage"]
        assert cov["complete"] is False and cov["stop_reason"] == "limit" and cov["omitted"] == 3
        assert cov["truncated_before"]["time"] == "오후 2:03"
        assert c.b.search("글3", "a")["coverage"]["stop_reason"] == "end_of_log"
    with room({"a": ROOM, "b": {"title": "둘", "send": False}}) as c:
        c.win.lines = lines(3)
        c.b.read("a")
        (c.b.data / "b.jsonl").write_text("".join(
            json.dumps({"date": "2026년 11월 30일", "time": f"오전 9:0{i}", "sender": "을", "text": f"글 b{i}"},
                       ensure_ascii=False) + "\n" for i in range(3)), "utf-8")
        out = c.b.search("글", limit=2)
        assert out["total"] == 6 and out["coverage"]["omitted"] == 4
        assert out["coverage"]["truncated_before"] is None, "hits from several logs are in room order, not time order"
        c.win.lines = [DAY] + [f"[상대] [오후 2:0{i}] 회의 일정 {i}" for i in range(5)]
        c.b.read("a")
        ranked = c.b.search("회의", "a", limit=2, rank=True)["coverage"]
        assert ranked["truncated_before"] is None and ranked["omitted"] == 3, "ranked hits are not cut by age"
        assert ranked["oldest"]["time"] <= ranked["newest"]["time"], "oldest and newest by time, not by score"


def test_missed_coverage_anchored_in_the_window():
    with room({"a": ROOM}) as c:
        c.win.lines = lines(2)
        c.b.missed("a")  # catch-up point set at 글1
        c.win.lines = lines(4)
        out = c.b.missed("a", peek=True)
        r = out["rooms"]["a"]
        assert [m["text"] for m in r["messages"]] == ["글2", "글3"] and r["count"] == 2 and r["omitted"] == 0
        assert r["coverage"]["complete"] is True and r["coverage"]["stop_reason"] == "anchor_reached"
        # The window no longer holds the anchor (more came in than it shows): there may be a hole.
        c.win.lines = [DAY] + [f"[상대] [오후 3:{i:02d}] 뒤{i}" for i in range(3)]
        r = c.b.missed("a", peek=True)["rooms"]["a"]
        assert r["coverage"]["complete"] is False
    with room({"a": ROOM}, win=MetaWin()) as c:
        c.win.lines = lines(2)
        c.b.missed("a")
        c.win.lines = lines(4)
        assert c.b.missed("a", peek=True)["rooms"]["a"]["coverage"]["complete"] is True
        c.win.split = True
        assert c.b.missed("a", peek=True)["rooms"]["a"]["coverage"]["complete"] is False, "a gap inside the window"
        c.win.split, c.win.skipped = False, 1
        assert c.b.missed("a", peek=True)["rooms"]["a"]["coverage"]["complete"] is False, "a skipped row"
        c.win.skipped, c.win.unreadable = 0, 2
        assert c.b.missed("a", peek=True)["rooms"]["a"]["coverage"]["complete"] is False, "an unreadable bubble"


def test_missed_without_anchor_is_not_complete():
    with room({"a": ROOM}) as c:
        c.win.lines = lines(3)
        r = c.b.missed("a")["rooms"]["a"]
        assert r["coverage"]["stop_reason"] == "end_of_log" and r["coverage"]["complete"] is False


def test_full_adds_sender_source_and_coverage():
    with room({"a": ROOM}) as c:
        c.win.lines = lines(2)
        out = c.b.full("a")
        assert out["full"] is False and out["message"]["text"] == "글1" and out["message"]["text_exact"] is True
        assert out["message"]["sender_source"] == "explicit" and out["coverage"]["stop_reason"] == "last_message"
        long = "가" * 495 + "..."
        c.win.lines = [DAY, f"[상대] [오후 2:00] {long}"]
        c.win.full_text = "가" * 600
        out = c.b.full("a")
        assert out["full"] is True and out["chars"] == 600 and out["message"]["text_exact"] is True


def test_ocr_text_is_marked_not_exact():
    import pathlib
    from agent_kakao.backends import ocr as ocr_mod
    saved = ocr_mod.recognize
    ocr_mod.recognize = lambda path: {"untrusted": True, "text": "글", "lines": []}
    try:
        out = bridge.Bridge.add_ocr({}, pathlib.Path("x.png"))
        assert out["ocr"]["text_exact"] is False and out["ocr"]["text"] == "글"
    finally:
        ocr_mod.recognize = saved


def test_windows_history_reports_why_loading_stopped():
    from agent_kakao.backends import windows

    class User32:
        def GetWindowRect(self, *a):
            pass

        def SendMessageTimeoutW(self, *a):
            return 1
    win = object.__new__(windows.Win32)
    win.u, win._child = User32(), lambda hwnd, cls: 1
    saved_sleep = windows.time.sleep
    windows.time.sleep = lambda s: None
    try:
        copies = iter(["a", "ab"] + ["ab"] * 10)
        win.read_raw = lambda hwnd: next(copies)
        assert win.read_all(1) == "ab" and win.last_load == {"stop_reason": "no_new_rows"}
        growing = iter("x" * n for n in range(1, 1000))
        win.read_raw = lambda hwnd: next(growing)
        rounds, windows.HISTORY_MAX_ROUNDS = windows.HISTORY_MAX_ROUNDS, 3
        try:
            win.read_all(1)
        finally:
            windows.HISTORY_MAX_ROUNDS = rounds
        assert win.last_load == {"stop_reason": "limit"}, "still growing when the rounds ran out"
    finally:
        windows.time.sleep = saved_sleep


def test_macos_transcript_records_sender_sources():
    def msg(body, own, clock=None, **k):
        return {"kind": "message", "body": body, "own": own, "time": clock, "edited": False, "areas": 1, **k}
    rows = [{"kind": "gap"}, {"kind": "date", "date": "2026년 11월 29일 토요일"},
            msg("누구?", False, "오전 8:00"),
            msg("하이", False, profile=True, name="갑"), msg("또", False, "오전 9:00"),
            msg("내 답", True, "오전 9:01"), msg("이어서", False, "오전 9:02"),
            msg("어느 쪽", None, "오전 9:03"), msg("시간 없음", False)]
    sources = []
    raw, skipped = mac.build_transcript(rows, sources)
    got = parse(raw)
    assert [(m["sender"], s) for m, s in zip(got, sources)] == [
        ("(알 수 없음)", None), ("갑", "explicit"), ("갑", "grouped"), ("(나)", "self_position"), ("갑", "grouped"),
        ("(알 수 없음)", None), ("(알 수 없음)", None)], (got, sources)
    assert len(sources) == len(got) and skipped == 0
    assert mac.build_transcript(rows) == (raw, skipped), "the old call shape gives the same transcript"
    evil = [msg("본문", False, "오전 9:00", profile=True, name="(나)")]
    out = []
    raw, _ = mac.build_transcript(evil, out)
    assert parse(raw)[0]["sender"] != "(나)" and out == ["explicit"], "a marked name is still the explicit one"


class ReplyWin(MetaWin):
    """A MetaWin that also reports replies and the frames, as macOS read_raw does (#63): a window at (100, 50) of
    380 x 600 points, captured at 2 pixels per point, whose message list shows y 120 to 520."""
    replies = None
    window, view = [100, 50, 380, 600], [100, 120, 380, 400]

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.captures, self.held = [], None

    def read_raw(self, hwnd):
        raw = super().read_raw(hwnd)
        self.last_meta = {**self.last_meta, "reply": self.replies, "window": self.window, "view": self.view}
        return raw

    def window_capture(self, hwnd):
        self.captures.append(self.held() if self.held else None)
        return 760, 1200, b"\x89PNG\r\n\x1a\n" + b"fake"


# Quote boxes in screen points: the first on rows 200-300 (a little wider than the window: a cell's x never hides
# it), the second on 400-450; one outside the window, one under the header (in the window, not in the list).
BOX1, BOX2, OUTSIDE, CLIPPED = [98, 200, 384, 100], [100, 400, 380, 50], [100, 700, 380, 80], [100, 80, 380, 60]


def test_replies_are_marked_and_nothing_else_changes():
    with room({"a": ROOM}, win=ReplyWin()) as c:
        c.win.lines = lines(4)
        plain = c.b.read("a")["messages"]
        c.win.replies = [None, {"quote": None, "quote_box": BOX1}, None, {"quote": "원문", "quote_box": None}]
        out = c.b.read("a")["messages"]
        assert [m.get("is_reply") for m in out] == [None, True, None, True]
        assert out[0] == plain[0] and out[2] == plain[2], "a plain message's dict is unchanged"
        assert set(out[1]) - set(plain[1]) == {"is_reply"}, "an unreadable quote is left out, never guessed"
        assert (out[3]["quote"], out[3]["quote_exact"]) == ("원문", True), "a quote read from AX text is exact"
        assert all("is_reply" not in m and "quote" not in m for m in c.b.current + c.b.saved("a")), \
            "nothing stored holds the reply keys"
        c.win.replies = [None, {"quote": None, "quote_box": BOX1}]  # does not line up: not used
        assert not any("is_reply" in m for m in c.b.read("a")["messages"])
    with room({"a": ROOM}) as c:  # Windows reports no meta: no reply keys at all
        c.win.lines = lines(2)
        assert not any("is_reply" in m for m in c.b.read("a", with_quotes=True)["messages"])


def fake_ocr(lines_, seen=None):
    def recognize(path):
        if seen is not None:
            seen.append(pathlib.Path(path).is_file())
        return {"untrusted": True, "text": "", "lines": lines_}
    return recognize


def test_with_quotes_recognizes_drawn_quotes():
    from agent_kakao.backends import ocr as ocr_mod
    saved = ocr_mod.recognize, ocr_mod.available
    # PNG pixels: (point - window origin) * 2. BOX1 spans y 300-500 px, BOX2 700-800 px.
    found = [{"text": "갑", "box": [20, 302, 60, 6]}, {"text": "갑에게 답장", "box": [20, 310, 200, 30]}, {"text": "내일 회의", "box": [20, 350, 200, 30]},
             {"text": "3시 어때요", "box": [20, 400, 200, 30]}, {"text": "을에게 답장", "box": [20, 710, 200, 30]},
             {"text": "본문 줄", "box": [20, 900, 200, 30]}, {"text": "상자 없음"}]
    seen = []
    ocr_mod.recognize, ocr_mod.available = fake_ocr(found, seen), lambda: None
    try:
        with room({"a": ROOM}, win=ReplyWin()) as c:
            c.win.lines = lines(5)
            c.win.replies = [{"quote": None, "quote_box": BOX1}, {"quote": None, "quote_box": BOX2},
                             {"quote": None, "quote_box": OUTSIDE}, {"quote": "원문", "quote_box": BOX1},
                             {"quote": None, "quote_box": CLIPPED}]
            assert all("quote" not in m for m in c.b.read("a")["messages"][:3]) and c.win.captures == [], \
                "nothing is captured without with_quotes"
            out = c.b.read("a", with_quotes=True)["messages"]
            assert len(c.win.captures) == 1 and seen == [True], "one capture, recognized while its PNG exists"
            assert (out[0]["reply_to"], out[0]["quote"], out[0]["quote_exact"]) == ("갑", "내일 회의\n3시 어때요", False)
            assert out[1]["quote_error"] == "not_recognized" and "quote" not in out[1], "a header with no quote under it"
            assert out[2]["quote_error"] == "not_visible" and "reply_to" not in out[2], "scrolled out of the window"
            assert (out[3]["quote"], out[3]["quote_exact"]) == ("원문", True) and "quote_error" not in out[3]
            assert out[4]["quote_error"] == "not_visible", "under the header: the header's text is never the quote"
            assert not list(c.b.data.glob("quote-*.png")), "the capture is deleted"
            assert all("quote" not in m and "reply_to" not in m for m in c.b.current), "self.current stays clean"
            # Failures never fail the read: they become quote_error.
            ocr_mod.recognize = lambda path: (_ for _ in ()).throw(KakaoError("ocr_unavailable", "no pack"))
            assert c.b.read("a", with_quotes=True)["messages"][0]["quote_error"] == "ocr_unavailable"
            ocr_mod.recognize = lambda path: (_ for _ in ()).throw(OSError("gone"))
            assert c.b.read("a", with_quotes=True)["messages"][0]["quote_error"] == "ocr_failed"
            assert not list(c.b.data.glob("quote-*.png")), "deleted after a failed recognition too"
            ocr_mod.available = lambda: (_ for _ in ()).throw(KakaoError("ocr_unsupported", "no"))
            before = len(c.win.captures)
            assert c.b.read("a", with_quotes=True)["messages"][0]["quote_error"] == "ocr_unsupported"
            assert len(c.win.captures) == before, "no engine: nothing captured"
            ocr_mod.available = lambda: None
            c.win.window_capture = lambda hwnd: (_ for _ in ()).throw(KakaoError("no_screen_recording", "grant"))
            assert c.b.read("a", with_quotes=True)["messages"][0]["quote_error"] == "no_screen_recording"
            ocr_mod.recognize = fake_ocr(found)
            c.win.window_capture = lambda hwnd: (760, 1000, b"\x89PNG\r\n\x1a\nfake")  # resized since the read
            assert c.b.read("a", with_quotes=True)["messages"][0]["quote_error"] == "layout_changed"
            c.win.window_capture = lambda hwnd: (760, 1200, b"\x89PNG\r\n\x1a\nfake")
            ocr_mod.recognize = fake_ocr([{"text": "다른 말풍선", "box": [20, 350, 200, 30]}])
            assert c.b.read("a", with_quotes=True)["messages"][0]["quote_error"] == "not_recognized", \
                "text with no 에게 답장 header is never taken for a quote"
            ocr_mod.recognize = fake_ocr([{"text": "갑에게 답장", "box": "bad"}])
            assert c.b.read("a", with_quotes=True)["messages"][0]["quote_error"] == "ocr_failed", \
                "a malformed OCR result never fails the read"
            c.win.window = None
            assert c.b.read("a", with_quotes=True)["messages"][0]["quote_error"] == "no_region"
    finally:
        ocr_mod.recognize, ocr_mod.available = saved


def test_with_quotes_through_the_cli_recognizes_after_the_lock():
    from agent_kakao.backends import ocr as ocr_mod
    saved = ocr_mod.recognize, ocr_mod.available
    held, during = [], []
    ocr_mod.available = lambda: None
    ocr_mod.recognize = lambda path: during.append(bool(held)) or {"lines": [{"text": "갑에게 답장", "box": [20, 310, 9, 9]},
                                                                            {"text": "인용", "box": [20, 350, 9, 9]}]}

    class Lock:
        def __enter__(self):
            held.append(True)

        def __exit__(self, *exc):
            held.pop()
    try:
        with room({"a": ROOM}, win=ReplyWin()) as c:
            c.win.lines = lines(2)
            c.win.replies, c.win.held = [None, {"quote": None, "quote_box": BOX1}], lambda: bool(held)
            c.b.lock = Lock
            spec = cli.COMMANDS["read"][2]
            assert any(a[0] == "--with-quotes" and a[1]["type"] == "boolean" for a in spec)
            assert cli.parser().parse_args(["read", "a", "--with-quotes"]).with_quotes is True
            assert cli.parser().parse_args(["read", "a"]).with_quotes is False
            assert code(lambda: cli.checked(spec, {"alias": "a", "with_quotes": "yes"})) == "invalid_args"
            out = cli.locked(c.b, "read", lambda: cli.COMMANDS["read"][3](c.b, {"alias": "a", "with_quotes": True}))()
            assert out["messages"][1]["quote"] == "인용" and c.win.captures == [True] and during == [False], \
                "captured under the lock, recognized after it"
            assert c.b.deferred_ocr is None and not list(c.b.data.glob("quote-*.png"))
            assert "quote" not in cli.COMMANDS["read"][3](c.b, {"alias": "a"})["messages"][1], "off by default"
    finally:
        ocr_mod.recognize, ocr_mod.available = saved


run_all(globals(), "coverage")
