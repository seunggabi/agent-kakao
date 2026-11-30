"""Run: python tests/safe_mode_check.py. Safe mode with a fake window and fake approver; KakaoTalk is never touched.
The gate is plain config logic, so the same checks hold on Windows and macOS."""
import io
import json
import pathlib
import sys
import tempfile

from agent_kakao import cli
from agent_kakao.bridge import SAFE_MODE_BLOCKS
from agent_kakao.core import Bridge, KakaoError


class FakeWin:
    """Records every UI call; a gated action must leave it empty."""
    title = "방"

    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        def call(*args, **kwargs):
            self.calls.append(name)
            if name == "chat_windows":
                return {self.title: [1]}
            if name == "locked":
                return False
            if name in ("read_raw", "read_all"):
                return "[나] [10:00] 안녕"
            return {}
        return call


def make(tmp, cfg, name="config.json"):
    path = pathlib.Path(tmp) / name
    if cfg is not None:
        path.write_text(json.dumps(cfg), "utf-8")
    win = FakeWin()
    return Bridge(win=win, approve=lambda *a: True, data=pathlib.Path(tmp) / "d", config=path, sleep=lambda s: None), win, path


def code(fn):
    try:
        fn()
    except KakaoError as e:
        return e.code, str(e)
    raise AssertionError("expected KakaoError")


ROOMS = {"a": {"title": "방", "send": True}}
BASE = {"send_enabled": True, "experimental": True, "rooms": ROOMS}

with tempfile.TemporaryDirectory() as tmp:
    afile = pathlib.Path(tmp) / "photo.png"
    afile.write_bytes(b"x")
    gated = {
        "edit": lambda b: b.edit("a", "고침"),
        "unsend": lambda b: b.unsend("a", True),
        "send-file": lambda b: b.send_file("a", str(afile)),
        "schedule": lambda b: b.schedule("a", "나중에", "2999-01-01T09:00"),
        "autoreply": lambda b: b.autoreply([{"room": "a", "keywords": ["x"]}], lambda e: "답", duration=1),
        "leave": lambda b: b.leave("a", yes=True),
        "leave --channel": lambda b: b.leave_channel("광고", yes=True),
        "leave-channels": lambda b: b.leave_channels(),
        "selftest": lambda b: b.selftest("a"),
    }
    assert set(cli.COMMANDS["safe-mode"][2][0][1]["enum"]) == {"on", "strict", "off", "status"}

    # Default off: no file, and an existing config without the key keeps working as before.
    b, _, path = make(tmp, None, "missing.json")
    assert b.safe_mode()["safe_mode"] is False and not path.exists(), "status never writes"
    b, _, _ = make(tmp, BASE)
    assert b.safe_mode("status") == {"safe_mode": False, "level": "off", "refuses": list(SAFE_MODE_BLOCKS)}
    b._safe("edit")  # no raise
    off, _, _ = make(tmp, {**BASE, "experimental": False}, "off.json")
    assert code(lambda: off.leave_channels())[0] == "experimental", "off: the gates behind safe mode still answer"
    assert code(lambda: off.send_file("a", str(afile) + ".missing"))[0] == "file_not_found"
    assert b.schedule("a", "나중에", "2999-01-01T09:00")["queued"], "default off: schedule still works"
    assert cli.status(b)["safe_mode"] is False
    assert "safe_mode=False" in next(c for c in cli.doctor(b)["checks"] if c["check"] == "config")["detail"]

    # Every gated action is refused before anything touches KakaoTalk, with a message naming the way out.
    b, win, path = make(tmp, {**BASE, "safe_mode": True})
    for name, fn in gated.items():
        win.calls.clear()
        got, message = code(lambda: fn(b))
        assert got == "safe_mode", (name, got)
        assert "agent-kakao safe-mode off" in message, message
        assert win.calls == [], (name, win.calls)
    env = cli.envelope("edit", lambda: b.edit("a", "x"))
    assert env["error"]["code"] == "safe_mode" and env["error"]["retry"] == "no", env
    assert "safe-mode off" in env["error"]["message"]
    assert cli.status(b)["safe_mode"] is True
    assert "safe_mode=True" in next(c for c in cli.doctor(b)["checks"] if c["check"] == "config")["detail"]
    assert set(b.safe_mode()["refuses"]) >= {"edit", "unsend", "send-file", "schedule", "autoreply", "leave", "leave-channels"}

    # Reading and plain sending are not safe mode's business.
    assert b.read("a", 5)["messages"], "read still works"

    # Scheduled items wait in the queue while safe mode is on; queued plain sends (at = None) still flow.
    state = {"sends": [], "rooms": {}, "queue": [{"id": "s1", "room": "a", "text": "예약", "at": "2000-01-01T09:00", "added": 0}]}
    b.data.mkdir(parents=True, exist_ok=True)
    (b.data / "state.json").write_text(json.dumps(state), "utf-8")
    out = b.flush()
    assert out["sent"] == [] and out["waiting"] == 1, out

    # autoreply re-reads safe mode per event: a person turning it on mid-loop stops replies, even during the hook.
    for flip_in_hook in (False, True):
        b, win, path = make(tmp, BASE, "race.json")
        hooks = []

        def hook(event):
            hooks.append(event)
            if flip_in_hook:
                b.safe_mode("on", cli=True)
            return "답장"

        def fake_watch(rooms, keywords, interval, duration, handle):
            if not flip_in_hook:
                b.safe_mode("on", cli=True)
            handle({"room": "a", "message": {"sender": "상대", "text": "키워드 있어요"}})
        b.watch = fake_watch
        win.calls.clear()
        out = b.autoreply([{"room": "a", "keywords": ["키워드"], "approve": False}], hook, duration=1)
        assert out["replies"] == [{"room": "a", "skipped": "safe_mode"}], out
        assert len(hooks) == int(flip_in_hook), "the hook does not run once safe mode is on"
        assert "send_text" not in win.calls, win.calls

    # CLI on/off persists in config.json and keeps every other key.
    b, _, path = make(tmp, BASE, "persist.json")
    assert b.safe_mode("on", cli=True)["safe_mode"] is True
    saved = json.loads(path.read_text("utf-8"))
    assert saved["safe_mode"] is True and saved["rooms"] == ROOMS and saved["send_enabled"] is True
    assert Bridge(win=FakeWin(), config=path, data=pathlib.Path(tmp) / "d").config()["safe_mode"] is True, "a new process sees it"
    assert b.safe_mode("off", cli=True)["safe_mode"] is False
    assert json.loads(path.read_text("utf-8"))["safe_mode"] is False
    assert code(lambda: b.safe_mode("bogus", cli=True))[0] == "invalid_args"
    assert not list(path.parent.glob(path.name + ".*.tmp")), "config writes leave no temp file"

    # init asks last and defaults to the current value: Enter keeps it.
    import builtins
    real_input, real_err = builtins.input, sys.stderr
    try:
        sys.stderr = io.StringIO()
        for start, answer, want in ((False, "", False), (True, "", True), (False, "y", True), (True, "n", False)):
            b, _, path = make(tmp, {**BASE, "safe_mode": start}, "init.json")
            answers = iter(["y", "", "", "", "", "", answer])  # risk, title, send, files, room default, allow-any
            builtins.input = lambda prompt="": next(answers)
            assert cli.init(b)["safe_mode"] is want and json.loads(path.read_text("utf-8"))["safe_mode"] is want
    finally:
        builtins.input, sys.stderr = real_input, real_err

    # main() marks the CLI as the caller; off works there.
    cli.CONFIG, cli.DATA = path, pathlib.Path(tmp) / "d"
    for argv, want in ((["safe-mode", "on"], True), (["safe-mode", "off"], False), (["safe-mode", "status"], False)):
        stdout = sys.stdout
        sys.stdout = io.TextIOWrapper(io.BytesIO())
        try:
            try:
                cli.main(argv)
            except SystemExit as e:
                assert e.code == 0, e.code
            sys.stdout.seek(0)
            got = json.loads(sys.stdout.read())
        finally:
            sys.stdout = stdout
        assert got["ok"] and got["data"]["safe_mode"] is want, got

    # MCP: on works and persists, off is refused even with a forged _cli, and gated tools return safe_mode.
    b, win, path = make(tmp, BASE, "mcp.json")
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "kakao_safe_mode", "arguments": {"action": "on"}}},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "kakao_safe_mode", "arguments": {"action": "off"}}},
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "kakao_safe_mode", "arguments": {"action": "off", "_cli": True}}},
        {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "kakao_edit", "arguments": {"alias": "a", "text": "x"}}},
        {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "kakao_unsend", "arguments": {"alias": "a"}}},
        {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "kakao_send_file", "arguments": {"alias": "a", "path": str(afile)}}},
        {"jsonrpc": "2.0", "id": 8, "method": "tools/call", "params": {"name": "kakao_schedule", "arguments": {"alias": "a", "text": "x", "at": "2999-01-01T09:00"}}},
        {"jsonrpc": "2.0", "id": 9, "method": "tools/call", "params": {"name": "kakao_safe_mode", "arguments": {"action": "status"}}},
    ]
    stdin, stdout = sys.stdin, sys.stdout
    sys.stdin, sys.stdout = io.TextIOWrapper(io.BytesIO("\n".join(map(json.dumps, requests)).encode())), io.TextIOWrapper(io.BytesIO())
    try:
        out = sys.stdout
        cli.serve_mcp(b)
        out.seek(0)
        replies = {r["id"]: r for r in map(json.loads, out.read().splitlines())}
    finally:
        sys.stdin, sys.stdout = stdin, stdout

    names = {t["name"] for t in replies[1]["result"]["tools"]}
    assert "kakao_safe_mode" in names

    def body(i):
        return json.loads(replies[i]["result"]["content"][0]["text"])
    assert body(2)["ok"] and body(2)["data"]["safe_mode"] is True
    for i in (3, 4):
        assert body(i)["error"]["code"] == "safe_mode" and body(i)["error"]["retry"] == "no", body(i)
        assert "agent-kakao safe-mode off" in body(i)["error"]["message"]
    for i in (5, 6, 7, 8):
        assert body(i)["error"]["code"] == "safe_mode", (i, body(i))
    assert body(9)["data"]["safe_mode"] is True, "MCP could not turn it off"
    assert json.loads(path.read_text("utf-8"))["safe_mode"] is True
    assert win.calls == [], win.calls

print("agent-kakao safe mode check ok")
