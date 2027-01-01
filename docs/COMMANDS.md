# Command reference

Generated from the CLI by `python -m agent_kakao.reference`. Do not edit by hand.

Commands print one JSON envelope, except `listen`: sanitized NDJSON events go to stdout and status, errors and a final summary go to stderr. **MCP** shows the tool name when the command is also an MCP tool; CLI-only commands change the allowlist, run commands, or need a person watching.

## Read and understand

| Command | MCP | What it does |
|---|---|---|
| `status` | `kakao_status` | platform, config path, send switch, open chat windows |
| `rooms` | `kakao_rooms` | allowlisted rooms and whether their windows are open; --folder: a chat-list folder's rooms (macOS) |
| `folders` | `kakao_folders` | chat-list folders with unread counts and which one shows (macOS; no folder is switched) |
| `members` | `kakao_members` | a group room's members: name, isSelf, role (owner/staff), from its 대화상대 list (macOS) |
| `read` | `kakao_read` | read a room and save new messages to its log |
| `history` | `kakao_history` | scroll up to load the whole history into the log |
| `full` | `kakao_full` | full text of the room's last message when KakaoTalk cut it at ~500 characters (전체보기) |
| `recent` | `kakao_recent` | messages from the last N minutes in open allowlisted rooms (or the rooms named) |
| `missed` | `kakao_missed` | what others wrote since your last message or the last catch-up, per room |
| `unread` | `kakao_unread` | names of rooms with unread messages, without opening them (nothing is marked read) |
| `search` | `kakao_search` | search saved logs for text, with context (no KakaoTalk access) |
| `digest` | `kakao_digest` | per-room overview to summarize: counts, senders, links, keyword hits, advertising flag |
| `todos` | `kakao_todos` | promises, deadlines, requests and dated events found in the logs |
| `stats` | `kakao_stats` | message counts by room, sender, date and hour from the logs |
| `export` | `kakao_export` | write a room's log for a date range to Markdown or JSONL |
| `style` | `kakao_style` | how you write in a room (length, endings, laughs, emoji, examples) from your own messages |
| `screenshot` | `kakao_screenshot` | save a PNG of the room's chat window (photos, emoticons) and print its path |
| `photo` | `kakao_photo` | save the room's newest photo as a PNG through KakaoTalk's photo viewer and print its path |
| `ocr` | `kakao_ocr` | text recognized in a saved screenshot or photo (Korean and English), line by line |
| `files` | `kakao_files` | list files KakaoTalk saved to its download folder (off when config sets files: false) |
| `open-windows` | CLI only | titles of chat windows open right now |

### status

```text
agent-kakao status
```

### rooms

```text
agent-kakao rooms [--folder FOLDER] [--offline]
```

- `--folder`: a chat-list folder by name, e.g. 안읽음 (see folders); macOS only
- `--offline`: read the allowlist without contacting KakaoTalk; open is null; incompatible with folder

### folders

```text
agent-kakao folders
```

### members

```text
agent-kakao members <alias>
```

- `alias`: room alias from the allowlist, or an exact chat title when read_any is on

### read

```text
agent-kakao read <alias> [-n N] [--offset OFFSET] [--snapshot SNAPSHOT] [--with-quotes]
```

- `alias`: room alias from the allowlist, or an exact chat title when read_any is on
- `-n`: how many recent messages to return (default 30)
- `--offset`: skip this many of the newest loaded messages (paging; needs --snapshot)
- `--snapshot`: the snapshot id from the first page; a changed room is snapshot_changed
- `--with-quotes`: recognize replies' quotes from a window capture (macOS, Screen Recording; OCR, may be inaccurate)

### history

```text
agent-kakao history <alias>
```

- `alias`: room alias from the allowlist, or an exact chat title when read_any is on

### full

```text
agent-kakao full <alias>
```

- `alias`: room alias from the allowlist, or an exact chat title when read_any is on

### recent

```text
agent-kakao recent [--minutes MINUTES] [--rooms ROOMS] [--open]
```

- `--minutes`: how far back (default 60)
- `--rooms`: comma-separated aliases or titles; default: open allowlisted rooms
- `--open`: also open closed rooms (marks their messages read)

### missed

```text
agent-kakao missed [--room ROOM] [--peek] [--all]
```

- `--room`: only this alias; default: every room with a log
- `--peek`: do not move the catch-up point
- `--all`: return up to 2000 messages per room instead of the newest 100

### unread

```text
agent-kakao unread [-n N] [--folder FOLDER]
```

- `-n`: how many rows to check (default 8, at most 15; with --folder: rooms to return, at most 300)
- `--folder`: a chat-list folder by name, e.g. 안읽음 (see folders); macOS only

### search

```text
agent-kakao search <query> [--room ROOM] [--context CONTEXT] [--rank]
```

- `query`: text to find (case-insensitive)
- `--room`: only this room's log (its alias)
- `--context`: messages before and after each hit (default 2)
- `--rank`: order by relevance (BM25) instead of time; finds partial word matches

### digest

```text
agent-kakao digest [--minutes MINUTES]
```

- `--minutes`: only messages from the last N minutes (default: the whole log)

### todos

```text
agent-kakao todos [--room ROOM] [--days DAYS] [--ics]
```

- `--room`: only this alias
- `--days`: how far back (default 14)
- `--ics`: also write the dated ones to an .ics file for calendars

### stats

```text
agent-kakao stats [--room ROOM]
```

- `--room`: only this alias

### export

```text
agent-kakao export <alias> [--from FROM] [--to TO] [--format FORMAT]
```

- `alias`: room alias from the allowlist, or an exact chat title when read_any is on
- `--from`: first day, YYYY-MM-DD (default: from the start of the log)
- `--to`: last day, YYYY-MM-DD, included (default: to the end of the log)
- `--format`: md (default) or jsonl

### style

```text
agent-kakao style <alias>
```

- `alias`: room alias from the allowlist, or an exact chat title when read_any is on

### screenshot

```text
agent-kakao screenshot <alias> [--ocr]
```

- `alias`: room alias from the allowlist, or an exact chat title when read_any is on
- `--ocr`: also recognize the text in the saved image (Korean and English)

### photo

```text
agent-kakao photo <alias> [--ocr]
```

- `alias`: room alias from the allowlist, or an exact chat title when read_any is on
- `--ocr`: also recognize the text in the saved image (Korean and English)

### ocr

```text
agent-kakao ocr <path>
```

- `path`: image path from screenshot, photo or files

### files

```text
agent-kakao files [-n N] [--kind KIND]
```

- `-n`: how many files (default 20)
- `--kind`: only this kind

### open-windows

```text
agent-kakao open-windows
```

## Send and change

| Command | MCP | What it does |
|---|---|---|
| `send` | `kakao_send` | send one message to a room that allows sending |
| `send-result` | `kakao_send_result` | what happened to a send with this --op-id (checks the room again if unknown) |
| `send-file` | `kakao_send_file` | send one file or image to a room that allows sending |
| `ask` | `kakao_ask` | send one message, then wait for the reply |
| `wait` | `kakao_wait` | wait until someone else writes in the room |
| `reply` | `kakao_reply` | send one message as a reply (인용 답장) to the message --to-text names |
| `react` | `kakao_react` | put a reaction (공감) on the message --to-text names, or take yours off with --remove |
| `edit` | `kakao_edit` | edit your last message in the room (KakaoTalk allows about 24 hours) |
| `unsend` | `kakao_unsend` | delete your last message in the room (--everyone: for everyone, within about 5 minutes) |
| `schedule` | `kakao_schedule` | send a message at a set time (YYYY-MM-DDTHH:MM); `run` delivers it |
| `queue` | `kakao_queue` | queued and scheduled messages |
| `cancel` | `kakao_cancel` | cancel a queued or scheduled message by id |
| `flush` | CLI only | send queued and due scheduled messages now (if the PC is unlocked) |
| `run` | CLI only | keep sending queued and scheduled messages; --once for Task Scheduler |

### send

```text
agent-kakao send <alias> [text] [--dry-run] [--op-id OP_ID] [--stdin] [--background-only]
```

- `alias`: room alias from the allowlist, or an exact chat title when read_any is on
- `text`: message text
- `--dry-run`: show the room, last speaker and last 3 messages; send nothing (it still reads the room, opening it if closed)
- `--op-id`: an id of your choice; the same id never sends twice (see send-result)
- `--stdin`: read the message text from stdin, keeping it out of process arguments
- `--background-only`: CLI only: use an already open, allowlisted chat without activating KakaoTalk or opening a room

### send-result

```text
agent-kakao send-result <op_id>
```

- `op_id`: the op_id given to send

### send-file

```text
agent-kakao send-file <alias> <path>
```

- `alias`: room alias from the allowlist, or an exact chat title when read_any is on
- `path`: local file path

### ask

```text
agent-kakao ask <alias> [text] [--timeout TIMEOUT] [--stdin]
```

- `alias`: room alias from the allowlist, or an exact chat title when read_any is on
- `text`: message text
- `--timeout`: seconds to wait (default reply_wait_s or 60)
- `--stdin`: read the message text from stdin, keeping it out of process arguments

### wait

```text
agent-kakao wait <alias> [--timeout TIMEOUT]
```

- `alias`: room alias from the allowlist, or an exact chat title when read_any is on
- `--timeout`: seconds to wait (default reply_wait_s or 60)

### reply

```text
agent-kakao reply <alias> [text] [--to-text TO_TEXT] [--sender SENDER] [--date DATE] [--time TIME] [--dry-run] [--stdin] [--background-only]
```

- `alias`: room alias from the allowlist, or an exact chat title when read_any is on
- `text`: message text
- `--to-text`: text of the message it is about: the whole text, or a part only one loaded message has
- `--sender`: only a message from this sender (the name as `read` shows it)
- `--date`: only a message of this day, e.g. 2026-12-13 or 2026년 12월 13일
- `--time`: only a message of this minute, e.g. 오후 2:01 or 14:01
- `--dry-run`: show the message it would reply to and the text; send nothing
- `--stdin`: read the message text from stdin, keeping it out of process arguments
- `--background-only`: CLI only: use an already open, allowlisted chat without activating KakaoTalk or opening a room

### react

```text
agent-kakao react <alias> [--to-text TO_TEXT] [--sender SENDER] [--date DATE] [--time TIME] [--type TYPE] [--remove] [--background-only]
```

- `alias`: room alias from the allowlist, or an exact chat title when read_any is on
- `--to-text`: text of the message it is about: the whole text, or a part only one loaded message has
- `--sender`: only a message from this sender (the name as `read` shows it)
- `--date`: only a message of this day, e.g. 2026-12-13 or 2026년 12월 13일
- `--time`: only a message of this minute, e.g. 오후 2:01 or 14:01
- `--type`: the reaction: heart 사랑, like 엄지척, check 체크, smile 웃음, wow 놀라움, sad 슬픔
- `--remove`: take your reaction off instead
- `--background-only`: CLI only: use an already open, allowlisted chat without activating KakaoTalk or opening a room (not with --remove)

### edit

```text
agent-kakao edit <alias> [text] [--stdin]
```

- `alias`: room alias from the allowlist, or an exact chat title when read_any is on
- `text`: message text
- `--stdin`: read the message text from stdin, keeping it out of process arguments

### unsend

```text
agent-kakao unsend <alias> [--everyone]
```

- `alias`: room alias from the allowlist, or an exact chat title when read_any is on
- `--everyone`: delete for everyone, not only on this PC

### schedule

```text
agent-kakao schedule <alias> [text] [--at AT] [--stdin]
```

- `alias`: room alias from the allowlist, or an exact chat title when read_any is on
- `text`: message text
- `--at`: local time, not in the past (one minute of grace), no UTC offset, e.g. 2026-11-30T09:00
- `--stdin`: read the message text from stdin, keeping it out of process arguments

### queue

```text
agent-kakao queue
```

### cancel

```text
agent-kakao cancel <id>
```

- `id`: id from queue or schedule

### flush

```text
agent-kakao flush
```

### run

```text
agent-kakao run [--interval INTERVAL] [--once]
```

## Automate

| Command | MCP | What it does |
|---|---|---|
| `listen` | CLI only | passively observe popup signals; NDJSON events on stdout, diagnostics on stderr (CLI only) |
| `watch` | `kakao_watch` | watch rooms for new messages or keywords; prints one JSON line per event and can run a hook |
| `autoreply` | CLI only | answer matching messages with a hook's reply (approval on by default) |

### listen

```text
agent-kakao listen [--source SOURCE] [--duration DURATION] [--webhook WEBHOOK]
```

- `--source`: native event source; auto uses X11 on Linux or Win32 on Windows
- `--duration`: positive seconds to listen; omit to run until Ctrl-C or TERM
- `--webhook`: explicitly POST sanitized events to HTTPS, or HTTP on loopback; optional signing uses AGENT_KAKAO_WEBHOOK_SECRET; queue and retries are bounded

### watch

```text
agent-kakao watch [--rooms ROOMS] [--keywords KEYWORDS] [--interval INTERVAL] [--duration DURATION] [--since-last] [--cursor CURSOR] [--hook HOOK] [--ndjson] [--webhook WEBHOOK] [--webhook-secret WEBHOOK_SECRET] [--on-signal]
```

- `--rooms`: comma-separated aliases or titles; default: open allowlisted rooms
- `--keywords`: comma-separated words; default: the config's keywords, else every message
- `--interval`: seconds between polls (default 15, at least 5)
- `--duration`: seconds to watch (CLI default: until stopped; MCP default 60)
- `--since-last`: start where the last --since-last watch of each room stopped, so a restart reports what came in meanwhile once (default: from now on)
- `--cursor`: name of the --since-last cursor (implies it), one per consumer, so two feeds on a room (e.g. other keywords) never skip each other's messages
- `--hook`: command to run per event; it gets the event JSON on stdin
- `--ndjson`: stdout gets only events, one flat JSON object per line; diagnostics and the final envelope go to stderr
- `--webhook`: POST each event as JSON to this URL (https, or http to localhost/127.0.0.1 only); with --since-last the cursor moves only past delivered events
- `--webhook-secret`: sign each POST: X-Agent-Kakao-Signature is sha256=<hex HMAC-SHA256 of "<X-Agent-Kakao-Timestamp>.<body>">; env AGENT_KAKAO_WEBHOOK_SECRET keeps it out of the process list
- `--on-signal`: experimental, Windows, CLI only: wait without touching KakaoTalk or the clipboard and read a room only when its own open window flashes on the taskbar; never opens a room (auto_open is ignored); --interval becomes the backup read interval (default 60, at least 5)

### autoreply

```text
agent-kakao autoreply [--rooms ROOMS] [--hook HOOK] [--keywords KEYWORDS] [--mention] [--all] [--every EVERY] [--no-approve] [--interval INTERVAL] [--duration DURATION]
```

- `--rooms`: comma-separated aliases to answer in
- `--hook`: command that gets the event JSON on stdin and prints the reply
- `--keywords`: comma-separated words that trigger a reply
- `--mention`: reply when someone writes @your-name
- `--all`: reply to every message from others (no keyword needed)
- `--every`: at most one reply per room in this many seconds
- `--no-approve`: send without the approval dialog (the room's own approve still applies)

## Organize rooms

| Command | MCP | What it does |
|---|---|---|
| `room` | `kakao_room` | mark read, mute/unmute, pin/unpin or hide a room from the chat list without opening it |
| `leave` | CLI only | leave a room (asks for approval every time; cannot be undone) |
| `channels` | CLI only | list channel (business) rooms and how much of each is advertising (opens them, marking them read) |
| `leave-channels` | CLI only | leave many channel rooms in one pass, no dialogs (experimental) |

### room

```text
agent-kakao room <alias> <action>
```

- `alias`: room alias from the allowlist, or an exact chat title when read_any is on
- `action`: what to do

### leave

```text
agent-kakao leave <alias> [--channel] [--yes] [--full-backup]
```

- `alias`: room alias, or with --channel the exact channel title from `channels`
- `--channel`: a channel (business) room, found through the 채널 filter
- `--yes`: no approval dialog, and press KakaoTalk's own 나가기 confirmation too
- `--full-backup`: save the room's whole history before leaving (slower)

### channels

```text
agent-kakao channels [-n N]
```

- `-n`: how many rooms (default 5, at most 10)

### leave-channels

```text
agent-kakao leave-channels [--only ONLY] [--keep KEEP] [--max MAX] [--older-than OLDER_THAN] [--unknown UNKNOWN] [--preview] [--full-backup]
```

- `--only`: comma-separated channel titles to leave; default: every channel not kept
- `--keep`: comma-separated channel titles to keep, e.g. banks
- `--max`: rows to check at most (default 30, or leave_channels_max when set)
- `--older-than`: only rooms whose newest message is older than this many days (oldest first)
- `--unknown`: with --older-than, a room whose date cannot be read (card-only channels): stop, keep it, or leave it
- `--preview`: with --older-than, list what would be left and leave nothing
- `--full-backup`: save each room's whole history before leaving (slower)

## Set up and health

| Command | MCP | What it does |
|---|---|---|
| `init` | CLI only | interactive first-run setup |
| `login` | CLI only | manage local KakaoTalk autofill |
| `add` | CLI only | allow a room (exact window title); only the user should do this |
| `remove` | CLI only | remove a room from the allowlist |
| `allow-any` | CLI only | let any room be used by its exact title (read only unless --send) |
| `safe-mode` | `kakao_safe_mode` | refuse edit, unsend, send-file, schedule, autoreply, leave, leave-channels and selftest (on, strict: also every send, off or status) |
| `doctor` | `kakao_doctor` | health checks safe to paste in a bug report (no room titles or paths) |
| `selftest` | CLI only | send, read, edit and delete one test message in your own chat to check this KakaoTalk version |
| `reset` | CLI only | allow sending again after unconfirmed sends stopped it (check KakaoTalk first) |
| `self-update` | CLI only | upgrade agent-kakao to the latest GitHub release with pip (Homebrew installs: brew upgrade agent-kakao) |
| `skills` | `kakao_skills` | print a usage guide for agents: skills get <name> | skills list |
| `mcp` | CLI only | serve the commands as MCP tools over stdio |

### init

```text
agent-kakao init
```

### login

```text
agent-kakao login <action> [--submit] [--stdin]
```

- `action`: save from terminal prompts (the password stays hidden), fill now, wait for a login form and fill once, or forget
- `--submit`: with fill or wait, press Login once. Another PC may be signed out
- `--stdin`: with save, read the account from the first line of stdin and the password from the second, instead of asking in a terminal

### add

```text
agent-kakao add <alias> <title> [--read-only] [--send] [--renamed]
```

- `--read-only`: read only: never send to this room (default: sending allowed)
- `--send`: accepted for compatibility; sending is already the default
- `--renamed`: the alias's room has a new title in KakaoTalk: keep its log

### remove

```text
agent-kakao remove <alias>
```

### allow-any

```text
agent-kakao allow-any [--send] [--off]
```

- `--send`: also allow sending to any room (unless send_enabled is false)
- `--off`: back to allowlisted rooms only

### safe-mode

```text
agent-kakao safe-mode <action>
```

- `action`: on, strict, off (CLI only) or status

### doctor

```text
agent-kakao doctor
```

### selftest

```text
agent-kakao selftest <alias>
```

- `alias`: room alias from the allowlist, or an exact chat title when read_any is on

### reset

```text
agent-kakao reset
```

### self-update

```text
agent-kakao self-update
```

### skills

```text
agent-kakao skills <action> [name]
```

### mcp

```text
agent-kakao mcp [--tools TOOLS]
```

- `--tools`: tool profile: read (17 read-only tools), send (read plus send, ask, wait, queue), or all (default, or config mcp_tools)
