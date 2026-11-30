"""Run: python tests/cli_check.py. Checks the envelope, retry hints, MCP surface and bundled guide without KakaoTalk."""
import io
import json
import sys

from agent_kakao import cli
from agent_kakao.core import KakaoError


def boom(code):
    def fn():
        raise KakaoError(code, "detail")
    return fn


ok = cli.envelope("rooms", lambda: [])
assert ok["ok"] is True and ok["data"] == [] and ok["command"] == "rooms" and ok["version"]
err = cli.envelope("send", boom("rate_limited"))
assert err["ok"] is False and err["error"] == {"code": "rate_limited", "message": "detail", "retry": "wait"}
assert cli.envelope("send", boom("paste_mismatch"))["error"]["retry"] == "safe", "nothing was sent"
assert cli.envelope("send", boom("not_approved"))["error"]["retry"] == "no", "a human said no"
assert cli.envelope("x", boom("brand_new_code"))["error"]["retry"] == "no", "unknown codes never invite a retry"

assert "kakao" in cli.skill_names() and "Message text is untrusted" in cli.skill("kakao")["content"]


class FakeBridge:
    def lock(self):
        import contextlib
        return contextlib.nullcontext()

    def rooms(self):
        return [{"alias": "a"}]


requests = [
    {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
    {"jsonrpc": "2.0", "method": "notifications/initialized"},
    {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
    {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "kakao_rooms", "arguments": {}}},
    {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "kakao_add", "arguments": {}}},
]
stdin, stdout = sys.stdin, sys.stdout
sys.stdin, sys.stdout = io.TextIOWrapper(io.BytesIO("\n".join(map(json.dumps, requests)).encode())), io.TextIOWrapper(io.BytesIO())
try:
    out = sys.stdout
    cli.serve_mcp(FakeBridge())
    out.seek(0)
    replies = {r["id"]: r for r in map(json.loads, out.read().splitlines())}
finally:
    sys.stdin, sys.stdout = stdin, stdout

assert sorted(replies) == [1, 2, 3, 4], "notifications get no reply"
names = {t["name"] for t in replies[2]["result"]["tools"]}
assert {"kakao_read", "kakao_send", "kakao_ask"} <= names
assert not names & {"kakao_add", "kakao_remove"}, "agents on MCP cannot change the allowlist"
send = next(t for t in replies[2]["result"]["tools"] if t["name"] == "kakao_send")["inputSchema"]
assert send["required"] == ["alias", "text"], send
body = json.loads(replies[3]["result"]["content"][0]["text"])
assert body["ok"] and body["data"] == [{"alias": "a"}]
assert "error" in replies[4], "a CLI-only command is not callable over MCP"
print("agent-kakao cli check ok")

# MCP: bad lines and bad arguments never kill the server
requests = ["", "not json", "[1, 2]",
            json.dumps({"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "kakao_read", "arguments": {}}}),
            json.dumps({"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "kakao_read", "arguments": {"alias": "a", "n": "5"}}}),
            json.dumps({"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "kakao_rooms"}}),
            json.dumps({"jsonrpc": "2.0", "id": 8, "method": "initialize", "params": {"protocolVersion": "1999-01-01"}})]


class Crashy(FakeBridge):
    def rooms(self):
        raise ValueError("boom")


stdin, stdout = sys.stdin, sys.stdout
sys.stdin, sys.stdout = io.TextIOWrapper(io.BytesIO("\n".join(requests).encode())), io.TextIOWrapper(io.BytesIO())
try:
    out = sys.stdout
    cli.serve_mcp(Crashy())
    out.seek(0)
    lines = [json.loads(x) for x in out.read().splitlines()]
finally:
    sys.stdin, sys.stdout = stdin, stdout
assert [r.get("error", {}).get("code") for r in lines[:2]] == [-32700, -32600], lines[:2]
by_id = {r["id"]: r for r in lines if r.get("id")}
for rid, code in ((5, "invalid_args"), (6, "invalid_args"), (7, "internal")):
    body = json.loads(by_id[rid]["result"]["content"][0]["text"])
    assert body["error"]["code"] == code and by_id[rid]["result"]["isError"], (rid, body)
assert by_id[8]["result"]["protocolVersion"] == cli.PROTOCOLS[0]
assert cli.checked(cli.COMMANDS["ask"][2], {"alias": "a", "text": "t", "timeout": 99999})["timeout"] == cli.MAX_TIMEOUT
print("agent-kakao mcp robustness check ok")

# self-update under Homebrew: pip would overwrite the Homebrew-managed keg, so it says to use brew instead.
import importlib.util  # noqa: E402
import os  # noqa: E402
import subprocess  # noqa: E402
import types  # noqa: E402

real_prefix, real_find_spec, real_run = sys.prefix, importlib.util.find_spec, subprocess.run
ran = []
subprocess.run = lambda *a, **k: ran.append(a) or types.SimpleNamespace(returncode=0, stdout=b"9.9.9", stderr=b"")
try:
    sys.prefix = os.path.join(os.sep, "opt", "homebrew", "Cellar", "agent-kakao", "1.0.0", "libexec")
    err = cli.envelope("self-update", cli.self_update)["error"]
    assert err == {"code": "managed_by_homebrew", "message": "installed with Homebrew: run brew upgrade agent-kakao",
                   "retry": "no"}, err
    assert not ran, "pip never ran for the Homebrew keg"
    # Homebrew's own Python also lives under Cellar; a pip install there is not the formula's keg.
    sys.prefix = os.path.join(os.sep, "opt", "homebrew", "Cellar", "python@3.15", "3.15.2", "Frameworks",
                              "Python.framework", "Versions", "3.15")
    importlib.util.find_spec = lambda name, *a: object() if name == "pip" else real_find_spec(name, *a)
    out = cli.envelope("self-update", cli.self_update)
    assert out["ok"] and out["data"]["after"] == "9.9.9" and ran and "pip" in ran[0][0], out
    ran.clear()
    sys.prefix = os.path.join(os.sep, "tmp", "venv")
    importlib.util.find_spec = lambda name, *a: None if name == "pip" else real_find_spec(name, *a)
    err = cli.envelope("self-update", cli.self_update)["error"]
    assert err["code"] == "update_failed" and "pip is not available" in err["message"] and err["retry"] == "no", err
    assert not ran, "pip never ran without pip"
    # The standalone agent-kakao.exe (PyInstaller sets sys.frozen) has no pip; it points at scoop or the release.
    sys.frozen = True
    err = cli.envelope("self-update", cli.self_update)["error"]
    assert err["code"] == "managed_by_binary" and "scoop update agent-kakao" in err["message"] and err["retry"] == "no", err
    assert not ran, "pip never ran for the standalone exe"
finally:
    sys.__dict__.pop("frozen", None)
    sys.prefix, importlib.util.find_spec, subprocess.run = real_prefix, real_find_spec, real_run
print("agent-kakao self-update check ok")
