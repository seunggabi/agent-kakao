"""Run: python tests/mcp_check.py. The stdio MCP server against a real Bridge on a fake window: what agents can and
cannot reach, how arguments are checked and clamped, and that a bad request never sends anything."""
import io
import json
import sys

from fakes import ROOM, capture, code, room, run_all

from agent_kakao import cli, reference

# Every CLI subcommand without an MCP description, derived from the parser and cli.COMMANDS.
CLI_ONLY = {f"kakao_{n.replace('-', '_')}" for n in reference._subparsers()[0]
            if not (n in cli.COMMANDS and cli.COMMANDS[n][1])}
# The tools/list of 1.1.0, before profiles existed, plus the tools added since (reply, react). The default must keep
# serving exactly these.
BEFORE_PROFILES = {
    "kakao_doctor", "kakao_status", "kakao_rooms", "kakao_read", "kakao_history", "kakao_send", "kakao_send_result",
    "kakao_ask", "kakao_wait", "kakao_send_file", "kakao_schedule", "kakao_queue", "kakao_cancel", "kakao_edit",
    "kakao_unsend", "kakao_recent", "kakao_search", "kakao_missed", "kakao_todos", "kakao_stats", "kakao_export",
    "kakao_digest", "kakao_watch", "kakao_full", "kakao_screenshot", "kakao_style", "kakao_room", "kakao_photo",
    "kakao_ocr", "kakao_unread", "kakao_folders", "kakao_members", "kakao_files", "kakao_safe_mode", "kakao_skills",
    "kakao_reply", "kakao_react"}
LIST = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}


def serve(c, *requests, profile=None):
    """Feed requests (dicts, or raw lines) to serve_mcp; return replies by id plus the id-less ones."""
    lines = [r if isinstance(r, str) else json.dumps(r, ensure_ascii=False) for r in requests]
    run = (lambda: cli.serve_mcp(c.b)) if profile is None else (lambda: cli.serve_mcp(c.b, profile))
    _, text = capture(run, "\n".join(lines) + "\n")
    replies = [json.loads(x) for x in text.splitlines()]
    return {r["id"]: r for r in replies if r.get("id") is not None}, [r for r in replies if r.get("id") is None]


def call(rid, name, arguments=None, **extra):
    params = {"name": name, **({"arguments": arguments} if arguments is not None else {}), **extra}
    return {"jsonrpc": "2.0", "id": rid, "method": "tools/call", "params": params}


def body(reply):
    return json.loads(reply["result"]["content"][0]["text"])


def test_cli_only_is_derived_and_complete():
    assert {"kakao_add", "kakao_reset", "kakao_selftest", "kakao_leave_channels", "kakao_autoreply", "kakao_mcp",
            "kakao_open_windows"} <= CLI_ONLY and not CLI_ONLY & BEFORE_PROFILES


def test_a_lone_surrogate_in_a_message_does_not_end_the_server():
    with room({"a": ROOM}) as c:
        c.win.lines = ["[상대] [09:00] 깨진 \ud83d 글자"]
        replies, _ = serve(c, call(1, "kakao_read", {"alias": "a"}), call(2, "kakao_search", {"query": "깨진"}))
        assert "\ud83d" in body(replies[1])["data"]["messages"][0]["text"] and body(replies[2])["data"]["total"] == 1


def test_offline_rooms_reject_live_folder():
    with room({"a": ROOM}) as c:
        replies, _ = serve(c, call(1, "kakao_rooms", {"offline": True}),
                           call(2, "kakao_rooms", {"offline": True, "folder": "x"}), profile="read")
        assert body(replies[1])["data"][0]["open"] is None
        assert body(replies[2])["error"]["code"] == "invalid_args" and not c.win.calls


def test_default_tool_list_is_unchanged():
    with room({}) as c:
        replies, _ = serve(c, LIST)
        assert {t["name"] for t in replies[1]["result"]["tools"]} == BEFORE_PROFILES
        assert cli.mcp_profile(c.b) == "all", "no flag and no config key: every tool, as before"


def test_cli_only_commands_are_not_tools():
    with room({}) as c:
        replies, _ = serve(c, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        names = {t["name"] for t in replies[1]["result"]["tools"]}
        assert {"kakao_read", "kakao_send", "kakao_send_result", "kakao_style"} <= names
        assert not names & CLI_ONLY, names & CLI_ONLY


def test_cli_only_commands_cannot_be_called_either():
    with room({"a": ROOM}) as c:
        replies, _ = serve(c, *(call(i, n, {"alias": "x", "title": "y"}) for i, n in enumerate(sorted(CLI_ONLY), 1)))
        assert all(r["error"]["code"] == -32602 for r in replies.values()) and len(replies) == len(CLI_ONLY)
        assert "x" not in c.b.config().get("rooms", {}) and c.win.calls == []


def test_every_tool_schema_requires_exactly_its_positionals():
    with room({}) as c:
        replies, _ = serve(c, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        for tool in replies[1]["result"]["tools"]:
            schema = tool["inputSchema"]
            assert schema["type"] == "object" and set(schema["required"]) <= set(schema["properties"]), tool["name"]
            assert all(not r.startswith("-") for r in schema["required"])


def test_cli_background_request_is_never_silently_run_in_the_foreground_over_mcp():
    with room({"a": ROOM}) as c:
        replies, _ = serve(c, LIST, call(2, "kakao_send", {"alias": "a", "text": "hello", "background_only": True}))
        for tool in replies[1]["result"]["tools"]:
            assert "background_only" not in tool["inputSchema"]["properties"]
        assert body(replies[2])["error"]["code"] == "invalid_args" and not c.win.sent


def test_send_over_mcp_takes_the_lock_and_sends_once():
    with room({"a": ROOM}) as c:
        depths = []
        real = c.win.send_text
        c.win.send_text = lambda hwnd, text: (depths.append(c.b._lock_depth), real(hwnd, text))
        replies, _ = serve(c, call(1, "kakao_send", {"alias": "a", "text": "안녕", "op_id": "op"}),
                           call(2, "kakao_send", {"alias": "a", "text": "안녕", "op_id": "op"}),
                           call(3, "kakao_send_result", {"op_id": "op"}))
        assert body(replies[1])["data"]["verified"] and body(replies[2])["data"]["duplicate_op"]
        assert body(replies[3])["data"]["verified"] and c.win.sent == ["안녕"] and depths == [1]


def test_mcp_dry_run_sends_nothing():
    with room({"a": ROOM}) as c:
        replies, _ = serve(c, call(1, "kakao_send", {"alias": "a", "text": "x", "dry_run": True}))
        assert body(replies[1])["data"]["dry_run"] and c.win.sent == []


def test_a_notification_is_never_executed():
    with room({"a": ROOM}) as c:
        note = call(None, "kakao_send", {"alias": "a", "text": "x"})
        del note["id"]
        replies, others = serve(c, note)
        assert replies == {} and others == [] and c.win.sent == []


def test_deep_json_does_not_stop_the_next_request():
    with room({}) as c:
        replies, others = serve(c, "[" * 10000 + "]" * 10000, LIST)
        assert others[0]["error"]["code"] in (-32700, -32600) and replies[1]["result"]["tools"]


def test_malformed_calls_do_not_run_or_break_the_session():
    with room({}) as c:
        replies, _ = serve(c, call(1, []), call(2, {}), call(3, "kakao_rooms", []),
                           call(4, "kakao_rooms", False), {"jsonrpc": "2.0", "id": 5, "method": "ping"})
        for rid in (1, 2):
            assert replies[rid]["error"]["code"] == -32602
        for rid in (3, 4):
            assert body(replies[rid])["error"]["code"] == "invalid_args"
        assert replies[5]["result"] == {} and not c.win.calls


def test_invalid_calls_skip_the_action_lock():
    with room({}) as c:
        attempts = []
        c.b.lock = lambda: attempts.append(True)
        bad = [False, 0, "", [], ["x"], {"alias": 1}, {"alias": "a", "text": "x", "dry_run": 1}]
        requests = [call(i, "kakao_send", value) for i, value in enumerate(bad)]
        replies, _ = serve(c, *requests)
        assert not attempts and not c.win.sent
        assert all(body(replies[i])["error"]["code"] == "invalid_args" for i in range(len(bad)))


def test_null_arguments_mean_none_given():
    with room({"a": ROOM}) as c:
        request = call(1, "kakao_rooms", {})
        request["params"]["arguments"] = None
        needs = call(2, "kakao_send", {})
        needs["params"]["arguments"] = None
        replies, _ = serve(c, request, needs)
        assert body(replies[1])["ok"] and body(replies[2])["error"]["code"] == "invalid_args" and not c.win.sent


def test_offline_rooms_do_not_wait_for_the_window_lock():
    with room({"a": ROOM}) as c:
        attempts, lock = [], c.b.lock
        c.b.lock = lambda: attempts.append(True) or lock()
        serve(c, call(1, "kakao_rooms", {"offline": True}))
        assert not attempts
        serve(c, call(1, "kakao_rooms", {}))
        assert attempts == [True]


def test_profile_refusal_precedes_argument_validation():
    with room({}) as c:
        replies, _ = serve(c, call(1, "kakao_send", []), profile="read")
        assert body(replies[1])["error"]["code"] == "tool_not_in_profile"
        assert not c.win.sent


def test_initialize_and_ping_survive_bad_names():
    with room({}) as c:
        for profile in ("read", "send", "all"):
            replies, _ = serve(c, call(1, False), call(2, None), call(3, 12),
                               {"jsonrpc": "2.0", "method": "initialize", "id": 4},
                               {"jsonrpc": "2.0", "method": "ping", "id": 5}, profile=profile)
            assert all(replies[i]["error"]["code"] == -32602 for i in (1, 2, 3))
            assert replies[4]["result"]["protocolVersion"] == cli.PROTOCOLS[0]
            assert replies[5]["result"] == {}


def test_wrong_types_are_refused_before_the_bridge_runs():
    with room({"a": ROOM}) as c:
        replies, _ = serve(c, call(1, "kakao_read", {"alias": "a", "n": True}),
                           call(2, "kakao_read", {"alias": "a", "n": 2.0}),
                           call(3, "kakao_send", {"alias": "a", "text": "x", "dry_run": "yes"}),
                           call(4, "kakao_send", {"alias": 7, "text": "x"}),
                           call(5, "kakao_export", {"alias": "a", "format": "pdf"}),
                           call(6, "kakao_send", {"alias": "a"}),
                           call(7, "kakao_send", "not an object"))
        for rid, r in replies.items():
            assert r["result"]["isError"] and body(r)["error"]["code"] == "invalid_args", rid
            assert body(r)["error"]["retry"] == "no"
        assert c.win.sent == [] and c.win.calls == []


def test_unknown_and_private_arguments_are_dropped():
    with room({"a": ROOM}) as c:
        seen = {}

        def watch(aliases=None, keywords=(), interval=15, duration=None, on_event=None, since_last=False, on_error=None,
                  cursor=None, checkpoint=None):
            seen.update(aliases=aliases, duration=duration, on_event=on_event, checkpoint=checkpoint)
            return {"untrusted": True, "events": []}
        c.b.watch = watch
        serve(c, call(1, "kakao_watch", {"_cli": True, "_on_event": "x", "_checkpoint": "x", "evil": 1}))
        assert seen == {"aliases": None, "duration": 60, "on_event": None, "checkpoint": None}, \
            "MCP always gets a bounded watch"


def test_on_signal_cannot_be_turned_on_over_mcp():
    with room({"a": ROOM}) as c:
        seen = []
        c.b.watch = lambda *args, **kw: seen.append((len(args), args[2], kw)) or {"untrusted": True, "events": []}
        replies, _ = serve(c, LIST, call(2, "kakao_watch", {"on_signal": True, "_on_signal": True}))
        assert seen == [(9, 15, {})], "the nine arguments of a polling watch, whatever the caller asks for"
        tool = next(t for t in replies[1]["result"]["tools"] if t["name"] == "kakao_watch")
        assert "on_signal" not in tool["inputSchema"]["properties"]


def test_open_ended_numbers_are_clamped():
    with room({"a": ROOM}) as c:
        seen = {}
        c.b.watch = lambda aliases=None, keywords=(), interval=15, duration=None, *rest: seen.update(
            duration=duration) or {}
        c.b.read = lambda alias, limit=30: seen.update(limit=limit) or {}
        c.b.wait_reply = lambda alias, timeout=None: seen.update(timeout=timeout) or {}
        serve(c, call(1, "kakao_watch", {"duration": 10 ** 9}), call(2, "kakao_read", {"alias": "a", "n": 10 ** 9}),
              call(3, "kakao_wait", {"alias": "a", "timeout": -5}))
        assert seen == {"duration": cli.MAX_TIMEOUT, "limit": cli.MAX_N, "timeout": 1}


def test_a_refusal_is_an_error_result_with_a_retry_hint():
    with room({"a": ROOM}, defaults={"min_interval_s": 30}) as c:
        replies, _ = serve(c, call(1, "kakao_send", {"alias": "a", "text": "1"}),
                           call(2, "kakao_send", {"alias": "a", "text": "2"}),
                           call(3, "kakao_read", {"alias": "nope"}))
        assert replies[1]["result"]["isError"] is False
        assert replies[2]["result"]["isError"] and body(replies[2])["error"]["retry"] == "wait"
        assert body(replies[3])["error"]["code"] == "room_not_allowed"


def test_protocol_handshake_and_errors():
    with room({}) as c:
        replies, others = serve(c, {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                    "params": {"protocolVersion": "2025-03-26"}},
                                {"jsonrpc": "2.0", "id": 2, "method": "ping"},
                                {"jsonrpc": "2.0", "id": 3, "method": "resources/list"},
                                {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": ["x"]},
                                call(5, "kakao_nope", {}),
                                "{broken")
        init = replies[1]["result"]
        assert init["protocolVersion"] == "2025-03-26" and init["serverInfo"]["name"] == "agent-kakao"
        assert "untrusted" in init["instructions"]
        assert replies[2]["result"] == {} and replies[3]["error"]["code"] == -32601
        assert replies[4]["error"]["code"] == -32600 and replies[5]["error"]["code"] == -32602
        assert [r["error"]["code"] for r in others] == [-32700]


def test_server_keeps_going_after_a_crash_in_one_tool():
    with room({"a": ROOM}) as c:
        c.b.rooms = lambda: 1 / 0
        replies, _ = serve(c, call(1, "kakao_rooms", {}), call(2, "kakao_status", {}))
        assert body(replies[1])["error"]["code"] == "internal" and body(replies[2])["ok"]


def names(replies):
    return {t["name"] for t in replies[1]["result"]["tools"]}


def test_profiles_list_only_their_tools_and_shrink_the_list():
    with room({"a": ROOM}) as c:
        sizes = {}
        for profile in ("read", "send", "all"):
            replies, _ = serve(c, LIST, profile=profile)
            sizes[profile] = len(json.dumps(replies[1]["result"], ensure_ascii=False).encode("utf-8"))
            want = BEFORE_PROFILES if profile == "all" else {f"kakao_{n.replace('-', '_')}" for n in cli.PROFILES[profile]}
            assert names(replies) == want, profile
        assert len(cli.PROFILES["read"]) <= 17 and set(cli.PROFILES["read"]) < set(cli.PROFILES["send"])
        assert not {"send", "ask", "edit", "unsend", "send-file", "schedule", "room", "reply", "react"} & set(cli.PROFILES["read"])
        assert not {"edit", "unsend", "reply", "react"} & set(cli.PROFILES["send"]), "only in all"
        assert sizes["read"] < sizes["send"] < sizes["all"] and sizes["read"] * 2 < sizes["all"], sizes


def test_a_tool_outside_the_profile_is_refused_with_a_code():
    with room({"a": ROOM}) as c:
        replies, _ = serve(c, call(1, "kakao_send", {"alias": "a", "text": "x"}),
                           call(2, "kakao_edit", {"alias": "a", "text": "x"}),
                           call(3, "kakao_add", {"alias": "x", "title": "y"}),
                           call(4, "kakao_read", {"alias": "a"}), profile="read")
        for rid in (1, 2):
            out = body(replies[rid])
            assert replies[rid]["result"]["isError"] and out["error"]["code"] == "tool_not_in_profile", out
            assert out["error"]["retry"] == "no" and "--tools all" in out["error"]["message"]
        assert replies[3]["error"]["code"] == -32602, "CLI-only stays unknown"
        assert body(replies[4])["ok"] and c.win.sent == []
        replies, _ = serve(c, call(1, "kakao_send", {"alias": "a", "text": "x"}),
                           call(2, "kakao_edit", {"alias": "a", "text": "x"}), profile="send")
        assert body(replies[1])["ok"] and body(replies[2])["error"]["code"] == "tool_not_in_profile"
        assert c.win.sent == ["x"]


def test_profile_comes_from_the_flag_then_config():
    with room({}) as c:
        assert cli.mcp_profile(c.b, "read") == "read"
        c.config(mcp_tools="send")
        assert cli.mcp_profile(c.b) == "send" and cli.mcp_profile(c.b, "all") == "all"
        for bad in ("bogus", ["read"], 1):
            c.config(mcp_tools=bad)
            assert code(lambda: cli.mcp_profile(c.b)) == "invalid_args", bad
        c.config(mcp_tools=["read"])
        real, cli.Bridge = cli.Bridge, lambda data, config: c.b
        try:
            exit_code, text = capture(lambda: cli.main(["mcp"]))
            assert exit_code == 2 and json.loads(text)["error"]["code"] == "invalid_args", "a list value fails loudly"
        finally:
            cli.Bridge = real
        c.config(mcp_tools="bogus")
        real, cli.Bridge = cli.Bridge, lambda data, config: c.b
        try:
            exit_code, text = capture(lambda: cli.main(["mcp"]))
            assert exit_code == 2 and json.loads(text)["error"]["code"] == "invalid_args", "a bad pin fails loudly"
            c.config(mcp_tools="read")
            _, text = capture(lambda: cli.main(["mcp"]), json.dumps(LIST) + "\n")
            assert {t["name"] for t in json.loads(text)["result"]["tools"]} == \
                {f"kakao_{n.replace('-', '_')}" for n in cli.PROFILES["read"]}
            _, text = capture(lambda: cli.main(["mcp", "--tools", "all"]), json.dumps(LIST) + "\n")
            assert {t["name"] for t in json.loads(text)["result"]["tools"]} == BEFORE_PROFILES
        finally:
            cli.Bridge = real


def test_a_lone_surrogate_in_a_request_is_refused_and_serving_goes_on():
    bad = (r'{"id":1,"method":"tools/call","params":{"name":"\ud800"}}',
           r'{"id":2,"method":"tools/call","params":{"name":"kakao_send","arguments":{"alias":"a","text":"\udfff"}}}',
           r'{"id":"\ud800","method":"ping"}',
           r'{"id":3,"method":"\ud800"}')
    pair = r'{"id":4,"method":"tools/call","params":{"name":"kakao_send","arguments":{"alias":"a","text":"\ud83d\ude00"}}}'
    with room({"a": ROOM}) as c:
        replies, no_id = serve(c, *bad, pair)
        assert [replies[i]["error"]["code"] for i in (1, 2, 3)] == [-32600] * 3, replies
        assert [r["error"]["code"] for r in no_id] == [-32600], "a surrogate id is not echoed"
        assert body(replies[4])["ok"] and c.win.sent == ["\U0001f600"]


def test_broken_utf8_on_stdin_is_refused_and_serving_goes_on():
    raw = (b'{"id":1,"method":"tools/call","params":{"name":"\xff"}}\n'
           b'\xff\n'
           b'{"id":2,"method":"ping"}\n')

    def run():
        sys.stdin = io.TextIOWrapper(io.BytesIO(raw), encoding="utf-8")  # capture() restores it
        cli.serve_mcp(c.b)

    with room({}) as c:
        _, text = capture(run)
        replies = [json.loads(x) for x in text.splitlines()]
        assert [r.get("error", {}).get("code") for r in replies] == [-32600, -32700, None], replies
        assert replies[2] == {"jsonrpc": "2.0", "id": 2, "result": {}}


def test_a_lone_surrogate_in_a_result_does_not_stop_the_server():
    real = cli.COMMANDS["doctor"]
    cli.COMMANDS["doctor"] = (*real[:3], lambda b, a: {"name": "\udcff"})
    try:
        with room({}) as c:
            replies, _ = serve(c, call(1, "kakao_doctor"), {"jsonrpc": "2.0", "id": 2, "method": "ping"})
            assert body(replies[1])["data"]["name"] == "\udcff" and replies[2]["result"] == {}
    finally:
        cli.COMMANDS["doctor"] = real


run_all(globals(), "mcp")
