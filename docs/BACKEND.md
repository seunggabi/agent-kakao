# Backend protocol

A backend drives one KakaoTalk app on one OS. `Bridge` (policy) and `cli.py` reach it only through the methods below, through `bridge.win`. `agent_kakao.backends.pick()` returns the backend for `sys.platform`:

| Platform | Backend | State |
|---|---|---|
| `win32` | `backends/windows.py`, class `Win32` | done |
| `darwin` | `backends/macos.py`, class `MacOS` | reading, sending, editing, deleting, opening and closing a room, chat-list actions, unread rooms and screenshots; the rest raises `unsupported_on_macos` (see "macOS differences" below and [#5](https://github.com/seunggabi/agent-kakao/issues/5)) |
| anything else | none | `unsupported_platform` |

The backend knows nothing of allowlists, limits, approvals or logs. `tests/modules_check.py` fails when `bridge` or `cli` uses a private member (`win._x`) or a backend imports `bridge` or `cli`.

## Rules every method keeps

- Errors are `KakaoError(code, detail)`. The codes are part of the contract: agents branch on them.
- Fail closed. When the backend cannot prove what is on screen (wrong window, menu, dialog, focus), it stops and raises before the click or key that would act. Errors raised partway through an action say what did not happen ("nothing sent", "nothing deleted").
- A draft the person is typing is never touched: anything that types first checks the input box (`input_not_empty`).
- The clipboard is restored after use. If it holds something other than text, the call stops with `clipboard_has_non_text` before touching it.
- Focus and the mouse go back where they were.
- A leave stops at KakaoTalk's own confirmation unless `auto` is passed. Nothing in the backend ever answers the approve dialog.
- A handle (`hwnd`) is whatever the backend uses for a chat window. `Bridge` only gets it from `chat_windows` or `open_room` and passes it back unchanged.

## App and windows

| Method | Returns | Errors |
|---|---|---|
| `kakao_exe()` | path of the running KakaoTalk program, or `None` when it is not running | none |
| `kakao_version()` | its file version such as `26.10.0.5364`, or `None` | none |
| `locked()` | `True` while the session is locked, when keys cannot reach the app; on macOS also while the session is switched out, login has not finished, or there is no GUI session | none |
| `chat_windows()` | `{title: [hwnd, ...]}` for open chat windows; the main window is not listed | none |
| `open_room(title)` | hwnd of the chat window whose title is exactly `title` | `kakao_not_running`, `chat_tab_unavailable`, `search_unavailable`, `focus_failed`, `room_not_found`; on macOS also `room_ambiguous`, `menu_not_found`, `menu_unexpected`, `room_search_active` |
| `close_window(hwnd, wait=0.0)` | nothing; with `wait`, blocks up to that many seconds until the window is gone | none |
| `attention()` | Windows only, optional and experimental: a context manager. Inside it, `wait(seconds)` waits up to that long and returns the hwnds, as `chat_windows()` gives them, of KakaoTalk windows whose taskbar button flashed, or `[]` once that long has passed (never sooner: `Bridge.watch` counts an empty wait as all of its time) | entering: `signal_unsupported`, `signal_hook_failed`; `wait`: `signal_pump_failed` |

`open_room` searches the chat list and opens the match, which marks its messages read. A row with another title is closed again. It never walks the whole list.

`attention` is what `Bridge.watch` waits on when `on_signal` is set; for a backend without it `Bridge` raises `signal_unsupported` before anything is read. Waiting sends nothing to KakaoTalk and does not use the clipboard. What it registers with Windows is in "Windows: arrival signals" below.

`cli status` and `cli doctor` use `chat_windows`, `kakao_version` and `kakao_exe`; `status` reports any `KakaoError` from them as `windows_error` instead of failing.

## Reading

| Method | Returns | Errors |
|---|---|---|
| `read_raw(hwnd)` | the chat's loaded text as KakaoTalk copies it (`[name] [time] text` lines, parsed by `messages.parse`) | `control_not_found`, `clipboard_busy`, `clipboard_has_non_text`, `empty_transcript` |
| `read_all(hwnd)` | the same, after scrolling up until nothing older loads | as `read_raw` |
| `export_all(hwnd, folder)` | Windows only, optional (`Bridge.history` uses it when `history_export` is on and the backend has it): the same, from KakaoTalk's own save of the chat (Ctrl+S), after a `<title> 님과 카카오톡 대화` header line. It is saved to a new `agent-kakao-export-<hex>.txt` in `folder` and deleted once read; nothing else in `folder` is touched. Only a save dialog the chat window owns and this call opened is used; the progress window the save leaves only gets `WM_CLOSE`. Sets `last_load = {"stop_reason": "exported"}` | `control_not_found`, `input_not_empty`, `focus_failed`, `screen_locked`, `save_dialog_not_found`, `save_dialog_unexpected`, `export_timeout`, `export_unreadable` |
| `open_full(hwnd)` | the full text of the lowest bubble's "view all" (전체보기) viewer, `\n` line ends | `focus_failed`, `bubble_not_found`, `viewer_not_found`, plus `read_raw`'s; on macOS also `click_blocked`, `screen_locked`, `empty_transcript` |
| `newest_photo(hwnd)` | `(width, height, bgra_bytes)`: a capture of the newest photo in KakaoTalk's viewer, which is closed again | `control_not_found`, `focus_failed`, `bubble_not_found`, `viewer_not_found`; on macOS `(width, height, png_bytes)`, plus `bubble_not_found` when the last row is not a photo, `click_blocked`, `screen_locked`, `no_screen_recording`, `capture_failed` |
| `unread_rooms(limit=8)` | `{"rooms", "channels", "other_rows", "unnamed", "filter_reset"}` from the 안읽음 filter; no room is opened or marked read; macOS reads the 안읽음 folder, switched to and back, and adds `left_out`, the unread rooms left out by `limit` | `kakao_not_running`, `chat_tab_unavailable`, `search_unavailable`, `focus_failed`, `chips_not_found`, `menu_not_found`, `menu_unexpected`, `dialog_not_found`, `folder_not_restored` (macOS) |
| `channel_rooms(limit=5)` | `[{"title", "kind": "channel", "messages", "promotional", "promotional_share", "senders", "last"}, ...]` for rooms in the 채널 filter (`messages` is a count, `last` the newest parsed message), read by opening them (marks them read); the filter goes back to 전체 | `kakao_not_running`, `chat_tab_unavailable`, `search_unavailable`, `focus_failed`, `chips_not_found`, `menu_not_found`, `menu_unexpected`, plus `read_raw`'s |

## Sending and changing messages

| Method | Returns | Errors |
|---|---|---|
| `check_input(hwnd)` | the input box (backend-specific); raises if it holds a draft | `control_not_found`, `input_not_empty` |
| `send_text(hwnd, text)` | nothing | `control_not_found`, `input_not_empty`, `clipboard_busy`, `clipboard_has_non_text`, `focus_failed`, `paste_mismatch` |
| `send_file(hwnd, path)` | nothing | `control_not_found`, `input_not_empty`, `focus_failed`, `picker_not_found`, `picker_unexpected`, `file_dialog_not_found`, `file_rejected`; on macOS also `clipboard_busy`, `clipboard_has_non_text`, `invalid_args` |
| `reply_text(hwnd, target, text)` | nothing | `reply_unavailable`, `reply_unverified`, `bubble_mismatch`, `bubble_not_found`, `menu_not_found`, `menu_unexpected`, `input_not_empty`, `control_not_found`, `focus_failed`, `paste_mismatch`, `invalid_args`, `screen_locked` |
| `react(hwnd, target, kind)` | `{"verified": bool}`, from the message's who-reacted list (or, removing on Windows, the reaction strip going away); `kind` is a key of `REACTIONS`, or `None` to take yours off | `react_unavailable`, `react_not_found`, `react_remove_unavailable`, `bubble_mismatch`, `bubble_not_found`, `menu_not_found`, `menu_unexpected`, `input_not_empty`, `control_not_found`, `focus_failed`, `invalid_args`, `screen_locked` |
| `edit_last(hwnd, original, text)` | nothing | `input_not_empty`, `control_not_found`, `focus_failed`, `bubble_not_found`, `bubble_is_reply`, `bubble_not_last`, `menu_not_found`, `menu_unexpected`, `edit_unverified`, `paste_mismatch`, clipboard errors |
| `unsend_last(hwnd, everyone, expected)` | nothing | `input_not_empty`, `focus_failed`, `bubble_not_found`, `bubble_is_reply`, `bubble_not_last`, `bubble_mismatch`, `menu_not_found`, `menu_unexpected`, `unsend_unavailable`, clipboard errors |

Safety contract, which `Bridge` relies on to count sends and stop duplicates:

- `send_text` puts `text` in the input box, reads the box back, and presses Enter only when it matches exactly and the chat window is in front. Otherwise it empties the box and raises `paste_mismatch`. After Enter it never raises: a failure restoring the clipboard is swallowed, because an error would invite a resend. So an error means nothing was sent, and a return means Enter was pressed (not that the message arrived; `Bridge` confirms that by reading the chat).
- `send_file` raises before the final Enter on KakaoTalk's "send N files" dialog, and only for a picker or dialog opened by this call for this chat window. A file KakaoTalk refuses closes the dialog and raises `file_rejected`.
- `reply_text` and `react` take a `target` of `{date, time, sender, text, nth, of}`: the `nth` of `of` loaded messages with that sender, date and text. `time` is left out of the match on purpose (a hovered row reads another time, #53). When the count is no longer `of`, the chat changed since `Bridge` read it, and the call raises `bubble_mismatch` instead of acting on a neighbour. `Bridge` finds the target from `--to-text`, `--sender`, `--date` and `--time` and handles `message_not_found` and the `ambiguous` candidates itself; the backend never guesses.
- `reply_text` presses 전송 only while the reply bar still previews the target and the box holds exactly `text`; every failure before it leaves reply mode (닫기; Escape on Windows) and raises `reply_unverified`, `paste_mismatch` or `input_not_empty`. After 전송 it never raises, as with `send_text`. A sent reply is never edited or unsent (`bubble_is_reply`). Windows cannot read the bar's quote (it is drawn); it pins the target before instead, as described under "Windows: reply and react" below.
- `react` adds a reaction through the menu's 리액션 and the picker's button for `kind`. `REACTIONS` is the tuple of kinds a backend accepts (`heart`, `like`, `check`, `smile`, `wow`, `sad` on macOS and Windows; a backend without reactions has `()`, and `Bridge` answers `react_unsupported`). `kind=None` takes yours off, which is a real mouse click on the reaction chip and is done only when the who-reacted list shows one kind with one person, you; otherwise `react_remove_unavailable`.
- `edit_last` acts on the lowest own bubble only (`bubble_not_last` when the chat is scrolled up or something is below it). It checks that edit mode put exactly `original` in the input box (`edit_unverified`), then the new text (`paste_mismatch`), before Enter. After Enter it never raises.
- `unsend_last` copies the lowest own bubble and deletes it only when the copy matches `expected` (`messages.same_text`), else `bubble_mismatch`. `everyone=True` raises `unsend_unavailable` when KakaoTalk no longer offers delete for everyone.

## Chat-list actions and leaving

| Method | Returns | Errors |
|---|---|---|
| `list_action(title, action, confirm=None, auto=False)` | `{"room", "action", "kind", "backup"?, "left"? or "note"?}` | `not_approved`, `kakao_not_running`, `chat_tab_unavailable`, `search_unavailable`, `focus_failed`, `menu_not_found`, `menu_unexpected`, `not_supported`, `room_not_found`; on macOS also `room_ambiguous`, `control_not_found`, `invalid_args` and `unsupported_on_macos` (leave) |
| `leave_channel(title, confirm, limit=10, auto=False)` | `{"room", "action": "leave", "kind": "channel", "backup", "left"? or "note"?}` | `not_approved`, `kakao_not_running`, `chat_tab_unavailable`, `search_unavailable`, `focus_failed`, `chips_not_found`, `menu_not_found`, `menu_unexpected`, `room_not_found` |
| `leave_channels(wanted=None, keep=(), limit=30)` | `{"left", "failed", "backups", "kept", "filter_restored"}` | `kakao_not_running`, `chat_tab_unavailable`, `search_unavailable`, `focus_failed`, `chips_not_found`, `menu_not_found`, `menu_unexpected` |
| `leave_old_channels(cutoff, keep=(), limit=40, unknown="stop", preview=False)` | `{"left", "failed", "kept", "stopped", "filter_restored"}`; with `preview`, `{"would_leave", ...}` and nothing is left | as `leave_channels`, but only while setting up the filter; later errors end the pass with `stopped: "error:<code>"` |

- `action` is `read`, `mute`, `pin`, `hide` or `leave`. `not_supported` when the room's menu has no such item, or it is a channel room (those go through `leave_channel`).
- `confirm(kind)` is called before any menu opens, with `kind` `"room"` or `"channel"`; a false answer raises `not_approved` and nothing is clicked. `Bridge` passes one that asks the person.
- Leave clicks the menu item and stops at KakaoTalk's own confirmation, returning a `note`. Only with `auto=True` does it confirm there too and return `left`.
- `leave_channels` and `leave_old_channels` stop at the first failure. `leave_old_channels` goes oldest first from the bottom of the 채널 filter and stops at the first room newer than `cutoff` (a `datetime`); a room whose date cannot be read stops it, or is kept with `unknown="keep"`.

Two attributes, set by `Bridge` before a leave:

- `backup`: `None` or `backup(title, raw_text) -> saved path`, called right before a room is left. The result is returned as `backup`. A room that cannot be copied is backed up as empty text rather than failing the leave.
- `full_backup`: when true, the backup uses `read_all` instead of `read_raw`.

## Approve dialog

`agent_kakao.backends.approve_dialog(title, text) -> bool` asks the person at the computer before a send or change when a room sets `approve`. Only a click on Yes returns `True`; No, closing or the 120 s timeout return `False`. On macOS a dialog that cannot be shown also returns `False`. Text starting with `[` (such as `[edit]`, `[leave ...]`, `[file] name`) asks "Do this?", other text "Send this message?".

- Windows: `MessageBoxTimeoutW`, topmost, No as the default button (`backends.windows.approve_dialog`).
- macOS: `osascript` `display dialog` with No as the default button, giving up after 120 s. The chat-derived text is passed as an argument to the script, never put into its source.

## macOS differences

- Wherever the Windows backend would raise `chat_tab_unavailable` because the chat list cannot be reached, the macOS backend raises `screen_locked` instead when `locked()` is true (a locked screen, or no GUI session): KakaoTalk's windows and menus cannot be reached then, and nothing was done. The guarded clicks of `full` and `photo` refuse with `screen_locked` too.
- Any Windows call that waits for a KakaoTalk window's answer raises `kakao_not_responding` after 15 s without one; calls in a dialog or a cleanup only stop waiting, and the result is checked instead. It is never raised after the Enter that sends.
- Wherever the Windows backend would raise `focus_failed`, it raises `screen_locked` instead when `locked()` is true (the session is locked, or the secure desktop is up): no window can take the foreground then, and nothing was sent or changed. A lock check that itself fails leaves the error `focus_failed`.
- Creating `MacOS` raises `kakao_not_running` (not running, or signed out) or `no_accessibility`; `doctor` gets its macOS checks from `backends.health()`, which works without a backend.
- A handle is a `ChatWindow` (the window's AX element and its title when handed out). Every call first checks the window still has that title and still looks like a chat window, else `control_not_found`. Anything that presses or types also stops with `control_not_found` while a sheet sits on the window or a KakaoTalk window is modal (`AXModal`, or subrole `AXDialog`/`AXSystemDialog`); reading goes ahead, and `read_all` then presses no gap. Before any irreversible press the input box must still hold exactly the text this call set; it is emptied on failure only when it still holds what this call put there.
- `full` (`open_full`) and `photo` (`newest_photo`) bring KakaoTalk to the front for a moment and post one guarded click on the cut message's view-all strip, or one double click on the last photo, through `backends/macinput.py` (it refuses unless the hit-test lands on the target). When the hit-test refuses, nothing was clicked: the chat is brought to the front and raised again, the window list is read again, and the click is tried once more before `click_blocked`. The window that opens is identified by shape (the full-text dialog, or the photo viewer), read or captured, closed with its own close button, and the front goes back; a window not identified is never closed. `send-file` uses the pasteboard (`backends/macboard.py`, which puts the file there with `NSPasteboard writeObjects:` and an `NSURL`, and reads it back) and the front. Everything else is AX attributes and actions, with no keys, mouse or pasteboard; `open_room` uses the chat-list row menu's `채팅방 열기`.
- `room_search` is an optional backend attribute: `Bridge` sets it from the config before `open_room`. When it is on and a full chat list (200 rooms) lacks the room, `open_room` brings KakaoTalk to the front, focuses the room search with `편집 > 찾기`, sets the title and opens the one exact match from its row menu. It types only while that field is the window's only one, has the focus and reads as empty. Afterwards, also on errors, it empties the field if it still holds the title and gives the front back. `room_search_active` means a person's search is typed there, the field could not be read, or the title could not be emptied. `background_only` never opens a room, so it never searches.
- `send_file` brings KakaoTalk to the front for a moment (`편집 > 붙여넣기` is disabled in the background): it puts the file on the pasteboard, sets `AXFrontmost`, raises the chat window, focuses the input, presses `붙여넣기`, and checks the `파일 전송` sheet on the chat window (one row with exactly this file name, `취소`, `1개 전송`). It then puts the pasteboard's plain text back and gives the front back to the app that had it, before pressing `1개 전송`; after that press nothing raises. Only the plain-text flavour is kept: a pasteboard holding any flavour that is not text (an image, a copied file), even next to text, stops it with `clipboard_has_non_text`, as on Windows. Before the press, every failure leaves the pasteboard text and the front app restored, its own sheet cancelled and the input as found; a surface that is not the send sheet is left open, unclicked, with `file_rejected`.
- `list_action` toggles mute both ways and pins; unpinning is refused with `not_supported`, because the item gains a submenu on a pinned room and no longer answers a press. It reports the state read back from the row (`muted`, `pinned`, `unread`, `hidden`). `read` on a room whose row shows no unread count and whose `읽음 처리` item is disabled presses nothing, cancels the menu and returns `unread: 0, already_read: true`; if the row shows an unread count by then, it raises `menu_not_found`. A disabled item next to an unread count still fails with `menu_not_found`. Nothing after the item press raises (a retried mute would toggle back): when the state cannot be read back the result carries `"note": "pressed; ..."` and no state key. `leave` raises `unsupported_on_macos` before anything is asked, opened, backed up or clicked: what `채팅방 나가기` asks is unverified, so leaving is done in KakaoTalk. `unread_rooms` reads `안읽음 N` from the loaded rows from the 안읽음 folder (shown for a moment, then switched back) or, without it, from the list under whatever filter is showing. A row `macos.channel_row()` calls a channel would be counted in `channels` and left out, as on Windows; no channel marker has been seen in the AX tree yet, so it answers None, nothing is hidden, `channels` is 0 and `channelsDetected` is false. `folder_rooms` follows the same rule (`channels`, `channelsDetected`).
- `reply_text` and `react(kind)` use Accessibility actions only: no mouse, no keys. When a message's menu does not open (the chat window is covered or not settled), KakaoTalk is brought to the front with that chat raised, the menu is tried once more, and the front is given back. `react(kind=None)` always brings KakaoTalk to the front for a moment and posts one guarded click through `backends/macinput.py`, then gives the front back at once.
- `unsend_last(everyone=False)` goes through selection mode: ticks only that message, presses `확인`, and presses `삭제` only when the sheet reads exactly as expected; otherwise it backs out with `취소`.
- Transcripts are built from the message table. Own messages read as sender `(나)`, and the backend's `own_sender` attribute tells `Bridge` so, instead of `Bridge` learning its name from the first send. An incoming name equal to `(나)` or `(알 수 없음)` reads with ` (상대)` after it. A body line after the first that would parse as a header or a date line starts with U+2060, which `messages.same_text` ignores. An incoming sender is the name after the 프로필 button on the first message of their run, carried over to the following nameless messages (and over own messages) until a date line, a gap or another profile row; with none loaded, or for a message whose side cannot be told (own means right gap at most 30 px and left gap over 70 px, incoming means left gap 50-70 px or a 프로필 button), it is `(알 수 없음)`. A reply reads its last text area (the quote comes first). Photos and emoticons read as `사진`. `수정됨` is not part of the text.
- `edit_last` and `unsend_last` also raise `bubble_mismatch` when your last message's text is not the expected one; `unsend_last` raises `unsend_unavailable` when `모두에게서 삭제` is missing or disabled.
- An optional `window_capture(hwnd)` is used by `screenshot` when a backend has it. It returns `(width, height, pixels)`, where pixels are raw BGRA or a finished PNG. On macOS the window server captures the window by number (`screencapture -l`), which also works on another Space; without the Screen Recording grant it raises `no_screen_recording`.

## Windows

### Windows: reply and react

Checked on KakaoTalk 26.10.0.5364, Windows 11 Pro 10.0.26300, in 나와의 채팅 (reply) and an open chat (react). Not seen yet: an ordinary 1:1 or group room's menus.

What KakaoTalk shows, and what can be read:

- The message list is owner-drawn: no text and no rows through Win32 or UI Automation. A message's right-click menu is a top-level `EVA_Menu` window with a size but no items; its labels are drawn.
  - Your own chat, own message: 답장, 공유, ChatGPT │ 공지, 게시글로 작성 │ 태그, 복사, 수정, 삭제▶ │ #검색 │ 대화 캡처. No 리액션.
  - Open chat, someone else's message: 댓글, 리액션, 공유, 나에게, ChatGPT │ 공지 │ 복사, 삭제▶ │ 가리기 │ #검색 │ 대화 캡처. 댓글 instead of 답장.
  - Off a message's row (far left of a row, a date line) the list opens a one-item menu (전체 선택, 32 px tall) instead.
- Hovering a message shows small buttons beside it: ↳ (답장 or 댓글) and a bookmark in your own chat, ↳ and a reaction button in an open chat.
- **Right-click on a message's row selects that message**; Escape closes the menu and `Ctrl+C` posted to the list then copies only that message's text (a reply's body, without its quote). A left click selects nothing. Arrow keys only scroll.
- **Reply mode**: 답장 puts a bar over the input (`나에게 답장` or `<name>에게 답장`, the quoted text, an X). The input box moves right (its left edge goes from 14 to 34 px past the list's) and the list's bottom rises (522 -> 469 in a 640 px window), typed text or not; an empty box reads `답장 메시지 입력`. The quote is drawn: Windows OCR misread it at 1-3x and read it right only at 4x. One Escape leaves reply mode and keeps typed text; Escape with nothing open closes the chat window.
- **Picker**: 리액션 opens a separate `EVA_Window` owned by the chat window, holding a search `Edit` and a grid: `최근 사용` (once used), then `기본`, whose first row is heart, thumbs up, check, smile, wow, sad (the macOS order). There are no tooltips, and the search mixes in emoticons, so a kind is picked by its column. Escape closes it.
- **A message with reactions** gains a strip under it: one pill per kind (emoji and count), then an add button and a who-reacted button. The who-reacted button opens another owned `EVA_Window`: `리액션`, one tab per kind, `N명`, then one row per person, yours with a dark `나` badge beside the avatar. All of it is drawn. Clicking your own chip took your reaction off and the strip went away.

How the backend uses it (`reply_text`, `react`):

- Neither starts while the input holds a draft or a reply bar is open (`input_not_empty`).
- The chat is copied again (`Ctrl+A`, `Ctrl+C`): the count for `nth`/`of` must still be `of` (`bubble_mismatch`), and **the target's text must appear once in the whole loaded chat, whoever sent it**, because a copied row carries only text. A repeated text is refused with `bubble_mismatch` rather than told apart by position.
- From the newest message up (End, then PageUp, at most `SCAN_PAGES` = 6 pages), bubbles are found by colour (`ui.bubbles`), and each is read back with right-click beside it (where its time is drawn), Escape and `Ctrl+C`. A menu under 100 px tall is the list's own menu and is ignored, so an older selection is never copied. Not found: `bubble_not_found`.
- The list must look exactly as when the row was copied before the menu is opened on that same spot, and the same again after the labels were read; else `bubble_mismatch` with the menu closed.
- Menu labels are read with Windows OCR at 4x (`backends/ocr.py`). The item is the one line holding `답장`, or `액션` for 리액션 (its 리 is often misread). No such line: `reply_unavailable` (an open chat offers 댓글) or `react_unavailable` (your own chat has no 리액션).
- `reply_text` presses Enter only after reply mode shows (moved input and the `답장 메시지 입력` placeholder) and the pasted box reads exactly `text` with the chat in front. Every failure before it presses one Escape only while reply mode shows, empties the box when it holds this call's text, and raises `reply_unverified` or `paste_mismatch`.
- `react(kind)` clicks 리액션, waits for the picker (an owned window with an `Edit`), finds the 기본 row by the red-yellow-blue of its first three cells below any 최근 사용 row (`ui.picker_row`), and clicks the kind's column. It finds the message again and reads the who-reacted list: `verified` is true when your badge is there.
- `react(None)` reads the strip (`ui.reaction_chips`) and the who-reacted list (`ui.who_reacted`), and clicks the one chip only when the strip has one kind and the list one person, you; otherwise `react_remove_unavailable`, or `react_not_found` with no strip or no badge of yours. `verified` is true when the strip is gone afterwards.
- `edit_last` and `unsend_last` raise `bubble_is_reply` when the lowest own bubble holds a line a shade darker than itself across its width, which is the line under a reply's quote (a long message's preview has one too and is refused the same way).

### Windows: background-only (#92)

Checked on KakaoTalk 26.10.0.5364, Windows 11 Pro, with a browser in front, in 나와의 채팅 (send, reply) and a two-person chat (react): the foreground window never changed. Background mode never calls `SetCursorPos` or `mouse_event`.

- `WM_SETTEXT` fills the input box but a posted Enter then only adds a line. `EM_REPLACESEL` into the empty box counts as typing: a posted `WM_KEYDOWN`/`WM_KEYUP` Enter then sends it. Lines go in as `\r`.
- A posted right-click on the list opens the same `EVA_Menu` as a real one, without taking the front, but KakaoTalk places it where the real cursor is. `PrintWindow` reads the list, the menu, the picker and the who-reacted list while other windows cover them. Posted left clicks on a menu item, the picker and the strip work like real ones; a posted Escape to the input box leaves reply mode, but with no reply bar it closes the chat window, so `Posted` never posts it then.
- `background_chat(title, guard)` pins the one open chat window that is neither minimized nor in front (`room_not_open`, `room_ambiguous`, `background_unavailable`, `screen_locked`) and swaps the screen for `Posted`: grabs crop a `PrintWindow` capture of the topmost KakaoTalk window holding the area, clicks go to the deepest control under the point, and keys go to an open menu or popup of the chat, else the input box while the reply bar shows, never the chat window (Escape closes it). Every click and Enter first rechecks the pinned window, the lock and the configuration. If KakaoTalk took the front anyway, it is handed back; failing that sets `background_restore_failed`.
- The pixel offsets are for 100% display scale and the default theme; elsewhere the checks fail and nothing is clicked.

### Windows: arrival signals (#117)

Measured on KakaoTalk 26.10.0.5364, Windows 11 Pro 10.0.26300, twice: with two chat windows open behind another app, and during an hour of `watch --on-signal` on one room. No window text was recorded: only classes, sizes, handles and times.

- Idle KakaoTalk sends nothing: no WinEvent and no shell hook message in 22 minutes.
- A message to a room that is not open flashes the main window's taskbar button (15 arrivals). A message to a room that is open but not in front flashes that room's own window and not the main one (5 arrivals, one of them with the window minimized). The alert window shows in both cases.
- Neither flash comes with a WinEvent on the window that flashes, nor on anything inside a chat window. For the chat window this was checked with a hook on every event of the KakaoTalk process, which did report the same window being opened and minimized (4 arrivals, 7 messages). Only the alert window sends events, and they do not say which room it is about. So the hook of `backends/winsignals.py` cannot tell which room to read.
- One arrival flashes 11 times, about 1.06 s apart. A further message during that time extends the run without a break.
- `read_raw` on the flashing room 1.5 to 2.2 s after its first flash had the new message, left the foreground window as it was, and left the room's unread badge in the chat list (5 arrivals). A minimized chat window is copied as it is, without being restored (30 reads).
- `attention()` (`backends/winflash.py`) registers one message-only window of this process with `RegisterShellHookWindow`. That registration is desktop-wide: Windows then sends it `SHELLHOOK` notifications (a code and a window handle) about every app's top-level windows. The flash is a posted message and a message-only window gets it, so there is no window procedure of ours: it comes out of `GetMessageW`. Only `HSHELL_FLASH` (`0x8006`) is used, and only for a window of a verified `KakaoTalk.exe` (the check `winsignals` has, asked again on every wait). Other codes are dropped unseen, and a flash of another app's window is dropped after one look at the process that owns it. No window text, class or size is read. This is not the per-process hook that `listen` uses, which stays as it is.
- The window has a thread of its own that only takes its messages, because one notification is a question and not a posted message: whenever any window on the desktop is minimized or restored, Windows asks every registered window in turn (`HSHELL_GETMINRECT`) and waits for the answer. When the window was on the thread that also reads rooms and runs `--hook` commands, Windows spent 101 to 115 ms on it whenever that thread was busy (16 of 16), and the windows registered after it were asked that much later. On its own thread it takes less than 1 ms (60 of 60), also while that other thread is busy, since the window class answers inside `GetMessageW` without Python. A posted notification brings the thread out, and it needs a turn of Python to go back in: asked at that very moment, it took 8 to 22 ms next to running Python code (8 of 8) and 103 to 115 ms, as before, next to one call that kept Python's lock all the while (8 of 8). Measured with windows of our own; nothing was sent to KakaoTalk.
- A flash that arrives while the caller reads a room or runs a hook is kept, each window once and 256 at most, and comes out at the next `wait`. However the signal thread ends, the next `wait` raises (`signal_pump_failed`, or `KeyboardInterrupt` when something asked that thread to quit): it never waits for a signal that can no longer come.
- Microsoft documents `RegisterShellHookWindow` as "not intended for general use" and says it "may be altered or unavailable in subsequent versions of Windows". When the window cannot be registered, entering `attention()` raises `signal_hook_failed`; when user32 lacks the functions, `signal_unsupported`. Nothing falls back to polling.
- A flash is a hint that a window is worth reading, not evidence of a message: KakaoTalk also flashes when Windows keeps it from taking the front.
- Signals can be absent. What one sends from the phone flashes nothing and shows no alert (9 messages), and once the chat list changed 6 times in 80 s with neither (probably a conversation on the phone). So `Bridge.watch` keeps a slow backup read.
- Not measured: a message while the room's window is in front, a muted room, Windows 10, Wine.

Findings about KakaoTalk for Mac that the macOS backend builds on are in [MACOS_NOTES.md](MACOS_NOTES.md).
