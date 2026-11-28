# Publishing (maintainer)

Steps that need the maintainer's own accounts. Nothing here runs automatically.

## PyPI

```powershell
python -m pip install --upgrade build twine
python -m build
python -m twine upload dist/*
```

After this, `pipx install agent-kakao` and `uvx agent-kakao mcp` work without the GitHub URL.

## Official MCP Registry

`server.json` at the repository root describes the server. The registry checks that the PyPI package belongs to this repository through the `mcp-name` line in README.md.

```powershell
winget install modelcontextprotocol.mcp-publisher   # or download mcp-publisher from its releases
mcp-publisher login github
mcp-publisher publish
```

Bump `version` in `server.json` together with `pyproject.toml` and `agent_kakao/__init__.py`.

## Skill directories

- skills.sh lists GitHub repositories that contain `skills/<name>/SKILL.md`; `npx skills add https://github.com/seunggabi/agent-kakao --skill agent-kakao` already works.
- clawhub.ai and aiskillstore take a submission with the repository URL and `skills/agent-kakao/SKILL.md`.
- glama.ai picks the repository up on its own; use "Claim" on https://glama.ai/mcp/servers/seunggabi/agent-kakao to manage the listing.
