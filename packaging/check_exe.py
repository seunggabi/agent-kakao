"""Smoke-test a built agent-kakao executable and write its SHA-256 next to it.

Run: python packaging/check_exe.py dist/agent-kakao.exe [expected-version]

Runs the binary from an empty folder with an empty home, so nothing from the source tree or a real config is used:
--version, --help, skills get kakao (the guide is package data, so this proves it was bundled), doctor (creates the
platform backend), a check that every agent_kakao module is in the bundle, and an MCP
initialize + tools/list over stdin. Then writes <exe>.sha256 in sha256sum format (LF, ASCII)."""
import hashlib
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import tomllib

ROOT = pathlib.Path(__file__).resolve().parents[1]
exe = pathlib.Path(sys.argv[1]).resolve()
expected = sys.argv[2] if len(sys.argv) > 2 else tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]["version"]
home = tempfile.mkdtemp(prefix="agent-kakao-home-")
env = {**os.environ, "HOME": home, "USERPROFILE": home, "PYTHONUTF8": "1"}


def run(*args, stdin=None):
    out = subprocess.run([str(exe), *args], input=stdin, capture_output=True, cwd=home, env=env, timeout=120,
                         encoding="utf-8")
    print(f"$ agent-kakao {' '.join(args)}  -> exit {out.returncode}")
    return out


out = run("--version")
print(out.stdout.strip())
assert out.returncode == 0 and out.stdout.strip() == expected, f"--version: {out.stdout!r} {out.stderr!r}, want {expected}"

out = run("--help")
print("\n".join(out.stdout.splitlines()[:3]))
assert out.returncode == 0 and "usage: agent-kakao" in out.stdout and "mcp" in out.stdout, out.stdout + out.stderr

out = run("skills", "get", "kakao")
env_out = json.loads(out.stdout)
assert out.returncode == 0 and env_out["ok"] and len(env_out["data"]["content"]) > 1000, f"skills get kakao: {out.stdout[:500]}"
print(f"skills get kakao: ok, {len(env_out['data']['content'])} characters")

# doctor creates the platform backend (on Windows it imports backends.windows and asks for KakaoTalk), so a module
# missing from the bundle shows up here as an internal error. KakaoTalk is not running on CI, which is fine.
out = run("doctor")
env_out = json.loads(out.stdout)
names = [c["check"] for c in env_out.get("data", {}).get("checks", [])]
assert env_out["ok"] and "No module named" not in out.stdout + out.stderr, f"doctor: {out.stdout[:800]} {out.stderr[-800:]}"
assert sys.platform != "win32" or "kakaotalk_running" in names, names
print(f"doctor: ok, checks {', '.join(names)}")

# Every module of the package is in the bundle, including those only a KakaoTalk-driving command imports.
toc = ROOT / "build" / exe.stem / "PYZ-00.toc"
if toc.exists():
    bundled = toc.read_text("utf-8")
    modules = [".".join(p.relative_to(ROOT).with_suffix("").parts).removesuffix(".__init__")
               for p in (ROOT / "agent_kakao").rglob("*.py")]
    missing = [m for m in modules if f"'{m}'" not in bundled]
    assert not missing, f"not bundled: {missing}"
    print(f"bundle: all {len(modules)} agent_kakao modules")

requests = [{"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "smoke", "version": "0"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}]
out = run("mcp", stdin="".join(json.dumps(r) + "\n" for r in requests))
replies = {r["id"]: r for r in map(json.loads, out.stdout.splitlines())}
assert out.returncode == 0, out.stderr
init = replies[1]["result"]
assert init["serverInfo"] == {"name": "agent-kakao", "version": expected}, init
tools = [t["name"] for t in replies[2]["result"]["tools"]]
assert "kakao_skills" in tools and "kakao_send" in tools, tools
print(f"mcp initialize: protocol {init['protocolVersion']}, server {init['serverInfo']}")
print(f"mcp tools/list: {len(tools)} tools, e.g. {', '.join(tools[:5])}")

digest = hashlib.sha256(exe.read_bytes()).hexdigest()
pathlib.Path(f"{exe}.sha256").write_bytes(f"{digest}  {exe.name}\n".encode("ascii"))
print(f"size: {exe.stat().st_size} bytes ({exe.stat().st_size / 1048576:.1f} MiB)")
print(f"sha256: {digest}  {exe.name}")
