# Contributing to agent-kakao

Thanks for helping. Korean or English is fine for issues, pull requests and commit messages. 한국어로 써도 됩니다.

## Before you start

- Read [Responsible use](README.en.md#responsible-use). Changes that add bulk sending, friend-adding, the LOCO protocol, token reuse, database decryption, memory reading or code injection into KakaoTalk will not be accepted.
- **Open an issue first, for every code change.** Describe the problem or the idea, and any measurements, in the issue; the pull request then carries the code. This way each commit can name the issue it belongs to, and the history says why a line changed. Only typo fixes in docs may skip the issue.
- Never paste real chats, room titles, names or phone numbers into issues, tests or screenshots. Use made-up examples.

## Reporting

- **Bugs:** use the bug form and paste the output of `agent-kakao doctor`. It leaves out room titles and paths. Add `agent-kakao status` if a command fails, with titles replaced.
- **Windows or macOS verification:** after a KakaoTalk or OS update, the "Verification report" form records which commands still work. These reports are how the project learns that something broke.
- **Security problems:** follow [SECURITY.md](SECURITY.md), not a public issue.

## Development setup

Python 3.11 or later, standard library only. No third-party runtime dependencies, please.

```bash
git clone https://github.com/seunggabi/agent-kakao
cd agent-kakao
python -m venv .venv
. .venv/bin/activate            # Windows: .venv\Scripts\activate
python -m pip install -e .
```

## Tests

None of these touch KakaoTalk. CI runs them on Windows and macOS for Python 3.11 and 3.14 on every pull request ([tests.yml](.github/workflows/tests.yml)).

```bash
python -W error::SyntaxWarning -m compileall -q agent_kakao tests
python tests/check.py
python tests/cli_check.py
python tests/ui_check.py
python tests/logs_check.py
python tests/modules_check.py
python tests/docs_check.py
python tests/ax_check.py
python tests/macos_check.py
python tests/macinput_check.py
```

After adding or changing a command, regenerate the reference, or `docs_check.py` fails:

```bash
python -m agent_kakao.reference > docs/COMMANDS.md
```

On Windows PowerShell 5, `>` writes UTF-16, so go through cmd: `cmd /c "python -m agent_kakao.reference > docs\COMMANDS.md"`.

If a change touches real KakaoTalk behaviour (sending, menus, the macOS Accessibility tree), say in the pull request what you ran by hand, on which OS and KakaoTalk version, and in which room (your own chat is best: `agent-kakao selftest me`). For a full pass on a Mac, run the manual live suite in [docs/LIVE_TESTS.md](docs/LIVE_TESTS.md); it is never part of CI.

## Commits

Write commit messages as `type(scope): summary (#issue)`, with the issue number at the end of the first line:

```text
feat(history): read the whole chat with KakaoTalk's own save (#123)
fix(read): a long reply can still be expanded with full (#123)
```

`type` is one of `feat`, `fix`, `docs`, `test`, `refactor`, `chore`. Every commit in the pull request names the issue, not only the first or the last, because the branch is merged with its commits kept.

## Pull requests

- Link the issue in the description with `Closes #<issue>`, so merging closes it.
- Keep each pull request to one topic, with tests for new logic.
- Respect the module boundaries in [README.en.md#development](README.en.md#development); `tests/modules_check.py` enforces them.
- Update both `README.md` (Korean, the default) and `README.en.md` when behaviour changes.
- New safety switches default to the safe side. New commands that widen access, run programs or click through dialogs stay CLI only, not MCP.
- Do not bump the version; releases are cut by the maintainer ([docs/PUBLISHING.md](docs/PUBLISHING.md)).

## The website

The homepage lives in [`site/`](site/) as plain HTML and CSS with no build step. Open `site/index.html` in a browser to preview. The Korean page is `site/index.html` and the English one is `site/en/index.html`; change both together. Every example on the site uses made-up rooms and messages. `site/assets/og.png` is rendered from `site/assets/og.html` with a headless browser at 1200x630.
