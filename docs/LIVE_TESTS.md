# Live tests on a real Mac or Windows PC

`tests/live/live_check.py` is a manual regression suite that runs the installed `agent-kakao` against the real
KakaoTalk for macOS or Windows. It is not part of CI and never will be: it sends real messages. A person runs it on
their own Mac or PC after a KakaoTalk or OS update, or before a release. What differs on Windows is in
[On Windows](#on-windows).

## What it does

- It sends only to **your own chat** (나와의 채팅). No other person, account or room is needed: see
  [Messages from someone else](#messages-from-someone-else).
- It uses a scratch `AGENT_KAKAO_HOME`: a new temp folder, or `--home` (an empty folder, or one this suite made before).
  Your real `~/.agent-kakao` is never read or written. The scratch home ends up holding chat logs and screenshots of
  the rooms it touched, so a new one is made with `tempfile.mkdtemp()`. That makes it owner-only (0700) and puts it in
  your per-user temp folder. At the end the suite deletes the folder it made. With `--keep-home` it stays and its path
  is printed. A `--home` you name is made 0700 and is never deleted.
- It runs the CLI (`--cli PATH`, default `agent-kakao` on PATH) and its MCP server over stdio. It parses the JSON
  envelopes and runs commands strictly one after another.
- Before the first step, and after every step (but not between two that only read), it checks the composer with `send --dry-run`. If a draft is waiting or
  an edit is in progress, the run stops and goes straight to cleanup.
- Each step is timed and reported as pass, fail or skip, with a reason.
- At the end it prints a coverage matrix. Every command and option of the CLI is listed, mapped either to the step that
  runs it or to the reason it is skipped. `--self-check` fails when a new command or option has neither.
- Cleanup always runs, even after a failure or Ctrl+C. It:
  - stops the watch and autoreply processes;
  - cancels queued items;
  - turns safe mode off;
  - unsends the suite's own texts that are still last in the chat, newest first;
  - restores mute;
  - checks that the composer is empty.

  Whatever it could not undo is printed as `LEFT:`.

Things it leaves behind on purpose:

- **Files and photos in your own chat.** The `send_files` step sends a PNG, a JPEG, a PDF and a .txt, and
  agent-kakao only unsends text. The step runs last among the self-chat steps.
- **A reply in your own chat.** The reply step sends one message as a reply (인용 답장), and agent-kakao never unsends
  a reply, so it stays.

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
| `--quick` | A shorter run. Skips the whole-history scroll and the wait for a scheduled message to go out (schedule, queue and cancel are still checked). |
| `--no-send` | Read-side steps only. The runner itself refuses every command that sends or changes a chat. |
| `--only a,b` / `--skip a,b` | Pick steps by name (`--list` prints them). |
| `--rerun REPORT` | Run again the failed and skipped steps (including `run stopped`) of an earlier `--json` report, plus the steps they need in a fresh home. Each result shows `(was …)` and keeps a `history`. Steps not run again are carried over (`carried: true`), so the new report stays complete. |
| `--home DIR` | Scratch home to use instead of a new temp folder. |
| `--keep-home` | Keep the temp scratch home after the run instead of deleting it. |
| `--download-dir DIR` | KakaoTalk's download folder, for the `files` steps; the suite sets it as `download_dir` in the scratch config. Default: none is set, so `files` lists the product's own default folder, exactly as for a user (`~/Downloads`, top level only, on macOS; `Documents\카카오톡 받은 파일` on Windows), and the `files` step checks that this is the folder it listed (only when the CLI under test is this checkout's version, since another version may pick another default; otherwise a `NOTE:` says it was not checked). When that folder does not exist, those steps skip. |
| `--json FILE` | Machine-readable report: steps, timings, reasons, leftovers and coverage. It holds no room titles and no message text except the suite's own test strings. |
| `--self-check` | Static checks only: the step list, the argument parsing, the coverage plan, the runner's refusals and the generated test files, plus the Windows and macOS branches (preflight, lock check, stopping a watch, mute restore, the files folder, the MCP reader) with fakes. Starts no agent-kakao and touches no KakaoTalk. It passes on macOS and Windows; `tests/followups_check.py` runs it in CI, while the suite itself never runs there. |

Exit status: 0 when nothing failed, 1 on a failure, a stopped run or a message left in a chat, 2 without
`AGENT_KAKAO_LIVE=1`.

## Expected results worth knowing

- **How long it takes.**
  - Speed comes from the scratch config: your own chat gets `min_interval_s: 1` and `max_per_minute: 20`.
  - The runner waits only as long as that limit needs, counted from when the last message really went out,
    and never before a call it expects to be refused, because nothing is typed then.
  - Every step prints its time, and the summary prints the total.

- **Keep the screen unlocked for the whole run.** A locked screen hides KakaoTalk's windows and menus. The suite
  checks the lock state (`ioreg`, `CGSSessionScreenIsLocked`; on Windows the backend's `locked()`) before it starts
  and before every step. If the screen
  is locked, it stops with `the screen is locked: unlock it and keep it unlocked during the run` instead of failing a
  step. It also stops with a clear message when KakaoTalk is not running or its main window cannot be reached. The CLI
  itself now answers `screen_locked` (retry `wait`) on the chat-list paths, instead of `chat_tab_unavailable`.

- **Your own chat has no "delete for everyone".** `unsend --everyone` there fails with `unsend_unavailable`, so the
  steps unsend with 나에게서만 삭제 (delete for me only) and `--everyone` is not run.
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
  `"<timestamp>.<body>"`), are in `stand_in_watch`.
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

Test these separately from the live suite. Use an allowlisted one-to-one chat with a friend who agreed to help,
sending enabled and no approval dialog. The CLI host needs Accessibility and Screen Recording permission.
Ask them to send a unique line, for example `Meet at three?`. Leave it visible in the chat, put another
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
change the chat. Confirm one message, one reply quoting that line and one check on that same line.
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
- **No `stand_in_*` steps.** The stand-in messages are marked in the macOS reader only, so these steps are skipped
  with that reason.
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

Test this by hand: the live suite skips it. Use an allowlisted room with a friend who agreed to help. Open that room in its own
window (not minimized), bring another app to the front and copy a line of text of your own, so that the clipboard
holds something to compare. In PowerShell, substitute the room's alias for `club`:

```powershell
agent-kakao watch --rooms club --on-signal --ndjson
```

Ask them to send one line to that room, then check five things:

1. The event comes out within 2 to 3 seconds of the message.
2. The app that was in front stays in front, and the clipboard still holds the line you copied.
3. The room keeps its unread badge in the chat list.
4. With a closed room named as well (`--rooms club,other`), stderr reports `room_not_open` for it once and no window
   opens.
5. Ctrl+C ends the watch with exit code 0 and one summary line on stderr.

Note the KakaoTalk and Windows versions with the result. Never put a real room title or message in a report.

## Messages from someone else

`ask`, `wait`, `watch` events, `missed` and `autoreply` react only to messages from others. The suite sends such a
message itself, in your own chat: a text that starts with `[agent-kakao test] stand-in`. The steps `stand_in_ask`,
`stand_in_watch` and `stand_in_autoreply` then run the CLI under test through `tests/live/stand_in.py`, which gives
only those messages a made-up sender.

- **Real:** sending, the chat window, reading it, waiting, the hook, the webhook with its signature, the automatic reply.
- **Made up:** the sender of the marked messages, and a time where KakaoTalk shows none. It shows one time for your
  messages of the same minute, on the last one; between two people each message has its own, so the earlier one gets
  the time of the one below it. So these steps do not show that the sender of a real incoming
  message, or its time, is read correctly.
- Your own messages without the mark must still read as your own. `stand_in_watch` and `stand_in_autoreply` each send
  one that holds the keyword: it must raise no event and get no automatic reply. `stand_in_ask` sends none besides the
  question, which must not count as its own answer.
- `stand_in.py` lives in the tests only. The installed product has no option for it.
- It runs with the Python named on the first line of the CLI's script. A single-file build names none, so the steps
  are skipped with that reason. `packaging/live_gate.py` refuses a macOS report in which one of them was skipped.
- agent-kakao unsends only the message it sent last. A step that sent several puts the record of the one before back
  into the scratch `state.json` after each delete. The product still checks that the last message in the room is that
  one. After a refusal the suite reads the chat and reports its texts that are still there as `LEFT:`.

Not run, because your own chat cannot show it (the coverage matrix lists each with its reason):

- reactions: `react`, except that it is refused;
- `unsend --everyone`;
- the unread badge of a new message;
- a photo or a file sent by someone else;
- `recent` and `digest` over several rooms.
