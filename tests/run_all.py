"""Run: python tests/run_all.py. Every tests/*check.py, several at a time; a new file is picked up by its name.

    python tests/run_all.py --before origin/main   # a bug fix: its changed checks must fail on the code before it
    python tests/run_all.py --coverage             # CI: under coverage, one data file per check

A check passes by its exit code only. See docs/REGRESSION.md."""
import argparse
import concurrent.futures
import io
import os
import pathlib
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
LEFT_OUT = {"xsignals_check.py": "needs Linux with Xvfb; the linux-listen CI job runs it",
            "wine_listen_check.py": "needs Wine, see docs/WINE.md"}

TIMEOUT_S = 300


def checks():
    found = {p.name for p in (ROOT / "tests").glob("*check.py")}
    assert set(LEFT_OUT) <= found, f"LEFT_OUT names a file that is gone: {sorted(set(LEFT_OUT) - found)}"
    return sorted(found - set(LEFT_OUT))


def run(name, root=ROOT, coverage=False):
    """(name, exit code, seconds, output) of one check, with its own empty home."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as home:
        tool = ["-m", "coverage", "run", "-p", "--source=agent_kakao"] if coverage else []
        env = {**os.environ, "AGENT_KAKAO_HOME": home, "PYTHONPATH": str(root), "PYTHONUTF8": "1"}
        started = time.monotonic()
        try:
            done = subprocess.run([sys.executable, *tool, f"tests/{name}"], cwd=root, env=env, stdin=subprocess.DEVNULL,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=TIMEOUT_S)
        except subprocess.TimeoutExpired as e:
            return name, 124, TIMEOUT_S, (e.stdout or b"").decode("utf-8", "replace") + f"\nstopped after {TIMEOUT_S} s"
        return name, done.returncode, time.monotonic() - started, done.stdout.decode("utf-8", "replace")


def git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, check=True, stdout=subprocess.PIPE).stdout


def unpack(into, *what):
    with tarfile.open(fileobj=io.BytesIO(git("archive", *what))) as tar:
        tar.extractall(into, filter="data")


def before(ref):
    """The changed checks of HEAD on the package and the installers as they were where this branch left ref. At least one has to fail."""
    base = git("merge-base", ref, "HEAD").decode().strip()
    changed = git("diff", "--name-only", base, "HEAD", "--", "tests").decode().split()
    names = [n for n in checks() if f"tests/{n}" in changed]
    if not names:
        print("no check file changed: a bug fix needs a check that fails without it")
        return 1
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        old = pathlib.Path(tmp)
        unpack(old, "HEAD")
        shutil.rmtree(old / "agent_kakao")
        unpack(old, base, "agent_kakao", "install.sh", "install.ps1")
        results = [run(n, old) for n in names]
    caught = [name for name, status, *_ in results if status]
    for name, status, _, output in results:  # the last line tells a caught bug from a check that only cannot start
        print(f"fails without the change: {name}: {output.strip().splitlines()[-1:]}" if status else
              f"passes without the change: {name}")
    print(f"{len(caught)} of {len(names)} changed checks fail on the code before the change ({base[:7]})")
    return 0 if caught else 1


def main():
    ap = argparse.ArgumentParser(description="Run every regression check.")
    ap.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 2) // 2))
    ap.add_argument("--coverage", action="store_true", help="run under coverage (CI)")
    ap.add_argument("--before", metavar="REF", help="run the changed checks on the code before this branch")
    args = ap.parse_args()
    if args.before:
        return before(args.before)
    names, failed = checks(), []
    with concurrent.futures.ThreadPoolExecutor(args.jobs) as pool:
        for name, status, seconds, output in pool.map(lambda n: run(n, coverage=args.coverage), names):
            print(f"{'FAIL' if status else 'ok  '} {seconds:6.1f}s {name}", flush=True)
            if status:
                failed.append(name)
                print(output, flush=True)
    for name, why in LEFT_OUT.items():
        print(f"left out: {name} ({why})")
    print(f"{len(names) - len(failed)} passed, {len(failed)} failed{': ' + ', '.join(failed) if failed else ''}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
