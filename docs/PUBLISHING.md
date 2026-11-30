# Publishing (maintainer)

Steps that need the maintainer's own accounts. Nothing here runs automatically.

## PyPI

```powershell
python -m pip install --upgrade build twine
python -m build
python -m twine upload dist/*
```

After this, `pipx install agent-kakao` and `uvx agent-kakao mcp` work without the GitHub URL.

### From a tag with GitHub Actions (optional)

`.github/workflows/release.yml` first checks that the tag matches every version field (`pyproject.toml`, `agent_kakao/__init__.py` and both in `server.json`; `tests/docs_check.py` also checks that they agree), then builds the sdist and wheel on every `v*` tag and uploads them with PyPI trusted publishing, so no token is stored in the repository. It needs a one-time setup by the maintainer, and until then the workflow's publish job fails without side effects:

1. On https://pypi.org/manage/account/publishing/ (or the project's Publishing page once it exists), add a GitHub trusted publisher: owner `seunggabi`, repository `agent-kakao`, workflow `release.yml`, environment `pypi`.
2. In the repository settings, create the environment `pypi` (Settings, Environments). Adding required reviewers there makes each upload wait for approval.

A tag whose version is already on PyPI fails the upload; PyPI never accepts the same version twice.

## Homebrew tap

`brew install seunggabi/tap/agent-kakao` installs from `Formula/agent-kakao.rb` in https://github.com/seunggabi/homebrew-tap. The formula builds the GitHub source tarball of a release tag into a virtualenv, so it has to be bumped after each tag.

The `homebrew-tap` job in `.github/workflows/release.yml` does this on every `v*` tag: it downloads the tag's tarball, writes the new `url` and `sha256` into the formula, and pushes `chore: bump agent-kakao to vX.Y.Z` to the tap as github-actions[bot]. It runs after the build and does not wait for the PyPI upload, so a PyPI failure does not block it. It needs a token that can push to seunggabi/homebrew-tap (a fine-grained token with Contents read and write on that repository), added once:

```bash
gh secret set HOMEBREW_TAP_TOKEN -R seunggabi/agent-kakao
```

Without the secret, or for a pre-release tag such as `v1.1.0-rc1`, the job skips the bump and leaves a notice in the run summary. To bump by hand:

```bash
version=1.0.1   # the new tag without the v
url="https://github.com/seunggabi/agent-kakao/archive/refs/tags/v$version.tar.gz"
curl -fsSL "$url" | shasum -a 256
```

In `Formula/agent-kakao.rb`, set `url` to that URL and `sha256` to the printed hash, then check and commit (the tap's commits read `chore: bump agent-kakao to v1.0.1`):

```bash
brew install --build-from-source seunggabi/tap/agent-kakao   # or brew reinstall
brew test agent-kakao
brew audit --strict seunggabi/tap/agent-kakao
```

Homebrew-installed copies update with `brew upgrade agent-kakao`; there `self-update` returns `managed_by_homebrew`, because pip would overwrite the Homebrew-managed keg. The formula has no Python `resource` blocks because agent-kakao uses only the standard library; add them if it ever gains a dependency.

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
