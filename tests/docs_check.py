"""Run: python tests/docs_check.py. Fails when docs/COMMANDS.md no longer matches the CLI, or a doc misses a command."""
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from agent_kakao import cli, reference  # noqa: E402

current = (ROOT / "docs/COMMANDS.md").read_text("utf-8")
assert current == reference.build(), "docs/COMMANDS.md is stale: run python -m agent_kakao.reference > docs/COMMANDS.md"

tools = [f"kakao_{n.replace('-', '_')}" for n, spec in cli.COMMANDS.items() if spec[1]]
readme = (ROOT / "README.md").read_text("utf-8")
guide = (ROOT / "agent_kakao/skills/kakao.md").read_text("utf-8")
assert "docs/COMMANDS.md" in readme, "README links the command reference"
for name, spec in cli.COMMANDS.items():
    if spec[1]:
        assert re.search(rf"agent-kakao {re.escape(name)}\b", guide), f"the agent guide does not show {name}"

import json  # noqa: E402
import tomllib  # noqa: E402

import agent_kakao  # noqa: E402

server = json.loads((ROOT / "server.json").read_text("utf-8"))
versions = {"pyproject.toml": tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]["version"],
            "agent_kakao/__init__.py": agent_kakao.__version__, "server.json version": server["version"]}
versions.update({f"server.json packages[{i}].version": p["version"] for i, p in enumerate(server["packages"])})
assert len(set(versions.values())) == 1, f"versions disagree: {versions}"
print("agent-kakao docs check ok")

# Users only ever get tagged releases: every install command in the READMEs and the site names the tag of the version
# in pyproject.toml (so a version bump cannot forget them), and nothing installs or fetches the installer from main.
tag = "v" + versions["pyproject.toml"]
repo = "https://github.com/seunggabi/agent-kakao"
for page in ["README.md", "README.en.md", "site/index.html", "site/en/index.html"]:
    text = (ROOT / page).read_text("utf-8")
    archives = re.findall(re.escape(repo) + r"/archive/refs/tags/([^/\s\"&]+)\.tar\.gz", text)
    scripts = re.findall(r"https://raw\.githubusercontent\.com/seunggabi/agent-kakao/([^/\s]+)/install\.(?:sh|ps1)", text)
    assert archives and scripts, f"{page} shows no release tarball or no one-line installer"
    wrong = sorted({ref for ref in archives + scripts if ref != tag})
    assert not wrong, f"{page} installs {wrong}, not {tag} from pyproject.toml"
    assert "git+https://github.com/seunggabi/agent-kakao" not in text, f"{page} still installs from main with git+"
for page in ["README.md", "README.en.md", "site/index.html", "site/en/index.html", "install.sh", "install.ps1",
             "agent_kakao/cli.py"]:
    text = (ROOT / page).read_text("utf-8")
    assert "git+https://" not in text and "/agent-kakao/main/install" not in text, f"{page} still points at main"
for script in ["install.sh", "install.ps1"]:
    text = (ROOT / script).read_text("utf-8")
    assert "https://api.github.com/repos/seunggabi/agent-kakao/releases/latest" in text, f"{script} skips the release"
    assert "/archive/refs/tags/$tag.tar.gz" in text, f"{script} does not install the release tag's tarball"

# The site describes the release: it deploys from a stable release tag, never on a push to main.
pages = (ROOT / ".github/workflows/pages.yml").read_text("utf-8")
on = pages[pages.index("\non:"):pages.index("\npermissions:")]
assert "release:" in on and "published" in on and "workflow_dispatch:" in on and "push:" not in on, on
assert "ref: refs/tags/${{ env.TAG }}" in pages and "release.prerelease" in pages, "pages.yml must check out the tag"
assert "gh workflow run pages.yml --ref main -f tag=" in (ROOT / ".github/workflows/release.yml").read_text("utf-8")
print("agent-kakao release pins check ok")
