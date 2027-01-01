# Publishing (maintainer)

Steps that need the maintainer's own accounts. Nothing here runs automatically.

## Release checklist

Users only ever get tagged releases, never untagged main: the README and site commands install the release tag's
tarball, the one-line installers are fetched from the release tag and install `releases/latest`, `self-update`
installs `releases/latest`, and the site deploys from the release tag.

1. On a branch from main, bump the four version fields: `version` in `pyproject.toml`, `__version__` in
   `agent_kakao/__init__.py`, and `version` and `packages[0].version` in `server.json` (also the example JSON
   `"version"` in `docs/EXAMPLES.md` and `docs/EXAMPLES.en.md`).
2. In the same change, point every install URL in every `README*.md` (six languages), `docs/INSTALLATION.md`,
   `docs/INSTALLATION.en.md`, every `site/*index.html` (six languages) at the new tag: `.../archive/refs/tags/vX.Y.Z.tar.gz` (pip, pipx, uvx) and
   `https://raw.githubusercontent.com/seunggabi/agent-kakao/vX.Y.Z/install.sh` (and `install.ps1`).
   `tests/docs_check.py` fails until all of them equal `pyproject.toml`, so neither can be forgotten.
   Update the version labels in every README.
3. Open a pull request to main and wait for every CI job to be green, then merge it.
4. Every release: run the full live suite ([LIVE_TESTS.md](LIVE_TESTS.md)) on that merge commit, on a real Mac with
   KakaoTalk signed in, and record the pass on the commit. It takes over the screen, so nobody can use the Mac meanwhile.

   ```bash
   git clone https://github.com/seunggabi/agent-kakao /tmp/agent-kakao-release && cd /tmp/agent-kakao-release  # a new clone: an old build/ folder would be installed too
   python3 -m venv /tmp/agent-kakao-live && /tmp/agent-kakao-live/bin/pip install .
   AGENT_KAKAO_LIVE=1 python3 tests/live/live_check.py --cli /tmp/agent-kakao-live/bin/agent-kakao --json live-report.json
   python3 packaging/live_gate.py live-report.json
   ```

   `live_gate.py` refuses a report with a failed or unfinished step, and prints why. Fix it and run all
   of it again: steps carried over with `--rerun` are refused, since they ran on other code. Name the skipped steps, and Windows when nobody
   ran it there, in the release notes.
5. Tag the same commit: `git tag vX.Y.Z && git push origin vX.Y.Z`. `release.yml` first checks that the tag matches the
   version fields and that this commit has passed `tests.yml` and has the `live/macos` status; otherwise nothing is
   published. After recording the missing one, re-run the workflow. It then publishes to PyPI, attaches the exe, bumps
   Homebrew and Scoop, and dispatches `pages.yml` for the tag. From then on `releases/latest`, and so the installers and
   `self-update`, give this version.
6. Update an installed older version the ways users do (`agent-kakao self-update`, `pipx install --force agent-kakao`, `brew upgrade`) and
   check `agent-kakao --version`.

Until the new tag exists, the README on main points at a tag that is not there yet; merge the release pull request
just before tagging.

Branches: all work goes to main through pull requests. A `release/x.y` branch is made only to backport a hotfix to an
older minor line (cut from its last `vX.Y.Z` tag, bump the patch version, tag `vX.Y.Z+1` from that branch); it is
never merged back, and the fix lands on main by its own pull request. `release.yml` marks a backport release not latest and leaves the site, Homebrew
and Scoop on the newest version (`packaging/newest_tag.py`); a `release/x.y` branch cut from v1.10.0 or v1.11.0 must first take `tests.yml`,
`tests/run_all.py`, `tests/release_check.py`, `tests/live/`, `packaging/live_gate.py`, and
`release.yml`, `pages.yml` and `packaging/newest_tag.py` from main, since a tag runs the workflows in its own commit. Do not
backport to a version older than v1.10.0: main's live suite needs options it does not have.

## GitHub Pages

`.github/workflows/pages.yml` publishes `site/` from a stable release tag, never from main: on `release: published`,
and on `workflow_dispatch` with a `tag` input, which `release.yml`'s `pages` job uses after each stable tag (a release
that the workflow creates with `GITHUB_TOKEN` does not fire the release trigger). To redeploy by hand: Actions,
pages, Run workflow on main with the tag. A pre-release never deploys.

The `github-pages` environment only allows deployments from main by default. A dispatched run is on main and passes;
for the `release: published` trigger (a release published by hand), the run's ref is the tag, so allow tags once:

```bash
gh api -X POST repos/seunggabi/agent-kakao/environments/github-pages/deployment-branch-policies -f name='v*' -f type=tag
```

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

The `homebrew-tap` job in `.github/workflows/release.yml` does this on every `v*` tag: it downloads the tag's tarball, writes the new `url` and `sha256` into the formula, and pushes `chore: bump agent-kakao to vX.Y.Z` to the tap as github-actions[bot]. It runs after the build and does not wait for the PyPI upload, so a PyPI failure does not block it. It needs a write-enabled deploy key on seunggabi/homebrew-tap (one key per target repository, no personal token). Its private key is stored in this repository as the `HOMEBREW_TAP_DEPLOY_KEY` secret, and the checkout step uses it over SSH, so the later `git push` uses it too. Create it once:

```bash
ssh-keygen -t ed25519 -N "" -f key
gh api repos/seunggabi/homebrew-tap/keys -f title="agent-kakao release" -f key="$(cat key.pub)" -F read_only=false
gh secret set HOMEBREW_TAP_DEPLOY_KEY -R seunggabi/agent-kakao < key
rm key key.pub   # the private key now lives only in the secret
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

## Stable and pre-release tags

Only a plain `vX.Y.Z` tag counts as stable. Any other tag the version check accepts (`v1.2.0rc1`, `v1.2.0.dev1`, `v1.2.0-rc1`) is a pre-release: the exe goes to a GitHub pre-release, and the Homebrew and Scoop jobs skip with a notice. PyPI still gets the upload, because pip does not install pre-releases unless asked.

## Windows exe (GitHub Release)

`agent-kakao.exe` is a single file with its own Python, built with PyInstaller `--onefile` (pinned in `.github/workflows/windows-exe.yml`; the reasons for PyInstaller over Nuitka are at the top of that file). The same workflow runs on every pull request (from `tests.yml`) and on every `v*` tag (from `release.yml`). It builds the exe on `windows-latest` and runs `packaging/check_exe.py`, which checks:

- `--version` prints the tag's version.
- `--help` works.
- `skills get kakao` returns the bundled guide, which proves the package data was included.
- `doctor` creates the platform backend without a missing-module error.
- Every `agent_kakao` module is in the bundle.
- `mcp` answers `initialize` and `tools/list` over stdin.

The workflow then writes `agent-kakao.exe.sha256` (sha256sum format). The run summary shows the size and the output.

On a tag, the `github-release` job attaches `agent-kakao.exe` and `agent-kakao.exe.sha256` to the tag's release. It is the only job with `contents: write`. If there is no release for the tag yet, it creates one with generated notes. For a pre-release tag it marks the release (even one made by hand) as a pre-release and not latest, so `releases/latest`, which Scoop's checkver and install.ps1 read, never points at it. The build is not reproducible, so the job never replaces a published exe: when the release already has `agent-kakao.exe`, a re-run checks that its hash equals the new build's and fails otherwise. `agent-kakao.exe.sha256` is uploaded with `--clobber` every time, so it always matches the exe on the release. To publish a new build on purpose, delete the exe from the release and re-run. Nothing needs to be set up for this.

To build it by hand on Windows:

```powershell
python -m pip install --require-hashes --only-binary ":all:" -r packaging/requirements-exe.txt
python -m PyInstaller --onefile --console --noupx --clean --noconfirm --name agent-kakao --paths . --collect-submodules agent_kakao --collect-data agent_kakao.skills packaging/agent_kakao_exe.py
python packaging/check_exe.py dist/agent-kakao.exe
```

The exe is not code-signed. SmartScreen may warn on first run ("More info", "Run anyway"), and some antivirus products flag PyInstaller one-file executables. Users can compare the file against the published SHA-256 before running it. `self-update` in the exe returns `managed_by_binary`; users update with Scoop, by running install.ps1 again, or by downloading the new exe.

The build tools (PyInstaller and its dependencies) are pinned with hashes in `packaging/requirements-exe.txt`, generated from `packaging/requirements-exe.in` with the `uv pip compile` command written at its top. Regenerate it to update PyInstaller.

## Scoop bucket

`scoop bucket add seunggabi https://github.com/seunggabi/scoop-bucket` and then `scoop install agent-kakao` install the exe from `bucket/agent-kakao.json` in https://github.com/seunggabi/scoop-bucket. The manifest's source of truth is `packaging/scoop/agent-kakao.json` in this repository. It also has `checkver` and `autoupdate` (hash read from `agent-kakao.exe.sha256`), so Scoop's `checkver.ps1 -u` can update it without this workflow.

The `scoop-bucket` job in `release.yml` runs after the exe is on the release. It writes the template with the new `version`, `url` and `hash` to `bucket/agent-kakao.json` (`packaging/scoop/bump.py`), checks that the published exe has that hash, and pushes `chore: bump agent-kakao to vX.Y.Z` as github-actions[bot]. It needs a write-enabled deploy key on seunggabi/scoop-bucket (one key per target repository, no personal token). Its private key is stored in this repository as the `SCOOP_BUCKET_DEPLOY_KEY` secret, and the checkout step uses it over SSH, so the later `git push` uses it too. Create it once:

```bash
ssh-keygen -t ed25519 -N "" -f key
gh api repos/seunggabi/scoop-bucket/keys -f title="agent-kakao release" -f key="$(cat key.pub)" -F read_only=false
gh secret set SCOOP_BUCKET_DEPLOY_KEY -R seunggabi/agent-kakao < key
rm key key.pub   # the private key now lives only in the secret
```

Without the secret, or for a pre-release tag, the job skips the bump and leaves a notice in the run summary. To bump by hand after a release:

```bash
version=1.2.0
sha256=$(curl -fsSL "https://github.com/seunggabi/agent-kakao/releases/download/v$version/agent-kakao.exe.sha256" | cut -d' ' -f1)
python packaging/scoop/bump.py packaging/scoop/agent-kakao.json ../scoop-bucket/bucket/agent-kakao.json "$version" "$sha256"
```

Then check it on Windows with `scoop install ./bucket/agent-kakao.json` and `agent-kakao --version`.

## winget

`docs/winget/` holds the three manifests for the next version (`seunggabi.agent-kakao`, portable installer, schema 1.12.0). `InstallerSha256` is a placeholder until that version's exe is on the release. No pull request to microsoft/winget-pkgs is opened automatically; the maintainer submits by hand after a stable release.

First submission, on Windows with [wingetcreate](https://github.com/microsoft/winget-create) (`winget install wingetcreate`):

1. Set `InstallerSha256` in `docs/winget/seunggabi.agent-kakao.installer.yaml` to the release's hash in upper case. Check that `PackageVersion`, `InstallerUrl` and `ReleaseNotesUrl` name the released version.
2. Run `winget validate --manifest docs/winget`.
3. Run `winget install --manifest docs/winget` after `winget settings --enable LocalManifestFiles`, then `agent-kakao --version`.
4. Run `wingetcreate submit --token <a GitHub token with public_repo> docs/winget`. This opens the pull request to microsoft/winget-pkgs from your fork.

Or let wingetcreate fill in the hash itself: `wingetcreate new https://github.com/seunggabi/agent-kakao/releases/download/v1.2.0/agent-kakao.exe`, answering with the values in `docs/winget/`.

Later versions, once the package is in winget-pkgs:

```powershell
wingetcreate update seunggabi.agent-kakao --version 1.4.0 --urls https://github.com/seunggabi/agent-kakao/releases/download/v1.4.0/agent-kakao.exe --submit --token <token>
```

## Docker Hub

`.github/workflows/docker.yml` builds the image from the `Dockerfile` and checks that `mcp` answers `initialize` and `tools/list` inside it. `tests.yml` runs it on every pull request without pushing. On a `v*` tag, the `docker` job in `release.yml` pushes `seunggabi/agent-kakao:X.Y.Z`, and `:latest` only for the newest stable tag, so a backport or pre-release does not move it.

It logs in as `seunggabi` with the `DOCKERHUB_TOKEN` repository secret: a Docker Hub access token with Read & Write scope. Create it under Docker Hub, Account settings, Personal access tokens, and store it with `gh secret set DOCKERHUB_TOKEN`.

The image only lets MCP directories and clients start the server and list its tools. The tools that drive KakaoTalk need the Windows or macOS desktop app, so inside the container they report that it is missing. Say so in the repository description on Docker Hub, which the workflow does not set.

## Official MCP Registry

`server.json` at the repository root describes the server. The registry checks that the PyPI package belongs to this repository through the `mcp-name` line in README.md.

The `mcp-registry` job in `release.yml` publishes it on every newest stable tag, after PyPI, logging in with the run's GitHub OIDC token, so no secret or setup is needed. The registry rejects a `description` longer than 100 characters.

To publish by hand (a re-run, or a fix to `server.json` without a new release):

```powershell
winget install modelcontextprotocol.mcp-publisher   # or brew install mcp-publisher, or download it from its releases
mcp-publisher login github
mcp-publisher publish
```

Bump `version` in `server.json` together with `pyproject.toml` and `agent_kakao/__init__.py`.

## Skill directories

- skills.sh lists GitHub repositories that contain `skills/<name>/SKILL.md`; `npx skills add https://github.com/seunggabi/agent-kakao --skill agent-kakao` already works.
- clawhub.ai and aiskillstore take a submission with the repository URL and `skills/agent-kakao/SKILL.md`.
- glama.ai picks the repository up on its own; use "Claim" on https://glama.ai/mcp/servers/seunggabi/agent-kakao to manage the listing.
