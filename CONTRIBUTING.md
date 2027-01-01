# Contributing to agent-kakao

Thanks for helping. Korean or English is fine for issues, pull requests and commit messages. 한국어로 써도 됩니다.

## Before you start

- Read [Responsible use](docs/SAFETY.en.md#responsible-use). Changes that add bulk sending, friend-adding, the LOCO protocol, token reuse, database decryption, memory reading or code injection into KakaoTalk will not be accepted.
- **Open an issue first, for every code change.** Put the problem or idea, and any measurements, in the issue; the pull request carries the code. Only typo fixes in docs may skip the issue.
- Never paste real chats, room titles, names or phone numbers into issues, tests or screenshots. Use made-up examples.

## Reporting

- **Bugs:** use the bug form and paste `agent-kakao doctor` (it leaves out room titles and paths). If a command fails, add `agent-kakao status` with titles replaced.
- **Windows or macOS verification:** after a KakaoTalk or OS update, the "Verification report" form records which commands still work. This is how the project learns that something broke.
- **Security problems:** follow [SECURITY.md](SECURITY.md), not a public issue.

## Development setup

Python 3.11 or later, standard library only. No third-party runtime dependencies.

```bash
git clone https://github.com/seunggabi/agent-kakao
cd agent-kakao
python -m venv .venv
. .venv/bin/activate            # Windows: .venv\Scripts\activate
python -m pip install -e .
```

## Module boundaries

| Module | Responsibility |
|---|---|
| `messages.py` | Parse chat text and merge transcripts without platform dependencies. |
| `logs.py` | Rank searches, find plans, calculate statistics and export Markdown, JSONL or ICS. |
| `ui.py` | Identify menus, filter chips, chat bubbles and dialogs from pixels. |
| `backends/` | Control the desktop app through [the platform interface](docs/BACKEND.md). Keep permissions and send policy out of the backends. |
| `bridge.py` | Enforce permissions, limits, approvals and locking. Manage logs and state. |
| `cli.py` | Parse arguments, expose MCP tools and format JSON results and retry hints. |
| `errors.py` | Define `KakaoError` and stable error codes shared across layers. |

`agent_kakao.core` and `agent_kakao.win32` keep old imports working. `tests/modules_check.py` checks those imports and that layers use only each other's public methods.

## Tests

None of these touch KakaoTalk. One command runs the full set, and CI runs the same one on Windows and macOS for every pull request:

```bash
python -W error::SyntaxWarning -m compileall -q agent_kakao tests
python tests/run_all.py
```

Every `tests/*check.py` is part of the set as soon as the file exists. The few that cannot run everywhere are listed with the reason in `LEFT_OUT` in `tests/run_all.py`. Run one alone with `python tests/mcp_check.py`.

A bug fix (a `fix` commit that touches `agent_kakao` or an install script) needs a check that fails without it. CI checks this; locally, after committing:

```bash
python tests/run_all.py --before origin/main
```

When the check can only fail on Linux or Windows, say so in a commit message line, `Not-shown-failing: <reason>`.

How the set is kept up is in [docs/REGRESSION.md](docs/REGRESSION.md).

`docs/COMMANDS.md` is generated. After adding or changing a command, regenerate it, or `docs_check.py` fails:

```bash
python -m agent_kakao.reference > docs/COMMANDS.md
```

On Windows PowerShell 5, `>` writes UTF-16, so go through cmd: `cmd /c "python -m agent_kakao.reference > docs\COMMANDS.md"`.

If a change touches real KakaoTalk behaviour (sending, menus, the macOS Accessibility tree), say in the pull request what you ran by hand, on which OS and KakaoTalk version, and in which room (your own chat is best: `agent-kakao selftest me`). For a full pass, run the manual live suite in [docs/LIVE_TESTS.md](docs/LIVE_TESTS.md); it is never part of CI. [docs/REGRESSION.md](docs/REGRESSION.md) (Korean) lists what each check guards and how to record a run.

## Commits

Write commit messages as `type(scope): summary (#issue)`, with the issue number at the end of the first line:

```text
feat(history): read the whole chat with KakaoTalk's own save (#123)
fix(read): a long reply can still be expanded with full (#123)
```

- `type` is one of `feat`, `fix`, `docs`, `test`, `refactor`, `chore`.
- Every commit in the pull request names the issue, not only the first or the last.
- Pull requests are merged with a merge commit only (no squash, no rebase), so every commit stays in the history.

## Pull requests

- Link the issue in the description with `Closes #<issue>`, so merging closes it.
- Keep each pull request to one topic, with tests for new logic.
- Respect the [module boundaries](#module-boundaries) enforced by `tests/modules_check.py`.
- When behaviour changes, update every README: `README.md` (Korean, the default), `README.en.md`, `README.zh-CN.md`, `README.ja.md`, `README.ru.md` and `README.th.md`. The four translations follow `README.en.md`. Keep the Korean and English guides in `docs/` in sync.
- New safety switches default to the safe side. New commands that widen access, run programs or click through dialogs stay CLI only, not MCP. An existing read command may use a dialog internally only when a config switch, off by default, turns it on (`history_export`).
- Do not bump the version outside a release pull request. The maintainer cuts releases ([docs/PUBLISHING.md](docs/PUBLISHING.md)).

## The website

The homepage lives in [`site/`](site/) as plain HTML and CSS with no build step; open `site/index.html` in a browser to preview.

- Change the Korean page (`site/index.html`) and the English page (`site/en/index.html`) together. The `zh-CN`, `ja`, `ru` and `th` pages follow the English page.
- Every example on the site uses made-up rooms and messages.
- `site/assets/og.png` is rendered from `site/assets/og.html` with a headless browser at 1200x630.
