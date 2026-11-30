"""Run: python tests/strict_check.py. safe-mode strict (every send refused, on as before), who may raise or lower it,
and the opt-in caps for autoreply (replies per room per hour) and leave-channels (rooms per run). Fake window only."""
import json

from fakes import ROOM, capture, code, json_values, room, run_all

from agent_kakao import cli
from agent_kakao.bridge import SAFE_MODE_BLOCKS, STRICT_BLOCKS, safe_level


def mcp(c, *calls):
    lines = [json.dumps({"jsonrpc": "2.0", "id": i, "method": "tools/call", "params": {"name": n, "arguments": a}})
             for i, (n, a) in enumerate(calls, 1)]
    _, text = capture(lambda: cli.serve_mcp(c.b), "\n".join(lines) + "\n")
    return {r["id"]: json.loads(r["result"]["content"][0]["text"]) for r in map(json.loads, text.splitlines())}


def main(c, *argv):
    real, cli.Bridge = cli.Bridge, lambda data, config: c.b
    try:
        exit_code, text = capture(lambda: cli.main(list(argv)))
    finally:
        cli.Bridge = real
    return exit_code, json_values(text)[-1]


def test_levels_read_old_and_new_configs():
    assert [safe_level({"safe_mode": v}) for v in (None, False, True, "strict", "yes")] == [0, 0, 1, 2, 1]


def test_init_keeps_strict_on_yes():
    import builtins
    import io
    import sys
    for answer, want in (("", "strict"), ("y", "strict"), ("n", False)):
        with room({}, safe_mode="strict") as c:
            answers = iter(["y", "", "", "", "", "", answer])  # risk, title, send, files, room default, allow-any
            real_input, real_err = builtins.input, sys.stderr
            builtins.input, sys.stderr = (lambda prompt="": next(answers)), io.StringIO()
            try:
                assert cli.init(c.b)["safe_mode"] == want
            finally:
                builtins.input, sys.stderr = real_input, real_err
            assert json.loads(c.b.config_path.read_text("utf-8"))["safe_mode"] == want


def test_on_keeps_sending_as_before():
    with room({"a": ROOM}, safe_mode=True) as c:
        assert c.b.send("a", "보냄")["verified"] and c.win.sent == ["보냄"]
        assert c.b.safe_mode()["refuses"] == list(SAFE_MODE_BLOCKS) and c.b.safe_mode()["level"] == "on"


def test_strict_refuses_every_send_before_kakaotalk_is_touched():
    with room({"a": ROOM}, safe_mode="strict") as c:
        c.win.lines = ["[상대] [10:00] 안녕"]
        assert code(lambda: c.b.send("a", "x")) == "safe_mode"
        assert code(lambda: c.b.send("a", "x", op_id="op")) == "safe_mode" and "op" not in c.state().get("ops", {})
        assert code(lambda: c.b.ask("a", "x")) == "safe_mode"
        assert code(lambda: c.b.flush()) == "safe_mode"
        assert code(lambda: c.b.run(once=True)) == "safe_mode"
        for gated in ("edit", "unsend", "autoreply", "selftest"):
            assert code(lambda: c.b._safe(gated)) == "safe_mode", gated
        assert c.b.send("a", "미리", dry_run=True)["dry_run"], "a dry run sends nothing and stays allowed"
        assert c.b.read("a")["messages"], "reading is not safe mode's business"
        assert c.win.sent == []
        status = c.b.safe_mode()
        assert status["level"] == "strict" and status["safe_mode"] is True
        assert status["refuses"] == list(SAFE_MODE_BLOCKS) + list(STRICT_BLOCKS)
        assert cli.status(c.b)["safe_mode_level"] == "strict"


def test_strict_stops_a_send_a_watch_hook_makes_through_the_cli():
    """A watch --hook (or autoreply hook) that sends runs `agent-kakao send`; strict refuses it there."""
    with room({"a": ROOM}, safe_mode="strict") as c:
        exit_code, out = main(c, "send", "a", "훅이 보냄")
        assert exit_code == 1 and out["error"]["code"] == "safe_mode" and out["error"]["retry"] == "no"
        assert c.win.sent == []


def test_strict_holds_the_queue():
    with room({"a": ROOM}) as c:
        c.win.is_locked = True
        assert c.b.send("a", "잠금 중")["queued"]
        c.win.is_locked = False
        c.b.safe_mode("strict", cli=True)
        exit_code, out = main(c, "flush")
        assert exit_code == 1 and out["error"]["code"] == "safe_mode"
        assert len(c.state()["queue"]) == 1 and c.win.sent == [], "the item stays queued, unsent"
        c.b.safe_mode("off", cli=True)
        assert c.b.flush()["sent"][0]["verified"] and c.win.sent == ["잠금 중"]


def test_mcp_raises_never_lowers():
    with room({"a": ROOM}) as c:
        out = mcp(c, ("kakao_safe_mode", {"action": "on"}), ("kakao_safe_mode", {"action": "strict"}),
                  ("kakao_safe_mode", {"action": "on"}), ("kakao_safe_mode", {"action": "off"}),
                  ("kakao_safe_mode", {"action": "strict"}), ("kakao_send", {"alias": "a", "text": "x"}),
                  ("kakao_ask", {"alias": "a", "text": "x"}), ("kakao_safe_mode", {"action": "status"}))
        assert out[1]["data"]["level"] == "on" and out[2]["data"]["level"] == "strict"
        for i in (3, 4):
            assert out[i]["error"]["code"] == "safe_mode" and "agent-kakao safe-mode off" in out[i]["error"]["message"]
        assert out[5]["ok"], "strict again is not lowering"
        assert out[6]["error"]["code"] == "safe_mode" and out[7]["error"]["code"] == "safe_mode"
        assert out[8]["data"]["level"] == "strict" and c.win.sent == []
        assert json.loads(c.b.config_path.read_text("utf-8"))["safe_mode"] == "strict"
        # A person at the terminal lowers it.
        assert c.b.safe_mode("on", cli=True)["level"] == "on"
        assert json.loads(c.b.config_path.read_text("utf-8"))["safe_mode"] is True, "on is stored as before"
        exit_code, got = main(c, "safe-mode", "off")
        assert exit_code == 0 and got["data"]["level"] == "off"


def autoreply(c, events, cap=None, step=61):
    if cap is not None:
        c.config(defaults={"min_interval_s": 0, "max_per_minute": 100, "autoreply_max_per_hour": cap})
    hooks = []

    def watch(rooms, keywords, interval, duration, handle):
        for i in range(events):
            c.clock.t += step
            c.win.lines.append(f"[상대] [10:{i:02d}] 질문 {i}")
            handle({"room": "a", "message": {"sender": "상대", "text": f"질문 {i}"}})
    c.b.watch = watch
    return c.b.autoreply([{"room": "a", "all": True, "approve": False}],
                         lambda e: hooks.append(e) or f"답 {len(hooks)}", duration=1)["replies"], hooks


def test_autoreply_cap_is_off_unless_set():
    with room({"a": ROOM}) as c:
        replies, hooks = autoreply(c, 8)
        assert len(c.win.sent) == 8 and not any(r.get("skipped") for r in replies)


def test_autoreply_cap_per_room_per_hour():
    with room({"a": ROOM}) as c:
        replies, hooks = autoreply(c, 5, cap=3)
        assert len(c.win.sent) == 3 and len(hooks) == 3, "the hook is not even asked past the cap"
        assert [r["skipped"] for r in replies if r.get("skipped")] == ["autoreply_cap", "autoreply_cap"]
        c.clock.t += 3600
        replies, _ = autoreply(c, 1, cap=3)
        assert len(c.win.sent) == 4, "a new hour, a new allowance (kept in state across runs)"


def test_leave_channels_cap_is_off_unless_set():
    with room({}, experimental=True) as c:
        c.b.leave_channels()
        assert c.win.calls[-1] == ("leave_channels", None, set(), 30), "default rows as before"
        c.b.leave_channels(only=[f"채널{i}" for i in range(20)], limit=50)
        assert c.win.calls[-1][3] == 50


def test_leave_channels_cap_refuses_more_rooms_per_run():
    with room({}, experimental=True, leave_channels_max=10) as c:
        assert code(lambda: c.b.leave_channels(only=[f"채널{i}" for i in range(11)])) == "leave_cap"
        assert code(lambda: c.b.leave_channels(limit=11)) == "leave_cap"
        assert code(lambda: c.b.leave_channels(limit=40, older_than=30)) == "leave_cap"
        assert c.win.calls == [], "refused before any click"
        c.b.leave_channels()
        assert c.win.calls[-1] == ("leave_channels", None, set(), 10), "no --max: the cap is the row limit"
        c.b.leave_channels(only=["채널1", "채널2"])
        assert c.win.calls[-1][1] == {"채널1", "채널2"}
        c.b.leave_channels(limit=40, older_than=30, preview=True)
        assert c.win.calls[-1][-1] is True, "a preview leaves nothing, so it is not capped"
        exit_code, out = main(c, "leave-channels", "--max", "20")
        assert exit_code == 1 and out["error"]["code"] == "leave_cap" and out["error"]["retry"] == "no"


def test_strict_mid_pass_holds_the_queue_instead_of_dropping_it():
    with room({"a": ROOM}) as c:
        c.win.is_locked = True
        for text in ("하나", "둘"):
            c.b.send("a", text)
        c.win.is_locked = False
        real = c.b.send

        def send(*a, **kw):  # a person turns strict on while the pass runs, right after the first item went out
            out = real(*a, **kw)
            c.b.safe_mode("strict", cli=True)
            return out
        c.b.send = send
        out = c.b.flush()
        assert [r["text"] for r in c.state()["queue"]] == ["둘"] and c.win.sent == ["하나"], (out, c.state()["queue"])
        # And if the refusal comes from send itself (strict read between the check and the send), the item goes back.
        c.b.send = lambda *a, **kw: (_ for _ in ()).throw(cli.KakaoError("safe_mode"))
        c.b.safe_mode("off", cli=True)
        c.b.flush()
        assert [r["text"] for r in c.state()["queue"]] == ["둘"], "a safe_mode refusal re-queues, never drops"


def test_strict_still_reports_an_op_id_that_already_went_out():
    with room({"a": ROOM}) as c:
        first = c.b.send("a", "보냄", op_id="op")
        c.b.safe_mode("strict", cli=True)
        again = c.b.send("a", "보냄", op_id="op")
        assert again["duplicate_op"] and again["verified"] == first["verified"] and c.win.sent == ["보냄"]
        assert code(lambda: c.b.send("a", "새 글", op_id="op2")) == "safe_mode"


def test_the_on_message_is_unchanged_and_strict_says_so():
    with room({}, safe_mode=True) as c:
        try:
            c.b._safe("edit")
        except cli.KakaoError as e:
            assert str(e).endswith("edit is refused in safe mode. A person can turn it off in a terminal with "
                                   "`agent-kakao safe-mode off`"), str(e)
        c.b.safe_mode("strict")
        try:
            c.b._safe("send")
        except cli.KakaoError as e:
            assert "refused in safe mode (strict)." in str(e)


def test_caps_reject_bad_config_and_zero():
    with room({"a": ROOM}, experimental=True, leave_channels_max=0) as c:
        assert code(lambda: c.b.leave_channels()) == "leave_cap"
        assert code(lambda: c.b.leave_channels(limit=1)) == "leave_cap"
        assert code(lambda: c.b.leave_channels(only=["채널"])) == "leave_cap" and c.win.calls == []
        c.config(leave_channels_max="5")
        assert code(lambda: c.b.leave_channels()) == "invalid_args"
        c.config(defaults={"autoreply_max_per_hour": "5"})
        assert code(lambda: c.b.autoreply([{"room": "a", "all": True}], lambda e: "답", duration=1)) == "invalid_args"


def test_autoreply_cap_is_checked_again_under_the_lock():
    """Another autoreply process replied while this one asked its hook: the send is skipped, not one over."""
    with room({"a": ROOM}) as c:
        c.config(defaults={"min_interval_s": 0, "max_per_minute": 100, "autoreply_max_per_hour": 1})

        def hook(event):
            state = c.state()
            state["rooms"].setdefault("a", {})["autoreplies"] = [c.clock.t]
            c.b._save_state(state)
            return "답"

        def watch(rooms, keywords, interval, duration, handle):
            handle({"room": "a", "message": {"sender": "상대", "text": "질문"}})
        c.b.watch = watch
        replies = c.b.autoreply([{"room": "a", "all": True, "approve": False}], hook, duration=1)["replies"]
        assert replies[0]["error"] == "autoreply_cap" and c.win.sent == [], replies


run_all(globals(), "strict")
