# Security policy

agent-kakao drives the KakaoTalk desktop app for AI agents, so a security bug here can mean messages sent where they should not go, or chat text reaching someone it should not. Reports are welcome and taken seriously.

## What counts

- A way around the allowlist, `send_enabled`, a room's `send`, the send limits, the duplicate check, the circuit breaker, approval dialogs or safe mode.
- An MCP client widening its own access (adding rooms, turning on `read_any` or `send_any`, running `reset`, `leave` or hooks) when it should not be able to.
- Chat text that gets executed or injected: through hooks, command arguments, file names or the JSON envelope.
- Chat text, room titles or file paths leaking to a place the user did not choose (logs outside `~/.agent-kakao`, `doctor` output, error messages, the clipboard).
- Problems in the installers (`install.sh`, `install.ps1`) or the release and publishing pipeline.

Prompt injection that an agent chooses to follow is a known limit, documented in the README; a report is still welcome when agent-kakao makes it easier than it should be.

## How to report

Please do not open a public issue with the details.

1. Contact the maintainer privately through the [GitHub profile](https://github.com/seunggabi).
2. If you get no answer within a few days, open an issue titled "Security contact request" with no details, and a private channel will be arranged.

Include the version (`agent-kakao --version` or the `version` field of any envelope), your OS and KakaoTalk version, and steps to reproduce. Never include real chats or room titles; use made-up ones.

## What to expect

- An acknowledgement within a few days.
- A fix in the next release when the report is confirmed, with credit in the release notes if you want it.
- Only the latest release gets security fixes.

## 보안 문제 신고

보안 문제는 공개 이슈에 자세히 쓰지 말고, [GitHub 프로필](https://github.com/seunggabi)로 관리자에게 따로 연락해 주세요. 며칠 안에 답이 없으면 내용 없이 "Security contact request"라는 제목으로 이슈를 열어 주시면 비공개 연락 방법을 안내하겠습니다. 실제 대화나 방 이름은 넣지 말고 지어낸 예시를 써 주세요.
