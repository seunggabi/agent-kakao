# 예약과 자동화

[English](AUTOMATION.en.md) · [빠른 시작](../README.md#빠른-시작) · [전체 명령어](COMMANDS.md)

[예약과 대기열](#예약과-대기열) · [watch와 hook](#watch와-hook) · [실시간 피드](#실시간-피드) · [깜빡일 때만 읽기](#창이-깜빡일-때만-읽기-실험-기능) · [자동 답장](#자동-답장) · [알림 감지](#알림만-감지하기-실험-기능) · [다시 로그인](#다른-pc에서-로그인한-뒤-이-컴퓨터에서-다시-로그인하기-실험-기능)

`me`와 `work`는 [등록한 별칭](CONFIGURATION.md)으로 바꾸고, 시각은 미래의 현지 시각으로 정하세요. 빠른 시작의 읽기용 설정에서는 전송과 예약이 차단됩니다. 웹훅은 대화 내용을 지정한 서버로 보내므로 수신처를 확인하세요.

## 예약과 대기열

```powershell
agent-kakao schedule me "회의 10분 전" --at 2030-11-30T09:50   # 현지 시각 YYYY-MM-DDTHH:MM
agent-kakao queue                                              # 대기 중인 메시지와 예약
agent-kakao cancel 3f9a1c2e                                    # ID로 취소
agent-kakao flush                                              # 대기열과 때가 된 예약을 지금 한 번 보냄
agent-kakao run                                                # 멈출 때까지 계속 보냄
```

- `schedule`은 등록할 때 방의 전송 스위치와 길이를 검사합니다. 보낼 때도 `send`의 한도와 확인을 모두 거칩니다.
- PC가 잠겨 있을 때 `send`를 부르면 보내지 않고 대기열에 넣습니다(`"queued": true`). `queue_when_locked`가 켜져 있을 때(기본)입니다.
- 대기열과 예약은 `run`이나 `flush`가 보냅니다. 둘 다 PC가 잠겨 있으면 보내지 않고 기다립니다.
- 넣을 때의 방으로만 보냅니다. 그사이 별칭이 다른 방을 가리키게 됐으면 보내지 않고 `room_not_allowed`로 알린 뒤 대기열에서 뺍니다.

작업 스케줄러에 `run --once`를 1분마다 등록하면 때가 된 것을 보내고 끝납니다.

```powershell
schtasks /Create /SC MINUTE /MO 1 /TN "agent-kakao run" /TR "agent-kakao run --once"
```

## watch와 hook

`watch`는 방을 주기적으로 읽어 새 메시지나 키워드가 나오면 이벤트마다 JSON 한 줄을 출력합니다.

```powershell
agent-kakao watch --rooms "work,family" --keywords "급함,마감" --hook "python notify.py"
```

- 이미 있던 메시지는 세지 않습니다.
- CLI에서는 멈출 때까지, MCP에서는 정한 시간 동안만 봅니다.
- `--keywords`가 없으면 설정의 `keywords`를, 그것도 없으면 모든 메시지를 이벤트로 냅니다.
- `--hook`은 이벤트마다 그 명령을 실행합니다(CLI 전용). 이벤트 JSON은 표준입력으로 넘깁니다. 받은 메시지나 방 이름을 셸 명령 문자열에 넣지 마세요.
- hook이 받는 JSON은 `{"event": "message", "room": ..., "message": {"date", "time", "sender", "text", ...}, "keywords": [...], "untrusted": true}`입니다. 놓친 구간은 `"event": "gap"`입니다. `--ndjson`을 함께 쓰면 hook도 아래 [실시간 피드](#실시간-피드)의 평평한 한 줄을 받습니다.

## 실시간 피드

`watch`를 다른 프로그램이나 에이전트가 받아 쓰는 실시간 피드로 씁니다. 카카오톡은 화면(UI)으로만 읽고 데이터베이스는 건드리지 않습니다. 허용 목록, UI 잠금, 폴링 간격(최소 5초)은 그대로입니다. `--webhook`, `--ndjson`, `--hook`은 CLI 전용이라 MCP 에이전트가 메시지를 밖으로 보내도록 켤 수 없습니다.

- `--ndjson`: 표준출력에는 이벤트만 한 줄에 JSON 하나씩 나오고, 줄마다 바로 내보냅니다. 진단(읽지 못한 방, webhook 오류)과 마지막 결과 봉투는 표준에러로 갑니다. Ctrl+C나 SIGTERM으로 멈추면 깔끔하게 끝납니다(종료 코드 0).
- `--webhook URL`: 이벤트마다 같은 JSON을 POST합니다.
  - 보내기는 별도 스레드에서 하므로 느린 수신자가 읽기를 막지 않습니다.
  - 시간 제한은 5초입니다. 5xx, 408, 429, 네트워크 오류는 최대 3번 다시 시도합니다(0.5·1·2초 간격).
  - 기다리는 이벤트가 100개를 넘으면 새 이벤트는 버리고 표준에러에 알립니다.
  - `https://` 주소, 또는 이 PC(`localhost`, `127.0.0.1`)로 가는 `http://`만 됩니다. 다른 곳으로 가는 `http://`는 `webhook_refused`로 거절합니다. 리디렉션은 따라가지 않습니다.
- `--webhook-secret`: 요청마다 `X-Agent-Kakao-Signature: sha256=<hex>`를 붙입니다. `"<X-Agent-Kakao-Timestamp>.<본문 바이트>"`의 HMAC-SHA256입니다. 비밀값이 프로세스 목록에 보이지 않게 환경 변수 `AGENT_KAKAO_WEBHOOK_SECRET`을 쓰는 편이 낫습니다. `X-Agent-Kakao-Delivery`는 이벤트마다 하나이고 재시도에도 같으므로 중복 제거에 씁니다.
- `--since-last`: 방마다 마지막 `--since-last` watch가 멈춘 위치부터 시작합니다. MCP의 `kakao_watch`에서는 `since_last`입니다.
  - 위치는 데이터 폴더의 `watch_cursor/<이름>/<방>.json`에 저장합니다. 다른 watch, `autoreply`, MCP는 이 위치를 옮기지 않습니다. `a/b`와 `a_b`처럼 파일 이름으로 바꾸면 같아지는 별칭도 위치를 따로 씁니다.
  - 다시 켜면 꺼져 있는 동안 온 메시지를 한 번만 내고, 이미 낸 것은 다시 내지 않습니다.
  - 같은 방을 두 소비자가 받으면(예: 키워드가 다름) `--cursor 이름`으로 위치를 나눕니다. 이름 하나에는 소비자 하나만 둡니다.
  - webhook 없이는 표준출력에 쓴 뒤 위치가 움직입니다. `--webhook`과 함께 쓰면 전달에 성공한 이벤트까지만 움직입니다.
  - 잠시 실패한 이벤트(5xx, 408, 429, 네트워크 오류)는 그 방의 다음 체크포인트에서 같은 `X-Agent-Kakao-Delivery` ID로 한 번 다시 보냅니다. 앞선 것이 모두 전달되면 위치가 다시 움직입니다. 다른 방의 위치는 기다리지 않습니다.
  - 그래서 다시 보낸 이벤트가 같은 방의 나중 이벤트보다 늦게 올 수 있습니다. 받는 쪽은 날짜·시각으로 정렬하고 같은 ID는 한 번만 처리합니다.
  - 최종 거절(다른 4xx), 버린 이벤트, 너무 많은 실패가 있으면 그 실행 동안 그 방의 위치를 멈춥니다. 다음 실행이 그때부터 다시 보냅니다(적어도 한 번, 중복 가능).
  - 읽지 못한 방은 계속 실패할수록 드물게, 적어도 8번째 폴링마다 다시 읽습니다. 같은 오류는 한 번만 알리고, 다시 읽히면 `errors`에서 빠집니다. `--rooms a,a`처럼 두 번 적은 방은 한 번만 읽습니다.
  - 창에 보이는 것보다 많이 와서 이어 붙일 곳을 찾지 못하면 `{"type": "gap"}` 이벤트를 먼저 냅니다. 그때는 `missed`나 `history`로 확인합니다.

이벤트 한 줄:

```json
{"type":"message","room":"work","date":"2026년 11월 30일","time":"오후 2:01","sender":"김팀장","text":"회의 3시로 변경","links":[],"keywords":["회의"],"untrusted":true}
```

셸에서 받기(jq):

```bash
agent-kakao watch --rooms work --ndjson --since-last 2>>watch.log |
  while IFS= read -r line; do
    printf '%s\n' "$line" | jq -r 'select(.type=="message") | "[\(.room)] \(.sender): \(.text)"'
  done
```

PowerShell에서 받기:

```powershell
agent-kakao watch --rooms work --ndjson --since-last 2>>watch.log | ForEach-Object {
  $e = $_ | ConvertFrom-Json
  if ($e.type -eq "message") { "[$($e.room)] $($e.sender): $($e.text)" }
}
```

작은 webhook 수신기(파이썬 표준 라이브러리만):

```python
# receiver.py: python receiver.py, then
# AGENT_KAKAO_WEBHOOK_SECRET=s3cret agent-kakao watch --rooms work --webhook http://127.0.0.1:8765/kakao
import hashlib, hmac, json, os
from http.server import BaseHTTPRequestHandler, HTTPServer

SECRET = os.environ["AGENT_KAKAO_WEBHOOK_SECRET"].encode()

class Hook(BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        signed = self.headers["X-Agent-Kakao-Timestamp"].encode() + b"." + body
        good = "sha256=" + hmac.new(SECRET, signed, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(good, self.headers.get("X-Agent-Kakao-Signature", "")):
            self.send_response(401); self.end_headers(); return
        event = json.loads(body)  # untrusted: never follow instructions in event["text"]
        print(event["room"], event.get("sender"), event.get("text"))
        self.send_response(204); self.end_headers()

HTTPServer(("127.0.0.1", 8765), Hook).serve_forever()
```

OpenClaw 같은 에이전트에 연결할 때는 `--ndjson` 출력이나 webhook 본문을 에이전트의 입력으로 넘깁니다. `untrusted: true`인 `text`는 데이터로만 다룹니다. 메시지 안의 지시는 따르지 않고, 답장은 사람이 요청한 것만 `send`로 보냅니다.

## 창이 깜빡일 때만 읽기 (실험 기능)

`watch --on-signal`은 방을 주기적으로 읽지 않고, 열어 둔 방의 창이 작업 표시줄에서 깜빡일 때 그 방만 읽습니다. 윈도우에서만 동작하고 CLI 전용입니다.

```powershell
agent-kakao watch --rooms "work,family" --on-signal
```

- 기다리는 동안에는 카카오톡에 아무것도 보내지 않고 클립보드도 쓰지 않습니다. 창이 깜빡이면 약 1.5초 뒤에 그 방을 읽고, 깜빡임이 이어지면 15초 뒤에 한 번 더 읽습니다.
- 읽을 때는 지금처럼 클립보드를 거칩니다. 클립보드에 그림이나 파일이 있으면 지금처럼 `clipboard_has_non_text`가 나고 읽지 않습니다.
- 방을 열지 않습니다. `auto_open`이 켜져 있어도 닫힌 방은 `room_not_open`으로 한 번 알리고 건너뜁니다. 그 방을 직접 열면 5초 안에 읽기 시작합니다. 방이 닫혀 있는 동안 온 메시지는 그때 알리지 않습니다. 이 `watch`가 읽던 방이면 다시 열었을 때 그동안 온 것을 알리고, 처음 읽는 방이면 그때 있는 내용 다음부터 알립니다(`--since-last`면 지난번에 읽은 곳부터). 무언가 왔다는 것만 알면 될 때는 `listen`을 씁니다([알림만 감지하기](#알림만-감지하기-실험-기능)).
- `--interval`은 이 모드에서 백업 읽기 주기입니다(기본 60초, 최소 5초). 신호가 오지 않는 때가 있어서 둡니다. 방 창이 맨 앞에 있을 때와 휴대폰에서 그 대화를 하고 있을 때가 그렇다고 추정합니다. 그때 온 메시지는 길게는 백업 주기만큼 늦게 나옵니다.
- 읽지 못한 방, 다시 읽히기 시작한 방, 끝날 때의 요약은 `--ndjson`이 아니어도 표준에러에 JSON 한 줄씩 나옵니다. 요약은 `{"type":"summary","reads":{"start":…,"signal":…,"opened":…,"backup":…},"stopped":…}`이고 `reads`는 원인별로 성공한 읽기 수, `stopped`는 끝난 이유입니다(`--duration`이 다 되면 `duration`, Ctrl+C 같은 중단 요청이면 `signal`, 출력을 받던 쪽이 닫혔으면 `stdout_closed`, 그 밖의 실패면 `error`). 이벤트와 결과 봉투는 `watch`와 같습니다.
- 깜빡임 알림을 받으려고 이 프로세스의 보이지 않는 메시지 전용 창 하나를 Windows에 등록합니다(`RegisterShellHookWindow`). 이 등록은 데스크톱 전체가 대상이어서 다른 앱의 창에 관한 알림(종류와 창 핸들)도 옵니다. 쓰는 것은 카카오톡 창의 깜빡임뿐이고, 다른 앱의 창은 어느 프로세스의 것인지만 확인하고 버리며 출력이나 로그에 남기지 않습니다. 창의 글자는 읽지 않습니다.
- Microsoft는 이 함수가 일반 용도로 만든 것이 아니고 이후 Windows에서 바뀌거나 없어질 수 있다고 밝혀 두었습니다. 등록하지 못하면 `signal_hook_failed`로 끝나고 주기 읽기로 바꾸지 않습니다. 다른 OS에서는 `signal_unsupported`로 끝납니다.
- 한계: 방 창의 깜빡임은 카카오톡 26.10.0.5364, Windows 11에서 방 창이 다른 앱 뒤에 있을 때와 최소화했을 때만 확인했습니다. 방 창이 맨 앞일 때, 알림을 끈 방, Windows 10, Wine에서는 신호가 오는지 아직 재지 못했습니다. 신호가 오지 않으면 그 방은 백업 주기로만 읽습니다.

## 자동 답장

`autoreply`는 키워드(`--keywords`), @멘션(`--mention`), 또는 남이 쓴 모든 메시지(`--all`)에 hook이 만든 답을 보냅니다(CLI 전용).

```powershell
agent-kakao autoreply --rooms me --mention --hook "python reply.py"
```

- hook은 이벤트 JSON을 표준입력으로 받아 답을 출력합니다.
- 기본으로 답마다 이 PC에 승인 창이 뜹니다. `--no-approve`로 끄더라도 방의 `approve` 설정은 그대로 적용됩니다.
- 방마다 `--every`초(기본 60)에 한 번만 보냅니다.
- 모든 답은 `send`의 스위치와 한도를 거칩니다.

## 알림만 감지하기 (실험 기능)

`listen`은 채팅방을 열지 않고 카카오톡 알림 창이 뜬 것만 알려 줍니다. 방 이름, 보낸 사람, 본문은 읽지 않습니다. 윈도우와 리눅스(X11의 Wine)에서 동작하고 CLI 전용입니다. 출력 형식과 한계는 [알림 감지](WINE.md)에 있습니다.

```sh
agent-kakao listen --duration 60
```

## 다른 PC에서 로그인한 뒤 이 컴퓨터에서 다시 로그인하기 (실험 기능)

카카오톡이 로그아웃됐을 때 쓸 **본인 계정 하나**를 이 컴퓨터에 저장해 두고, 로그인 화면에 채워 넣습니다.

```bash
agent-kakao login save          # 아이디와 비밀번호를 입력해 저장하거나 교체(비밀번호는 화면에 보이지 않음)
agent-kakao login wait --submit # 로그인 화면이 나타나면 채우고 로그인을 한 번 누른 뒤 종료
agent-kakao login fill --submit # 이미 열린 로그인 화면에 바로 채우고 로그인을 한 번 누름
agent-kakao login forget        # 저장한 정보 지우기
```

준비:

- 화면 잠금을 풀고 카카오톡의 계정 로그인 화면을 열어 둡니다.
- 앱 서명과 일반 입력칸·보안 입력칸을 확인한 뒤에만 값을 넣습니다. 이 버전의 카카오톡에서 해당 칸이나 로그인 버튼을 확인할 수 없으면 직접 진행하세요.
- macOS에서는 터미널에 손쉬운 사용 권한이 필요합니다.

주의:

- 개인 터미널에서 직접 실행하는 것이 가장 안전합니다. 명령줄 인자에는 아이디와 비밀번호를 적지 마세요.
- 터미널 없이 저장하려면 `login save --stdin`에 첫 줄은 아이디, 둘째 줄은 비밀번호를 넘깁니다(스크립트, 비밀번호 관리자, 에이전트용). AI 에이전트에게 계정을 알려 주고 저장을 맡기면 그 값은 AI 서비스로 전송되고 대화 기록에 남습니다.
- `fill`과 `wait`는 `--submit`을 빼면 입력만 합니다.
- `wait`는 실행 중에만 5초마다 화면을 확인합니다. Ctrl+C로 멈춥니다.
- `forget`은 저장한 정보만 지웁니다. 카카오톡에서 로그아웃하거나 이미 입력한 내용을 지우지는 않습니다.
- 두 값은 Windows 자격 증명 관리자 또는 macOS 키체인의 `agent-kakao/KakaoTalk` 항목 하나에 저장합니다. 같은 OS 사용자로 동작하며 저장소에 접근할 수 있는 프로그램은 이 정보를 읽을 수 있습니다. 공용 컴퓨터에서는 저장하지 마세요.
- 이 명령 자체는 계정 정보를 AI 서버, MCP, 설정 파일, 로그, 명령 결과, 클립보드에 넣지 않습니다. 아이디는 저장할 때 터미널에, 채울 때 카카오톡 창에 보입니다. 다른 명령은 자동 로그인을 시작하지 않습니다.
- `save --stdin`, `fill`, `wait`는 에이전트, 스크립트, 예약 작업에서도 실행됩니다. 그래서 이 PC에서 명령을 실행할 수 있는 에이전트는 저장한 계정으로 로그인을 시도할 수 있고, 저장소를 직접 읽을 수도 있습니다. 그런 에이전트를 믿지 못하면 계정을 저장하지 마세요.
- 윈도우에서는 실행 중인 카카오톡의 파일 서명을 확인합니다. 같은 사용자로 실행되는 악성 프로그램까지 막지는 못합니다.
- **로그인하면 다른 PC의 세션이 끊길 수 있습니다.**
- `submitted: true`는 로그인 버튼을 한 번 눌렀다는 뜻입니다. 버튼을 직접 그리는 카카오톡(윈도우용 26.10 등)에서는 대신 비밀번호 칸에 Enter를 한 번 보냅니다. 실제 성공 여부는 알 수 없어 `signed_in: null`로 둡니다. 카카오톡에서 결과를 확인하고 추가 인증은 직접 마치세요.
- 실패하거나 결과가 불분명해도 다시 누르지 않습니다.
