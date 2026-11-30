"""Run: python tests/install_check.py. install.sh and install.ps1 install the latest stable release's tag, never main:
each runs against fake curl/Invoke-RestMethod answers for GitHub's releases/latest, with pipx and agent-kakao stubbed,
so nothing is downloaded or installed. install.sh runs wherever sh exists, install.ps1 wherever pwsh exists."""
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
TARBALL = "https://github.com/seunggabi/agent-kakao/archive/refs/tags/v9.9.9.tar.gz"
OK = '{"tag_name": "v9.9.9", "prerelease": false}'
# What the GitHub API might say instead of a stable tag; none of it may reach pipx.
BAD = ["fail", "not json", '{"message": "API rate limit exceeded"}', '{"tag_name": "main"}',
       '{"tag_name": "v1.2.0-rc1"}', '{"tag_name": "v1.2.0; touch pwned"}', '{"tag_name": "v\u0661.2.0"}']
# The failure keeps the underlying reason, not only a guess.
WHY = {"fail": "22", '{"message": "API rate limit exceeded"}': "API rate limit exceeded",
       '{"tag_name": "main"}': "main"}
checks = 0


def stub(folder, name, body):
    path = folder / name
    path.write_text("#!/bin/sh\n" + body + "\n", "utf-8")
    path.chmod(0o755)


def run_sh(api):
    with tempfile.TemporaryDirectory() as tmp:
        bin_dir, log = pathlib.Path(tmp), pathlib.Path(tmp) / "pipx.log"
        stub(bin_dir, "uname", "echo Darwin")
        stub(bin_dir, "python3", f'exec "{sys.executable}" "$@"')
        stub(bin_dir, "curl", '[ "$FAKE_API" = fail ] && exit 22; printf "%s" "$FAKE_API"')
        stub(bin_dir, "pipx", f'echo "$@" >> "{log}"')
        stub(bin_dir, "agent-kakao", """echo '{"ok": true, "data": {"checks": []}}'""")
        env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "HOME": tmp, "FAKE_API": api}  # no brew on this PATH
        out = subprocess.run(["sh", str(ROOT / "install.sh")], env=env, capture_output=True, text=True, timeout=60)
        return out, (log.read_text("utf-8") if log.exists() else "")


if shutil.which("sh") and os.name != "nt":
    out, pipx = run_sh(OK)
    assert out.returncode == 0, out
    assert pipx.split() == ["install", "--force", TARBALL], pipx
    checks += 1
    for api in BAD:
        out, pipx = run_sh(api)
        assert out.returncode == 1 and "Could not look up the latest agent-kakao release" in out.stderr, (api, out)
        assert WHY.get(api, "") in out.stderr, (api, out.stderr)
        assert not pipx, (api, pipx)
        checks += 1
else:
    print("install.sh: no sh here, skipped")

PS_HARNESS = r"""
$env:LOCALAPPDATA = $args[0]
$env:AGENT_KAKAO_EXE = ""
$global:pipxCalls = @()
function Invoke-RestMethod { param($Uri, $Headers, [switch]$UseBasicParsing)
    if ($env:FAKE_API -eq "fail") { throw "rate limited" }
    return ($env:FAKE_API | ConvertFrom-Json) }
function python { "3.12" }
function pipx { $global:pipxCalls += ($args -join " ") }
function agent-kakao { "doctor ran" }
. $args[1]
Write-Output ("PIPX=" + ($global:pipxCalls -join "|"))
"""


def run_ps(pwsh, api):
    with tempfile.TemporaryDirectory() as tmp:
        harness = pathlib.Path(tmp) / "harness.ps1"
        harness.write_text(PS_HARNESS, "utf-8")
        env = dict(os.environ, FAKE_API=api)
        return subprocess.run([pwsh, "-NoProfile", "-NonInteractive", "-File", str(harness), tmp,
                               str(ROOT / "install.ps1")], env=env, capture_output=True, timeout=120,
                              # pwsh writes in the console code page (cp949 on Korean Windows): never crash on it
                              text=True, encoding="utf-8", errors="replace")


pwsh = shutil.which("pwsh")
if pwsh:
    out = run_ps(pwsh, OK)
    assert out.returncode == 0 and f"PIPX=install --force {TARBALL}" in out.stdout, out
    checks += 1
    for api in BAD:
        out = run_ps(pwsh, api)
        assert "Could not look up the latest agent-kakao release" in out.stdout and "PIPX=\n" in out.stdout + "\n", (api, out)
        assert "doctor ran" not in out.stdout, (api, out)
        assert {"fail": "rate limited", '{"tag_name": "main"}': "main"}.get(api, "") in out.stdout, (api, out)
        checks += 1
else:
    print("install.ps1: no pwsh here, skipped")
print(f"agent-kakao install scripts check ok ({checks} checks)")
