"""Run: python tests/gates_check.py. Every safety gate in front of a send, each with a refusal and a control that
shows the same call goes through once the gate is satisfied. Fake window, fake clock, temp config: no KakaoTalk."""
import json
import pathlib

from fakes import ROOM, code, room, run_all

APPROVE = {**ROOM, "approve": True}
OTHER = {"title": "다른", "send": True}  # open once its window is in extra_windows


# --- allowlist and allow-any ---

def test_unlisted_alias_is_refused_for_every_room_command():
    with room({"a": ROOM}) as c:
        for call in (lambda: c.b.read("x"), lambda: c.b.send("x", "t"), lambda: c.b.history("x"),
                     lambda: c.b.full("x"), lambda: c.b.screenshot("x"), lambda: c.b.photo("x"),
                     lambda: c.b.edit("x", "t"), lambda: c.b.unsend("x"), lambda: c.b.wait_reply("x", 1),
                     lambda: c.b.room_action("x", "read"), lambda: c.b.leave("x"),
                     lambda: c.b.schedule("x", "t", "2999-01-01T09:00")):
            assert code(call) == "room_not_allowed"
        assert c.win.sent == [] and c.win.calls == [], "nothing reached the window"


def test_a_title_is_not_an_alias_without_read_any():
    with room({"a": ROOM}) as c:
        assert code(lambda: c.b.read("방")) == "room_not_allowed", "the title of a listed room is not its alias"
        assert c.b.read("a")["new_count"] == 0


def test_send_file_to_unlisted_alias_is_refused():
    with room({"a": ROOM}) as c:
        f = c.tmp / "a.txt"
        f.write_text("x")
        assert code(lambda: c.b.send_file("x", str(f))) == "room_not_allowed" and c.win.files_sent == []
        assert c.b.send_file("a", str(f))["verified"]


def test_read_any_reads_any_title_but_never_sends():
    with room({}) as c:
        c.b.allow_any()
        c.win.lines = ["[상대] [09:00] 안녕"]
        assert c.b.read("방")["new_count"] == 1
        assert code(lambda: c.b.send("방", "x")) == "send_disabled" and c.win.sent == []


def test_send_any_still_needs_the_master_switch():
    with room({}, send_enabled=False) as c:
        c.b.allow_any(send=True)
        assert code(lambda: c.b.send("방", "x")) == "send_disabled" and c.win.sent == []
        c.config(send_enabled=True)
        assert c.b.send("방", "x")["verified"]


def test_send_any_does_not_open_a_listed_read_only_room():
    with room({"a": {"title": "방", "send": False}}) as c:
        c.b.allow_any(send=True)
        assert code(lambda: c.b.send("a", "x")) == "send_disabled", "the room's own switch wins over send_any"
        assert c.win.sent == []


def test_allow_any_send_implies_read_and_off_turns_both_off():
    with room({}) as c:
        assert c.b.allow_any(read=False, send=True) == {"read_any": True, "send_any": True, "send_enabled": True}
        assert c.b.allow_any(read=False, send=False)["read_any"] is False
        assert code(lambda: c.b.read("방")) == "room_not_allowed"


def test_remove_room_closes_it_again():
    with room({"a": ROOM}) as c:
        assert c.b.remove_room("a") == {"removed": "a"}
        assert code(lambda: c.b.read("a")) == "room_not_allowed"
        assert code(lambda: c.b.remove_room("a")) == "room_not_allowed"


# --- master and per-room switches ---

def test_master_switch_off_blocks_every_action_that_changes_kakaotalk():
    with room({"a": ROOM}, send_enabled=False, experimental=True) as c:
        f = c.tmp / "a.txt"
        f.write_text("x")
        for call in (lambda: c.b.send("a", "t"), lambda: c.b.send_file("a", str(f)), lambda: c.b.edit("a", "t"),
                     lambda: c.b.unsend("a"), lambda: c.b.schedule("a", "t", "2999-01-01T09:00"),
                     lambda: c.b.room_action("a", "mute"), lambda: c.b.leave("a", yes=True),
                     lambda: c.b.leave_channel("채널", yes=True), lambda: c.b.leave_channels()):
            assert code(call) == "send_disabled"
        assert c.win.sent == [] and c.win.files_sent == [] and c.win.calls == [] and c.asked == []


def test_room_switch_off_blocks_every_room_action():
    with room({"a": {"title": "방", "send": False}}) as c:
        f = c.tmp / "a.txt"
        f.write_text("x")
        for call in (lambda: c.b.send("a", "t"), lambda: c.b.send_file("a", str(f)), lambda: c.b.edit("a", "t"),
                     lambda: c.b.unsend("a"), lambda: c.b.schedule("a", "t", "2999-01-01T09:00"),
                     lambda: c.b.room_action("a", "pin"), lambda: c.b.leave("a", yes=True)):
            assert code(call) == "send_disabled"
        assert c.win.sent == [] and c.win.calls == []


def test_defaults_can_turn_send_on_for_every_room():
    with room({"a": {"title": "방"}}, defaults={"send": True}) as c:
        assert c.b.send("a", "x")["verified"], "room, then defaults, then built-in defaults"


def test_room_setting_overrides_defaults():
    with room({"a": {"title": "방", "send": False}}, defaults={"send": True}) as c:
        assert code(lambda: c.b.send("a", "x")) == "send_disabled"


def test_empty_text_is_refused_before_anything_is_typed():
    with room({"a": ROOM}) as c:
        assert code(lambda: c.b.send("a", " \r\n ")) == "empty_text" and c.win.sent == []
        assert code(lambda: c.b.edit("a", "  ")) == "empty_text"
        assert code(lambda: c.b.schedule("a", "  ", "2999-01-01T09:00")) == "empty_text"


# --- rate limits ---

def test_per_minute_limit_counts_every_room_together():
    with room({"a": ROOM, "b": ROOM, "c": ROOM}, defaults={"max_per_minute": 2}) as c:
        c.b.send("a", "1")
        c.b.send("b", "2")
        assert code(lambda: c.b.send("c", "3")) == "rate_limited" and len(c.win.sent) == 2


def test_per_minute_window_is_sixty_seconds():
    with room({"a": ROOM}, defaults={"max_per_minute": 1}) as c:
        c.b.send("a", "1")
        c.clock.t += 59
        assert code(lambda: c.b.send("a", "2")) == "rate_limited"
        c.clock.t += 2
        assert c.b.send("a", "2")["verified"]


def test_min_interval_is_per_room():
    with room({"a": ROOM, "b": OTHER}, defaults={"min_interval_s": 30}) as c:
        c.win.extra_windows = {"다른": [2]}
        c.b.send("a", "1")
        assert code(lambda: c.b.send("a", "2")) == "rate_limited", "the same room waits"
        assert c.b.send("b", "3")["verified"], "another room does not"
        c.clock.t += 30
        assert c.b.send("a", "2")["verified"]


def test_max_sends_is_a_lifetime_total_per_room():
    with room({"a": {**ROOM, "max_sends": 2}, "b": ROOM}) as c:
        c.b.send("a", "1")
        c.b.send("a", "2")
        c.clock.t += 86400
        assert code(lambda: c.b.send("a", "3")) == "max_sends", "time does not refill the room's total"
        assert c.b.send("b", "3")["verified"]


def test_max_chars_counts_the_signature():
    with room({"a": {**ROOM, "max_chars": 10, "signature": "-bot"}}) as c:
        assert code(lambda: c.b.send("a", "123456")) == "too_long", "6 + newline + 4 is 11"
        assert code(lambda: c.b.schedule("a", "123456", "2999-01-01T09:00")) == "too_long"
        assert c.b.send("a", "12345")["verified"] and c.win.sent == ["12345\n-bot"]


def test_null_limits_turn_their_check_off():
    """README (config table): a limit set to null turns its check off. These three used to fail with a TypeError."""
    with room({"a": ROOM}, defaults={"max_per_minute": None, "min_interval_s": None, "max_chars": None}) as c:
        assert c.b.send("a", "가" * 5000)["verified"]
        assert c.b.send("a", "둘")["verified"]
        assert c.b.schedule("a", "셋", "2999-01-01T09:00")["queued"]


def test_a_refused_send_does_not_use_up_a_limit():
    with room({"a": {**APPROVE, "max_sends": 1}}, approve=False) as c:
        assert code(lambda: c.b.send("a", "x")) == "not_approved"
        c.config(rooms={"a": {**ROOM, "max_sends": 1}})
        assert c.b.send("a", "x")["verified"], "the refused attempt did not count"


# --- duplicate refusal ---

def test_same_text_to_same_room_within_a_minute_is_refused():
    with room({"a": ROOM}) as c:
        c.b.send("a", "같은 글")
        c.clock.t += 59
        assert code(lambda: c.b.send("a", "같은 글")) == "duplicate_send" and c.win.sent == ["같은 글"]
        c.clock.t += 2
        assert c.b.send("a", "같은 글")["verified"]


def test_duplicate_check_ignores_surrounding_space_and_line_endings():
    with room({"a": ROOM}) as c:
        c.b.send("a", "줄\n바꿈")
        assert code(lambda: c.b.send("a", "  줄\r\n바꿈  ")) == "duplicate_send"


def test_duplicate_check_is_per_room():
    with room({"a": ROOM, "b": OTHER}) as c:
        c.win.extra_windows = {"다른": [2]}
        c.b.send("a", "같은 글")
        assert c.b.send("b", "같은 글")["verified"]


def test_duplicate_window_null_allows_repeats():
    with room({"a": {**ROOM, "duplicate_window_s": None}}) as c:
        c.b.send("a", "네")
        assert c.b.send("a", "네")["verified"]


# --- one room under two names ---

TWO = {"x": ROOM, "y": ROOM}


def test_two_aliases_of_one_room_share_its_duplicate_window():
    with room(TWO) as c:
        assert c.b.send("x", "같은 글")["verified"]
        assert code(lambda: c.b.send("y", "같은 글")) == "duplicate_send" and c.win.sent == ["같은 글"]


def test_two_aliases_of_one_room_share_its_duplicate_window_for_files():
    with room(TWO) as c:
        f = c.tmp / "a.txt"
        f.write_text("x")
        assert c.b.send_file("x", str(f))["verified"]
        assert code(lambda: c.b.send_file("y", str(f))) == "duplicate_send" and len(c.win.files_sent) == 1


def test_two_aliases_of_one_room_share_its_interval():
    with room(TWO, defaults={"min_interval_s": 3}) as c:
        c.b.send("x", "하나")
        assert code(lambda: c.b.send("y", "둘")) == "rate_limited"
        assert code(lambda: c.b.reply("y", "둘", "하나")) == "rate_limited"
        c.clock.t += 4
        assert c.b.send("y", "둘")["verified"]


def test_two_aliases_of_one_room_share_its_total():
    with room(TWO, defaults={"max_sends": 2}) as c:
        c.b.send("x", "하나")
        c.b.send("y", "둘")
        assert code(lambda: c.b.send("x", "셋")) == "max_sends" and code(lambda: c.b.send("y", "셋")) == "max_sends"


def test_an_alias_and_the_exact_title_share_the_rooms_limits():
    with room({"x": ROOM}, defaults={"max_sends": 2}, send_any=True) as c:
        c.b.send("방", "하나")
        assert code(lambda: c.b.send("x", "하나")) == "duplicate_send"
        c.b.send("x", "둘")
        assert code(lambda: c.b.send("방", "셋")) == "max_sends" and c.win.sent == ["하나", "둘"]


def test_sends_through_a_removed_alias_still_count_for_its_room():
    with room({"x": ROOM}, send_any=True) as c:
        c.b.send("x", "같은 글")
        c.b.remove_room("x")
        c.b.add_room("y", "방")
        assert code(lambda: c.b.send("y", "같은 글")) == "duplicate_send"
        assert code(lambda: c.b.send("방", "같은 글")) == "duplicate_send" and c.win.sent == ["같은 글"]


def test_a_chat_titled_like_a_removed_alias_keeps_its_own_limits():
    with room({"x": ROOM}, send_any=True) as c:
        c.b.send("x", "하나")
        c.b.remove_room("x")
        c.win.extra_windows = {"x": [2]}
        c.b.send("x", "둘")
        assert code(lambda: c.b.send("x", "둘")) == "duplicate_send"


def test_an_alias_spelled_like_another_rooms_title_does_not_count_for_it():
    with room({"방": OTHER, "x": ROOM}, defaults={"max_sends": 1}) as c:
        c.win.extra_windows = {"다른": [2]}
        c.b.send("방", "하나")
        assert c.b.send("x", "하나")["verified"], "the entry under 방 belongs to the room 다른"


def test_two_aliases_of_one_room_wait_for_the_same_reply():
    with room(TWO, defaults={"reply_wait_s": 60}) as c:
        c.b.send("x", "질문")
        assert code(lambda: c.b.send("y", "추가")) == "awaiting_reply"
        c.win.lines.append("[상대] [10:01] 답")
        assert c.b.send("y", "추가")["verified"]


def test_limits_read_a_v1_9_0_state_and_keep_its_keys():
    with room(TWO, defaults={"max_sends": 5}) as c:
        old = {"sends": [], "rooms": {"x": {"last_sent": 990.0, "count": 3, "recent": [[990.0, "옛 글"]], "me": "나"},
                                      "y": {"last_sent": 900.0, "count": 1, "recent": [[900.0, "먼저"]], "me": "나"}}}
        c.b._save_state(old)
        assert code(lambda: c.b.send("y", "옛 글")) == "duplicate_send"
        assert c.b.send("y", "새 글")["verified"]
        rooms = c.state()["rooms"]
        assert set(rooms) == {"x", "y"} and rooms["x"] == old["rooms"]["x"] and rooms["y"]["count"] == 2, rooms
        assert code(lambda: c.b.send("x", "또")) == "max_sends"


# --- unconfirmed sends stop sending until reset ---

def blind(c):
    c.win.send_text = lambda hwnd, text: c.win.sent.append(text)  # typed, but never shows up in the copy


def test_two_unconfirmed_sends_stop_every_room_until_reset():
    with room({"a": ROOM, "b": ROOM}) as c:
        blind(c)
        assert c.b.send("a", "1")["sent"] == "unknown"
        assert c.b.send("a", "2")["sent"] == "unknown"
        assert code(lambda: c.b.send("b", "3")) == "circuit_open", "the stop covers every room"
        f = c.tmp / "a.txt"
        f.write_text("x")
        assert code(lambda: c.b.send_file("b", str(f))) == "circuit_open"
        assert len(c.win.sent) == 2
        assert c.b.reset() == {"unconfirmed_before": 2}
        assert c.b.send("b", "3")["sent"] == "unknown", "reset opens sending again"


def test_a_verified_send_clears_the_unconfirmed_count():
    with room({"a": ROOM}) as c:
        real = c.win.send_text
        blind(c)
        c.b.send("a", "1")
        c.win.send_text = real
        assert c.b.send("a", "2")["verified"]
        assert c.state()["unconfirmed"] == 0
        blind(c)
        assert c.b.send("a", "3")["sent"] == "unknown", "one unknown after a verified send is not a stop"


def test_unconfirmed_edits_count_toward_the_stop():
    with room({"a": ROOM}) as c:
        c.b.send("a", "보냄")
        c.win.edit_last = lambda hwnd, original, text: None  # the edit never shows
        assert c.b.edit("a", "고침")["edited"] == "unknown"
        assert c.state()["unconfirmed"] == 1


def test_max_unconfirmed_null_never_stops():
    with room({"a": {**ROOM, "max_unconfirmed": None}}) as c:
        blind(c)
        for i in range(4):
            assert c.b.send("a", str(i))["sent"] == "unknown"


# --- op-id idempotency and send-result ---

def test_same_op_id_never_sends_twice():
    with room({"a": ROOM}) as c:
        first = c.b.send("a", "작업", op_id="op")
        c.clock.t += 3600
        again = c.b.send("a", "작업", op_id="op")
        assert first["op_id"] == "op" and again["duplicate_op"] and again["verified"] and c.win.sent == ["작업"]


def test_op_id_reused_for_another_text_or_room_conflicts():
    with room({"a": ROOM, "b": ROOM}) as c:
        c.b.send("a", "작업", op_id="op")
        assert code(lambda: c.b.send("a", "다른 글", op_id="op")) == "op_id_conflict"
        assert code(lambda: c.b.send("b", "작업", op_id="op")) == "op_id_conflict"
        assert c.win.sent == ["작업"]


def test_a_refused_approval_frees_the_op_id():
    answers = [False, True]
    with room({"a": APPROVE}, approve=lambda t, x: answers.pop(0)) as c:
        assert code(lambda: c.b.send("a", "확인", op_id="op")) == "not_approved"
        assert "op" not in c.state().get("ops", {}), "the pending record is removed: nothing was sent"
        assert c.b.send("a", "확인", op_id="op")["verified"] and c.win.sent == ["확인"]


def test_a_crash_after_enter_leaves_pending_for_send_result():
    with room({"a": ROOM}) as c:
        c.b.send("a", "처음")  # teaches our name
        c.clock.t += 5

        def crash(hwnd, text):
            c.win.lines.append(f"[나] [10:01] {text}")
            raise RuntimeError("process died after Enter")
        c.win.send_text = crash
        try:
            c.b.send("a", "중요", op_id="op")
        except RuntimeError:
            pass
        assert c.state()["ops"]["op"]["result"] == {"sent": "pending"}, "recorded before Enter"
        r = c.b.send_result("op")
        assert r["sent"] is True and r["seen_in_room"] and r["checked_again"]


def test_send_result_without_a_known_name_does_not_guess():
    with room({"a": ROOM}) as c:
        blind(c)
        c.b.send("a", "모름", op_id="op")
        r = c.b.send_result("op")
        assert r["sent"] == "unknown" and r["checked_again"] is False and "note" in r


def test_send_result_confirming_a_send_lowers_the_unconfirmed_count():
    with room({"a": ROOM}) as c:
        c.b.send("a", "처음")
        c.clock.t += 5
        blind(c)
        c.b.send("a", "늦게 보임", op_id="op")
        assert c.state()["unconfirmed"] == 1
        c.win.lines.append("[나] [10:02] 늦게 보임")
        assert c.b.send_result("op")["sent"] is True and c.state()["unconfirmed"] == 0


def test_op_ledger_keeps_the_newest_200():
    with room({"a": ROOM}, defaults={"duplicate_window_s": None}) as c:
        for i in range(202):
            c.clock.t += 1
            c.b.send("a", f"m{i}", op_id=f"op{i}")
        ops = c.state()["ops"]
        assert len(ops) == 200 and "op0" not in ops and "op1" not in ops and "op201" in ops


def test_dry_run_with_op_id_does_not_record_it():
    with room({"a": ROOM}) as c:
        c.b.send("a", "미리", op_id="op", dry_run=True)
        assert "op" not in c.state().get("ops", {})
        assert c.b.send("a", "미리", op_id="op")["verified"]


def test_send_result_for_an_unknown_id_is_not_found():
    with room({"a": ROOM}) as c:
        assert code(lambda: c.b.send_result("nope")) == "not_found"


# --- dry run ---

def test_dry_run_sends_nothing_and_asks_no_one():
    with room({"a": APPROVE}) as c:
        c.win.lines = ["[갑] [09:00] 하나", "[을] [09:01] 둘", "[갑] [09:02] 셋", "[을] [09:03] 넷"]
        d = c.b.send("a", "미리보기", dry_run=True)
        assert d["dry_run"] and d["sent"] is False and d["would_send"] == "미리보기" and d["approve"] is True
        assert [m["text"] for m in d["last_messages"]] == ["둘", "셋", "넷"] and d["untrusted"] is True
        assert c.win.sent == [] and c.asked == []


def test_dry_run_does_not_use_up_limits():
    with room({"a": {**ROOM, "max_sends": 1, "min_interval_s": 60}}) as c:
        c.b.send("a", "x", dry_run=True)
        c.b.send("a", "x", dry_run=True)
        assert c.b.send("a", "x")["verified"], "no interval, total or duplicate was used by the previews"


def test_dry_run_still_reports_a_closed_gate():
    with room({"a": {"title": "방", "send": False}}) as c:
        assert code(lambda: c.b.send("a", "x", dry_run=True)) == "send_disabled"
    with room({"a": ROOM}) as c:
        c.b.send("a", "x")
        assert code(lambda: c.b.send("a", "x", dry_run=True)) == "duplicate_send"


def test_dry_run_while_locked_previews_instead_of_queueing():
    with room({"a": ROOM}) as c:
        c.win.is_locked = True
        assert c.b.send("a", "x", dry_run=True)["dry_run"] and c.b.queue()["items"] == []


# --- queue while locked, schedule, flush ---

def test_locked_pc_queues_without_typing_or_asking():
    with room({"a": APPROVE}) as c:
        c.win.is_locked = True
        q = c.b.send("a", "잠금 중")
        assert q["queued"] and c.win.sent == [] and c.asked == []
        assert [i["text"] for i in c.b.queue()["items"]] == ["잠금 중"]


def test_queue_when_locked_off_sends_right_away():
    with room({"a": {**ROOM, "queue_when_locked": False}}) as c:
        c.win.is_locked = True
        assert c.b.send("a", "바로")["verified"]


def test_queue_false_never_queues():
    with room({"a": ROOM}) as c:
        c.win.is_locked = True
        assert c.b.send("a", "x", queue=False)["verified"], "ask and flush pass queue=False"


def test_a_queued_message_still_needs_the_switches():
    with room({"a": {"title": "방", "send": False}}) as c:
        c.win.is_locked = True
        assert code(lambda: c.b.send("a", "x")) == "send_disabled" and c.b.queue()["items"] == []


def test_flush_keeps_rate_limited_items_for_later():
    """Two queued messages to a room with the default 3-second gap: the second must not be lost."""
    with room({"a": ROOM}, defaults={"min_interval_s": 3}) as c:
        c.win.is_locked = True
        c.b.send("a", "첫째")
        c.b.send("a", "둘째")
        c.win.is_locked = False
        out = c.b.flush()  # 1.4 s of the code's own pauses is shorter than the 3 s gap
        assert c.win.sent == ["첫째"] and [i["text"] for i in c.b.queue()["items"]] == ["둘째"], out
        assert out["sent"][1]["held"] == "rate_limited" and "error" not in out["sent"][1], "a wait is not an error"
        c.clock.t += 5
        c.b.flush()
        assert c.win.sent == ["첫째", "둘째"] and c.b.queue()["items"] == []


def two_rooms_with_a_queue(c, x_room):
    c.win.extra_windows = {"다른": [2]}
    c.win.is_locked = True
    for alias, text in (("x", "first"), ("y", "other"), ("x", "second")):
        c.b.send(alias, text)
    c.win.is_locked = False


def test_flush_keeps_a_rooms_order_when_its_first_item_must_wait():
    with room({"x": ROOM, "y": {"title": "다른", "send": True}}, defaults={"min_interval_s": 3}) as c:
        two_rooms_with_a_queue(c, "x")
        state = c.state()
        state["rooms"].setdefault("x", {})["last_sent"] = c.clock.t - 1.5
        c.b._save_state(state)
        c.b.flush()
        assert c.win.sent == ["other"], "x's second message must not overtake its first"
        assert [q["text"] for q in c.b.queue()["items"]] == ["first", "second"]
        for _ in range(2):  # the 3 s gap holds "second" back for one more pass
            c.clock.t += 5
            c.b.flush()
        assert c.win.sent[1:] == ["first", "second"] and c.b.queue()["items"] == []


def test_flush_keeps_a_rooms_order_while_it_awaits_a_reply():
    with room({"x": {**ROOM, "reply_wait_s": 3600}, "y": {"title": "다른", "send": True}}) as c:
        c.b.send("x", "질문")
        two_rooms_with_a_queue(c, "x")
        out = c.b.flush()
        assert c.win.sent == ["질문", "other"] and [q["text"] for q in c.b.queue()["items"]] == ["first", "second"]
        assert [r.get("held") for r in out["sent"] if r["room"] == "x"] == ["awaiting_reply"], "reported once"


def test_flush_does_not_hold_other_rooms_behind_a_waiting_one():
    with room({"a": {**ROOM, "reply_wait_s": 3600}, "b": ROOM}) as c:
        c.b.send("a", "질문")
        c.win.is_locked = True
        c.b.send("a", "추가")
        c.b.send("b", "다른 방")
        c.win.is_locked = False
        out = c.b.flush()
        assert c.win.sent == ["질문", "다른 방"], out
        assert [i["text"] for i in c.b.queue()["items"]] == ["추가"] and out["waiting"] == 1


def test_flush_reports_and_drops_an_item_whose_room_was_closed():
    with room({"a": ROOM}) as c:
        c.win.is_locked = True
        c.b.send("a", "보낼 글")
        c.config(send_enabled=False)
        c.win.is_locked = False
        out = c.b.flush()
        assert out["sent"][0]["error"] == "send_disabled" and c.win.sent == [] and out["waiting"] == 0


def test_flush_reports_an_unexpected_error_and_goes_on():
    with room({"a": ROOM, "b": ROOM}) as c:
        c.win.is_locked = True
        c.b.send("a", "하나")
        c.b.send("b", "둘")
        c.win.is_locked = False
        real = c.win.send_text
        calls = []

        def once_broken(hwnd, text):
            calls.append(text)
            if len(calls) == 1:
                raise ValueError("boom")
            real(hwnd, text)
        c.win.send_text = once_broken
        out = c.b.flush()
        assert out["sent"][0]["error"] == "internal" and "boom" in out["sent"][0]["message"]
        assert out["sent"][1]["verified"]


def requeued(c, send):
    """What flush does with an item queued for 방 after its alias got the title 다른."""
    c.win.is_locked = True
    send()
    c.b.add_room("a", "다른", renamed=True)
    c.win.extra_windows = {"다른": [2]}
    c.win.is_locked = False
    return c.b.flush()


def test_a_queued_item_goes_only_to_the_room_it_was_queued_for():
    with room({"a": ROOM}) as c:
        out = requeued(c, lambda: c.b.send("a", "보낼 글"))
        assert out["sent"][0]["error"] == "room_not_allowed" and c.win.sent == [] and out["waiting"] == 0, out


def test_a_scheduled_item_goes_only_to_the_room_it_was_scheduled_for():
    with room({"a": ROOM}) as c:
        def due():
            c.b.schedule("a", "예약", "2999-01-01T09:00")
            state = c.state()
            state["queue"][0]["at"] = "2000-01-01T09:00"
            c.b._save_state(state)
        assert requeued(c, due)["sent"][0]["error"] == "room_not_allowed" and c.win.sent == []


def test_a_queued_op_id_item_for_another_room_is_settled_as_not_sent():
    with room({"a": ROOM}) as c:
        requeued(c, lambda: c.b.send("a", "작업", op_id="op"))
        got = c.b.send_result("op")
        assert got["sent"] is False and got["error"] == "room_not_allowed" and c.win.sent == [], got


def test_a_queued_item_of_a_removed_alias_never_goes_to_a_chat_titled_like_it():
    with room({"a": ROOM}, send_any=True) as c:
        c.win.is_locked = True
        c.b.send("a", "보낼 글")
        c.b.remove_room("a")
        c.win.extra_windows, c.win.is_locked = {"a": [2]}, False
        assert c.b.flush()["sent"][0]["error"] == "room_not_allowed" and c.win.sent == []


def test_a_queued_item_still_goes_out_when_its_alias_was_added_again_for_the_same_room():
    with room({"a": ROOM}) as c:
        c.win.is_locked = True
        c.b.send("a", "보낼 글")
        c.b.add_room("a", "방")
        c.win.is_locked = False
        assert c.b.flush()["sent"][0]["verified"] and c.win.sent == ["보낼 글"]


def test_an_item_queued_by_v1_9_0_has_no_title_and_goes_out_as_before():
    with room({"a": ROOM}) as c:
        c.b._save_state({"sends": [], "rooms": {}, "queue": [
            {"id": "s1", "room": "a", "text": "옛 항목", "at": None, "added": 0}]})
        assert c.b.flush()["sent"][0]["verified"] and c.win.sent == ["옛 항목"]


def test_run_once_flushes_and_returns():
    with room({"a": ROOM}) as c:
        c.win.is_locked = True
        c.b.send("a", "x")
        c.win.is_locked = False
        seen = []
        r = c.b.run(once=True, on_result=seen.append)
        assert len(r["sent"]) == 1 and seen == r["sent"] and r["waiting"] == 0 and r["locked"] is False


def test_schedule_rejects_bad_times():
    with room({"a": ROOM}) as c:
        assert code(lambda: c.b.schedule("a", "x", "2999-01-01T09:00+09:00")) == "invalid_args", "no UTC offsets"
        assert code(lambda: c.b.schedule("a", "x", "어제")) == "invalid_args"
        assert code(lambda: c.b.schedule("a", "x", "2000-01-01T09:00")) == "invalid_args"


def test_cancel_unknown_id_is_not_found():
    with room({"a": ROOM}) as c:
        assert code(lambda: c.b.cancel("nope")) == "not_found"


# --- approval ---

def test_approval_shows_exactly_what_is_sent_signature_included():
    with room({"a": {**APPROVE, "signature": "- bot"}}) as c:
        c.b.send("a", "안녕")
        assert c.asked == [("방", "안녕\n- bot")] and c.win.sent == ["안녕\n- bot"]


def test_a_no_sends_nothing():
    with room({"a": APPROVE}, approve=False) as c:
        assert code(lambda: c.b.send("a", "x")) == "not_approved" and c.win.sent == []
        f = c.tmp / "a.txt"
        f.write_text("x")
        assert code(lambda: c.b.send_file("a", str(f))) == "not_approved" and c.win.files_sent == []
        assert c.asked[-1] == ("방", "[file] a.txt")


def test_approved_flag_skips_the_room_dialog():
    with room({"a": APPROVE}, approve=False) as c:
        assert c.b.send("a", "x", approved=True)["verified"] and c.asked == []


def test_a_draft_typed_during_the_dialog_stops_the_send():
    with room({"a": APPROVE}) as c:
        def approve_then_type(t, x):
            c.win.draft = True
            return True
        c.b.approve = approve_then_type
        assert code(lambda: c.b.send("a", "x")) == "input_not_empty" and c.win.sent == []


def test_edit_and_unsend_ask_first_and_a_no_changes_nothing():
    with room({"a": APPROVE}, approve=lambda t, x: not x.startswith(("[edit]", "[delete"))) as c:
        c.b.send("a", "원래")
        assert code(lambda: c.b.edit("a", "고침")) == "not_approved"
        assert code(lambda: c.b.unsend("a", everyone=True)) == "not_approved"
        assert [x for _, x in c.asked][1:] == ["[edit] 원래\n->\n고침", "[delete for everyone] 원래"]
        assert not [k for k in c.win.calls if k[0] in ("edit_last", "unsend_last")]


def test_edit_refuses_when_the_chat_changed_during_approval():
    with room({"a": APPROVE}) as c:
        c.b.send("a", "원래")

        def approve_then_reply(t, x):
            c.win.lines.append("[상대] [10:01] 끼어듦")
            return True
        c.b.approve = approve_then_reply
        assert code(lambda: c.b.edit("a", "고침")) == "not_own_message"
        assert not [k for k in c.win.calls if k[0] == "edit_last"]


def test_unsend_refuses_when_the_message_changed_during_approval():
    with room({"a": APPROVE}) as c:
        c.b.send("a", "원래")

        def approve_then_edit(t, x):
            c.win.lines[-1] = "[나] [10:00] 손으로 고침"
            return True
        c.b.approve = approve_then_edit
        assert code(lambda: c.b.unsend("a")) == "not_agent_message"


def test_editing_to_the_same_text_changes_nothing():
    with room({"a": ROOM}) as c:
        c.b.send("a", "같음")
        assert c.b.edit("a", "같음")["edited"] is False and not c.win.calls


def test_edit_respects_max_chars():
    with room({"a": {**ROOM, "max_chars": 3}}) as c:
        c.b.send("a", "짧음")
        assert code(lambda: c.b.edit("a", "너무 길어요")) == "too_long"


def test_unsend_that_never_shows_counts_as_unconfirmed():
    with room({"a": ROOM}) as c:
        c.b.send("a", "지울 글")
        c.win.unsend_last = lambda hwnd, everyone, expected=None: None
        assert c.b.unsend("a")["deleted"] == "unknown" and c.state()["unconfirmed"] == 1


def test_a_read_hiccup_after_edit_is_retried():
    with room({"a": ROOM}) as c:
        c.b.send("a", "원래")
        real, calls = c.b.sync, []

        def flaky(alias):
            calls.append(1)
            if len(calls) == 2:  # _last_own reads once; the first check after the edit fails
                from agent_kakao.core import KakaoError
                raise KakaoError("clipboard_busy")
            return real(alias)
        c.b.sync = flaky
        assert c.b.edit("a", "고침")["verified"]


# --- autoreply ---

def autoreply_room(c, arrivals):
    real_sleep = c.clock.sleep

    def tick(s):
        real_sleep(s)
        if arrivals:
            c.win.lines += arrivals.pop(0)
    c.b.sleep = tick


def test_autoreply_asks_a_person_by_default_and_a_no_sends_nothing():
    with room({"a": ROOM}, approve=False) as c:
        autoreply_room(c, [["[상대] [09:01] 회의 몇 시?"]])
        out = c.b.autoreply([{"room": "a", "keywords": ["회의"]}], lambda e: "3시", interval=5, duration=6)
        assert out["replies"] == [{"room": "a", "skipped": "not_approved"}] and c.win.sent == []
        assert c.asked == [("방", "[auto-reply] 회의 몇 시?\n->\n3시")]


def test_autoreply_without_approval_still_meets_the_room_approval():
    with room({"a": APPROVE}) as c:
        autoreply_room(c, [["[상대] [09:01] 회의 몇 시?"]])
        out = c.b.autoreply([{"room": "a", "keywords": ["회의"], "approve": False}], lambda e: "3시",
                            interval=5, duration=6)
        assert c.asked == [("방", "3시")], "the room's own approve still asks, with the exact text"
        assert out["replies"][0]["verified"]


def test_autoreply_result_is_marked_untrusted():
    with room({"a": ROOM}) as c:
        autoreply_room(c, [["[상대] [09:01] 회의 몇 시?"]])
        out = c.b.autoreply([{"room": "a", "keywords": ["회의"]}], lambda e: "3시", interval=5, duration=6)
        assert out["replies"][0]["to"] == "회의 몇 시?", "the result quotes someone else's message"
        assert out.get("untrusted") is True


def test_autoreply_skips_an_empty_reply_and_messages_without_a_trigger():
    with room({"a": ROOM}) as c:
        autoreply_room(c, [["[상대] [09:01] 잡담"], ["[상대] [09:02] 회의?"]])
        out = c.b.autoreply([{"room": "a", "keywords": ["회의"]}], lambda e: "  ", interval=5, duration=11)
        assert out["replies"] == [{"room": "a", "skipped": "no_reply"}] and c.asked == []


def test_autoreply_never_answers_its_own_signed_reply():
    with room({"a": {**ROOM, "signature": "- bot"}}) as c:
        autoreply_room(c, [["[상대] [09:01] 아무거나"], ["[봇] [09:02] 답\n- bot"]])
        out = c.b.autoreply([{"room": "a", "all": True, "every_s": 0}], lambda e: "답", interval=5, duration=11)
        assert len([r for r in out["replies"] if r.get("verified")]) == 1, out


def test_autoreply_mention_uses_mention_names():
    with room({"a": ROOM}, mention_names=["갑돌"]) as c:
        autoreply_room(c, [["[상대] [09:01] @갑돌 확인 부탁"]])
        out = c.b.autoreply([{"room": "a", "mention": True}], lambda e: "네", interval=5, duration=6)
        assert out["replies"][0]["verified"]


def autoreply_to_both(c, **rule):
    rules = [{"room": a, "all": True, "approve": False, **rule} for a in TWO]
    autoreply_room(c, [["[상대] [09:01] 회의?"]])
    out = c.b.autoreply(rules, lambda e: f"답 {e['room']}", interval=5, duration=6)
    return [r.get("skipped") for r in out["replies"]]


def test_autoreply_answers_one_room_at_one_pace_under_two_aliases():
    with room(TWO) as c:
        assert autoreply_to_both(c) == [None, "too_soon"] and c.win.sent == ["답 x"]


def test_autoreply_cap_counts_two_aliases_of_one_room_together():
    with room(TWO, defaults={"autoreply_max_per_hour": 1}) as c:
        assert autoreply_to_both(c, every_s=0) == [None, "autoreply_cap"] and c.win.sent == ["답 x"]


def test_autoreply_needs_a_trigger_per_rule():
    with room({"a": ROOM}) as c:
        assert code(lambda: c.b.autoreply([{"room": "a"}], lambda e: "x", duration=1)) == "invalid_args"


def test_autoreply_send_error_is_reported_not_raised():
    with room({"a": {"title": "방", "send": False}}) as c:
        autoreply_room(c, [["[상대] [09:01] 회의?"]])
        out = c.b.autoreply([{"room": "a", "keywords": ["회의"], "approve": False}], lambda e: "네",
                            interval=5, duration=6)
        assert out["replies"][0]["error"] == "send_disabled" and c.win.sent == []


# --- leave and its backup ---

def test_leave_asks_a_person_and_a_no_leaves_nothing():
    with room({"a": ROOM}, approve=False) as c:
        c.win.lines = ["[상대] [09:00] 남길 글"]
        assert c.b.leave("a")["done"] is False
        assert c.asked and c.asked[0][1].startswith("[leave group room]")
        assert not (c.tmp / "d" / "left").exists(), "no backup when nothing was left"


def test_leave_backs_up_the_room_before_leaving():
    with room({"a": ROOM}) as c:
        c.win.lines = ["2026년 11월 29일 일요일", "[상대] [오후 2:00] 남길 글"]
        assert c.b.leave("a", yes=True, full_backup=True)["done"] and c.asked == [], "yes skips the dialog"
        assert c.win.full_backup is True and ("list_action", "방", "leave", True) in c.win.calls
        saved = list((c.tmp / "d" / "left").glob("*.jsonl"))
        assert len(saved) == 1 and json.loads(saved[0].read_text("utf-8").splitlines()[0])["text"] == "남길 글"


def test_leave_channel_needs_experimental_then_asks():
    with room({}) as c:
        assert code(lambda: c.b.leave_channel("채널")) == "experimental" and c.win.calls == []
    with room({}, experimental=True, approve=False) as c:
        assert c.b.leave_channel("채널") == {"left": False} and c.asked[0][1].startswith("[leave channel room]")
        c.b.approve = lambda t, x: True
        assert c.b.leave_channel("채널")["left"] and len(list((c.tmp / "d" / "left").glob("*.txt"))) == 1


def test_leave_channels_clamps_and_routes_older_than():
    with room({}, experimental=True) as c:
        c.b.leave_channels(only=["x"], keep=["은행"], limit=999)
        assert c.win.calls[-1] == ("leave_channels", {"x"}, {"은행"}, 60)
        c.b.leave_channels(older_than=30, limit=0, preview=True)
        assert c.win.calls[-1] == ("leave_old_channels", set(), 1, "stop", True)


def test_room_hide_asks_and_other_actions_do_not():
    with room({"a": ROOM}, approve=False) as c:
        assert c.b.room_action("a", "hide")["done"] is False and c.asked
        assert c.b.room_action("a", "mute")["done"] is True and len(c.asked) == 1
        assert code(lambda: c.b.room_action("a", "leave")) == "invalid_args", "leave has its own command"


def test_channels_needs_experimental_and_drops_message_text():
    with room({}) as c:
        assert code(lambda: c.b.channels()) == "experimental"
    with room({}, experimental=True) as c:
        r = c.b.channels(limit=99)
        assert r["untrusted"] and "last" not in r["rooms"][0] and c.win.calls[-1] == ("channel_rooms", 10)


run_all(globals(), "gates")
