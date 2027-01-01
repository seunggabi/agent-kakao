# Room and agent configuration

[한국어](CONFIGURATION.md) · [Quick start](../README.en.md#quick-start) · [Commands](COMMANDS.md)

[Aliases](#aliases) · [Any room](#any-room) · [Settings](#settings) · [MCP](#mcp) · [CLI only](#cli-only)

> **Check permissions first.** On a new setup, pressing Enter at the sending and any-room prompts of `init` allows sending to unregistered chats by exact title. Check `send_enabled`, `read_any` and `send_any` with `agent-kakao doctor`. [Read-only answers per prompt](../README.en.md#2-choose-permissions)

## Aliases

Register an alias and the KakaoTalk chat window title. The title must match exactly.

```bash
agent-kakao add me "My Name"
agent-kakao add family "Family" --read-only
agent-kakao rooms
agent-kakao remove family
```

- A room added with `add` can send. With `--read-only`, sends, edits and deletes are refused with `send_disabled`.
- Running `add` again on an existing alias rewrites it. Without `--read-only`, `send` becomes `true` and per-room keys such as `approve` are dropped.
- An alias you already used cannot go to another room, not even after `remove` (`invalid_args`). Pick another alias for the new room. When the room only has a new name in KakaoTalk, run `agent-kakao add <alias> "<new title>" --renamed` to keep its log. Messages queued before that are not sent: `flush` reports them as `room_not_allowed`. Editing the title in `config.json` by hand skips this check.
- Aliases whose log files would have the same name, such as `a/b` and `a_b` or `Fam` and `fam`, cannot be registered together (`invalid_args`).
- Your own chat is a safe place to try sending.

## Any room

Instead of registering rooms one by one, you can let the agent use any chat by its exact title. Put the chat title where the alias goes.

```bash
agent-kakao allow-any
agent-kakao read "Family" -n 20
```

| Command | Effect |
|---|---|
| `allow-any` | Read any room (`read_any`). Sending only to allowlisted rooms with `send` on |
| `allow-any --send` | Also send to any room (`send_any`). `send_enabled: false` and the limits still apply |
| `allow-any --off` | Back to the allowlist |

With any room open, the agent reads every chat's text, including group chats where anyone can write instructions. With sending open too, a misread title or a prompt injection can reach any chat. Keep the rooms you send to on the allowlist.

Safe mode (`safe-mode on`, `strict`, `off`, `status`), which blocks kinds of actions, is described in [Safe mode](SAFETY.en.md#safe-mode).

## Settings

The file is `%USERPROFILE%\.agent-kakao\config.json` on Windows and `~/.agent-kakao/config.json` on macOS. Set `AGENT_KAKAO_HOME` to move it.

This example **enables sending**. The family chat asks for confirmation before each send and limits a message to 300 characters.

```json
{
  "send_enabled": true,
  "files": true,
  "keywords": ["회의", "마감"],
  "defaults": {"max_per_minute": 10, "min_interval_s": 3},
  "rooms": {
    "me": {"title": "My Name", "send": true},
    "family": {"title": "Family", "send": true, "approve": true, "max_chars": 300}
  }
}
```

How the settings combine:

- Sending needs both the global `send_enabled` and the room's `send`.
- The defaults in the table apply when a key is **absent**. `init` may write different values.
- Room values override `defaults`, which override the table.
- "Global" keys go at the top level. "Per room" keys go in `defaults` or in a room.
- Setting a limit to `null` turns that check off.

| Setting | Scope | Default | What it controls |
|---|---|---|---|
| `send_enabled` | global | `true` | Switch for all sends, edits, deletes, room changes and leaving. `false` refuses them whatever the room says |
| `files` | global | `true` | Allow `files` and `ocr` on the download folder. It holds files from every room, so set `false` to keep agents out |
| `read_any` | global | `false` | Read any chat by exact title. Enabling `send_any` also allows reading |
| `send_any` | global | `false` | Send to any chat by exact title (`send_enabled` is also needed) |
| `safe_mode` | global | `false` | `true` refuses edits, deletes, leaving and more, and holds scheduled messages. `"strict"` also refuses regular sends. See [Safe mode](SAFETY.en.md#safe-mode) |
| `mcp_tools` | global | `all` | MCP tool profile: `read`, `send` or `all`. `agent-kakao mcp --tools` overrides it |
| `leave_channels_max` | global | none | `leave-channels` leaves at most this many rooms per run. More is refused with `leave_cap` |
| `experimental` | global | `false` | Allow chip-driven commands (`channels`, `leave --channel`, `leave-channels`) that can misfire |
| `history_export` | global | `false` | On Windows, `history` reads the whole chat with KakaoTalk's own "save chat" (Ctrl+S in the chat window) instead of scrolling. See [Limits](TROUBLESHOOTING.en.md#limits) |
| `room_search` | global | `false` | On macOS, find a room that is not in the chat list (the newest 200 rooms) with KakaoTalk's own room search and open it. KakaoTalk comes to the front for a moment. See [Limits](TROUBLESHOOTING.en.md#limits) |
| `keywords` | global | none | Words that `digest` and `missed` count and `watch` looks for |
| `mention_names` | global | none | Names `autoreply --mention` answers to, besides your own name in the room |
| `download_dir` | global | Windows `Documents\카카오톡 받은 파일`, macOS `~/Downloads` | Where KakaoTalk saves files. The macOS folder also holds other apps' downloads, so without `download_dir` only its top level is listed. The Windows folder and a folder you set include subfolders |
| `download_top_only` | global | `false` | `true` lists a broad `download_dir` (home, `~/Downloads`, `~/Documents` or a folder above them, such as a drive root) at its top level only (`files`, `ocr`) |
| `send` | per room | `true` | Send to this room. `false` makes it read only. `add` writes `true`, `add --read-only` writes `false`. `"send": false` in `defaults` makes every room without the key read only |
| `approve` | per room | `false` | A Yes/No dialog on this PC before each send (nothing is sent after 2 minutes) |
| `signature` | per room | none | A line added under messages the tool sends |
| `queue_when_locked` | per room | `true` | While the computer is locked, queue sends. `run` or `flush` sends them later |
| `max_per_minute` | per room | 10 | Sends per minute, across all rooms |
| `min_interval_s` | per room | 3 | Minimum gap in seconds between sends to one room |
| `max_sends` | per room | none | Total sends allowed to a room |
| `max_chars` | per room | 1000 | Message length limit, signature included |
| `duplicate_window_s` | per room | 60 | Refuse the same text to the same room within this many seconds |
| `max_unconfirmed` | per room | 2 | Stop all sending after this many unconfirmed sends in a row |
| `autoreply_max_per_hour` | per room | none | `autoreply` sends at most this many replies to a room per hour. More are skipped (`autoreply_cap`) |
| `keep_messages` | per room | all | Messages kept in the local log |
| `reply_wait_s` | per room | none | Block the next send until the other side answers or this many seconds pass. Also the default wait for `ask` and `wait` |
| `poll_s` | per room | 2 | How often in seconds `ask` and `wait` read the room again |
| `auto_open` | per room | `true` | Open a closed allowlisted room by searching the chat list |
| `lock_wait_s` | `defaults` only | 60 | Seconds a command waits in line while another one uses KakaoTalk, then `busy` |

### Upgrading from 1.1.0 or earlier

- Values you wrote are kept. When the key is absent, `send_enabled`, `files` and a room's `send` count as on, so write `false` to keep them off.
- Rooms added earlier without `--send` are stored with `"send": false` and stay read only.
- After switching to `strict`, restart any running agent-kakao process (`mcp`, `run`, `watch`). A 1.1.0 process reads `"strict"` as plain on and may save it as `true`, lowering the level.

## MCP

Client setup is in [Connect an AI agent](../README.en.md#connect-an-ai-agent) in the README. `agent-kakao mcp` starts a stdio MCP server. Each command is one tool, such as `kakao_read` or `kakao_send`, and returns the same JSON as the CLI. The [command reference](COMMANDS.md) lists every tool name.

### Tool profiles

With only `["mcp"]` and no `mcp_tools` in the configuration, the server exposes **every tool**. Room and sending settings apply on top of the exposed tools.

| Profile | Tools | `tools/list` |
|---|---|---|
| `read` | `skills`, `status`, `doctor`, `rooms`, `folders`, `members`, `read`, `history`, `full`, `recent`, `missed`, `unread`, `search`, `digest`, `todos`, `stats`, `safe_mode` (17) | about 9.6 KB |
| `send` | `read` plus `send`, `send_result`, `ask`, `wait`, `queue`, `cancel` (23) | about 12.2 KB |
| `all` (default) | every MCP tool (37, including `reply` and `react`) | about 22.4 KB |

- Set it in the client's `args`, for example `"--tools", "read"`.
- `"mcp_tools": "read"` in config.json applies to every client. `--tools` wins over it.
- Calling a tool outside the profile returns the error `tool_not_in_profile` (`retry: no`).

### uvx and raw calls

Without an install, uvx fetches the package from PyPI. This example exposes every tool.

```json
{ "mcpServers": { "agent-kakao": { "command": "uvx", "args": ["agent-kakao", "mcp"] } } }
```

To see the protocol, make a raw call.

```powershell
'{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"kakao_read","arguments":{"alias":"me","n":5}}}' | agent-kakao mcp
```

## CLI only

These commands are left out of MCP on purpose. An agent on MCP cannot widen its own access, run programs, or leave rooms on its own.

| Command | Why it is CLI only |
|---|---|
| `init`, `add`, `remove`, `allow-any` | They change the allowlist and settings |
| `safe-mode off` | An agent cannot widen its own scope. `kakao_safe_mode` refuses `off` |
| `reset` | It lets sending resume after unconfirmed sends. A person checks KakaoTalk first |
| `watch --hook`, `--webhook`, `--ndjson`, `autoreply` | They run a command for each message or send it elsewhere. `kakao_watch` has no hook or webhook |
| `flush`, `run` | They send queued messages unattended. Start them yourself or from Task Scheduler |
| `leave`, `channels`, `leave-channels` | Leaving cannot be undone and filter chip clicks can misfire, so a person watches the screen |
| `selftest` | It sends, edits and deletes a real message. A person watches it |
| `self-update` | It runs pip |
| `open-windows` | A quick shell check. `kakao_status` reports the same windows |
| `mcp` | It is the server itself |

MCP limits do not apply to an agent with shell or file access ([Room access](SAFETY.en.md#room-access)).
