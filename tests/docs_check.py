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
