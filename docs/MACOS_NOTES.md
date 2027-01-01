# macOS notes

Findings for the macOS backend (issue #5), so later work does not redo them. Checked on KakaoTalk for Mac 26.10.0,
macOS 27.2 (Apple silicon), Python 3.15.

This file records structure and roles only. No room names, senders or message text belong here.

## Status

| area | state |
|---|---|
| App identity, signature, sandbox | checked, below |
| Dependency choice | decided: `ctypes`, below |
| Lock, approval dialog, screen-lock detection | checked, below |
| Main window, chat list rows, menu bar | checked, below |
| Chat window: messages, input box, send, edit, delete | checked on a real room, and through the CLI, below |
| Opening a room, incoming messages, the chat-list row menu, screenshots | checked on real rooms, below |
| Attachments (`send-file`), the photo viewer (`photo`), the full-text window (`full`) | built, below |
| Text recognition (`--ocr`, `ocr`) through Vision | checked on a rendered image, below |
| Leaving a room, channels, notifications | **not built**: see "Still to inspect" |

Inspecting the app shows real room names and previews, so it needs the account owner's go-ahead.

## App identity

- Bundle id: `com.kakao.KakaoTalkMac`. Path: `/Applications/KakaoTalk.app`. Universal binary (x86_64, arm64).
- Version: `CFBundleShortVersionString` in `Contents/Info.plist` (`26.10.0`).
- Distributed through the Mac App Store. `Contents/_MASReceipt` exists and `spctl -a -vv` reports
  `source=Mac App Store`.
- Signature (`codesign -dv --verbose=4`):
  - `Identifier=com.kakao.KakaoTalkMac`
  - `TeamIdentifier=L75WVXX68A`
  - `Authority=Apple Mac OS Application Signing`, then Apple Worldwide Developer Relations, then Apple Root CA.

  The issue expected the authority to name Kakao Corp. It does not: App Store builds are re-signed by Apple, so the
  authority chain is Apple's. `doctor` should check the bundle identifier, the team identifier `L75WVXX68A` and that
  `spctl` accepts the app, not an authority string. A build downloaded outside the App Store, if one exists, would
  carry a `Developer ID Application: ...` authority; that case is unverified.

## Sandbox

The app is sandboxed (`com.apple.security.app-sandbox`), with a container at
`~/Library/Containers/com.kakao.KakaoTalkMac`. Relevant entitlements:

- `files.downloads.read-write`: the app can write to `~/Downloads` without asking. The sandboxed app's own Downloads
  folder links to `~/Downloads` (26.10.0), so `files` and `ocr` use `~/Downloads` when `download_dir` is not set.
  This was inferred from that link, not from watching a save. Because the folder also holds other apps' downloads,
  only its top level is read; a folder set in `download_dir` keeps its subfolders; with the opt-in `download_top_only`, a
  broad one (home, Downloads, Documents or above) is read at its top level only.
- `files.user-selected.read-write` and `files.bookmarks.app-scope`: any other save folder goes through a picker.
- `application-groups`: a shared group container exists. Do not read it or the app container. They hold the local
  database, which is out of scope (see [Responsible use](../README.en.md#responsible-use)).

## Dependency choice: ctypes, no new dependency

Both options work. The backend starts on `ctypes` so the package stays stdlib-only.

- `ctypes` against `ApplicationServices` and `CoreFoundation` was proven on Finder: `AXIsProcessTrusted`,
  `AXUIElementCreateApplication`, `AXUIElementCopyAttributeValue`, CFString create and read, CFArray iteration and
  `CFRelease` all work.
  - Set `argtypes` and `restype` on every function. The default `int` return truncates pointers on arm64.
  - `kAXErrorNoValue` (-25212) is a normal answer for a missing attribute, not a failure.
  - Every `Copy` or `Create` result must be released.
- AXValue structs (point, size, rect, range) convert in `ctypes` too. The wrapper is `agent_kakao/backends/ax.py`,
  tested by `tests/ax_check.py` without needing the Accessibility grant.
- `pyobjc-framework-ApplicationServices` and `pyobjc-framework-Quartz` 13.1 install from universal2 wheels on Python
  3.11, 3.14 and 3.15, with no source build. They add four packages and about 9 MB. Keep this as a fallback
  (`agent-kakao[macos]`) if AXValue structs or CoreGraphics events become painful in `ctypes`.

## Platform helpers

- **Lock**: `fcntl.flock(LOCK_EX | LOCK_NB)` on `ui.lock`. Checked across two processes: the second gets `busy` while
  the first holds it and acquires it after release.
  Waiters line up first come, first served: each takes a ticket file in `ui.queue` (kept locked while it waits) and
  only the oldest live ticket may take `ui.lock`; a ticket whose process died is unlocked and removed by the next waiter.
- **Approval dialog**: `osascript` with `display dialog`, default button No, `giving up after 120`. The text goes in
  as an `argv` item, never into the script source, because it comes from chats. Giving up, an error or a timeout all
  mean not approved.
- **Screen lock**: `CGSessionCopyCurrentDictionary()` from CoreGraphics returns the session dictionary through
  `ctypes`. The key `CGSSessionScreenIsLocked` is absent while unlocked. `locked()` counts the session as locked when
  there is no dictionary (no GUI session, such as a login over SSH), when that key is set, when
  `kCGSSessionOnConsoleKey` is false (another user switched in) or when `kCGSessionLoginDoneKey` is false. When the
  chat list cannot be reached and `locked()` is true, the error is `screen_locked` (retry `wait`), not
  `chat_tab_unavailable`.
- **Permissions**: `AXIsProcessTrusted()` reports the Accessibility grant of the process that hosts Python (the
  terminal, or the MCP client). Screen Recording is a separate grant, needed only for `screenshot` and `photo`.

## Accessibility tree

Read with the Accessibility API, no clicks. Names below are what AX reports (`AXIdentifier`, `AXDescription`,
`AXValue`); identifiers of the form `_NS:123` are generated by AppKit and change between builds, so never match on them.

### App and windows

- The app's localized name is `카카오톡`; the process is `KakaoTalk`. Find it by bundle id, not by name.
- The main window has `AXIdentifier = "Main Window"`. Its title is `로그인` when signed out and `카카오톡` when
  signed in, so a signed-out app can be told apart without reading anything else.
- **Spaces.** While KakaoTalk sits on another Space (for example, the person works in a full-screen app), the app
  element's `AXWindows` and `AXChildren` list no windows at all. `AXMainWindow` and `AXFocusedWindow` still return
  the window, and everything inside it reads normally. So a window that is neither main nor focused cannot be found
  from another Space through public AX calls. The `창` menu has one item per open window; pressing one makes that
  window the focused one, which is the way to reach it.
- Closing the main window leaves the app running with no window. `창` → `채팅` (AXPress on the menu item) brings the
  main window back on the chat tab without activating the app.

### Main window, signed in

- Sidebar buttons carry stable identifiers: `friends`, `chatrooms`, `more`. The total unread count is a static text
  next to `chatrooms`. Further buttons are named `알림`, `설정`, `채팅방 추가`, `검색`.
- The chat list is `AXScrollArea` → `AXTable` → `AXRow` → one `AXCell`. A cell holds, in order:
  1. a button named `프로필`
  2. a static text with the room title (your own chat reads `나와의 채팅, <your name>`)
  3. a static text with the time or date, then flags: `, 핀 설정됨`
  4. a scroll area with one read-only text field: the last-message preview (a file shows as `파일: <name>`,
     the same wording as on Windows)
- The row's description joins these: `<title> [<N>명] <time>[, 알림 끄기][, 핀 설정됨]`, with `오픈채팅, ` in front
  for open chats. So mute and pin state are readable as text, with no pixels. About one row in fifteen had no
  description at all; read the cell's children instead of trusting the row.
- A row has no actions. Its `AXSelected` is settable, and so is the table's `AXSelectedRows`. The cell offers only
  `AXShowMenu`; `AXPress` on it fails with `kAXErrorAttributeUnsupported`. A room is opened from the row's menu: see
  "Chat list row menu, and opening a room".
- Most main-window buttons (`friends`, `chatrooms`, `more`, `알림`, `설정`, `채팅방 추가`, `검색`) expose **no** AX
  actions. They are custom views that only take mouse clicks. Use the `창` menu items instead where one exists.
- A second scroll area holds an `AXList` titled `채팅방 폴더`: the folder bar (confirmed live on 26.10.0). Its one child
  is an `AXList` (subrole `AXSectionList`) with one `AXGroup` per folder, whose static text reads `전체 폴더`,
  `안읽음 폴더`, `<name> 폴더`, and per kakaotalk-ax `<name> 폴더, 새로운 메시지 N개` when the folder has unread
  messages. A last group holds the `채팅방 폴더 관리` button. The groups expose no actions (`AXUIElementCopyActionNames`
  fails), but the outer list's `AXSelectedChildren` is settable: setting it to `[group]` switches the folder at once,
  and the chat-list table reloads in place (same table element). Setting it back restores the previous folder.
  Selecting the `ChatGPT` folder leaves `AXSelectedChildren` empty: it is not a plain room folder. `backends/maclists.py`
  waits for the selection and a visible reload (row count and first titles), reads, and always switches back.
- Live, the 전체 row of your own chat read `<name>`, `어제` with no `나와의 채팅, ` prefix on one account; a row's labels
  may also include `N명` (member count) and `안읽음 N`.
- `AXShowMenu` on a cell returns at once when it is called from another process's AX client in the background. One
  early try, with KakaoTalk in front, did not return within 5 s and the app answered nothing for a few seconds:
  a menu that is being tracked on screen blocks. Keep a messaging timeout on every call.
- On screen the list has folder chips (`전체`, `안읽음 N`, the person's own folders, an add button): the folder bar above.

### Chat window

Everything below works while KakaoTalk is in the background or on another Space, with no clipboard, key or mouse.

- The window title is the room title. Its close button is the standard `AXCloseButton` (press).
- Header: buttons described `프로필`, `검색`, `보이스톡`, `페이스톡`, `메뉴` (none has an AX action), a static text with the
  title, and a button whose description is the member count.
- **Member list** (from kakaotalk-ax; not yet seen live here, no group window was open): in group rooms that button
  is titled `대화상대 N명` with description `N`. `AXPress` opens an `AXPopover` under the button holding a search field
  and one table: a row per member, its cell's first static text the name, images described `badge me` (you),
  `badge openchat king` (방장, 팀장) or `badge openchat staff` (부방장), then an empty spacer row. `AXCancel` on the
  popover closes it. The press is ignored for about 0.5 s after the list closed, and the button toggles, so look for
  the popover before each re-press. 1:1 rooms and your own chat have no such button. Reading skips popovers, so an
  open list never passes for the message table.
- Messages: `AXScrollArea` → `AXTable` → `AXRow` → `AXCell`. A cell is one of:
  - **date line**: one button whose description is `2026년 6월 19일 금요일`, the format `parse()` already reads
  - **gap**: one button described `지난 대화 보기` with a press action. It marks history that is not loaded
  - **message**: an `AXTextArea` whose value is the full body (line breaks kept), then optional static texts:
    `수정됨` after an edit, and the time, `오전 9:03` or `오전 9:03, 안읽음 1`. Messages in the same minute share one
    time; only the last carries it. The cell and the text area offer `AXShowMenu`
  - **deleted message**: a text area with the placeholder body and no time
  - an empty cell closes the table
- A gap older than what the server keeps cannot be loaded. Pressing its button opens an `AXPopover` in that cell
  whose first text is `대화를 불러올 수 없습니다.`, with a button `톡클라우드 알아보기` that must not be pressed. `AXCancel`
  on the popover closes it. `read_all` presses a gap, and stops at the first one that answers this way.
- **Whose message.** Measured in a 380 px wide window: an incoming text area starts 60 px from the cell's left edge
  (54 px for a photo or emoticon), and an own text area always ends 18 px from the cell's right edge (12 px for an own
  photo). Without a scrollbar gutter the cell spans the full window; when macOS reserves a scrollbar gutter (with an
  external mouse or "Show scroll bars: Always"), `AXCell` narrows by 17 px (`363 px` in a `380 px` window, `383 px` in
  a `400 px` window), putting an own text area 35 px from the window's right edge (left gap 78 px at its 267 px maximum
  width) while keeping the 18 px gap to its cell. Compare against the cell's edges when the cell spans the window up to
  that gutter. The bubble's midpoint is a weaker test, and the time text can sit on either side.
- **Sender.** The first message of a sender's run is `프로필` button, static text with the name, text area. The
  messages that follow have no name and belong to the same sender. Own messages never have the button.
- **Reply (인용 답장)** (26.10.0, #63). A reply bubble shows its quote above the body: `<name>에게 답장` and a preview
  of the quoted message. That header is drawn, not in AX: the cell holds the same nodes as a plain message (`프로필`
  and the name on the first of a run, then **one** text area with the body only). An older assumption was two text
  areas, the quote first; that shape is still read (the first area becomes `quote`). What tells a reply apart is
  where the body sits: `dy` = text area `y` − cell `y` was 42 for a plain incoming bubble with profile and name and
  about 10 for one without, but 219 for a profiled reply quoting 4 lines (cell height 243, name at `y` + 9) and 126
  for an unprofiled reply quoting 3 lines (cell height 148). `parse_cell` calls a body more than 60 below the cell's
  top (30 without a profile) a reply: never an edit or unsend target, and `read` marks it `is_reply`. Own replies
  were not measured; they use the threshold of 30. The quote's region (below the name, or from the cell's top, down
  to the body, the cell's width) is what `read --with-quotes` recognizes in a window capture (Vision); a reply
  not wholly inside the message list (scrolled away, or under the header or input box) is not recognized
  (`quote_error: not_visible`).
- A photo is an `AXImage` described `사진` where the text area would be. It has no AX action.
- A file is an `AXGroup` described `파일`. Inside it: a static text with the file name, then `유효기간:  ~2026. 12. 13.`
  and `용량:  120.5KB`, then buttons titled `저장` and `다른 이름으로 저장` (no AX action). The backend reads it as
  `파일: <name>`, the line a Windows copy gives, which is what `send-file` looks for when it verifies.
- The cell menu of a photo or a file has `저장하기`. On a photo past its validity it opened a sheet on the chat
  window, `파일 저장하기 실패`, with the buttons `확인` and `더 알아보기`; `확인` closes it. What it does with a photo
  that can still be saved (straight to Downloads, or a save panel) is not seen yet.
- The table holds the loaded rows, including those scrolled out of view, not only the visible ones.
- The text area's `AXDescription` and `AXIdentifier` often fail with `kAXErrorFailure` (-25200), and retrying does
  not help. Read `AXValue` and treat that error as "no value" on optional attributes.
- So `read_raw` needs no clipboard on macOS: walk the rows and build the lines `parse()` expects.
- **New-message preview.** When the window is scrolled up and a message arrives, KakaoTalk lays a preview over the
  bottom of the message list (26.10.0): a `프로필` button, a static text with the sender's name and a text area in
  its own scroll area holding the start of the message. It stays until the list is scrolled down. That text area
  is not the input: a text area whose centre lies inside the message list's viewport is never taken for it.
  Before this was handled, a window showing the preview was not recognised as a chat window at all, so the room
  could not be read or opened again (`room_not_found` after `채팅방 열기`).
- **A hovered row hides its time** (26.10.0, #53). While the pointer is over a message, its time label is replaced
  by quick-action buttons (reply, keep), and the row's AX tree has no time text at all. Such a row takes the time of
  the message before it (`time_from: previous`) or after it (`next`). Seen live on the newest photo: `오전 7:29`
  while hovered, `오전 7:30` once the pointer moved off. The tool's own photo click left the pointer there: the
  pointer was warped back before the posted click was delivered, so the click moved it onto the photo again. The
  restore now waits for the click to land. A person's pointer can still hover a row, so `sync` matches a message
  to its logged copy when only an inexact time differs, and the exact reading wins in both (the log is corrected,
  or the read takes the logged time). Where each logged time came from is kept beside the log
  (`<room>.time_from.json`, newest 50 lines). A loose match needs a run of two or more that fits in one place
  only, and times at most 15 minutes apart (live, a hovered photo read 13 minutes early). Known edge: a message
  deleted for me only (it leaves no placeholder) followed by the same text sent again within 15 minutes can be read
  as the same message, so the resend is not logged as new.

### Long messages

- A message over about 500 characters shows 500 of them and ends with ` …` (U+2026). The cell then also holds a
  button with no title, no description and **no AX action**: the "view all" strip. The backend turns the ellipsis
  into the three dots Windows' copy leaves, so `Bridge` treats both alike.
- The full text of a long message is therefore out of reach through AX alone: the strip only takes a click. `full`
  posts one guarded click on it (`backends/macinput.py`), trying the middle of the strip, then near its top and
  bottom edge, since part of it may be covered.
- The click opens a window of subrole `AXDialog`: a scroll area with one text area holding the whole text (948
  characters read back for a 948-character message), a static text `<name>님의 메시지`, and a close button. `full`
  reads the text area and closes the window with that button.
- Sending up to the 1000-character limit, then editing and deleting that message, works and verifies.
- With another chat window over the target window, `full` and `photo` still worked (26.10.0): bringing KakaoTalk to
  the front and `AXRaise` on the chat put it on top before the hit-test. A pointer resting on the bubble shows a
  share button beside it, not over the strip. When the hit-test still finds something else over the point, no
  click is made; the chat is raised again and the click tried once more.

### Screenshots

`CGWindowListCopyWindowInfo` lists the app's windows on every Space with their numbers and bounds. Titles come only
with the Screen Recording grant, so the chat window is picked by its frame: the window server's bounds sit one
pixel inside the frame AX reports. `screencapture -x -o -l <number>` then writes the window as a PNG, also while it
is covered or on another Space (a 380×640 window gave 760×1280 pixels). `screenshot` is built on this.

### Text recognition (Vision through ctypes)

`--ocr` and `ocr` call `VNRecognizeTextRequest` in process through the Objective-C runtime: `libobjc.A.dylib`'s
`objc_getClass`, `sel_registerName` and `objc_msgSend`, after loading `Foundation` and `Vision` with `ctypes.CDLL`.
The code is `agent_kakao/backends/vision.py`; it follows kakaotalk-ax's `vision_ocr`.

- `objc_msgSend` must be cast to an exact prototype for each call (`CFUNCTYPE(restype, id, SEL, args...)`). Calling
  it as a variadic function passes `BOOL`, `float` and struct values wrongly on arm64.
- `VNRecognizedText.confidence` comes back as a `float` (`c_float`). `boundingBox` is a 32-byte `CGRect`: on arm64 it
  comes back in registers through plain `objc_msgSend`; on Intel it needs `objc_msgSend_stret` (written, not run on
  Intel). The box is normalised with the origin bottom left and is turned into pixels from the top left.
- Objects are created inside `objc_autoreleasePoolPush`/`Pop` and autoreleased, so nothing leaks per call.
- Settings: accurate level, languages `ko-KR` then `en-US`, language correction off (it changes names and slang).
- `supportedRecognitionLanguagesAndReturnError:` exists from macOS 12 only. An unknown selector raises an Objective-C
  exception that ctypes cannot catch (the process aborts), so `respondsToSelector:` is asked first and its absence
  is `ocr_unavailable`. Every other selector used is macOS 10.15 or older, like the class itself.
  `supportedRecognitionLanguagesAndReturnError:` is checked first; a missing language is `ocr_unavailable`.
- The image is never handed to Vision as a file. The size is read first, from the PNG, JPEG or GIF header or from
  ImageIO's `CGImageSourceCopyPropertiesAtIndex` (no pixels decoded), and checked against 16384 px a side and 40 M
  pixels; an unknown size is `image_unreadable`. ImageIO's size is authoritative: a PNG, JPEG or GIF header that
  disagrees with it is refused. ImageIO then decodes with `CGImageSourceCreateThumbnailAtIndex`
  (`ThumbnailMaxPixelSize` set to the checked longer side, EXIF orientation applied), the decoded width and
  height must match the checked size, and Vision gets that `CGImage` through
  `initWithCGImage:options:`. JPEG and HEIC made from the fixture with `sips` read the same three lines.
- Checked on macOS 27.2 (arm64): a 900×300 PNG rendered with the system font, three lines (two Korean, one English),
  read exactly with confidence 1.0 and correct boxes; about 0.2 s per call once Vision is warm, one observation of about
  20 s for the first call of the session while the model loaded. `tests/ocr_check.py` repeats this on CI with
  `tests/fixtures/ocr_ko.png`.
- The fallback considered was `osascript -l JavaScript` with the ObjC bridge. It was not needed: the ctypes path
  worked first time, runs in process and needs no script string.

kmsg's background-safe reading (read only an already-open window; never launch, activate, search, open or close)
and its cached AX paths were compared and not ported. macOS reads here are already Accessibility-only and never
activate KakaoTalk; the commands that must take the front (`send-file`, `full`, `photo`) give it back to the
previous app (`_give_front`). A read-only mode that refuses to open a closed room, and an AX path cache, would both
live in `macos.py` room lookup and are left for a separate change.

OCR does not touch KakaoTalk: `screenshot --ocr` still captures by window number without activating anything, and
`photo --ocr` recognizes the capture after the viewer is closed and the front given back.

### Attachments

The three buttons under the input have no AX actions. Their help texts are `추가 기능`, `이모티콘 ⌘E` and
`파일전송 ⌘O`. A file goes in through the pasteboard and the Edit menu instead, with no key or mouse event:

- While KakaoTalk is in the background, `편집` → `붙여넣기` is disabled, also with the room's input focused. Setting
  the app element's `AXFrontmost` (it is settable) and raising the window brings it to the front; the item is then
  enabled.
- With one file on the pasteboard, pressing `붙여넣기` opens an `AXSheet` on the chat window and sends nothing yet.
  The sheet holds the text `파일 전송`, a table with one row per file (an image, the file name, the size, a button),
  and the buttons `취소` and `1개 전송`, plus one described `전송 메뉴`.
- The sheet stays reachable after KakaoTalk goes back to the background. `1개 전송` sends; its press returns
  `kAXErrorFailure` like the others.
- An image arrives as a photo (`사진`), anything else as `파일: <name>`.
- macOS hands a path back from the pasteboard with Korean decomposed into jamo, so names are compared in composed
  form. Without that, a Korean file name was refused before anything was pasted.
- `set the clipboard to POSIX file` through `osascript` sometimes reported success and left the pasteboard empty (no
  flavour at all, for every read-back over 2.4 s). The file is now put with `NSPasteboard writeObjects:` and an
  `NSURL`, as Finder's copy does, and that call's result says whether the pasteboard took it. The read-back is still
  polled for up to a second and the file put once more before `send-file` gives up with `picker_unexpected`.
- Only the plain text that was on the pasteboard is put back. An image, rich text or a file that was there is lost,
  so `send-file` refuses when the pasteboard holds something that is not text.

The cell menu of a file or photo you sent has `열기` (a file) or `폴더열기` (a photo), and no item that opens the photo
viewer. Photo cells also do not open their menu reliably through `AXShowMenu`: of several tried, some did and some
did not. So the photo viewer takes a real double click, posted by `photo` through the same guarded click.

The viewer is a standard window holding an `AXImage`, buttons described `이전` and `더보기`, and a close button.
`photo` captures that window by its number (`screencapture -l`, as `screenshot` does) and closes it with its close
button. A window that does not have this shape is not closed.

### Sending

- The input is an `AXTextArea` inside its own scroll area, with a settable `AXValue`. An empty value means no draft.
- Setting `AXValue` enables the button titled `전송`, a moment later and not at once: wait for it to turn enabled
  instead of looking once. Pressing it sends. Line breaks and emoji in the value arrive as they are.
- **`AXPress` on `전송` returned `kAXErrorFailure` and the message was sent anyway.** The same happened on the `수정`
  button. An error after the press says nothing about delivery: never retry on it, and decide by re-reading the
  table. Checked: the new row appeared within 0.25 s and the input was empty again.

### Message context menu

- `AXShowMenu` on a message's text area returns at once and adds an `AXMenu` as a child of that text area.
  `AXCancel` on that menu closes it. A menu search must skip the menu bar, whose menus are always in the tree.
- Items on your own message, by title: `찾아보기: …`, `… 번역`, `오려두기`, `복사하기`, `붙여넣기`, `공유…`, `대화 캡처`,
  `모두에게서 삭제`, `나에게서만 삭제`, `수정`, `답장`, `리액션`, `태그`, `공유`, `공지`, plus the person's own shortcuts. In your own chat
  (나와의 채팅) the menu has `답장` but no `리액션`. Match the
  exact title; two items are both called `공유`-something.
- **Edit**: pressing `수정` fills the input with the original text, shows a static text `메시지 수정`, and swaps `전송`
  for a button titled `수정`. Two more things appear, and both matter when telling what is what: a button with an
  empty title whose **description** is `닫기`, and a second, read-only text area straight under the window that
  previews the original. The input is the text area inside a scroll area. Setting the new value and pressing `수정`
  changes the message; the row gains `수정됨`. Check that the input holds the expected original before typing.
  `닫기` backs out and empties the input.
- **Delete for everyone**: `모두에게서 삭제` deleted the message **at once, with no confirmation**, for both sides. So
  every check (the target is the last message, it is ours, its text matches) must pass before the item is pressed.
  Nothing can stop it afterwards. The row stays, as a placeholder with no time.
- **Delete for me**: `나에게서만 삭제` starts a selection mode instead:
  1. The window shows `삭제할 메시지를 선택하세요.`, every message cell gains an `AXCheckBox` (value 0 or 1, press to
     tick), the input and `전송` go away, and buttons `확인` (disabled) and `취소` appear. Nothing is ticked.
  2. Ticking one box changes the text to `선택된 메시지 1개` and enables `확인`.
  3. `확인` opens an `AXSheet` that is a child of the chat window itself, with the texts `나에게서만 삭제` and
     `현재 사용중인 기기에서만 삭제됩니다.` and the buttons `취소` and `삭제`. While it is up, `AXFocusedWindow` returns
     the sheet and `AXMainWindow` the chat window.
  4. `삭제` removes the row and the window returns to normal. Its press also returned `kAXErrorFailure`.

  Check after step 2 that exactly one box is ticked and that it is the target's. Check both sheet texts before
  step 4. `취소` backs out at either point. Selection mode rebuilds the rows, so the target's element is a new one:
  find it again as the last row with the same text.

- **Reply**: pressing the menu's `답장` shows a static text `<name>에게 답장` (`나에게 답장` for your own message) above the
  input, a button with an empty title whose **description** is `닫기`, an image described `답장`, and a read-only text
  area straight under the window that previews the quoted message (the same place edit mode puts its preview).
  `전송` stays (edit mode swaps it for `수정`); the input stays empty. `닫기` leaves the mode. Setting the input's
  value and pressing `전송` sends the reply and the bar goes away. The menu opens on a message that is not the last one
  too; a row outside the viewport is scrolled in first. An open-chat room observed had `리액션` and `댓글` but no `답장`.
- **Reactions**: `리액션` (identifier `showReactionAction:`) is a plain item with no submenu. Pressing it opens an
  `AXPopover` whose parent is the row's `AXCell`, about a second later: a search field, then an `AXList`
  (`AXCollectionList`) of `AXSectionList`s described `최근 사용` (once you have used one) and `기본`; each cell is an
  `AXGroup` holding one `AXButton` whose description names the kind: `사랑`, `엄지척`, `체크`, `웃음`, `놀라움`, `슬픔`,
  then many more, some names repeated (several hearts are all `사랑`). `AXPress` on the button puts the reaction and
  closes the popover; `AXCancel` on the popover closes it without choosing. For the picker and the who-reacted list, check
  the target cell's direct children first (#85). If they show no popover yet, search from the table, since the
  children can be late. Both paths require one popover with that cell as its `AXParent`.
- **A message with reactions** grows (cell height 41 -> 70 for a one-line message) and gains two untitled, undescribed
  24x24 buttons under the body: the left one opens the picker again, the right one opens a who-reacted popover (static
  text `리액션`, one image per kind, a table with `N명` and then one row per person: a `프로필` button, the name, and
  for yourself an image described `badge me`). The chips themselves (emoji and count) are drawn and are not in the AX
  tree; a hit-test on a chip returns the cell.
- Pressing a kind you already put there changes nothing. Another kind was added beside the first (observed in an
  open-chat room: two kinds from one person). Taking a reaction off is a click on its chip: there is no AX action for
  it, so `react --remove` posts one guarded real click 20 points left of the add button, only when the who-reacted
  list shows one kind and one person, you.
- **Covered window**: right after a room was opened, `AXShowMenu` on a message opened no menu; later it did.
  `reply`/`react` therefore raise the window and retry once when the menu does not open. While KakaoTalk is
  frontmost, keys a person types land in the chat's input box (two stray characters were seen during testing), so the
  front is given back immediately after the click and nothing slow runs between activating and clicking.

### Chat list row menu, and opening a room

`AXShowMenu` on a row's cell adds an `AXMenu` under that cell. Items, by title: `채팅방 열기`, `보이스톡`, `페이스톡`,
`채팅방 이름 설정`, `채팅방 상단 고정`, `즐겨찾기`, `알림`, `읽음 처리` (disabled when nothing is unread), `새폴더 만들기`,
`조용한 채팅방으로 보관`, `채팅방 나가기`.

- **The menu only opens under two conditions.** The row must be inside the list's viewport: scroll by setting the
  `AXValue` of the list's `AXScrollBar`, then fetch the row again, because cells are reused. And `창` → `채팅` must
  have been pressed just before: without it `AXShowMenu` returned success and opened nothing, most often after an
  attempt on an off-screen row. Opening a menu changes nothing, so one retry after pressing `창` → `채팅` again is
  safe.
- **Opening a room needs no key event**: press `채팅방 열기`. The room window becomes `AXFocusedWindow`, also in the
  background. When the room is already open, the same item focuses it, which is how a window that lost focus on
  another Space is reached again.
- Return on a selected row opens the room too (one key event posted to the process, with focus on the table).
  The menu item is preferred: it needs no event and cannot land anywhere else.
- A room window stays reachable for as long as nothing else in KakaoTalk takes focus (watched for 7 s).
- **State is a check mark.** `채팅방 상단 고정` and `알림` carry `AXMenuItemMarkChar = ✓` when the room is pinned or its
  notifications are on. The titles are the same in both directions. The row's flag text (`알림 끄기`, `핀 설정됨`)
  says the same and needs no menu.
- **`알림` toggles** at once, both ways. Pressed twice, the room ends where it started.
- **`채팅방 상단 고정` pins, and cannot unpin through AX.** Pressing it on an unpinned room pins the room and moves its
  row to the top of the list, so the row's old element goes stale: look the row up again by title before reading
  the result. On a pinned room the item gains a submenu (`최상단으로`, `한 칸 위로`, `한 칸 아래로`), and then neither
  `AXPress` nor `AXPick` on it unpins; the menu just stays open. Unpinning is refused and left to the person.
- `읽음 처리` is disabled when nothing is unread (26.10.0, checked again on your own chat), so `room read` on such a
  room presses nothing and reports it already read. Not pressed yet: `읽음 처리` on an unread room,
  `조용한 채팅방으로 보관` and `채팅방 나가기`.
- **Your own chat's row menu is shorter**: `채팅방 열기`, `채팅방 이름 설정`, `채팅방 상단 고정`, `알림`, `읽음 처리`,
  `새폴더 만들기`, `숨김`. It has no `조용한 채팅방으로 보관`, so `room hide` is refused there.
- **Reading the whole list is slow**: about 50 ms a row, 10 s for 199 rows, because off-screen cells are built on
  demand. Scan once to prove a title unique, then read only that row again.
- **The list holds 200 rooms at most**, also scrolled to its end (26.10.0): an older room is not in it, so its title is
  not found until it gets a message, is pinned or is opened by hand, or through the room search.
- **The room search needs no click** (26.10.0, 4 s with opening the room; used only with `room_search` on):
  - `편집 > 찾기` is disabled while KakaoTalk is behind and for up to about 1 s after it comes to the front.
    `AXPress` on it shows one `AXTextField` in the main window and focuses it. The field then stays shown, and
    pressing `찾기` again only focuses it. (`검색` itself has no AX action.)
  - Setting its `AXValue` filters the list only when `찾기` focused the field first. Otherwise all rows stay.
  - Results show in the same kind of `AXTable` about 0.6 s later. Meanwhile reading a row can fail as invalid, and
    setting a second word can show 0 rows. Member names match too: one person's name gave 15 rows.
  - A result row has the cells and the menu of a list row, and its `채팅방 열기` opens the room.
  - Setting `AXValue` to an empty string brings the whole list back.
  - Your own chat is found by your name. `나와의 채팅, <name>` finds nothing.
- **The folder bar is outside the list**: looking for it must skip the list's rows (17 s against 0.04 s). `unread` reads
  the `안읽음` folder and switches back, 1.1 s against 8 s for the whole list.
- **Read an element's attributes in one call** (`Element.many`, #147): every separate read costs 3 to 7 ms. A chat of
  65 rows went from 4.7 s to under 2 s and the list of 199 rows from 14 s to 10 s, with the same result.

Row texts, beyond the title: the member count (`22명`) for groups, the time or date with flags, and after the
preview an unread text of the form `안읽음 23` (sometimes with a further flag after a comma).

### Menu bar

Items are pressable by title:

- `카카오톡`: `환경설정...`, `잠금모드`, `로그아웃`, `KakaoTalk 종료`
- `편집`: the standard items, plus `찾기`
- `창`: `창 닫기`, `모든 채팅창 닫기`, `친구`, `채팅`, `더보기`, then one item per open window

`창 닫기` gives `close_window` a way that needs no key event, and `채팅` switches the main window to the chat list.

## Checked through the CLI

Run against a real room with `agent-kakao` itself, KakaoTalk in the background on another Space: `doctor`, `status`,
`add`, `rooms`, `read` (which opens the room from the list by itself), `history`, `unread`, `send`, `send --stdin`
with three lines and an emoji, a message near the length limit, the duplicate block, `edit`, `unsend --everyone`,
`unsend`, `screenshot`, and `send-file` with an image and with a text file whose name is Korean. Each send, edit and delete came back `verified: true` from the re-read. `agent-kakao mcp` lists the same
tools as on Windows.

Also run: `room <alias> mute` twice (on, then off again) and `room <alias> pin`.

Also run, in your own chat: `full` on a 903-character message (the whole text came back), `send-file` with an
image, and `photo` on it (the capture shows the viewer window with the image). All three brought KakaoTalk to the
front and gave it back; the viewer and the full-text window were closed again.

`read` on a group room with other people's messages: of 40 messages, 20 read as own and 20 under two contact names,
none as the unknown sender, five as `사진`. And on your own chat: its window is titled with your own name, not
`나와의 채팅`, so add it under your name; the row in the list reads `나와의 채팅, <name>` and matches either way.

Also run: `selftest` (send, read, edit, delete: all four steps verified), and `schedule` with `run --once`, which sent
the message at its minute and emptied the queue. A regular install from the repository (`pip install git+…` into
a fresh environment) ships the backend and the agent guide, and its `doctor` passes.

Also run: `room <alias> read` on your own chat with nothing unread (nothing pressed, `already_read: true`).

Run by the live suite ([LIVE_TESTS.md](LIVE_TESTS.md)) on 2026-12-01: `ask`, `wait`, `watch`, `missed` and
`autoreply` against a real 1:1 room with a tester who answered (the `tester_ask`, `tester_watch`, `tester_missed` and
`tester_autoreply` steps), and `watch` in your own chat (`watch_self`: no events, since your own messages are
skipped).

Not run on a real room: `room` read on an unread room, `room` hide, and the queue while the screen is locked. `leave` raises `unsupported_on_macos`: `채팅방 나가기` has never been pressed,
and this app's `모두에게서 삭제` acts with no confirmation, so nothing may assume that leaving asks first.

## Still to inspect

In 나와의 채팅 only. Ask before sending anything.

`python -m agent_kakao.backends.macos_probe` prints the tree of every KakaoTalk window with all text replaced by
shapes (`[text len=12 lines=1]`), so its output can be shared. It never clicks, types or touches the clipboard.
With `--menus` it also prints menu-bar titles as they are; read that output before sharing it.

- [ ] The context-menu items of an incoming message.
- [ ] A gap that can still be loaded: do rows appear in place after the press?
- [ ] The row menu items listed above as not pressed.
- [ ] The filter chips above the chat list.
- [ ] `저장하기` on a photo or file that can still be saved.
- [ ] Whether KakaoTalk posts macOS notifications.
- [x] `CGSSessionScreenIsLocked` while locked, and AX while locked. The live suite's preflight reads
  `CGSSessionScreenIsLocked` from `ioreg` and stops on a locked screen. On a real locked screen the chat list could
  not be reached through AX, which gave `chat_tab_unavailable` before #44; the chat-list paths now answer
  `screen_locked` (retry `wait`) when `locked()` is true.
- [ ] Keyboard shortcuts (search, close window).
- [ ] Where a received file is saved.
