"""Check the generated reference, guide links, setup examples and release versions."""
import json
import pathlib
import re
import shlex
import sys
import tomllib

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import agent_kakao  # noqa: E402
from agent_kakao import cli, reference  # noqa: E402

current = (ROOT / "docs/COMMANDS.md").read_text("utf-8")
assert current == reference.build(), "docs/COMMANDS.md is stale: run python -m agent_kakao.reference > docs/COMMANDS.md"

guide = (ROOT / "agent_kakao/skills/kakao.md").read_text("utf-8")
for name, spec in cli.COMMANDS.items():
    if spec[1]:
        assert re.search(rf"agent-kakao {re.escape(name)}\b", guide), f"the agent guide does not show {name}"

readmes = ["README.md", "README.en.md", "README.zh-CN.md", "README.ja.md", "README.ru.md", "README.th.md"]
install_guides = ["docs/INSTALLATION.md", "docs/INSTALLATION.en.md"]
parser = cli.parser()
for page in readmes:
    text = (ROOT / page).read_text("utf-8")
    assert "docs/COMMANDS.md" in text, f"{page} must link the command reference"
    # Parse the copyable quick-start commands without running installers or reaching KakaoTalk.
    blocks = re.findall(r"^```(?:sh|bash|powershell)\n(.*?)^```$", text, re.M | re.S)
    for line in re.findall(r"^agent-kakao (.+)$", "\n".join(blocks), re.M):
        parser.parse_args(shlex.split(line))
    expected = {"command": "agent-kakao", "args": ["mcp", "--tools", "read"]}
    for kind, key, load in [("json", "mcpServers", json.loads), ("toml", "mcp_servers", tomllib.loads)]:
        blocks = re.findall(rf"^```{kind}\n(.*?)^```$", text, re.M | re.S)
        servers = [cfg[key]["agent-kakao"] for cfg in map(load, blocks) if key in cfg]
        assert expected in servers, f"{page} missing reading profile for {kind}"

# Follow inline links in the README and its local guides, including moved sections.
for source in [*(ROOT / name for name in readmes), *ROOT.glob("docs/*.md"), ROOT / "CONTRIBUTING.md"]:
    prose = re.sub(r"^```.*?^```$", "", source.read_text("utf-8"), flags=re.M | re.S)
    for link in re.findall(r"\]\((?![a-z]+:)([^)\s]+)\)", prose):
        path, _, anchor = link.partition("#")
        target = source.parent / path if path else source
        assert target.exists(), f"{source.name}: missing {link}"
        if anchor:
            body = target.read_text("utf-8")
            headings = re.findall(r"^#+ (.+)$", body, re.M)
            ids = {re.sub(r"[^\w -]", "", h.lower()).replace(" ", "-") for h in headings}
            assert anchor in ids or f'name="{anchor}"' in body, f"{source.name}: missing section {link}"

server = json.loads((ROOT / "server.json").read_text("utf-8"))
versions = {"pyproject.toml": tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]["version"],
            "agent_kakao/__init__.py": agent_kakao.__version__, "server.json version": server["version"]}
versions.update({f"server.json packages[{i}].version": p["version"] for i, p in enumerate(server["packages"])})
assert len(set(versions.values())) == 1, f"versions disagree: {versions}"
for page in ["docs/EXAMPLES.md", "docs/EXAMPLES.en.md"]:
    text = (ROOT / page).read_text("utf-8")
    assert f'"version": "{agent_kakao.__version__}"' in text, f"{page} has a stale response example"
print("agent-kakao docs check ok")

# Users only ever get tagged releases: every install command in the READMEs and the site names the tag of the version
# in pyproject.toml (so a version bump cannot forget them), and nothing installs or fetches the installer from main.
tag = "v" + versions["pyproject.toml"]
repo = "https://github.com/seunggabi/agent-kakao"
install_pages = readmes + install_guides + ["site/index.html"] + [f"site/{code}/index.html" for code in ("en", "zh-CN", "ja", "ru", "th")]
for page in install_pages:
    text = (ROOT / page).read_text("utf-8")
    archives = re.findall(re.escape(repo) + r"/archive/refs/tags/([^/\s\"&]+)\.tar\.gz", text)
    scripts = re.findall(r"https://raw\.githubusercontent\.com/seunggabi/agent-kakao/([^/\s]+)/install\.(?:sh|ps1)", text)
    assert archives and scripts, f"{page} shows no release tarball or no one-line installer"
    wrong = sorted({ref for ref in archives + scripts if ref != tag})
    assert not wrong, f"{page} installs {wrong}, not {tag} from pyproject.toml"
    assert "git+https://github.com/seunggabi/agent-kakao" not in text, f"{page} still installs from main with git+"
for page in install_pages + ["install.sh", "install.ps1", "agent_kakao/cli.py"]:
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
