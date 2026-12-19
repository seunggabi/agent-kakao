# 리눅스에서 Wine 카카오톡 팝업 감지하기

[English](WINE.en.md) · [자동화](AUTOMATION.md) · [README](../README.md)

리눅스에서 Wine으로 실행한 카카오톡의 알림 팝업을 `listen`으로 감지하는 방법을 다룹니다.

`listen`은 다음 릴리스에 포함되는 실험 기능이라 지금은 소스에서 설치해야 합니다. 아래 명령은 저장소 체크아웃에서 실행합니다. `listen`은 카톡을 열거나 키를 보내지 않고, 새로 뜬 팝업 후보만 알려 줍니다. 포커스와 클립보드를 바꾸지 않고, 대화나 로그인 정보를 저장하지 않습니다. 카톡이 꺼져 있으면 실행될 때까지 기다립니다.

## 출력

- **표준 출력:** 팝업 후보마다 JSON 한 줄(NDJSON). 필드는 `type`, `source`, `timestamp`, `untrusted`뿐입니다.
- **표준 오류:** 시작할 때와 실행 상태가 바뀔 때 `status`, 약 10초마다 `heartbeat`, 오류는 `error`, 끝날 때 `summary`.
- 방 이름, 보낸 사람, 본문, 창 제목은 읽지 않습니다. 윈도우용 카카오톡 26.10은 알림 글자를 직접 그려서 읽을 수 있는 본문도 없습니다.

```json
{"type":"status","source":"x11","running":true}
{"type":"popup","source":"x11","timestamp":"2026-12-17T00:00:00.000+00:00","untrusted":true}
```

`popup`과 `running`을 읽는 법:

- `running`은 카카오톡 프로세스가 보인다는 뜻입니다. 로그인 화면에서도 참입니다.
- 윈도우에서는 항상 위에 뜨는 알림 창만 `popup`으로 봅니다.
- 리눅스 X11에서는 그 구분이 안 되어 카톡의 메뉴, 이모티콘 선택 창, 툴팁도 `popup`으로 나올 수 있습니다.
- Flatpak처럼 PID 네임스페이스가 분리된 Wine과 Wine의 Wayland 드라이버에서는 `running`이 참이어도 `popup`이 나오지 않습니다. Wayland 전용 세션은 지원하지 않습니다.
- X11에서 여러 Wine 환경을 함께 돌리면 같은 사용자의 다른 카톡 창도 잡힐 수 있습니다.
- 메시지 건수나 로그인 성공 여부는 판단할 수 없습니다.
- macOS는 지원하지 않습니다(`unsupported_platform`).

## 1. 리눅스에서 실행하기

카톡을 실행하는 사용자와 같은 X11 데스크톱에서 저장소 루트를 열고 실행합니다. Python 3.11 이상과 시스템 libX11이 필요하고, Windows Python은 필요 없습니다.

```sh
python3 -m agent_kakao.cli listen --duration 60
```

- 리눅스의 기본 소스는 `x11`입니다(`--source auto|x11|win32`).
- `--duration`을 빼면 Ctrl+C나 SIGTERM으로 멈출 때까지 실행합니다.

## 2. Wine 안에서 실행하기

카톡과 같은 Wine 환경에서 Windows Python을 실행하면 `win32` 소스가 카카오톡 프로세스의 창 표시 이벤트를 관찰합니다. 1번과 함께 쓰면 같은 팝업이 두 번 오니 한 경로만 고릅니다.

1. [Python 공식 Windows 배포본](https://www.python.org/downloads/windows/)의 64비트 embeddable ZIP을 신뢰할 수 있는 위치에 풉니다.
2. 그 안의 `python.exe`의 리눅스 절대 경로를 `AGENT_KAKAO_WINE_PYTHON`에 지정합니다. 체크아웃의 `build/wine-python/python.exe`에 풀었다면 생략합니다.
3. `WINEPREFIX`는 카톡 바로가기와 같게 둡니다. 일반 환경이면 기본값 `~/.wine`입니다.

```sh
export AGENT_KAKAO_WINE_PYTHON="$HOME/win-python/python.exe"
./tools/wine-agent-kakao listen --duration 60
```

- 실행기는 저장소 소스와 Windows Python을 연결할 뿐, 카톡을 실행하거나 로그인하지 않습니다. Wine은 지정한 환경을 초기화하거나 갱신할 수 있습니다.
- `./tools/wine-agent-kakao mcp --tools read`로 조회용 MCP도 띄울 수 있습니다. MCP의 대화 조회는 카톡 창을 열거나 읽음 처리할 수 있습니다.

## 3. 웹훅으로 보내기

기본은 로컬 출력뿐입니다. `--webhook`을 주면 표준 출력과 같은 JSON만 그 주소로 POST합니다.

```sh
python3 -m agent_kakao.cli listen --webhook http://127.0.0.1:8765/kakao
```

- 주소는 HTTPS이거나, 이 PC(루프백)로 가는 HTTP여야 합니다. 주소에 아이디·비밀번호를 넣을 수 없습니다.
- `AGENT_KAKAO_WEBHOOK_SECRET`을 설정하면 [기존 웹훅 서명 방식](AUTOMATION.md#실시간-피드)으로 서명합니다.
- 재시도로 겹친 요청은 `X-Agent-Kakao-Delivery`로 가려냅니다.
- 메모리 대기열과 재시도 횟수에 한도가 있고, 다시 보낼 원본을 디스크에 저장하지 않습니다.

## 4. 터미널을 닫아도 계속 실행하기

Ubuntu 그래픽 세션에서 임시 사용자 서비스로 실행합니다. 상태와 팝업 시각은 사용자 저널에 남습니다.

```sh
systemd-run --user --collect --unit=agent-kakao-listen \
  --property=PartOf=graphical-session.target \
  --property=Restart=on-failure --property=RestartSec=5s \
  --working-directory="$PWD" /usr/bin/python3 -m agent_kakao.cli listen
journalctl --user -u agent-kakao-listen -f -o cat
```

- Ctrl+C는 로그 보기만 멈춥니다. 감지를 멈추려면 `systemctl --user stop agent-kakao-listen`을 실행합니다.
- 그래픽 세션이 끝나면 서비스도 멈추고, 다음 로그인 때 자동으로 시작하지 않습니다.

## 놓칠 수 있는 신호

- 그래픽 세션이 유지되고 절전에 들어가지 않아야 합니다.
- 화면 잠금, 트레이 숨김, 알림 끄기, 여러 알림 묶음, 팝업 재사용, 세션 종료 때는 신호가 빠질 수 있습니다. 창을 열거나 읽음 처리해 빠진 것을 채우지 않습니다.
- X11에서는 프로세스를 약 1초마다 확인하므로 최소화 직후 아주 짧게 뜬 창은 놓칠 수 있습니다. 창은 최대 4,096개까지 추적하고, 창 관리자 프레임은 4단계까지 찾습니다. X 서버 연결이 끊기면 감지기도 끝날 수 있습니다.
- X11 창 속성이나 프로세스 이름으로는 앱의 진위를 보장할 수 없습니다. 팝업을 근거로 자동 발송이나 권한 변경을 하지 않습니다.

## 로그인 없는 재현 테스트

```sh
python3 tests/wine_listen_check.py
```

Linux, Wine, Xvfb, xauth, dbus-run-session, Windows embeddable Python이 필요하고, 실제 카톡이나 계정은 필요 없습니다. 테스트 전용 임시 Wine 환경에서 모의 프로그램과 두 감지기를 실행해, 메인 창이 최소화된 상태에서 두 소스가 각각 팝업 3개를 감지하는지 확인합니다. 실제 카톡 알림 형식까지 검증하지는 않습니다.
