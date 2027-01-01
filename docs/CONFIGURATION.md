# 방과 에이전트 설정

[English](CONFIGURATION.en.md) · [빠른 시작](../README.md#빠른-시작) · [전체 명령어](COMMANDS.md)

[방 등록](#방-추가와-삭제) · [모든 방 허용](#모든-방-허용) · [설정 파일](#설정-파일) · [MCP](#mcp-설정) · [CLI 전용 명령](#cli-전용-명령)

> **권한을 먼저 확인하세요.** 새 `init`에서 전송과 모든 방 질문에 Enter를 누르면 등록하지 않은 방에도 정확한 제목으로 보낼 수 있습니다. `agent-kakao doctor`에서 `send_enabled`, `read_any`, `send_any`를 확인하세요. [질문별 읽기 전용 답](../README.md#2-초기-권한-설정)

## 방 추가와 삭제

별칭과 카카오톡 채팅창 제목을 등록합니다. 제목은 정확히 같아야 합니다.

```powershell
agent-kakao add me "내 이름"
agent-kakao add family "가족" --read-only
agent-kakao rooms
agent-kakao remove family
```

- `add`로 넣은 방은 보낼 수 있습니다. `--read-only`를 붙이면 보내기·수정·삭제를 `send_disabled`로 거부합니다.
- 이미 있는 별칭으로 `add`를 다시 실행하면 그 방을 새로 씁니다. `--read-only`가 없으면 `send`가 `true`가 되고 `approve` 같은 방별 값은 지워집니다.
- 이미 쓰던 별칭은 `remove`한 뒤에도 다른 방에 쓸 수 없습니다(`invalid_args`). 새 방에는 다른 별칭을 정하세요. 카카오톡에서 방 이름만 바뀌었으면 `agent-kakao add <별칭> "<새 제목>" --renamed`로 기록을 이어 갑니다. 이때 전에 대기열에 넣은 메시지는 보내지 않고 `flush`에서 `room_not_allowed`로 알립니다. `config.json`에서 제목을 직접 고치면 이 검사를 거치지 않습니다.
- `a/b`와 `a_b`, `Fam`과 `fam`처럼 기록 파일 이름이 같아지는 별칭은 함께 등록할 수 없습니다(`invalid_args`).
- 나와의 채팅은 전송을 시험하기 좋은 방입니다.

## 모든 방 허용

방을 하나씩 등록하지 않고 정확한 제목으로 아무 방이나 쓰게 할 수 있습니다. 이때는 별칭 자리에 채팅방 제목을 씁니다.

```powershell
agent-kakao allow-any
agent-kakao read "가족" -n 20
```

| 명령 | 효과 |
|---|---|
| `allow-any` | 모든 방 읽기 허용(`read_any`). 전송은 허용 목록에서 `send`가 켜진 방만 |
| `allow-any --send` | 모든 방에 전송까지 허용(`send_any`). `send_enabled: false`와 한도는 그대로 적용 |
| `allow-any --off` | 허용 목록 방식으로 돌아감 |

모든 방을 열면 단톡방에서 아무나 쓴 지시문도 에이전트가 읽습니다. 전송까지 열면 제목을 잘못 짚거나 메시지 속 지시에 속았을 때 엉뚱한 방으로 보낼 수 있습니다. 보내는 방은 허용 목록으로 관리하세요.

작업 종류를 막는 안전 모드(`safe-mode on`, `strict`, `off`, `status`)는 [안전 모드](SAFETY.md#안전-모드)에 있습니다.

## 설정 파일

경로는 Windows `%USERPROFILE%\.agent-kakao\config.json`, macOS `~/.agent-kakao/config.json`입니다. 환경 변수 `AGENT_KAKAO_HOME`으로 위치를 바꿀 수 있습니다.

다음은 **전송을 허용한** 예시입니다. 가족방에는 보낼 때마다 확인 창을 띄우고 한 메시지를 300자로 제한합니다.

```json
{
  "send_enabled": true,
  "files": true,
  "keywords": ["급함", "회의", "마감"],
  "defaults": { "max_per_minute": 10, "min_interval_s": 3 },
  "rooms": {
    "me": { "title": "내 이름", "send": true },
    "family": { "title": "가족", "send": true, "approve": true, "max_chars": 300 }
  }
}
```

읽는 규칙은 다음과 같습니다.

- 전송하려면 전체 스위치 `send_enabled`와 방의 `send`가 모두 켜져야 합니다.
- 표의 기본값은 **키가 없을 때** 적용됩니다. `init`이 저장하는 값과 다를 수 있습니다.
- 방별 값이 `defaults`보다, `defaults`가 표의 기본값보다 우선합니다.
- "전체" 키는 최상위에, "방별" 키는 `defaults`나 각 방에 둡니다.
- 한도 값을 `null`로 두면 그 검사를 끕니다.

| 이름 | 위치 | 기본값 | 뜻 |
|---|---|---|---|
| `send_enabled` | 전체 | `true` | 모든 전송·수정·삭제·방 정리·나가기의 스위치. `false`면 방 설정과 상관없이 모두 거부 |
| `files` | 전체 | `true` | `files` 명령과 다운로드 폴더의 `ocr` 허용. 이 폴더에는 모든 방의 파일이 섞여 있으니, 막으려면 `false` |
| `read_any` | 전체 | `false` | 허용 목록에 없는 방도 정확한 제목으로 읽기. `send_any`를 켜면 읽기도 허용됨 |
| `send_any` | 전체 | `false` | 허용 목록에 없는 방에도 정확한 제목으로 보내기(`send_enabled`도 필요) |
| `safe_mode` | 전체 | `false` | `true`면 수정·삭제·나가기 등을 거부하고 예약 메시지를 보내지 않음. `"strict"`면 일반 전송도 거부. [안전 모드](SAFETY.md#안전-모드) |
| `mcp_tools` | 전체 | `all` | MCP 도구 묶음: `read`, `send`, `all`. `agent-kakao mcp --tools`가 우선 |
| `leave_channels_max` | 전체 | 없음 | `leave-channels` 한 번에 나갈 수 있는 방 수. 넘으면 `leave_cap`으로 거부 |
| `experimental` | 전체 | `false` | 채널 필터 칩을 누르는 명령(`channels`, `leave --channel`, `leave-channels`) 허용 |
| `history_export` | 전체 | `false` | 윈도우에서 `history`가 스크롤 대신 카톡의 "대화 내용 저장"(채팅창에서 Ctrl+S)으로 대화 전체를 읽음. [한계와 주의](TROUBLESHOOTING.md#한계와-주의) |
| `room_search` | 전체 | `false` | macOS에서 대화 목록(최근 방 200개)에 없는 방을 카톡의 방 검색으로 찾아 엶. 카톡이 잠깐 맨 앞으로 나옴. [한계와 주의](TROUBLESHOOTING.md#한계와-주의) |
| `keywords` | 전체 | 없음 | `digest`·`missed`가 세고 `watch`가 찾는 단어 |
| `mention_names` | 전체 | 없음 | `autoreply --mention`이 반응할 이름(방에서 쓰는 내 이름 외에) |
| `download_dir` | 전체 | 윈도우 `문서\카카오톡 받은 파일`, 맥 `~/Downloads` | 카톡이 파일을 저장하는 폴더. 맥의 다운로드 폴더에는 다른 앱이 받은 파일도 있어서, `download_dir`를 정하지 않으면 맨 위 단계만 봄. 윈도우 폴더와 직접 정한 폴더는 하위 폴더까지 봄 |
| `download_top_only` | 전체 | `false` | `true`면 `download_dir`가 홈 폴더, `~/Downloads`, `~/Documents`나 그 위 폴더(드라이브 루트 등)처럼 넓은 폴더일 때 맨 위 단계만 봄(`files`, `ocr`) |
| `send` | 방별 | `true` | 이 방에 보내기. `false`면 읽기 전용. `add`는 `true`, `add --read-only`는 `false`로 적음. `defaults`에 `"send": false`를 두면 키가 없는 방이 모두 읽기 전용 |
| `approve` | 방별 | `false` | 보낼 때마다 PC에 예/아니요 창을 띄움(2분 지나면 보내지 않음) |
| `signature` | 방별 | 없음 | 보내는 메시지 아래에 붙일 한 줄 |
| `queue_when_locked` | 방별 | `true` | PC나 맥이 잠겨 있으면 대기열에 넣었다가 `run`·`flush`가 보냄 |
| `max_per_minute` | 방별 | 10 | 1분에 보낼 수 있는 수(모든 방 합계) |
| `min_interval_s` | 방별 | 3 | 한 방에 보내는 최소 간격(초) |
| `max_sends` | 방별 | 없음 | 그 방에 보낼 수 있는 총 개수 |
| `max_chars` | 방별 | 1000 | 메시지 길이 한도(서명 포함) |
| `duplicate_window_s` | 방별 | 60 | 같은 방에 같은 글을 이 시간(초) 안에 다시 보내면 거부 |
| `max_unconfirmed` | 방별 | 2 | 전송 확인이 이만큼 연달아 안 되면 모든 전송을 멈춤 |
| `autoreply_max_per_hour` | 방별 | 없음 | `autoreply`가 한 방에 한 시간 동안 보낼 수 있는 답장 수. 넘으면 건너뜀(`autoreply_cap`) |
| `keep_messages` | 방별 | 전부 | 로컬 로그에 남길 메시지 수 |
| `reply_wait_s` | 방별 | 없음 | 상대가 답하거나 이 시간이 지날 때까지 다음 전송을 막음. `ask`·`wait`의 기본 대기 시간 |
| `poll_s` | 방별 | 2 | `ask`·`wait`가 방을 다시 읽는 간격(초) |
| `auto_open` | 방별 | `true` | 닫힌 허용 방을 대화 목록 검색으로 엶 |
| `lock_wait_s` | `defaults`만 | 60 | 다른 명령이 카톡을 쓰는 동안 줄 서서 기다리는 시간(초). 넘으면 `busy` |

### 1.1.0 이하에서 올리는 경우

- 직접 적은 값은 그대로입니다. 키가 없으면 `send_enabled`, `files`, 방의 `send`가 켜진 것으로 보니, 막으려면 `false`를 적으세요.
- 예전에 `--send` 없이 넣은 방은 `"send": false`로 저장되어 계속 읽기 전용입니다.
- `strict`로 바꾼 뒤에는 실행 중인 agent-kakao 프로세스(`mcp`, `run`, `watch`)를 다시 시작하세요. 1.1.0 프로세스는 `"strict"`를 그냥 켜짐으로 읽고 `true`로 저장해 단계를 낮출 수 있습니다.

## MCP 설정

클라이언트별 설정은 [README의 AI 에이전트 연결](../README.md#ai-에이전트-연결)에 있습니다. `agent-kakao mcp`는 표준입출력 MCP 서버를 띄웁니다. 도구는 `kakao_read`, `kakao_send`처럼 명령마다 하나씩 있고 CLI와 같은 JSON을 돌려줍니다. 도구 이름 전체는 [명령어 레퍼런스](COMMANDS.md)에 있습니다.

### 도구 묶음

`--tools` 없이 `["mcp"]`만 주고 설정에 `mcp_tools`도 없으면 **모든 도구**를 내놓습니다. 도구를 노출해도 전송 권한과 방 설정은 따로 적용됩니다.

| 묶음 | 도구 | `tools/list` |
|---|---|---|
| `read` | `skills`, `status`, `doctor`, `rooms`, `folders`, `members`, `read`, `history`, `full`, `recent`, `missed`, `unread`, `search`, `digest`, `todos`, `stats`, `safe_mode`(17개) | 약 9.6KB |
| `send` | `read`에 `send`, `send_result`, `ask`, `wait`, `queue`, `cancel`을 더함(23개) | 약 12.2KB |
| `all`(기본) | 모든 MCP 도구(37개, `reply`·`react` 포함) | 약 22.4KB |

- 클라이언트 설정의 `args`에 `"--tools", "read"`처럼 지정합니다.
- config.json의 `"mcp_tools": "read"`는 모든 클라이언트에 적용되고, `--tools`가 그보다 우선합니다.
- 묶음 밖의 도구를 부르면 `tool_not_in_profile` 오류(`retry: no`)가 납니다.

### uvx와 직접 호출

설치하지 않았다면 uvx가 PyPI에서 받아 띄웁니다. 이 예시는 모든 도구를 내놓습니다.

```json
{ "mcpServers": { "agent-kakao": { "command": "uvx", "args": ["agent-kakao", "mcp"] } } }
```

프로토콜을 직접 보려면 이렇게 호출합니다.

```powershell
'{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"kakao_read","arguments":{"alias":"me","n":5}}}' | agent-kakao mcp
```

## CLI 전용 명령

아래 명령은 일부러 MCP에 넣지 않았습니다. MCP로 붙은 에이전트는 스스로 범위를 넓히거나, 프로그램을 실행하거나, 혼자 방을 나갈 수 없습니다.

| 명령 | MCP에 없는 이유 |
|---|---|
| `init`, `add`, `remove`, `allow-any` | 허용 목록과 설정을 바꿉니다 |
| `safe-mode off` | 에이전트가 스스로 범위를 넓힐 수 없게 합니다. `kakao_safe_mode`는 `off`를 거부합니다 |
| `reset` | 전송 중단을 풉니다. 사람이 카톡을 확인한 뒤 합니다 |
| `watch --hook`, `--webhook`, `--ndjson`, `autoreply` | 메시지마다 명령을 실행하거나 밖으로 보냅니다. MCP의 `kakao_watch`에는 hook과 webhook이 없습니다 |
| `flush`, `run` | 대기열을 사람 없이 보냅니다. 직접 또는 작업 스케줄러로 시작합니다 |
| `leave`, `channels`, `leave-channels` | 되돌릴 수 없거나 필터 칩 클릭이 오작동할 수 있어 사람이 화면을 봅니다 |
| `selftest` | 실제 메시지를 보내고 고치고 지웁니다. 사람이 지켜봅니다 |
| `self-update` | pip를 실행합니다 |
| `open-windows` | 셸용 빠른 점검입니다. `kakao_status`가 같은 창 목록을 알려줍니다 |
| `mcp` | 서버 자체입니다 |

셸이나 파일 접근 권한이 있는 에이전트에게는 MCP 제한이 적용되지 않습니다([접근 범위](SAFETY.md#접근-범위)).
