# 문제 해결과 동작 원리

[English](TROUBLESHOOTING.en.md) · [빠른 시작](../README.md#빠른-시작) · [전체 명령어](COMMANDS.md)

[오류 코드](#오류-코드) · [한계와 주의](#한계와-주의) · [동작 원리](#동작-원리)

## 첫 실행 점검

1. `agent-kakao doctor`의 `data.ok`와 `data.checks`를 봅니다. 바깥쪽 `ok`는 점검이 실행됐는지만 알려 줍니다. `config`가 실패하면 [초기 설정](INSTALLATION.md#초기-설정)을 마칩니다.
2. 카카오톡 로그인과 한국어 화면을 확인합니다. macOS에서는 명령을 실행하는 앱의 손쉬운 사용 권한도 확인합니다.
3. `agent-kakao rooms`로 등록한 별칭을 확인합니다.
4. `agent-kakao status`는 카톡 버전, 열린 창, 확인 안 된 전송, selftest 상태를 보여 줍니다. 방 제목과 경로가 들어 있으니 공유할 때 지웁니다.

이슈에는 `agent-kakao doctor` 결과를 붙입니다. 방 제목과 경로는 빠져 있습니다.

## 오류 코드

`error.retry`가 같은 명령을 다시 해도 되는지 알려 줍니다.

- `safe`: 보낸 것이 없으니 바로 다시 실행합니다. `focus_failed`, `paste_mismatch`, `clipboard_busy`, `control_not_found`, `empty_transcript`, `search_unavailable`, `chat_tab_unavailable`, `member_list_not_observed`, `folder_reload_not_observed`, `snapshot_changed`.
- `wait`: 잠시 뒤 다시 실행합니다. `rate_limited`, `awaiting_reply`, `busy`, `screen_locked`, `kakao_not_responding`.
- `no`(그 밖의 모든 코드): 반복하지 말고 원인을 고치거나 사람에게 묻습니다.

| 코드 | 뜻 | 할 일 |
|---|---|---|
| `room_not_allowed` | 허용 목록에 없는 방. `flush`·`run`에서는 넣은 뒤 별칭이 다른 방으로 바뀐 것도 포함 | 별칭 확인. 새 방은 `agent-kakao add <별칭> "<정확한 제목>" --read-only` |
| `send_disabled` | 전송 스위치가 꺼짐(`"send_enabled": false` 또는 방의 `"send": false`). 수정·삭제·방 정리·나가기도 같은 스위치 필요 | 사람이 설정을 바꿈 |
| `room_not_found` | 그 제목의 방을 못 찾음 | 제목과 로그인 확인. 다른 PC에서 로그인했다 돌아오면 대화 목록이 비어 있으니 폰에서 그 방에 메시지를 하나 보냄 |
| `room_ambiguous` | 같은 제목의 창이 여러 개 | 카톡에서 방 이름을 서로 다르게 바꿈 |
| `input_not_empty` | 입력창에 쓰던 글이나 열린 답장 띠가 있음 | 글을 보내거나 지우고 답장 띠를 닫은 뒤 다시 |
| `rate_limited` | 분당 한도나 최소 간격에 걸림 | 잠시 뒤 다시 |
| `duplicate_send` | 같은 글을 `duplicate_window_s`(60초) 안에 다시 보냄 | 이미 갔는지 확인. 정말 다시 보낼 때는 시간이 지난 뒤 |
| `circuit_open` | 확인 안 된 전송이 연달아 나와 전송이 멈춤 | 카톡에서 실제로 갔는지 확인한 뒤 사람이 `agent-kakao reset` |
| `max_sends` | 그 방의 총 전송 수(`max_sends`)를 다 씀 | 멈추고 사람에게 알림. 더 보내려면 사람이 설정값을 올림 |
| `op_id_conflict` | 같은 `--op-id`를 다른 방이나 다른 글에 씀 | 정말 새 전송일 때만 새 id로 |
| `awaiting_reply` | `reply_wait_s`를 정한 방에서 상대 답을 기다리는 중 | 답이 오거나 그 시간이 지난 뒤 다시 |
| `busy` | 다른 agent-kakao 명령(메시지에 나옴)이 `lock_wait_s`보다 오래 카톡을 씀 | 잠시 뒤 다시 |
| `bubble_is_reply` | 마지막 내 메시지가 답장 말풍선. 인용된 메시지가 대신 바뀔 수 있어 막음 | 카톡에서 직접 |
| `bubble_not_last` | 수정·삭제할 말풍선이 맨 아래가 아님(위로 스크롤했거나 새 메시지가 옴) | 채팅창을 맨 아래로 내린 뒤 다시. `full`은 그냥 다시 |
| `bubble_mismatch` | 읽은 뒤 채팅이 바뀌었거나(`reply`·`react`는 같은 글·보낸 사람·날짜의 개수가 달라짐) 말풍선이 예상과 다름. 윈도우 `reply`·`react`는 대상 글이 불러온 대화에 두 번 이상 있을 때도 | 다시 읽고 실행 |
| `not_agent_message` | 마지막 메시지를 agent-kakao가 보내지 않음 | 손으로 처리 |
| `not_own_message` | 수정·삭제: 방의 마지막 메시지가 내 것이 아니거나, 이 방에서 agent-kakao로 보낸 적이 없어 내 이름을 모름 | 마지막 메시지를 확인. 처음이면 agent-kakao로 한 번 보낸 뒤 다시 |
| `edit_unverified` | 수정 상태의 입력창에 원래 메시지가 보이지 않음. 바꾼 것 없음 | 카톡 창을 확인하고 사람에게 알림 |
| `unsend_unavailable` | 카톡이 "모두에게서 삭제"를 주지 않음(너무 오래됐거나 나와의 채팅) | `--everyone` 없이 이 PC에서만 지우거나 그대로 둠 |
| `message_not_found` | `reply`·`react`: `--to-text`(와 `--sender`·`--date`·`--time`)에 맞는 메시지가 없음 | `read`로 확인하고 모자라면 `history`로 더 불러옴. 여럿이 맞으면 오류 대신 `ambiguous`와 `candidates`가 옴 |
| `reply_unavailable` | 메뉴에 `답장`이 없음(오픈채팅은 `댓글`만 줌). 보낸 것 없음 | 카톡에서 직접 |
| `reply_unverified` | 답장 띠에 대상 메시지가 보이지 않음. 보낸 것 없음 | 카톡 창을 확인하고 사람에게 알림. 그대로 반복하지 않음 |
| `react_unavailable` | 누를 수 있는 `리액션`이 없거나(나와의 채팅), 선택 창을 확인하지 못했거나, 그 종류가 없음 | 오류 메시지에서 원인 확인 |
| `react_not_found` | `--remove`: 그 메시지에 내 공감이 없음 | 이미 뺐는지 카톡에서 확인 |
| `react_remove_unavailable` | `--remove`: 다른 사람이나 여러 종류의 공감이 있어 내 것을 가려낼 수 없음 | 카톡에서 직접 뺌 |
| `react_unsupported` | 이 백엔드는 공감을 못 함. 바꾼 것 없음 | 카톡에서 직접 |
| `menu_not_found`, `menu_unexpected` | 우클릭 메뉴가 안 뜨거나 모양이 다름. 누른 것 없음 | 밝은 테마·배율 100% 확인. 수정은 너무 오래된 메시지일 수 있음. 아래 `AGENT_KAKAO_DEBUG` 참고 |
| `safe_mode` | 안전 모드(또는 strict)가 그 명령을 막음 | 필요하면 사람이 터미널에서 `agent-kakao safe-mode off` |
| `tool_not_in_profile` | MCP 서버가 작은 도구 묶음(`--tools read`·`send`, `mcp_tools`)으로 떠 있음 | 그 도구가 필요하면 `--tools all`로 띄움 |
| `leave_cap` | `leave-channels`가 `leave_channels_max`보다 많은 방을 요청함. 나간 방 없음 | 그 수 이하로 나눠 실행하거나 설정값을 올림 |
| `experimental` | 실험 기능이 꺼져 있음(`channels`, `leave --channel`, `leave-channels`) | `"experimental": true`를 켜고 화면을 지켜보며 실행 |
| `kakao_not_responding` | 윈도우: 카톡이 15초 동안 응답하지 않음. 보낸 것 없음 | 카톡이 다시 움직이면(또는 다시 켠 뒤) 실행 |
| `focus_failed` | 다른 창이 끼어듦. 입력하거나 누른 것 없음 | 그 창을 닫거나 내리고 다시 |
| `paste_mismatch` | 붙여넣은 글이 다름. 보내지 않음 | 다시 |
| `clipboard_has_non_text` | 클립보드에 이미지·파일이 있음 | 클립보드를 비우거나 글자를 복사한 뒤 다시 |
| `not_approved` | 승인 창에서 거절했거나 2분이 지남 | 사람에게 다시 물음 |
| `too_long` | 서명 포함 `max_chars` 초과 | 줄여서 다시. 나눠 보내지 않음 |
| `file_rejected` | 카톡이 열 수 없는 파일. 보내지 않음 | 형식을 바꾸거나 손으로 보냄 |
| `not_a_photo` | `photo`: 마지막 메시지가 사진이 아님 | `screenshot`으로 화면을 봄 |
| `files_disabled` | 다운로드 폴더 조회가 꺼짐(`"files": false`) | `"files": true`로 바꾸거나 그 줄을 지움 |
| `kakao_not_running` | 카톡 메인 창(`카카오톡`/`KakaoTalk`)이 없음. 한국어·영어 외 화면 언어도 이렇게 나옴 | 카톡을 실행하고 로그인 |
| `unsupported_platform` | 윈도우도 macOS도 아님 | 윈도우나 macOS 카카오톡에서 실행 |
| `unsupported_on_macos` | macOS에서 아직 못 쓰는 명령 | [한계와 주의](#한계와-주의) 참고. 우회하지 않음 |
| `click_blocked` | macOS `full`·`photo`: 채팅창을 다시 올려 한 번 더 시도해도 대상이 가려졌거나 창 밖이라 누르지 않음 | 채팅창이 가려지지 않게 한 뒤 다시 |
| `screen_locked` | 화면이 잠겼거나 GUI 세션이 없음(macOS: SSH 로그인, 로그인 창. 윈도우: 보안 데스크톱). 아무것도 하지 않음 | 잠금을 풀고(또는 데스크톱 세션에서) 다시 |
| `background_unavailable` | `--background-only`: 방에 `approve`가 켜져 있거나, 채팅창이 맨 앞이거나 최소화됨, macOS에서 카톡이 맨 앞 등 뒤에서 할 수 없음 | 메시지의 이유를 고치거나 `--background-only` 없이 실행 |
| `background_unsupported` | 이 플랫폼에는 `--background-only`가 없음 | `--background-only` 없이 실행 |
| `signal_unsupported` | `watch --on-signal`: 이 플랫폼(또는 이 Windows)에는 창 깜빡임 신호가 없음. 아무것도 읽지 않음 | `--on-signal` 없이 실행 |
| `signal_hook_failed` | `watch --on-signal`, `listen`: 신호를 받도록 Windows에 등록하지 못함. `watch`는 아무것도 읽지 않고 끝남 | 데스크톱 세션에서 다시 실행. `watch`는 계속되면 `--on-signal` 없이 실행 |
| `signal_pump_failed` | `watch --on-signal`, `listen`: 신호를 기다리다 실패해 멈춤 | 다시 실행. `watch`는 계속되면 `--on-signal` 없이 실행 |
| `room_not_open` | 방 창이 열려 있지 않고 `auto_open`이 꺼져 있음. `watch --on-signal`과 `--background-only`는 `auto_open`이 켜져 있어도 방을 열지 않음 | 그 방을 자기 창으로 열어 둠 |
| `webhook_refused` | `watch --webhook`: 원격 주소로 가는 http이거나 URL이 아님. `listen --webhook`은 주소 속 아이디·비밀번호도 거부 | HTTPS 주소나 이 PC(localhost)로 가는 http를 씀 |
| `no_accessibility` | 명령을 실행하는 앱에 손쉬운 사용 권한이 없음 | 시스템 설정 → 개인정보 보호 및 보안 → 손쉬운 사용에서 켜고 앱을 다시 시작 |
| `no_screen_recording` | macOS `screenshot`·`photo`: 화면 기록 권한이 없음 | 시스템 설정 → 개인정보 보호 및 보안 → 화면 기록에서 켬 |
| `terminal_required` | `login save`: 비밀번호를 가릴 수 있는 터미널이 아님 | 개인 터미널에서 실행하거나 `login save --stdin`에 두 줄을 넘김 |
| `invalid_credentials` | 아이디나 비밀번호가 비었거나 제어 문자가 있음 | 다시 입력 |
| `credentials_missing` | 저장한 계정이 없음 | 먼저 개인 터미널에서 `agent-kakao login save` |
| `credential_store` | 윈도우 자격 증명 관리자나 macOS 키체인에 접근하지 못함 | 같은 OS 사용자로 실행했는지 확인하고 다시 |
| `login_cancelled` | Ctrl+C나 입력 종료로 멈춤 | 필요하면 다시 실행 |
| `login_unavailable` | 입력할 수 있는 계정 로그인 화면을 찾지 못함 | 카톡의 계정 로그인 화면을 연 뒤 다시. 기다리려면 `login wait` |
| `login_untrusted` | 카톡의 서명을 확인하지 못함. 채운 것 없음 | 공식 카톡인지 확인하고 직접 로그인 |
| `login_changed` | 채우는 동안 로그인 화면이 바뀜 | 카톡을 확인하고 다시 |
| `login_button_unavailable` | 채웠지만 누를 로그인 버튼 하나를 가려내지 못함 | 카톡에서 직접 로그인 |
| `login_submit_unknown` | 로그인 버튼이 눌렸는지 확인하지 못함 | 다시 누르지 말고 카톡에서 확인 |
| `login_failed` | 로그인 화면을 채우지 못함 | 카톡을 확인하고 직접 로그인 |
| `sent: "unknown"` | 보냈는지 확인하지 못함 | 다시 보내지 않음. [전송 한도와 결과](SAFETY.md#전송-한도와-결과) 참고 |
| `status`의 selftest `warning` | 마지막으로 통과한 selftest 뒤로 카톡이 바뀌었거나 selftest를 한 적이 없음 | 사람이 화면을 보며 `agent-kakao selftest me` |

알 수 없는 메뉴를 만나면 `AGENT_KAKAO_DEBUG`에 폴더를 정하고 다시 실행합니다. 그 폴더에 메뉴 스크린샷이 저장되니 이슈에 붙입니다.

```powershell
$env:AGENT_KAKAO_DEBUG = "C:\kakao-debug"
```

## 한계와 주의

- **한국어 화면 기준.** 날짜와 시각은 한국어 형식(`2026년 11월 29일`, `오후 2:01`)으로, 초안은 한국어 안내 문구로 알아봅니다. 다른 화면 언어에서는 날짜 기반 명령이 아무것도 찾지 못하고 전송은 `input_not_empty`로 멈춥니다.
- **화면 설정(윈도우).** 픽셀로 찾는 명령(수정·삭제·방 정리·사진)은 기본 밝은 테마, 배율 100%에 맞춰져 있습니다.
- **클립보드(윈도우).** 읽기가 클립보드를 거칩니다. 클립보드 기록이나 동기화를 켜 두면 대화가 거기 남습니다(`doctor`가 경고). 되돌리는 것은 원래 있던 글자뿐입니다.
- **클립보드(macOS).** `send-file`만 클립보드를 씁니다. 글자는 되돌리지만 이미지·서식 있는 글·파일은 사라지고, 클립보드 관리 앱이나 유니버설 클립보드가 파일 참조를 기록할 수 있습니다.
- **읽음 처리.** 방을 열면 읽음 처리됩니다. `unread`와 `room`은 방을 열지 않고, `recent`는 기본으로 닫힌 방을 열지 않습니다. `channels`, `leave --channel`, `leave-channels`는 채널 방을 하나씩 엽니다. `send --dry-run`도 방을 읽으므로 닫힌 방을 엽니다.
- **불러온 메시지만.** `read`는 창에 불러온 메시지(열 때 약 10개)만 봅니다. 더 보려면 `history`를 씁니다. 긴 메시지는 약 500자까지 복사되니 나머지는 `full`로 엽니다.
- **받은 사진.** 카톡의 암호화된 캐시에 있어 읽지 않습니다. 카톡에서 저장하면 `files`에 나옵니다.
- **대화 내용 저장(`history_export`, 윈도우).** 켜면 저장 창의 기본 폴더가 `~/.agent-kakao/saved-chats`로 바뀝니다. 저장 파일은 읽은 뒤 지우고, 남은 파일은 `export_leftover`에 나옵니다. `complete`는 늘 `false`입니다.
- **같은 제목.** 방은 정확한 제목으로 찾습니다. 제목이 같은 방은 카톡에서 이름을 다르게 바꿉니다.
- **채널 방**은 대화 목록 검색에 나오지 않습니다. 채널 명령은 `채널` 필터로 찾아가고 `"experimental": true`가 필요합니다.
- **수정·삭제**는 [전송 한도와 결과](SAFETY.md#전송-한도와-결과)의 조건에서만 됩니다. "모두에게서 삭제"는 카톡이 약 5분 동안만 주며, 다른 사람과는 아직 시험하지 않았습니다.
- **답장·공감**은 macOS와 윈도우에서 됩니다. 윈도우의 제약은 [답장과 공감](EXAMPLES.md#답장과-공감)에 있습니다(카카오톡 26.10.0.5364, Windows 11에서 확인). 보낸 답장은 고치거나 지우지 않습니다. `react --remove`는 공감 목록에 한 종류, 나 한 사람만 있을 때만 됩니다. 오픈채팅은 `답장` 대신 `댓글`만 줄 수 있고, 나와의 채팅에는 `리액션`이 없습니다.
- **macOS.**
  - `leave`, `channels`, `leave --channel`, `leave-channels`는 `unsupported_on_macos`를 돌려줍니다. 방 나가기는 카톡에서 직접 합니다.
  - `screenshot`과 `photo`는 명령을 실행하는 앱에 화면 기록 권한이 필요합니다.
  - `room`: 알림(`mute`)은 켜고 끄기, 고정(`pin`)은 고정만 됩니다. 고정 해제는 `not_supported`로 거부하니 카톡에서 직접 합니다. 안 읽은 메시지가 없는 방의 읽음은 아무것도 누르지 않고 `already_read: true`를 돌려줍니다. 안 읽은 방의 읽음과 숨김은 실제 방에서 아직 확인하지 못했습니다. 나와의 채팅은 숨길 수 없습니다(`menu_not_found`).
  - 카톡이 다른 Space에 있으면 포커스 없는 채팅창은 보이지 않아, 필요할 때 대화 목록에서 방을 다시 엽니다.
  - 대화 목록은 최근 방 200개까지만 담습니다. 더 오래된 방은 카톡에서 한 번 열거나 고정합니다. 설정 `room_search`를 켜면 카톡의 방 검색으로 찾아 엽니다. 이때 카톡이 몇 초 맨 앞으로 나오고, 끝나면 검색어를 비웁니다. 빈 검색창은 남습니다. 카톡에 검색어가 이미 있으면 `room_search_active`로 멈추니 지우고 다시 실행합니다.
  - `full`, `photo`, `send-file`은 카톡을 잠깐 맨 앞으로 가져옵니다. 다른 Space에 있으면 화면이 그쪽으로 갔다 돌아올 수 있습니다.
- **카톡 업데이트.** 창 구조나 메뉴가 바뀌면 깨질 수 있습니다. 마지막으로 통과한 `selftest` 뒤로 카톡이 바뀌면 `status`가 알려 줍니다.

## 동작 원리

agent-kakao는 사람이 하듯 데스크톱 앱을 조작합니다. 안에 모델은 없고 판단은 에이전트가 합니다. 백엔드의 세부 규칙은 [백엔드 프로토콜](BACKEND.md)에 있습니다.

### Windows

- **방 찾기.** 채팅창을 Win32 창 클래스와 정확한 제목으로 찾습니다. 닫힌 방은 대화 목록 검색창에 제목을 넣어 엽니다(`auto_open`).
- **읽기.** 채팅 목록에 Ctrl+A, Ctrl+C를 보내 `[이름] [시각] 내용` 줄을 복사하고, 해석해 로컬 JSONL 로그에 합칩니다. 포커스는 필요 없습니다.
- **대화 내용 저장(`history_export`).** Ctrl+S로 카톡 저장 창을 열어 `~/.agent-kakao/saved-chats`에 저장하고, 읽은 뒤 바로 지웁니다. 첫 줄의 방 제목과, 끝부분이 창의 최근 메시지와 이어지는지 확인합니다.
- **보내기.** 실제 키 입력으로 입력창에 붙여넣고, 들어간 글이 같을 때만 Enter를 누릅니다. 그다음 방을 다시 읽어 확인합니다.
- **메뉴.** 수정, 삭제, 읽음 처리, 알림, 고정, 숨김, 나가기는 접근성 트리에 없는 우클릭 메뉴에만 있습니다. 말풍선, 대화 목록 행, 메뉴 항목을 픽셀로 찾고 실제 마우스로 누릅니다. 바꾸기 전에 방을 정확한 제목으로 확인하고, 알아보지 못한 화면이면 누르지 않고 멈춥니다.
- **사진과 파일.** `screenshot`은 PrintWindow로 창을 찍고, `photo`는 카톡 사진 보기 창을 열어 찍습니다. 받은 파일은 카톡 받은 파일 폴더에서 읽습니다.

### macOS

손쉬운 사용(Accessibility) API를 씁니다. 방은 창 제목이나 대화 목록에서 찾고, 메시지는 메시지 표에서 읽고, 입력창에 글을 넣어 전송 버튼으로 보냅니다. 보낸 뒤 방을 다시 읽어 확인합니다. 내 메시지의 보낸 사람은 `(나)`, 파일은 `파일: <이름>`, 사진은 `사진`으로 읽힙니다. `send-file`, `full`, `photo`의 동작은 [macOS differences](BACKEND.md#macos-differences)에, 확인한 내용은 [MACOS_NOTES.md](MACOS_NOTES.md)에 있습니다.

### 마우스와 포커스

잠금 파일로 한 번에 한 명령만 카톡을 조작합니다. 다른 명령이 쓰는 중이면 온 순서대로 `lock_wait_s`(기본 60초)까지 기다리고, 그래도 차례가 안 오면 `busy`가 나옵니다.

| 구분(윈도우) | 명령 |
|---|---|
| 마우스·포커스를 쓰지 않음(작업 중에 돌려도 됨) | `read`, `history`(기본), `recent`, `missed`, `digest`, `search`, `todos`, `stats`, `export`, `style`, `files`, `screenshot`, `status` |
| 몇 초 동안 가져감 | `send`(약 0.5초), `send-file`, `edit`·`unsend`(약 2초), `reply`, `react`, `full`, `photo`, `room`, `unread`, `leave`, `history_export`를 켠 `history`, 닫힌 방 열기 |
| 몇 분 동안 가져감(PC를 쓰지 않을 때) | `channels`, `leave-channels`, `--full-backup`을 붙인 나가기 |

- 이 명령이 도는 동안 마우스와 키보드를 쓰지 않습니다. `send` 중에 타자를 치면 멈춥니다.
- 윈도우의 `reply`·`react`는 마우스와 키보드를 수십 초까지 씁니다. 제약은 [답장과 공감](EXAMPLES.md#답장과-공감)에 있습니다([세부 동작](BACKEND.md#windows-reply-and-react)).
- macOS의 `reply`와 `react --type`은 접근성 동작만 씁니다. 메뉴가 안 열리면 카톡을 잠깐 맨 앞으로 올려 한 번 더 시도합니다.
- macOS의 `full`, `photo`, `react --remove`는 카톡을 잠깐 맨 앞으로 가져와 실제 마우스로 한 번 클릭합니다. 그동안 타자를 치면 글자가 채팅 입력창에 들어갑니다.
