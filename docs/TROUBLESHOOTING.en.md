# Troubleshooting and platform behavior

[한국어](TROUBLESHOOTING.md) · [Quick start](../README.en.md#quick-start) · [Commands](COMMANDS.md)

[Error codes](#error-codes) · [Limits](#limits) · [How it works](#how-it-works)

## First run

1. Check `data.ok` and `data.checks` in `agent-kakao doctor`. The outer `ok` only says the check ran. If `config` fails, finish [initial setup](INSTALLATION.en.md#initial-setup).
2. Make sure KakaoTalk is signed in and uses the Korean UI. On macOS, the app that runs the command needs the Accessibility permission.
3. Check your aliases with `agent-kakao rooms`.
4. `agent-kakao status` shows the KakaoTalk version, open windows, unconfirmed sends and selftest state. It includes room titles and paths, so remove them before sharing.

For an issue, paste the output of `agent-kakao doctor`. It leaves out room titles and paths.

## Error codes

`error.retry` says whether the same call may be repeated.

- `safe`: nothing was sent; run it again. `focus_failed`, `paste_mismatch`, `clipboard_busy`, `control_not_found`, `empty_transcript`, `search_unavailable`, `chat_tab_unavailable`, `member_list_not_observed`, `folder_reload_not_observed`, `snapshot_changed`.
- `wait`: run it again later. `rate_limited`, `awaiting_reply`, `busy`, `screen_locked`, `kakao_not_responding`.
- `no` (every other code): do not repeat; fix the cause or ask a person.

| Code | Meaning | Do |
|---|---|---|
| `room_not_allowed` | the room is not on the allowlist. From `flush` or `run`, also an alias that names another room than when the message was queued | check the alias. Register a new one with `agent-kakao add <alias> "<exact title>" --read-only` |
| `send_disabled` | sending is off (`"send_enabled": false`, or the room's `"send": false`). Edit, delete, room actions and leaving need it too | a person changes the config |
| `room_not_found` | no room has that title | check the exact title and the sign-in. After you sign in on another PC and come back, the chat list is empty until a message arrives; send one to the room from your phone |
| `room_ambiguous` | several windows have the same title | rename the rooms in KakaoTalk |
| `input_not_empty` | the room's input holds a draft, or a reply bar is open | send or clear the draft, close the bar, run again |
| `rate_limited` | a per-minute limit or the minimum gap was hit | wait |
| `duplicate_send` | the same text went to that room within `duplicate_window_s` (60 s) | check the chat; resend only after the window if you really mean it |
| `circuit_open` | sends in a row could not be confirmed, so sending stopped | check KakaoTalk, then a person runs `agent-kakao reset` |
| `max_sends` | the room's total send limit (`max_sends`) is used up | stop and tell the person. Only a person raises the setting |
| `op_id_conflict` | this `--op-id` was used for another room or text | use a new id only for a truly new send |
| `awaiting_reply` | the room sets `reply_wait_s` and no answer came yet | wait for the answer or the time |
| `busy` | another agent-kakao command (named in the message) held KakaoTalk longer than `lock_wait_s` | wait |
| `bubble_is_reply` | your last message is a reply; edit and delete refuse it because the quoted message could be hit | do it in KakaoTalk |
| `bubble_not_last` | the bubble to edit or delete is not at the bottom (scrolled up, or something new arrived) | scroll the chat to the bottom, run again. For `full`, just run again |
| `bubble_mismatch` | the chat changed since it was read (`reply` / `react`: the count of identical messages differs), or a bubble was not what was expected. Also on Windows `reply` / `react` when the target text appears more than once in the loaded chat | read again, then run |
| `not_agent_message` | agent-kakao did not send the last message | do it by hand |
| `not_own_message` | edit / delete: the room's last message is not yours, or agent-kakao has not sent to this room yet and does not know your name | check the last message. The first time, send one message with agent-kakao, then run again |
| `edit_unverified` | the input box in edit mode did not show the original message; nothing changed | check the window and tell the person |
| `unsend_unavailable` | KakaoTalk does not offer delete for everyone (too old, or your own chat) | delete on this PC only (no `--everyone`), or leave it |
| `message_not_found` | `reply` / `react`: no loaded message fits `--to-text` (and `--sender`, `--date`, `--time`) | `read` shows what is loaded, `history` loads more. Several fits are not an error: they come back as `ambiguous` with `candidates` |
| `reply_unavailable` | the menu has no 답장 (open chats offer 댓글); nothing was sent | do it in KakaoTalk |
| `reply_unverified` | the reply bar did not show the target; nothing was sent | check the window and tell the person; do not repeat as is |
| `react_unavailable` | no enabled 리액션 (your own chat has none), the picker was not identified in time, or it lacks that kind | read the error message |
| `react_not_found` | `--remove`: you have no reaction on that message | check KakaoTalk |
| `react_remove_unavailable` | `--remove`: other people or several kinds are on it, so your chip cannot be told apart | take it off in KakaoTalk |
| `react_unsupported` | this backend cannot react; nothing changed | do it in KakaoTalk |
| `menu_not_found`, `menu_unexpected` | a menu did not open or did not look as expected; nothing was clicked | check light theme and 100% scale. An edit may target a message that is too old. See `AGENT_KAKAO_DEBUG` below |
| `safe_mode` | safe mode (or strict) refuses that command | if needed, a person runs `agent-kakao safe-mode off` in a terminal |
| `tool_not_in_profile` | the MCP server runs a smaller profile (`--tools read` or `send`, or `mcp_tools`) | start it with `--tools all` if the agent needs that tool |
| `leave_cap` | `leave-channels` asked for more rooms than `leave_channels_max`; nothing was left | ask for that many or fewer per run, or raise the setting |
| `experimental` | an experimental command is off (`channels`, `leave --channel`, `leave-channels`) | set `"experimental": true` and watch the screen |
| `kakao_not_responding` | Windows: KakaoTalk did not answer for 15 s; nothing was sent | wait until it responds (or restart it), run again |
| `focus_failed` | another window came to the front; nothing was typed or clicked | close or minimize it, run again |
| `paste_mismatch` | the pasted text differed; nothing was sent | run again |
| `clipboard_has_non_text` | an image or file is on the clipboard | clear it or copy some text, run again |
| `not_approved` | the approve dialog was declined or timed out (2 min) | ask the person again |
| `too_long` | over `max_chars`, signature included | shorten it. It is never split |
| `file_rejected` | KakaoTalk cannot open the file; nothing was sent | convert it or send it by hand |
| `not_a_photo` | `photo`: the last message is not a photo | look with `screenshot` |
| `files_disabled` | the download-folder listing is off (`"files": false`) | set `"files": true` or remove the line |
| `kakao_not_running` | no KakaoTalk main window (`카카오톡` / `KakaoTalk`). A UI language other than Korean or English also gives this | start KakaoTalk and sign in |
| `unsupported_platform` | neither Windows nor macOS | run it with KakaoTalk for Windows or macOS |
| `unsupported_on_macos` | the command is not available on macOS yet | see [Limits](#limits). Do not work around it |
| `click_blocked` | macOS `full` / `photo`: the target was covered or off the window, also after the chat was raised and tried once more; nothing was clicked | uncover the chat window, run again |
| `screen_locked` | the screen is locked or there is no GUI session (macOS: SSH login, login window; Windows: secure desktop); nothing was done | unlock (or use the desktop session), run again |
| `background_unavailable` | `--background-only` cannot work from behind: the room has `approve` on, the chat window is in front or minimized, KakaoTalk is in front on macOS, and so on | fix the reason in the message, or run without `--background-only` |
| `background_unsupported` | this platform has no `--background-only` | run without `--background-only` |
| `signal_unsupported` | `watch --on-signal`: this platform (or this Windows) has no window flash signal; nothing was read | run without `--on-signal` |
| `signal_hook_failed` | `watch --on-signal`, `listen`: could not register with Windows to receive the signal. `watch` ends without reading anything | run again in a desktop session. For `watch`, run without `--on-signal` if it keeps happening |
| `signal_pump_failed` | `watch --on-signal`, `listen`: waiting for the signal failed, so it stopped | run again. For `watch`, run without `--on-signal` if it keeps happening |
| `room_not_open` | the room's window is not open and `auto_open` is off. `watch --on-signal` and `--background-only` never open a room, even with `auto_open` on | keep that room open in its own window |
| `webhook_refused` | `watch --webhook`: plain http to a remote host, or not a URL. `listen --webhook` also refuses credentials in the URL | use an HTTPS URL, or http to this PC (localhost) |
| `no_accessibility` | the app that runs the command lacks Accessibility | turn it on in System Settings → Privacy & Security → Accessibility, then restart the app |
| `no_screen_recording` | macOS `screenshot` / `photo`: no Screen Recording permission | turn it on in System Settings → Privacy & Security → Screen Recording |
| `terminal_required` | `login save`: the terminal cannot hide the password | run it in a private terminal, or pipe two lines to `login save --stdin` |
| `invalid_credentials` | the account or password is empty or has control characters | enter them again |
| `credentials_missing` | no account is saved | first run `agent-kakao login save` in a private terminal |
| `credential_store` | Windows Credential Manager or the macOS keychain could not be reached | check that you run it as the same OS user, then try again |
| `login_cancelled` | stopped by Ctrl+C or closed input | run again if needed |
| `login_unavailable` | no editable account login form was found | open KakaoTalk's account login form, then run again. Use `login wait` to wait for it |
| `login_untrusted` | KakaoTalk's signature could not be verified; nothing was filled | check that it is the official KakaoTalk and sign in by hand |
| `login_changed` | the login form changed while it was being filled | check KakaoTalk, then run again |
| `login_button_unavailable` | the form was filled but no single login button could be identified | finish signing in in KakaoTalk |
| `login_submit_unknown` | the login press could not be confirmed | do not press again; check KakaoTalk |
| `login_failed` | the login form could not be filled | check KakaoTalk and sign in by hand |
| `sent: "unknown"` | the send could not be confirmed | do not resend; see [Send limits and results](SAFETY.en.md#send-limits-and-results) |
| a selftest `warning` in `status` | KakaoTalk changed since the last passing selftest, or it never ran | a person runs `agent-kakao selftest me` and watches it |

For an unknown menu, set `AGENT_KAKAO_DEBUG` to a folder and run again. Screenshots of the menu are saved there for an issue.

```powershell
$env:AGENT_KAKAO_DEBUG = "C:\kakao-debug"
```

## Limits

- **Korean UI.** Dates and times are parsed in Korean format (`2026년 11월 29일`, `오후 2:01`), and drafts are detected by the Korean placeholders. With another UI language, date-based commands find nothing and sends stop with `input_not_empty`.
- **Display (Windows).** Pixel-based commands (edit, delete, room actions, photos) are tuned for the default light theme at 100% scale.
- **Clipboard (Windows).** Reads pass through the clipboard. With clipboard history or sync on, chat text lands there (`doctor` warns). Only plain text is restored.
- **Clipboard (macOS).** Only `send-file` uses it. Plain text is restored, but an image, rich text or files on it are lost, and clipboard managers and Universal Clipboard may record the file reference.
- **Read receipts.** Opening a room marks it read. `unread` and `room` do not open rooms, and `recent` leaves closed rooms closed by default. `channels`, `leave --channel` and `leave-channels` open each channel room. `send --dry-run` still reads the room, opening it if closed.
- **Loaded messages.** `read` sees what the window has loaded (about 10 messages when it opens); `history` loads more. KakaoTalk copies about 500 characters of a long message; `full` opens the rest.
- **Received photos** stay in KakaoTalk's encrypted cache, which is not decrypted. Save them in KakaoTalk; then `files` lists them.
- **Saving a chat (`history_export`, Windows).** Once on, the save dialog's default folder becomes `~/.agent-kakao/saved-chats`. Saved files are deleted after reading, and any left behind are listed in `export_leftover`. `complete` is always `false`.
- **Same titles.** Rooms are matched by exact title. Rename rooms that share one.
- **Channel rooms** do not show up in the chat-list search. Channel commands reach them through the 채널 filter and need `"experimental": true`.
- **Edit and delete** work only under the conditions in [Send limits and results](SAFETY.en.md#send-limits-and-results). "Delete for everyone" is offered by KakaoTalk for about 5 minutes and has not been tested with another person yet.
- **Reply and react** work on macOS and Windows. Windows limits are in [Replies and reactions](EXAMPLES.en.md#replies-and-reactions) (checked on KakaoTalk 26.10.0.5364, Windows 11). A sent reply is never edited or unsent. `react --remove` works only when the who-reacted list shows one kind with one person, you. Open chats may offer 댓글 instead of 답장, and your own chat has no 리액션.
- **macOS.**
  - `leave`, `channels`, `leave --channel` and `leave-channels` return `unsupported_on_macos`. Leave rooms in KakaoTalk itself.
  - `screenshot` and `photo` need the Screen Recording permission for the app that runs the command.
  - `room`: mute toggles both ways, pin only pins. Unpinning is refused (`not_supported`); unpin in KakaoTalk. Read on a room with nothing unread presses nothing and returns `already_read: true`. Read on an unread room and hide are not checked on a real room yet. Your own chat cannot be hidden (`menu_not_found`).
  - Most commands run while KakaoTalk is in the background or on another Space. A chat window that is not focused on another Space cannot be seen, so the room is re-opened from the chat list when needed.
  - The chat list holds only the newest 200 rooms. Open an older room once in KakaoTalk, or pin it. With `room_search` on in the config, KakaoTalk's own room search finds and opens it. KakaoTalk then comes to the front for a few seconds, and the search text is emptied afterwards. The empty search field stays. If a search is already typed in KakaoTalk, it stops with `room_search_active`: clear the search and run again.
  - `full`, `photo` and `send-file` bring KakaoTalk to the front for a moment. If it is on another Space, the screen may switch there and back.
- **Updates.** A KakaoTalk update that changes windows or menus can break it. `status` warns when KakaoTalk changed since the last passing `selftest`.

## How it works

agent-kakao drives the desktop app the way a person would. It has no model inside; your agent decides. The backend rules are in the [backend protocol](BACKEND.md).

### Windows

- **Finding rooms.** Chat windows are found by Win32 window class and exact title. A closed room is opened by typing its title into the chat-list search (`auto_open`).
- **Reading.** Ctrl+A and Ctrl+C are posted to the chat list, which copies `[name] [time] text` lines. They are parsed and merged into a local JSONL log. No focus is needed.
- **Saving a chat (`history_export`).** Ctrl+S opens KakaoTalk's save dialog; the chat is saved to `~/.agent-kakao/saved-chats`, read and deleted at once. The first line must name the room, and the end must continue into what the window shows.
- **Sending.** The text is pasted into the input box with real keys and sent with Enter only when the box matches. The room is read again to confirm.
- **Menus.** Edit, delete, mark read, mute, pin, hide and leave live only in right-click menus that are not in the accessibility tree. Bubbles, chat-list rows and menu items are found by pixels and pressed with the real mouse. The room is checked by exact title before anything changes; anything unrecognised stops the command without a click.
- **Media.** `screenshot` uses PrintWindow; `photo` opens KakaoTalk's photo viewer and captures it. Received files are read from KakaoTalk's download folder.

### On macOS

The Accessibility API does the work. Rooms are found by window title or the chat list, messages are read from the message table, and text is set into the input box and sent with its send button. Every send is read back. Your own messages read with the sender `(나)`, a file as `파일: <name>` and a photo as `사진`. How `send-file`, `full` and `photo` work is in [macOS differences](BACKEND.md#macos-differences); the findings are in [MACOS_NOTES.md](MACOS_NOTES.md).

### What takes the mouse and focus

A lock lets one command drive KakaoTalk at a time. Others wait in line up to `lock_wait_s` (60 s by default), then fail with `busy`.

| Windows | Commands |
|---|---|
| No focus needed (fine while you work) | `read`, `history` (default), `recent`, `missed`, `digest`, `search`, `todos`, `stats`, `export`, `style`, `files`, `screenshot`, `status` |
| Takes the mouse or focus for seconds | `send` (~0.5 s), `send-file`, `edit` and `unsend` (~2 s), `reply`, `react`, `full`, `photo`, `room`, `unread`, `leave`, `history` with `history_export`, opening a closed room |
| Takes it for minutes (run when the PC is idle) | `channels`, `leave-channels`, leaving with `--full-backup` |

- Leave the mouse and keyboard alone while these run. Typing during `send` stops it.
- On Windows, `reply` and `react` use the mouse and keyboard for up to tens of seconds. Their limits are in [Replies and reactions](EXAMPLES.en.md#replies-and-reactions) ([details](BACKEND.md#windows-reply-and-react)).
- On macOS, `reply` and `react --type` use Accessibility actions only. If a menu does not open, KakaoTalk is brought to the front once and the menu tried again.
- On macOS, `full`, `photo` and `react --remove` bring KakaoTalk to the front and click once with the real mouse. Keys typed meanwhile land in the chat's input box.
