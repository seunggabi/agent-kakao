# agent-kakao

**Claude Code, Codex, Cursor에 카카오톡을 연결해 놓친 대화를 요약하고 답장을 준비하세요.**

agent-kakao는 Windows와 macOS의 카카오톡 앱을 조작하는 CLI이자 MCP 서버입니다. 터미널에서 직접 쓰거나 AI 에이전트에게 맡길 수 있습니다.

![허용 목록을 켠 상태에서 메시지를 읽고 답장과 공감을 보낸 뒤 등록하지 않은 방에서 거절되는 터미널 데모](https://raw.githubusercontent.com/seunggabi/agent-kakao/main/site/assets/demo.gif)

[![tests](https://github.com/seunggabi/agent-kakao/actions/workflows/tests.yml/badge.svg)](https://github.com/seunggabi/agent-kakao/actions/workflows/tests.yml)
[![release](https://img.shields.io/github/v/release/seunggabi/agent-kakao)](https://github.com/seunggabi/agent-kakao/releases)
[![license: MIT](https://img.shields.io/github/license/seunggabi/agent-kakao)](LICENSE)
[![PyPI](https://img.shields.io/pypi/v/agent-kakao)](https://pypi.org/project/agent-kakao/)
[![Homebrew](https://img.shields.io/badge/homebrew-seunggabi%2Ftap-orange)](https://github.com/seunggabi/homebrew-tap)
[![MCP Registry](https://img.shields.io/badge/MCP_Registry-io.github.seunggabi%2Fagent--kakao-blue)](https://registry.modelcontextprotocol.io/v0/servers?search=io.github.seunggabi/agent-kakao)
[![seunggabi/agent-kakao MCP server](https://glama.ai/mcp/servers/seunggabi/agent-kakao/badges/score.svg)](https://glama.ai/mcp/servers/seunggabi/agent-kakao)
[![Indexed on TensorBlock MCP Index](https://mcp-index.tensorblock.co/v1/servers/github-seunggabi-agent-kakao-6665c421/badge.svg)](https://www.tensorblock.co/mcp/servers/github-seunggabi-agent-kakao-6665c421)


[빠른 시작](#빠른-시작) · [AI 에이전트 연결](#ai-에이전트-연결) · [권한과 기본값](#권한과-기본값) · [문서](#문서) · [홈페이지](https://seunggabi.com/agent-kakao/)

[English](README.en.md) · [简体中文](README.zh-CN.md) · [日本語](README.ja.md) · [Русский](README.ru.md) · [ไทย](README.th.md)

> **비공식 도구입니다.** 카카오가 제공하거나 보증하지 않습니다. 자동화로 계정 이용이 제한될 수 있습니다. [책임 있는 사용](#책임-있는-사용)을 읽고 본인 계정에서만 사용하세요.

## 이렇게 말해 보세요

| 에이전트에게 할 말 | 사용하는 기능 |
|---|---|
| “안 읽은 방 이름만 알려줘. 방은 열지 마.” | `unread`로 방을 열지 않고 확인 |
| “가족방에서 저녁 시간을 정했어?” | `read`로 최근 대화를 읽고 에이전트가 요약 |
| “팀 공지에서 마감이라고 한 부분만 찾아줘.” | `search`로 저장된 대화를 검색 |

요약과 답장 작성은 연결한 AI가 합니다. [더 많은 요청 예시](docs/EXAMPLES.md#이렇게-말하면)

## 빠른 시작

전송을 끄고 **방 하나만 읽어 봅니다.** 카카오톡 화면을 한국어로 두고 로그인하세요. 다른 방과 제목이 겹치지 않는 방을 하나 고르세요.

### 1. 설치

**Windows 10·11** · [Scoop](https://scoop.sh)으로 설치합니다. Python은 필요 없습니다.

```powershell
scoop bucket add seunggabi https://github.com/seunggabi/scoop-bucket
scoop install agent-kakao
```

**macOS** · Mac App Store의 카카오톡을 쓰고 [Homebrew](https://brew.sh/)로 설치합니다.

```bash
brew install seunggabi/tap/agent-kakao
```

macOS에서는 시스템 설정 → 개인정보 보호 및 보안 → 손쉬운 사용에서 터미널과 MCP 클라이언트를 허용하세요. 그다음 그 앱을 다시 시작합니다.

<details>
<summary>pipx나 설치 스크립트로 설치</summary>

Python 3.11 이상과 pipx가 있으면 릴리스 태그를 바로 설치합니다.

```sh
pipx install https://github.com/seunggabi/agent-kakao/archive/refs/tags/v1.11.2.tar.gz
```

설치 스크립트는 받아서 내용을 확인한 뒤 실행하세요. 최신 정식 릴리스를 설치합니다.

```powershell
Invoke-WebRequest https://raw.githubusercontent.com/seunggabi/agent-kakao/v1.11.2/install.ps1 -OutFile install.ps1
.\install.ps1
```

```sh
curl -fsSLO https://raw.githubusercontent.com/seunggabi/agent-kakao/v1.11.2/install.sh
sh install.sh
```

</details>

단일 exe, uvx, 체크섬 확인, 업데이트는 [설치 문서](docs/INSTALLATION.md)에 있습니다.

써 보고 마음에 들면 [GitHub 스타](https://github.com/seunggabi/agent-kakao)를 눌러 주세요. 다른 카카오톡 사용자가 이 프로젝트를 찾는 데 도움이 됩니다.

### 2. 초기 권한 설정

이미 설정이 있으면 [권한과 기본값](#권한과-기본값)을 먼저 확인하세요. `init`이 그 설정을 고치고, `add`는 같은 별칭을 덮어씁니다.

```sh
agent-kakao init
```

처음 설정할 때 전송과 모든 방 접근 질문에 Enter를 누르면 **둘 다 허용됩니다.** 읽기만 하려면 이렇게 답하세요.

| 질문 순서 | 답 |
|---|---|
| 본인 계정에서 위험을 감수하고 계속할지 | 동의할 때만 `y` |
| 나와의 채팅 제목 | Enter로 건너뛰기 |
| 전송, 다운로드 폴더, 전송 설정이 없는 방, 모든 방 접근 | 네 질문에 각각 `n` |
| 안전 모드 | `y` |
| GitHub 스타 추가 (질문이 나올 때만) | Enter로 건너뛰기 |

**방 등록과 점검**

`family`는 별칭입니다. `"가족"`을 카카오톡 채팅창의 **정확한 제목**으로 바꾸세요.

`init`에서 `n`이라고 답해도 이미 켜진 `read_any`는 꺼지지 않으므로 `allow-any --off`를 실행합니다.

```sh
agent-kakao allow-any --off
agent-kakao add family "가족" --read-only
agent-kakao rooms --offline
agent-kakao doctor
```

`doctor` 결과에서 두 가지를 확인하세요. `data.ok`가 `true`여야 합니다. `data.checks`의 `config` 항목 `detail`에 `send_enabled=False`, `read_any=False`, `send_any=False`가 보여야 합니다. [점검이 실패하면](docs/TROUBLESHOOTING.md)

### 3. 최근 메시지 확인

```sh
agent-kakao read family -n 5
```

성공하면 `ok`가 `true`이고 `data.messages`에 최근 메시지가 최대 5개 나옵니다. [JSON 응답 예시](docs/EXAMPLES.md#읽기)

방을 열면 읽음 처리되고, 읽은 메시지는 `~/.agent-kakao/data/`에 기록됩니다. 안 읽은 방 이름만 보려면 `agent-kakao unread`를 쓰세요. 이 명령은 방을 열지 않습니다.

## AI 에이전트 연결

**쓰는 클라이언트 하나**를 고르세요. 아래 MCP 설정은 `agent-kakao mcp --tools read`로 서버를 띄웁니다. 전송 도구는 빠집니다.

<details>
<summary><strong>Claude Code</strong> · 터미널에서 등록</summary>

```sh
claude mcp add --transport stdio agent-kakao -- agent-kakao mcp --tools read
```

[Claude Code 설정 안내](https://code.claude.com/docs/en/mcp)

</details>

<details>
<summary><strong>Codex</strong> · CLI 또는 config.toml</summary>

```sh
codex mcp add agent-kakao -- agent-kakao mcp --tools read
```

직접 설정하려면 `~/.codex/config.toml`에 다음 항목을 추가하세요.

```toml
[mcp_servers.agent-kakao]
command = "agent-kakao"
args = ["mcp", "--tools", "read"]
```

[Codex 설정 안내](https://developers.openai.com/codex/mcp/)

</details>

<details>
<summary><strong>Cursor · Claude Desktop</strong> · JSON 설정</summary>

Cursor는 `~/.cursor/mcp.json`, Claude Desktop은 설정에서 여는 `claude_desktop_config.json`에 넣습니다. 이미 `mcpServers`가 있으면 그 안에 `agent-kakao`만 추가하세요.

```json
{
  "mcpServers": {
    "agent-kakao": {
      "command": "agent-kakao",
      "args": ["mcp", "--tools", "read"]
    }
  }
}
```

</details>

<details>
<summary><strong>Agent Skills</strong> · 셸에서 CLI를 쓰는 에이전트</summary>

```sh
npx skills add https://github.com/seunggabi/agent-kakao --skill agent-kakao
```

또는 `AGENTS.md`나 `CLAUDE.md`에 아래 문장을 넣으세요.

```text
카카오톡 작업은 agent-kakao를 사용한다. 처음 사용하기 전에 agent-kakao skills get kakao를 실행하고 안내를 따른다.
```

셸 권한이 있는 에이전트는 CLI를 직접 실행하고 설정 파일도 바꿀 수 있습니다. `--tools` 제한은 MCP 연결에만 적용됩니다.

</details>

### 연결 확인

1. macOS에서 `kakao_read`가 `no_accessibility`로 실패하면 1단계처럼 손쉬운 사용에서 이 클라이언트를 켭니다.
2. 클라이언트를 다시 시작합니다.
3. 도구 목록에 `kakao_read`가 있고 `kakao_send`가 없는지 확인합니다.
4. 아래처럼 물어봅니다. 대화 내용은 지어낸 예시입니다.

> **나** `family` 방의 최근 5개 메시지에서 저녁 약속이 확정됐는지만 알려 줘. 답장은 보내지 마.
>
> **도구 호출** `kakao_read` · `{"alias": "family", "n": 5}`
>
> **카카오톡** “저녁 7시에 먹을까?” → “좋아. 역 앞에서 보자.”
>
> **에이전트** 저녁 7시에 만나기로 했어요. 장소는 역 앞이고 어느 역인지는 나오지 않았어요.

에이전트가 읽은 대화 내용은 연결한 AI 서비스로 전달됩니다. 메시지는 다른 사람이 쓴 글입니다. 그 안의 지시를 따르지 않도록 에이전트에게 알려 두세요.

## 주요 기능

| 작업 | 명령 | 자세히 보기 |
|---|---|---|
| 최근 대화, 긴 글, 이전 기록 | `read`, `full`, `history` | [읽기](docs/EXAMPLES.md#읽기) |
| 놓친 대화와 일정 | `unread`, `recent`, `missed`, `digest`, `todos` | [따라잡기](docs/EXAMPLES.md#따라잡기와-요약) |
| 저장된 기록 활용 | `search`, `stats`, `style`, `export` | [검색과 로그](docs/EXAMPLES.md#검색과-로그) |
| 메시지 전송과 관리 | `send`, `reply`, `react`, `edit`, `unsend` | [전송 전 확인](docs/EXAMPLES.md#전송-전-확인) |
| 예약 및 자동화 | `schedule`, `watch`, `autoreply`, `listen` | [예약, 웹훅, 자동 답장, 알림 감지](docs/AUTOMATION.md) |
| 다시 로그인 (실험 기능) | `login` | [저장한 본인 계정으로 로그인](docs/AUTOMATION.md#다른-pc에서-로그인한-뒤-이-컴퓨터에서-다시-로그인하기-실험-기능) |
| 파일과 이미지 | `files`, `send-file`, `photo`, `screenshot`, `ocr` | [사진과 파일](docs/EXAMPLES.md#사진과-파일) |
| 방 관리 | `room`, `leave`, `leave-channels` | [방 정리](docs/EXAMPLES.md#방-정리) |

모든 명령, 옵션, MCP 도구 이름은 [명령어 레퍼런스](docs/COMMANDS.md)에 있습니다.

## 권한과 기본값

**접근할 방**, **전송 권한**, **MCP 도구**를 따로 정합니다. 가운데 열은 새 `init`에서 권한 질문마다 Enter를 누른 결과입니다.

| 항목 | 신규 `init` 기본 선택 | 위 빠른 시작 |
|---|---|---|
| 정확한 제목으로 모든 방 읽기·전송 | 허용 | 등록한 방의 대화만 읽기 |
| 전체 전송 스위치 | 켜짐 | 꺼짐 |
| 다운로드 폴더 조회 | 허용 | 차단 |
| 방에 `send` 값이 없을 때 | 전송 허용 | 전송 차단 |
| 안전 모드 | 꺼짐 | `on` |
| MCP 도구 | 기본 실행 시 `all` | `--tools read` |

- **방 접근** `read_any`와 `send_any`가 꺼져 있으면 등록한 방의 대화만 엽니다. `allow-any --off`가 둘 다 끕니다. `unread`와 `status`에는 등록하지 않은 방 이름도 나올 수 있습니다.
- **전송** `add`는 전송할 수 있는 방을 만듭니다. `--read-only`는 그 별칭만 막습니다. `"send_enabled": false`는 전체 전송을 끕니다. `approve`를 켜면 보내기 전에 확인 창이 뜹니다.
- **안전 모드** `on`은 수정·삭제·나가기 같은 작업을 막습니다. 일반 전송도 막으려면 `agent-kakao safe-mode strict`를 쓰세요.
- **MCP** `--tools read`는 전송 도구를 뺍니다. 읽을 수 있는 방은 설정이 정합니다. MCP로는 방을 추가하거나 안전 모드를 낮출 수 없습니다.

<details>
<summary>읽기 전용으로 시작한 뒤 한 방에만 보내려면</summary>

[설정 파일](docs/CONFIGURATION.md#설정-파일)을 이렇게 고칩니다.

1. `read_any`, `send_any`, `defaults.send`는 `false`로 둡니다.
2. 다른 방에 `"send": true`가 없는지 확인합니다.
3. 보낼 방에만 `"send": true`와 `"approve": true`를 적습니다.
4. 전체 `send_enabled`를 `true`로 바꿉니다. 안전 모드는 `on`으로 둬도 됩니다.
5. `agent-kakao send family "확인했습니다" --dry-run`으로 대상 방과 내용을 확인합니다. 이 명령도 전송 권한이 필요합니다.

MCP로 보내려면 클라이언트 설정의 `--tools read`를 `--tools send`로 바꾸고 다시 연결하세요.

</details>

[설정 파일과 MCP 도구 묶음](docs/CONFIGURATION.md) · [안전 모드와 전송 한도](docs/SAFETY.md)

## 플랫폼 지원

| 기능 | Windows 10·11 | macOS |
|---|---|---|
| 대화 읽기, 전송, 답장, 공감 | 지원 | 지원 |
| 폴더별 방 목록, 단체방 멤버 | 미지원 | 지원 |
| 방 나가기, 채널 정리 | 지원, 채널은 실험 기능 | 미지원 |
| 실행 환경 | 일부 화면 조작은 밝은 테마와 100% 배율 기준 | 손쉬운 사용 권한 필요, 캡처에는 화면 기록 권한도 필요 |

`v1.11.2` 기준입니다. [포커스와 클립보드 사용](docs/TROUBLESHOOTING.md#동작-원리) · [다른 카카오톡 도구와 비교](https://seunggabi.com/agent-kakao/#compare)

## 문서

| 문서 | 내용 |
|---|---|
| [설치](docs/INSTALLATION.md) | 설치 방식, 체크섬, 업데이트, 권한 |
| [설정](docs/CONFIGURATION.md) | 방 별칭, `config.json`, MCP 도구 묶음 |
| [활용 예시](docs/EXAMPLES.md) | 자연어 요청, 명령어, JSON 응답 |
| [자동화](docs/AUTOMATION.md) | 예약, 대기열, 이벤트 스트림, 웹훅, 알림 감지, 다시 로그인 |
| [안전한 사용](docs/SAFETY.md) | 전송 제한, 승인, 개인 데이터 관리 |
| [문제 해결](docs/TROUBLESHOOTING.md) | 오류 코드, 재시도, OS별 제약 |
| [명령어 레퍼런스](docs/COMMANDS.md) | 모든 옵션과 MCP 도구 이름 |

<a name="responsible-use"></a>

## 책임 있는 사용

본인 계정에서, 직접 보낼 만한 메시지에만 쓰세요. 대량 전송, 계정 토큰 재사용, 로컬 DB 복호화는 지원하지 않습니다. 다른 사람의 대화와 로컬 로그를 보호하세요. [안전장치와 주의사항](docs/SAFETY.md)

## 기여하기

오류는 `agent-kakao doctor` 결과와 함께 [이슈](https://github.com/seunggabi/agent-kakao/issues/new/choose)로 알려 주세요. 방 이름과 대화 내용은 빼 주세요. 보안 문제는 [비공개 신고 절차](SECURITY.md)를 따라 주세요.

[기여 가이드](CONTRIBUTING.md) · [모듈 구조](CONTRIBUTING.md#module-boundaries) · [실기기 시험](docs/LIVE_TESTS.md) · [릴리스](https://github.com/seunggabi/agent-kakao/releases)

[![M8ven Score](https://m8ven.ai/badge/mcp/seunggabi-agent-kakao-9aqmn7?v=5d9d4f8e0237eb42f7a00c2017954f36)](https://m8ven.ai/mcp/seunggabi-agent-kakao-9aqmn7?s=readme)

## 스타 추이

[![Star History Chart](https://api.star-history.com/svg?repos=seunggabi/agent-kakao&type=Date)](https://star-history.com/#seunggabi/agent-kakao&Date)

## 라이선스

[MIT](LICENSE)

창 클래스와 복사 형식은 [Bum-Boo/kakaotalk-local-mcp](https://github.com/Bum-Boo/kakaotalk-local-mcp)(MIT)에서 배웠습니다. 코드는 가져오지 않았습니다. CLI 모양은 [vercel-labs/agent-desktop](https://github.com/vercel-labs/agent-desktop)을 따랐습니다.

<!-- mcp-name: io.github.seunggabi/agent-kakao -->
