"""Run: python tests/mcp_check.py. The stdio MCP server against a real Bridge on a fake window: what agents can and
cannot reach, how arguments are checked and clamped, and that a bad request never sends anything."""
import argparse
import json

from fakes import ROOM, capture, room, run_all

from agent_kakao import cli

def tool(name):
    return f"kakao_{name.replace('-', '_')}"


# A command is a tool only when cli.COMMANDS gives it an MCP description; every other subcommand is CLI-only.
SUBCOMMANDS = next(a for a in cli.parser()._actions if isinstance(a, argparse._SubParsersAction)).choices
TOOLS = {tool(n) for n, (_, d, _, _) in cli.COMMANDS.items() if d}
CLI_ONLY = {tool(n) for n in SUBCOMMANDS} - TOOLS
assert {"kakao_add", "kakao_reset", "kakao_selftest", "kakao_flush", "kakao_mcp"} <= CLI_ONLY, CLI_ONLY


def serve(c, *requests):
    """Feed requests (dicts, or raw lines) to serve_mcp; return replies by id plus the id-less ones."""
    lines = [r if isinstance(r, str) else json.dumps(r, ensure_ascii=False) for r in requests]
    _, text = capture(lambda: cli.serve_mcp(c.b), "\n".join(lines) + "\n")
    replies = [json.loads(x) for x in text.splitlines()]
    return {r["id"]: r for r in replies if r.get("id") is not None}, [r for r in replies if r.get("id") is None]


def call(rid, name, arguments=None, **extra):
    params = {"name": name, **({"arguments": arguments} if arguments is not None else {}), **extra}
    return {"jsonrpc": "2.0", "id": rid, "method": "tools/call", "params": params}


def body(reply):
    return json.loads(reply["result"]["content"][0]["text"])


def test_cli_only_commands_are_not_tools():
    with room({}) as c:
        replies, _ = serve(c, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        names = {t["name"] for t in replies[1]["result"]["tools"]}
        assert {"kakao_read", "kakao_send", "kakao_send_result", "kakao_style"} <= names
        assert not names & CLI_ONLY, names & CLI_ONLY
        assert names == TOOLS, names ^ TOOLS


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


run_all(globals(), "mcp")
