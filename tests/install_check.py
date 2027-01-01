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


def run_sh(api, pipx_exit=0):
    with tempfile.TemporaryDirectory() as tmp:
        bin_dir, log = pathlib.Path(tmp), pathlib.Path(tmp) / "pipx.log"
        stub(bin_dir, "uname", "echo Darwin")
        stub(bin_dir, "python3", f'exec "{sys.executable}" "$@"')
        stub(bin_dir, "curl", '[ "$FAKE_API" = fail ] && exit 22; printf "%s" "$FAKE_API"')
        stub(bin_dir, "pipx", f'echo "$@" >> "{log}"; exit ' + str(pipx_exit))
        stub(bin_dir, "agent-kakao", """echo '{"ok": true, "data": {"checks": []}}'""")
        env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "HOME": tmp, "FAKE_API": api}  # no brew on this PATH
        out = subprocess.run(["sh", str(ROOT / "install.sh")], env=env, capture_output=True, text=True, timeout=60)
        return out, (log.read_text("utf-8") if log.exists() else "")


if shutil.which("sh") and os.name != "nt":
    out, pipx = run_sh(OK)
    assert out.returncode == 0, out
    assert pipx.split() == ["install", "--force", TARBALL], pipx
    checks += 1
    # pipx can refuse to install over an older install (#192): say what to do, remove nothing.
    out, pipx = run_sh(OK, pipx_exit=1)
    assert out.returncode == 1 and f"pipx uninstall agent-kakao && pipx install {TARBALL}" in out.stderr, out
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
$global:fetched = @()
function Invoke-RestMethod { param($Uri, $Headers, [switch]$UseBasicParsing)
    if ($env:FAKE_API -eq "fail") { throw "rate limited" }
    return ($env:FAKE_API | ConvertFrom-Json) }
function Invoke-WebRequest { param($Uri, $OutFile, [switch]$UseBasicParsing)
    $global:fetched += $Uri
    throw "offline" }
function python { if ($env:FAKE_PY) { $env:FAKE_PY } else { "3.12" } }
function Read-Host { param($Prompt)
    if ($env:FAKE_ANSWER -eq "throw") { throw "no console" }
    return $env:FAKE_ANSWER }
function pipx { $global:pipxCalls += ($args -join " "); if ($env:FAKE_PIPX_EXIT) { $global:LASTEXITCODE = [int]$env:FAKE_PIPX_EXIT } }
function agent-kakao { "doctor ran" }
if ($args[2] -eq "yes") { . $args[1] -Yes } else { . $args[1] }
Write-Output ("PIPX=" + ($global:pipxCalls -join "|"))
Write-Output ("FETCHED=" + ($global:fetched -join "|"))
"""


def run_ps(pwsh, api, py="", answer="", yes=False, pipx_exit=""):
    with tempfile.TemporaryDirectory() as tmp:
        harness = pathlib.Path(tmp) / "harness.ps1"
        harness.write_text(PS_HARNESS, "utf-8")
        env = dict(os.environ, FAKE_API=api, FAKE_PY=py, FAKE_ANSWER=answer, FAKE_PIPX_EXIT=pipx_exit)
        return subprocess.run([pwsh, "-NoProfile", "-NonInteractive", "-File", str(harness), tmp,
                               str(ROOT / "install.ps1"), "yes" if yes else "no"], env=env, capture_output=True,
                              timeout=120,
                              # pwsh writes in the console code page (cp949 on Korean Windows): never crash on it
                              text=True, encoding="utf-8", errors="replace")


pwsh = shutil.which("pwsh")
if pwsh:
    out = run_ps(pwsh, OK)
    assert out.returncode == 0 and f"PIPX=install --force {TARBALL}" in out.stdout, out
    assert "doctor ran" in out.stdout and "pipx uninstall" not in out.stdout, out
    out = run_ps(pwsh, OK, pipx_exit="1")
    assert f"pipx uninstall agent-kakao; pipx install {TARBALL}" in out.stdout and "doctor ran" not in out.stdout, out
    assert f"PIPX=install --force {TARBALL}\n" in out.stdout, out
    checks += 2
    for api in BAD:
        out = run_ps(pwsh, api)
        assert "Could not look up the latest agent-kakao release" in out.stdout and "PIPX=\n" in out.stdout + "\n", (api, out)
        assert "doctor ran" not in out.stdout, (api, out)
        assert {"fail": "rate limited", '{"tag_name": "main"}': "main"}.get(api, "") in out.stdout, (api, out)
        checks += 1
    # Python too old: the exe is downloaded only on an explicit y or -Yes. An empty answer (Read-Host with stdin
    # redirected) or no console at all downloads nothing (#34).
    for answer, yes, fetches in (("", False, False), ("   ", False, False), ("throw", False, False), ("n", False, False),
                                 ("y", False, True), ("Yes", False, True), ("", True, True)):
        out = run_ps(pwsh, OK, py="3.9", answer=answer, yes=yes)
        assert "PIPX=\n" in out.stdout + "\n" and "doctor ran" not in out.stdout, (answer, yes, out)
        if fetches:
            assert "FETCHED=https://github.com/seunggabi/agent-kakao/releases/latest/download/agent-kakao.exe.sha256" \
                in out.stdout and "Could not download agent-kakao.exe" in out.stdout, (answer, yes, out)
        else:
            assert "FETCHED=\n" in out.stdout + "\n" and "Nothing was installed" in out.stdout, (answer, yes, out)
        checks += 1
else:
    print("install.ps1: no pwsh here, skipped")
print(f"agent-kakao install scripts check ok ({checks} checks)")
