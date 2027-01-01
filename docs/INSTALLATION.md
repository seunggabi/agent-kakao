# 설치와 업데이트

[English](INSTALLATION.en.md) · [빠른 시작](../README.md#빠른-시작) · [전체 명령어](COMMANDS.md)

필요한 것은 다음과 같습니다.

- Windows 10·11의 PC 카카오톡, 또는 macOS의 Mac App Store 카카오톡(26.10.0으로 시험)
- 카카오톡 로그인, 한국어 화면
- Python 3.11 이상. Windows 단일 실행 파일(`agent-kakao.exe`)을 쓰면 필요 없습니다.

설치 방법은 하나만 고르세요. [Windows](#windows) · [macOS](#macos) · [Python](#python) · [초기 설정](#초기-설정) · [업데이트](#업데이트)

## Windows

[Scoop](https://scoop.sh)으로 설치합니다. Python은 필요 없습니다.

```powershell
scoop bucket add seunggabi https://github.com/seunggabi/scoop-bucket
scoop install agent-kakao
```

### 단일 실행 파일과 체크섬

[Releases](https://github.com/seunggabi/agent-kakao/releases)마다 64비트 `agent-kakao.exe`와 SHA-256 파일 `agent-kakao.exe.sha256`이 올라갑니다.

1. 두 파일을 받고 체크섬을 비교합니다. 두 값이 다르면 실행하지 말고 지우세요.

   ```powershell
   $base = "https://github.com/seunggabi/agent-kakao/releases/latest/download"
   Invoke-WebRequest "$base/agent-kakao.exe" -OutFile agent-kakao.exe
   Invoke-WebRequest "$base/agent-kakao.exe.sha256" -OutFile agent-kakao.exe.sha256
   (Get-FileHash agent-kakao.exe -Algorithm SHA256).Hash.ToLower()   # 아래 줄의 첫 값과 같아야 합니다
   Get-Content agent-kakao.exe.sha256
   ```

2. exe를 PATH에 있는 폴더로 옮깁니다.
3. 코드 서명이 없어 처음 실행할 때 SmartScreen 경고가 뜰 수 있습니다. 추가 정보 → 실행을 누르세요.

### PowerShell 설치 스크립트

```powershell
Invoke-WebRequest https://raw.githubusercontent.com/seunggabi/agent-kakao/v1.11.2/install.ps1 -OutFile install.ps1
.\install.ps1
```

받은 파일의 내용을 확인한 뒤 실행하세요. 스크립트는 최신 정식 릴리스를 설치하고 마지막에 `doctor`를 실행합니다.

- **Python 3.11 이상이 있으면** pipx로, pipx가 없으면 pip로 설치합니다. pip로 설치하면 Python `Scripts` 폴더를 사용자 PATH에 넣습니다.
- **Python이 없으면** `agent-kakao.exe`를 받을지 묻습니다. `y`라고 답해야 받습니다. SHA-256이 릴리스 값과 같을 때만 `%LOCALAPPDATA%\Programs\agent-kakao`에 설치합니다.
- Python이 있어도 exe를 쓰거나 묻지 않고 받으려면 먼저 `$env:AGENT_KAKAO_EXE = "1"`을 실행합니다.
- exe로 설치한 뒤 다시 실행하면 exe를 업데이트합니다. pip 설치로 바꾸려면 Python 3.11 이상을 설치하고 `%LOCALAPPDATA%\Programs\agent-kakao` 폴더를 지운 뒤 다시 실행합니다.

`agent-kakao`를 찾을 수 없다고 나오면 Python `Scripts` 폴더가 PATH에 없는 것입니다. 스크립트로 설치했다면 새 터미널을 여세요. 직접 설치했다면 아래 명령이 알려 주는 폴더를 PATH에 넣으세요.

```powershell
python -c "import sysconfig; print(sysconfig.get_path('scripts'))"
```

## macOS

Homebrew로 설치합니다. 맞는 Python도 함께 설치됩니다.

```bash
brew install seunggabi/tap/agent-kakao
```

설치 스크립트를 써도 됩니다. 내려받아 내용을 확인한 뒤 실행하세요. Homebrew가 있으면 Homebrew로, 없으면 pipx로, pipx도 없으면 `pip install --user`로 설치하고 `doctor`를 실행합니다.

```bash
curl -fsSLO https://raw.githubusercontent.com/seunggabi/agent-kakao/v1.11.2/install.sh
sh install.sh
```

`pip install --user`로 설치하면 `~/Library/Python/3.x/bin`이 PATH에 없을 수 있습니다. pipx는 이 문제가 없습니다.

### 손쉬운 사용 권한

명령을 실행하는 앱에 손쉬운 사용 권한이 필요합니다. 터미널, iTerm, Claude Code·Claude Desktop 같은 MCP 클라이언트가 여기에 해당합니다.

1. 시스템 설정 → 개인정보 보호 및 보안 → 손쉬운 사용에서 그 앱을 켭니다.
2. 앱을 다시 시작합니다.
3. 권한을 확인합니다. 권한을 주기 전에는 accessibility 점검이 실패합니다.

   ```bash
   agent-kakao doctor
   ```

## Python

릴리스마다 [PyPI](https://pypi.org/project/agent-kakao/)에도 올라갑니다.

```sh
pipx install agent-kakao
```

GitHub 릴리스 태그에서 직접 설치할 수도 있습니다. main이 아니라 태그를 설치합니다.

```sh
pip install "agent-kakao @ https://github.com/seunggabi/agent-kakao/archive/refs/tags/v1.11.2.tar.gz"
pipx install https://github.com/seunggabi/agent-kakao/archive/refs/tags/v1.11.2.tar.gz
```

### 설치 없이 uvx로 실행

[빠른 시작](../README.md#빠른-시작)의 각 명령 앞에 `uvx`를 붙입니다. `uvx agent-kakao init`부터 시작하고, MCP 클라이언트를 연결하기 전에 방을 등록하세요. 클라이언트는 다음 명령으로 표준입출력 서버를 띄웁니다.

```sh
uvx agent-kakao mcp --tools read
uvx --from https://github.com/seunggabi/agent-kakao/archive/refs/tags/v1.11.2.tar.gz agent-kakao mcp --tools read
```

둘째 줄은 PyPI 대신 릴리스 태그에서 받습니다.

## 초기 설정

```sh
agent-kakao init
agent-kakao doctor
```

질문 순서와 읽기 전용 답은 [빠른 시작](../README.md#2-초기-권한-설정)에 있습니다. 새 설정에서는 전송부터 아무 방 질문까지 Enter가 "예", 안전 모드는 "아니요"입니다.

`gh`에 로그인돼 있고 아직 별을 누르지 않았으면 마지막에 저장소에 별을 누를지 묻습니다. `y`일 때만 누르고, `AGENT_KAKAO_NO_STAR=1`이면 묻지 않습니다.

`doctor`는 OS와 Python 버전, 설정 스위치, 카카오톡 실행 여부와 시험한 버전인지, 실행 파일 서명, 클립보드 기록, 확인되지 않은 전송 수를 점검합니다. 방 제목과 경로는 출력하지 않으므로 이슈에 붙여도 됩니다. `data.ok`와 각 점검 결과를 확인하세요.

## 업데이트

| 설치 방법 | 업데이트 |
|---|---|
| Scoop | `scoop update agent-kakao` |
| Homebrew | `brew upgrade agent-kakao` |
| pipx | `pipx install --force agent-kakao` (`pipx upgrade`는 릴리스 주소로 설치한 버전에 머뭅니다). 이 명령이 거부되면 `pipx uninstall agent-kakao`, 그다음 `pipx install agent-kakao`를 실행합니다. 설정은 `~/.agent-kakao`에 그대로 남습니다 |
| pip | `agent-kakao self-update` (최신 정식 릴리스 설치) |
| 단일 exe | Releases에서 새 exe를 받거나 PowerShell 설치 스크립트를 다시 실행합니다. exe에서 `self-update`는 `managed_by_binary`를 돌려줍니다 |
