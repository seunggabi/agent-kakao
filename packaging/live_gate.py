"""Usage: python packaging/live_gate.py live-report.json
Record a full live run (docs/LIVE_TESTS.md) of the checked-out commit as the GitHub commit status live/macos or
live/windows, through gh. release.yml publishes only a commit that has one. Refuses a report that is not a full pass."""
import json
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
NOT_RUN = ("run stopped", "screen locked", "--quick")  # skips that say the run was cut short, not that a step cannot apply


def problems(data, steps, version, digest):
    """Why this report is not a full pass of these steps on this code; empty when it is."""
    out = []
    if data["version"] != version:
        out.append(f"it tested {data['version']}, this commit is {version}")
    elif data.get("digest") != digest:
        out.append("the tested CLI is not a plain (not editable) venv install of this commit")
    if data["aborted"]:
        out.append("the run stopped early")
    if data["no_send"]:
        out.append("--no-send leaves out the sending steps")
    # Messages KakaoTalk cannot unsend "stay" in the chat after every run; anything else left behind is a failed cleanup.
    out += [f"cleanup: {left}" for left in data["leftovers"] if " stay " not in left]
    if data["not_planned"]:
        out.append(f"commands without a step: {', '.join(data['not_planned'])}")
    ran = {s["step"]: s for s in data["steps"]}
    if missing := [name for name in steps if name not in ran]:
        out.append(f"steps not in the report: {', '.join(missing)}")
    for name, s in ran.items():
        if s.get("carried"):
            out.append(f"{name} was carried over from an earlier run (--rerun), not run on this code")
        elif s["status"] == "fail":
            out.append(f"{name} failed")
        elif s["status"] == "skip" and str(s.get("reason", "")).startswith(NOT_RUN):
            out.append(f"{name} was not run: {s['reason']}")
        elif s["status"] == "skip" and data["platform"] == "darwin" and name.startswith("stand_in_"):
            out.append(f"{name} was skipped, and on macOS it always applies: {s.get('reason')}")
    return out


def main(path):
    def git(*args):
        return subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True, text=True).stdout.strip()
    sys.path.insert(0, str(ROOT / "tests" / "live"))
    from live_check import STEPS, package_digest
    data = json.loads(pathlib.Path(path).read_text("utf-8"))
    version = re.search(r'^version = "(.+)"', (ROOT / "pyproject.toml").read_text("utf-8"), re.M)[1]
    bad = problems(data, [s["name"] for s in STEPS], version, package_digest(ROOT / "agent_kakao"))
    if git("status", "--porcelain", "--untracked-files=no"):
        bad.append("the checkout has uncommitted changes")
    if bad:
        print("not recorded:\n- " + "\n- ".join(bad), file=sys.stderr)
        return 1
    passed, skipped = (sum(s["status"] == kind for s in data["steps"]) for kind in ("pass", "skip"))
    name = {"darwin": "live/macos", "win32": "live/windows"}[data["platform"]]
    text = f"{version}: {passed} passed, {skipped} skipped with a reason"
    subprocess.run(["gh", "api", "--silent", f"repos/{{owner}}/{{repo}}/statuses/{git('rev-parse', 'HEAD')}",
                    "-f", "state=success", "-f", f"context={name}", "-f", f"description={text}"], cwd=ROOT, check=True)
    print(f"{name} {text}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
