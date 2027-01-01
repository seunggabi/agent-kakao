# Live tests on a real Mac or Windows PC

`tests/live/live_check.py` is a manual regression suite that runs the installed `agent-kakao` against the real
KakaoTalk for macOS or Windows. It is not part of CI and never will be: it sends real messages. A person runs it on
their own Mac or PC after a KakaoTalk or OS update, or before a release. What differs on Windows is in
[On Windows](#on-windows).

## What it does

- It sends only to **your own chat** (나와의 채팅). It can also use the 1:1 room of one **tester**: a real person who has
  agreed to help with the steps that need someone else (see [With a tester](#with-a-tester)).
- It uses a scratch `AGENT_KAKAO_HOME`: a new temp folder, or `--home` (an empty folder, or one this suite made before).
  Your real `~/.agent-kakao` is never read or written. The scratch home ends up holding chat logs and screenshots of
  the rooms it touched, so a new one is made with `tempfile.mkdtemp()`. That makes it owner-only (0700) and puts it in
  your per-user temp folder. At the end the suite deletes the folder it made. With `--keep-home` it stays and its path
  is printed. A `--home` you name is made 0700 and is never deleted.
- It runs the CLI (`--cli PATH`, default `agent-kakao` on PATH) and its MCP server over stdio. It parses the JSON
  envelopes and runs commands strictly one after another.
- Before the first step, and around every step that sends (not between two that only read), it checks the composer with `send --dry-run`. If a draft is waiting or
  an edit is in progress, the run stops and goes straight to cleanup.
- Each step is timed and reported as pass, fail or skip, with a reason.
- At the end it prints a coverage matrix. Every command and option of the CLI is listed, mapped either to the step that
  runs it or to the reason it is skipped. `--self-check` fails when a new command or option has neither.
- Cleanup always runs, even after a failure or Ctrl+C. It:
  - stops the watch and autoreply processes;
  - cancels queued items;
  - turns safe mode off;
  - unsends the suite's last own message in each room;
  - restores mute;
  - removes the tester from the scratch allowlist;
  - checks that the composer is empty.

  Whatever it could not undo is printed as `LEFT:`.

Things it leaves behind on purpose:

- **Files and photos in your own chat.** The `send_files` step sends a PNG, a JPEG, a PDF and a .txt, and
  agent-kakao only unsends text. The step runs last among the self-chat steps.
- **A reply in your own chat.** The reply step sends one message as a reply (인용 답장), and agent-kakao never unsends
  a reply, so it stays.
- **The tester's room keeps the instruction messages.** That means an intro, up to six numbered instructions (one
  of them is deleted again for everyone), three bare copy bubbles and one automatic reply. All but the copy bubbles
  start with `[agent-kakao 테스트`.

## Run it

Install the code you want to test. A Homebrew release may lag behind main, and the suite refuses a CLI that lacks the
current options:

```bash
python3 -m venv ~/.venvs/agent-kakao-main
~/.venvs/agent-kakao-main/bin/pip install -e .
```

Then, with KakaoTalk running and logged in, the composer of your own chat empty, and the Accessibility permission
granted:

```bash
AGENT_KAKAO_LIVE=1 python3 tests/live/live_check.py \
  --cli ~/.venvs/agent-kakao-main/bin/agent-kakao \
  --self-title "<exact title of your own chat window>" \
  --json live-report.json
```

Without `--self-title` the suite looks for the one `나와의 채팅` row in the 전체 folder and stops if there is not
exactly one. Sends find a room by its open window first, so before anything is sent the suite also stops in two
cases:

- Another row in 전체 has the same title (a friend saved under your own name).
- A chat window with that title is already open.

Close it and run again.

| Option | Meaning |
|---|---|
| `--quick` | About 1–2 minutes. Skips the whole-history scroll and the wait for a scheduled message to go out (schedule, queue and cancel are still checked). Runs the tester steps only when `--tester` (or `AGENT_KAKAO_TESTER`) names the room. |
| `--no-send` | Read-side steps only. The runner itself refuses every command that sends or changes a chat. |
| `--only a,b` / `--skip a,b` | Pick steps by name (`--list` prints them). |
| `--rerun REPORT` | Run again the failed and skipped steps (including `run stopped`) of an earlier `--json` report, plus the steps they need in a fresh home. Each result shows `(was …)` and keeps a `history`. Steps not run again are carried over (`carried: true`), so the new report stays complete. |
| `--home DIR` | Scratch home to use instead of a new temp folder. |
| `--keep-home` | Keep the temp scratch home after the run instead of deleting it. |
| `--download-dir DIR` | KakaoTalk's download folder, for the `files` steps; the suite sets it as `download_dir` in the scratch config. Default: none is set, so `files` lists the product's own default folder, exactly as for a user (`~/Downloads`, top level only, on macOS; `Documents\카카오톡 받은 파일` on Windows), and the `files` step checks that this is the folder it listed (only when the CLI under test is this checkout's version, since another version may pick another default; otherwise a `NOTE:` says it was not checked). When that folder does not exist, those steps skip. |
| `--json FILE` | Machine-readable report: steps, timings, reasons, leftovers and coverage. It holds no room titles and no message text except the suite's own test strings. |
| `--tester TITLE` | Exact title of the tester's 1:1 room (or env `AGENT_KAKAO_TESTER`). Default: the one 1:1 room titled `tester` or `테스터`. |
| `--no-tester` | Run no tester steps. |
| `--tester-timeout S` | How long each tester step waits for the tester (default 45). A timeout is a skip, never a failure. |
| `--self-check` | Static checks only: the step list, the argument parsing, the coverage plan, the runner's refusals and the generated test files, plus the Windows and macOS branches (preflight, lock check, stopping a watch, mute restore, the files folder, the MCP reader) with fakes. Starts no agent-kakao and touches no KakaoTalk. It passes on macOS and Windows; `tests/followups_check.py` runs it in CI, while the suite itself never runs there. |

Exit status: 0 when nothing failed, 1 on a failure, a stopped run or a message left in a chat, 2 without
`AGENT_KAKAO_LIVE=1`.

## Expected results worth knowing

- **How long it takes.**
  - Speed comes from the scratch config: your own chat gets `min_interval_s: 1` and `max_per_minute: 20`. The tester
    room keeps the product's 3 s and 10 a minute.
  - The runner waits only as long as the target room's limit needs, and never before a call it expects to be refused,
    because nothing is typed then.
  - Every step prints its time, and the summary prints the total.

- **Keep the screen unlocked for the whole run.** A locked screen hides KakaoTalk's windows and menus. The suite
  checks the lock state (`ioreg`, `CGSSessionScreenIsLocked`; on Windows the backend's `locked()`) before it starts
  and before every step. If the screen
  is locked, it stops with `the screen is locked: unlock it and keep it unlocked during the run` instead of failing a
  step. It also stops with a clear message when KakaoTalk is not running or its main window cannot be reached. The CLI
  itself now answers `screen_locked` (retry `wait`) on the chat-list paths, instead of `chat_tab_unavailable`.

- **Your own chat has no "delete for everyone".** `unsend --everyone` there fails with `unsend_unavailable`, so the
  self-chat steps unsend with 나에게서만 삭제 (delete for me only) and `--everyone` is tested in the tester room.
- **Every step that changes a state puts it back in its own `finally`:** safe mode, the files switch, mute, queued
  items and its own last message. Cleanup runs once more at the end, and the report and coverage code can no longer
  skip it.
- **The coverage matrix comes from the `--help` of the CLI under test,** so it describes that CLI, not the checkout.
  Run the suite from a checkout all the same: it imports the checkout's `agent_kakao` for the product's default
  download folder (without it, the `files` step only skips the check that the right folder was listed) and, on
  Windows, for the lock check (without it, the run stops in preflight). The Korean test image is
  `tests/fixtures/ocr_ko.png`, found next to this file. If the fixture is missing, macOS renders the image at run time
  with `cupsfilter` and `sips`; Windows cannot, and the steps that need it skip.

- **Watch in your own chat reports no events.** `watch` reports messages from others only: on macOS your own messages
  always read as `(나)` and are skipped. In your own chat the suite therefore asserts three things:
  - zero events;
  - a cursor that moved past the new message;
  - a clean SIGINT stop, and no replay when the watch is rerun.

  The "one message gives exactly one event" check, and the live HMAC check of a webhook delivery (`sha256=` over
  `"<timestamp>.<body>"`), run in the tester room.
- **Pin cannot be undone on macOS.** The suite presses pin only when your own chat is already pinned, and expects
  `not_supported`. Mute is toggled twice and must come back to where it was. The row can lag a toggle by a moment,
  so the restore reads it again after a short pause before it toggles, and after a toggle it waits up to 5 s for the
  row itself to show the original state (`room mute`'s own answer comes from the same row, so it is not trusted
  alone). Until the row confirms it, the restore stays pending: if it fails inside the step, the step still reports
  its own failure and cleanup tries again; if cleanup cannot restore it either, a `LEFT:` line says mute is still not
  back, and the run fails.
- **Skipped on purpose:**
  - `leave` and `leave-channels`: destructive;
  - `channels`: marks channel rooms read;
  - `room hide`: GUI approval, not reversible;
  - `autoreply --all` and `--mention`;
  - the lock-screen queue path.

  `self-update` runs only on a Homebrew install, where it must refuse with `managed_by_homebrew`.

## Background actions on macOS

Test these separately from the live suite. Use an allowlisted one-to-one chat with a consenting tester,
sending enabled and no approval dialog. The CLI host needs Accessibility and Screen Recording permission.
Ask the tester to send a unique line, for example `Meet at three?`. Leave it visible in the chat, put another
chat in front of it, then switch to a Space with no KakaoTalk windows. In Terminal, substitute the test alias
for `club` and check the target without sending:

```bash
agent-kakao send club "Background test" --background-only --dry-run
agent-kakao reply club "Sounds good" --to-text "Meet at three?" --background-only --dry-run
```

Check that Terminal stays frontmost, the Space never changes and KakaoTalk's previous window selection
is restored after each command. With the target closed or two windows sharing its title, the dry runs must
stop without opening a chat. A locked session must not enqueue a send.

Only for a planned live test, restore the initial arrangement and run the two commands once without
`--dry-run`, observing the room's rate limits. Then run
`agent-kakao react club --to-text "Meet at three?" --type check --background-only` once. All three actions
change the chat. Confirm one message, one reply quoting the tester's line and one check on that same line.
If any result is uncertain, stop and check the chat manually. Do not repeat the action.

On Windows, open the chat in its own window (not minimized), then bring another app to the front. Run the same
commands and watch that the app stays in front, the mouse cursor does not move and the clipboard keeps its content.
The message menu of `reply` and `react` flashes where the cursor is, several times during the scan; do not click while it runs. A minimized chat window must
stop with `background_unavailable`, and a closed one with `room_not_open`, without opening anything.

## On Windows

The same suite runs on a Windows PC with KakaoTalk for Windows (Korean or English UI). Install the code under test and
run it from PowerShell:

```powershell
py -m venv $HOME\venvs\agent-kakao-main
& $HOME\venvs\agent-kakao-main\Scripts\pip install -e .
$env:AGENT_KAKAO_LIVE = "1"
py tests\live\live_check.py --cli $HOME\venvs\agent-kakao-main\Scripts\agent-kakao.exe `
  --self-title "<exact title of your own chat window>" --json live-report.json
```

To test the standalone exe instead, pass `--cli` with the path of `agent-kakao.exe`. Run it from a console window
(PowerShell or Windows Terminal), not from a scheduled task: stopping a watch needs a console (see below).

Before anything else the suite checks, without starting the CLI or clicking anything:

- **The session is unlocked**, with the product's own Windows check (`locked()` in `backends/windows.py`: the input
  desktop cannot be opened while the PC is locked or on the secure desktop). It checks again before every step, and
  stops with the same message as on macOS.
- **KakaoTalk is running** (`tasklist`), and **its main window is there**, found by its title as the product finds it
  (KakaoTalk only in the tray, with its window closed, stops the run: open it first).

What differs, and why:

- **`--self-title` is required.** KakaoTalk for Windows draws its chat list itself, so the suite cannot read the rows
  to find your own chat or check that no other room has the same title. The suite still stops when a chat window with
  that title is already open. **The risk is real:** if a friend or a group has the same title, the self-chat steps'
  test messages and files go to them, and nothing on Windows lets the suite notice: neither the chat list, nor the
  window, nor the sender names (your own messages carry your display name in every room). Before the run, type the
  title into KakaoTalk's chat-list search and check that exactly one room, your own chat, comes up; rename a friend
  saved under your own name first. The preflight prints this warning and waits 10 s, before anything is sent, so
  you can still press Ctrl+C.
- **No tester steps.** The tester room cannot be checked to be a plain 1:1 room without the rows, and nothing is sent
  to a room that was not checked, so every tester step is skipped with that reason, even with `--tester`.
- **Skipped or narrowed, with the reason in the report:**
  - `folders`, `rooms --folder` and `unread --folder`: no folders on Windows; the suite checks that they answer
    `folder_unsupported`.
  - `room` mute and pin: their state cannot be read back, so mute is never toggled; only `room read` runs.
  - `members` (and `kakao_members` over MCP): `member_list_unsupported`, before any room is opened.
  - The JPEG and HEIC copies of the test image are made with macOS `sips`, so the `ocr` step reads the PNG only and
    `send_files` sends no JPEG. The run's OCR token image is the suite's own pure-Python glyph PNG (on macOS it is
    rendered in a real font with `cupsfilter` and `sips`). The Korean test image is `tests/fixtures/ocr_ko.png` on both.
- **Stopping a watch.** On macOS the suite sends SIGINT. Windows has no SIGINT for another process, so `watch` and
  `autoreply` run in their own process group and get Ctrl+Break, which the CLI handles like Ctrl+C. Windows delivers
  it once the current poll's sleep ends (up to `--interval`, 5 s here). The final envelope must still say
  `"stopped": "signal"`. The self-check stops a real child process this way, and CI runs that check on Windows. A
  watch, autoreply or MCP server that does not stop is killed with its whole process tree (`taskkill /T /F`), since a
  pip launcher or the one-file exe runs the real CLI as a child that would otherwise outlive the suite.
- **Your own messages in `watch`.** Windows names your own messages with your display name, learned from the first
  verified send (the `send_op` step). Run the self-chat steps in order, or `watch_self` may count its own message.
- **Hooks** run through `cmd.exe`, so the suite puts each argument in double quotes. `cmd.exe` expands `%VAR%` even
  inside quotes, so a path holding `%` or `"` is refused (the step skips) instead of being quoted wrongly.
- **The scratch home.** Windows has no 0700 mode. The temp scratch home sits in your own `%TEMP%`, which only your
  account can open; a `--home` you name keeps that folder's own permissions, so pick one inside your profile.

## watch --on-signal on Windows

Test this by hand: the live suite skips it. Use an allowlisted room with a consenting tester. Open that room in its own
window (not minimized), bring another app to the front and copy a line of text of your own, so that the clipboard
holds something to compare. In PowerShell, substitute the room's alias for `club`:

```powershell
agent-kakao watch --rooms club --on-signal --ndjson
```

Ask the tester to send one line to that room, then check five things:

1. The event comes out within 2 to 3 seconds of the message.
2. The app that was in front stays in front, and the clipboard still holds the line you copied.
3. The room keeps its unread badge in the chat list.
4. With a closed room named as well (`--rooms club,other`), stderr reports `room_not_open` for it once and no window
   opens.
5. Ctrl+C ends the watch with exit code 0 and one summary line on stderr.

Note the KakaoTalk and Windows versions with the result. Never put a real room title or message in a report.

## With a tester

Some features need a second person: `ask`, `wait`, a watch event from someone else, `autoreply`, `missed` and `unread`
for a real incoming message, a photo and a file received from them.

The tester is a real person who **has agreed** to take part. Save them in KakaoTalk under the name `tester` (or
`테스터`) and the suite finds their 1:1 room by itself, with no flag and no question. The match is the exact title, in any
case. To pick the room:

- `--tester "<title>"` (or env `AGENT_KAKAO_TESTER`) uses another room instead.
- `--no-tester` runs no tester steps, even when such a room exists.
- With no such room, or with more than one, every tester step is skipped (`no tester`, never a failure).

The room must be a plain 1:1 room: not a group, not your own chat, not an open chat. Before any message goes out, the
suite checks that it is exactly one such row in 전체.

1. Ask the tester to send you one message before the run while the room is closed, so `unread` has something to find.
2. Run the suite. The tester room being there (or named with `--tester`) is the permission: nothing else is asked. The
   suite prints one line listing every message it will send, then goes on.
3. An intro message goes first and says a test is starting. Every instruction after it is in Korean and can be
   followed without any other context: its step number, the time limit, and what to do. A step that needs a text back
   sends it as a **second bubble with nothing else in it**, so the tester can copy it as is:

   ```
   [agent-kakao 테스트 2/6] 아래 말풍선을 그대로 복사해서 이 방에 보내 주세요 (45초 안에)
   ping 123456
   ```

   A message that needs no answer says `답장 필요 없음` (no reply needed). Every text is printed on the console as it
   goes out.
4. Every message carries the `[agent-kakao 테스트` prefix, except a copy bubble. The runner allows one bare copy bubble,
   and only its exact text, right after its own instruction.
5. At most eleven messages go out per run: the intro, six instructions (the photo and the file are asked for separately), three copy bubbles and one automatic reply. The
   tester room is capped in the scratch config too (`max_sends`, `autoreply_max_per_hour: 1`).
6. The tester's replies are told apart from the suite's own copy bubbles by **sender**, never by their text:
   - `ask`, `wait`, `watch`, `missed` and `autoreply` skip your own messages;
   - the suite also checks that the reply's sender is not `(나)`.
7. agent-kakao can unsend only the last message it sent in a room. So the suite unsends its last tester message in
   cleanup when nothing came after it. Earlier instructions and copy bubbles stay in the room, which the report lists.
8. If the tester does not answer within `--tester-timeout`, the step is skipped with `tester did not reply`.
9. If the tester room cannot be opened again mid-run (`room_not_found`), the remaining tester steps are skipped and the
   rest of the run goes on.
10. The tester room gets one reaction on the suite's own message: `react` puts it and `react --remove` takes it off again.
