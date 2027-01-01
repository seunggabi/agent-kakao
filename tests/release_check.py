"""Run: python tests/release_check.py. Only the highest stable vX.Y.Z tag becomes the GitHub "latest" release and moves
the site, the Homebrew tap and the Scoop bucket: a backport release (v1.1.1 after v1.2.0) or a pre-release must not
roll any of them back. Checks packaging/newest_tag.py and that release.yml and pages.yml gate on it."""
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packaging"))
from newest_tag import is_newest  # noqa: E402

refs = ["refs/tags/v1.0.0", "refs/tags/v1.1.0", "refs/tags/v1.2.0", "refs/tags/v1.2.0-rc1", "refs/tags/v1.10.0rc1",
        "refs/tags/not-a-version"]
assert is_newest("v1.2.0", refs), "the highest stable tag, listed itself"
assert is_newest("v1.2.1", refs), "a new patch not yet listed"
assert is_newest("v1.3.0", refs + ["refs/tags/v1.3.0"])
assert not is_newest("v1.1.1", refs + ["refs/tags/v1.1.1"]), "a backport after v1.2.0"
assert not is_newest("v1.0.9", refs)
assert not is_newest("v1.2.0-rc1", refs) and not is_newest("v1.3.0rc1", refs), "pre-releases are never latest"
assert is_newest("v1.10.0", refs + ["refs/tags/v1.9.0"]), "compared as numbers, not text"
assert not is_newest("v1.9.0", ["refs/tags/v1.10.0"]), "compared as numbers, not text"
assert not is_newest("v١.2.0", refs) and not is_newest("main", refs), "only ASCII vX.Y.Z"
assert is_newest("v1.0.0", []), "the first release"

out = subprocess.run([sys.executable, str(ROOT / "packaging/newest_tag.py"), "v1.1.1"], input="\n".join(refs),
                     capture_output=True, text=True, check=True)
assert out.stdout.strip() == "false", out
out = subprocess.run([sys.executable, str(ROOT / "packaging/newest_tag.py"), "v1.2.0"], input="\n".join(refs),
                     capture_output=True, text=True, check=True)
assert out.stdout.strip() == "true", out

release = (ROOT / ".github/workflows/release.yml").read_text("utf-8")
assert "newest: ${{ steps.newest.outputs.newest }}" in release and "packaging/newest_tag.py" in release
assert "flags+=(--latest=true)" in release and 'gh release edit "$TAG" --latest=false' in release
assert release.count('elif [ "$NEWEST" != true ]') == 2, "Homebrew and Scoop bump only for the newest tag"
assert "if: needs.build.outputs.newest == 'true'" in release, "the site is dispatched only for the newest tag"
assert "latest: ${{ needs.build.outputs.newest == 'true' }}" in release, "Docker :latest moves only for the newest tag"
assert "STABLE: ${{ needs.build.outputs.stable }}\n      SHA256" not in release
# The .sha256 always goes up with the exe, replacing an old one, so the two never disagree (#34).
assert 'gh release upload "$TAG" agent-kakao.exe.sha256 --clobber' in release, "the .sha256 is not re-uploaded"
assert "grep -qx agent-kakao.exe.sha256" not in release, "the .sha256 is still uploaded only when missing"
pages = (ROOT / ".github/workflows/pages.yml").read_text("utf-8")
assert "packaging/newest_tag.py" in pages and "if: needs.build.outputs.newest == 'true'" in pages
# Publishing needs tests.yml and a live run on the tagged commit, and a live report counts only when it is a full pass.
from live_gate import problems  # noqa: E402
good = {"version": "1.2.0", "digest": "d", "platform": "darwin", "aborted": None, "no_send": False, "leftovers": [], "not_planned": [],
        "steps": [{"step": "send", "status": "pass"}, {"step": "folders", "status": "skip", "reason": "no folders on Windows"}]}
assert problems(good, ["send", "folders"], "1.2.0", "d") == []
assert problems({**good, "leftovers": ["me: 3 file/photo messages stay (text only)"]}, ["send"], "1.2.0", "d") == []
stand_in = {"step": "stand_in_ask", "status": "skip", "reason": "the CLI under test does not name its Python"}
assert problems({**good, "platform": "win32", "steps": [stand_in]}, ["stand_in_ask"], "1.2.0", "d") == []
for change, steps in (({"version": "1.1.0"}, ["send"]), ({"digest": "other"}, ["send"]), ({"digest": None}, ["send"]),
                      ({"leftovers": ["cleanup stopped: X"]}, ["send"]),
                      ({"steps": [{"step": "send", "status": "pass", "carried": True}]}, ["send"]),
                      ({"aborted": "interrupted"}, ["send"]), ({"no_send": True}, ["send"]),
                      ({"leftovers": ["alias still there"]}, ["send"]), ({"not_planned": ["new"]}, ["send"]),
                      ({}, ["send", "left_out_with_only"]), ({"steps": [{"step": "send", "status": "fail"}]}, ["send"]),
                      ({"steps": [{"step": "send", "status": "skip", "reason": "run stopped"}]}, ["send"]),
                      ({"steps": [stand_in]}, ["stand_in_ask"])):
    assert problems({**good, **change}, steps, "1.2.0", "d"), (change, steps)
build = (ROOT / ".github/workflows/release.yml").read_text("utf-8").split("\n  publish:")[0]
assert "--workflow tests.yml --event push --commit" in build and "live/macos" in build, "the first job no longer waits for both"

print("agent-kakao release check ok")
