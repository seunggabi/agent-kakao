# 시스템 경계와 회귀 테스트

## 요청 경로

```text
CLI 인자 ───────────┐
MCP 요청 → 프로필 검사 ├→ COMMANDS → 공통 실행 정책 → Bridge → macOS / Windows
                    │                              └→ 설정·상태·기록
                    └→ 입력 오류 응답
```

| 경계 | 유지할 동작 | 검사 파일 |
|---|---|---|
| CLI와 MCP | CLI 전용 명령을 MCP에서 호출할 수 없습니다. 프로필 밖의 호출은 거부합니다. | cli_check, cli_main_check, mcp_check |
| 인자와 잠금 | 형식 오류는 창 제어 잠금 전에 반환합니다. 허용된 전송은 한 번만 실행합니다. | mcp_check, gates_check |
| 설정과 상태 | 등록 목록의 창 미확인과 닫힘을 구분합니다. 상태 저장 실패 시 이전 파일을 유지합니다. | bridge_check, defaults_check, safe_mode_check |
| 앱 제어 | 동명 방을 거부하고 목록이 움직이면 대상을 다시 확인합니다. | macos_check, maclists_check, windows_check |
| 기록 처리 | 커서·스냅샷 범위와 누락 표시를 확인합니다. 대화에서 읽은 텍스트는 신뢰하지 않습니다. | logs_check, coverage_check, untrusted_check |
| 감시와 발송 | 재시작 후 중복 이벤트와 동일 작업 ID의 중복 발송을 검사합니다. | stream_check, watch_signal_check, check |

설정 파일과 상태 파일을 각각 교체해도 여러 프로세스의 읽기·수정·쓰기가 하나의 트랜잭션이 되지는 않습니다. 동시 수정이 가능한 경로는 잠금 범위를 따로 검토합니다.

## 회귀 테스트 묶음 관리

`python tests/run_all.py`가 전체 묶음입니다. `tests/*check.py`는 파일을 만들면 자동으로 들어갑니다. 사람이든 LLM 에이전트든 같은 순서를 따릅니다.

| 언제 | 하는 일 | 막는 곳 |
|---|---|---|
| 버그 수정 | 그 버그를 잡는 검사를 추가합니다. 수정 전 코드에서 실패해야 합니다(`--before origin/main`). | CI `fix-is-tested` |
| 기능 추가·변경 | 새 동작의 검사와 실기기 단계를 추가합니다. 실기기 단계가 없으면 제외 사유를 적습니다. | CI `test`(`docs_check`, `followups_check`) |
| 모든 PR | 전체 묶음이 통과해야 합니다. | CI `test` |
| 모든 릴리스 | 배포할 커밋으로 실기기 시험을 통과하고 기록합니다([절차](PUBLISHING.md#release-checklist)). | `release.yml` |

- 통과는 종료 코드로만 판정합니다. 출력 문구로 판정하지 않습니다.
- 실패했다가 다시 돌려 통과하면 `보류`입니다. 원인을 이슈에 적기 전에는 통과로 치지 않습니다.
- 검사를 지우거나 기대값을 바꾸면 PR에 이유를 적습니다. 통과시키려고 기대값을 고치지 않습니다.
- "끝났다"고 보고할 때는 커밋, 실행한 것, 실행하지 않은 것과 이유를 함께 적습니다.

## 회귀 기록

1. [자동 검사 목록](../CONTRIBUTING.md)과 [CI 환경](../.github/workflows/tests.yml)을 확인합니다. 기준 커밋, OS, Python 버전, 검사 파일, 종료 코드, 소요 시간과 내부 제외 항목을 기록합니다.
2. 아래 정적 검사로 CLI 옵션과 MCP 도구의 누락을 확인합니다. 새 옵션은 실행 단계 또는 제외 사유를 등록합니다.
3. [실기기 절차](LIVE_TESTS.md)에 따라 OS별 결과를 나눠 기록합니다. 실기기 단계는 실제 발송과 설정 변경을 포함합니다. 나와의 채팅만 사용합니다.
4. 실패하면 첫 오류 코드와 재현 조건을 남깁니다. 방 제목, 계정, 대화 원문과 화면 캡처는 공개 기록에서 제외합니다.

```sh
python tests/live/live_check.py --self-check
```

| 판정 | 기준 |
|---|---|
| 통과 | 해당 환경에서 실행했고 기대 결과를 확인했습니다. |
| 실패 | 오류가 발생했거나 기대 결과와 다릅니다. |
| 미실행 | 해당 환경에서 실행한 기록이 없습니다. |
| 보류 | 실행했으나 결과를 확정할 수 없습니다. |
| 제외 | 플랫폼 제약이나 되돌릴 수 없는 작업 등 사유를 기록했습니다. |

정적 검사 성공은 실행 계획이 완전하다는 뜻입니다. 실제 앱 동작은 각 실기기 단계에서 따로 판정합니다. 라인 커버리지는 같은 실행 환경과 측정 대상에서 비교합니다.

## 1.11.3 기준 기록

다음 릴리스에서는 배포할 커밋의 `tests.yml` push 실행, 실기기 보고서(`report.json`), `SKIPS`·`MCP_SKIPPED`로 이 절을 새 버전 값으로 바꿉니다.

| 항목 | 값 |
|---|---|
| 버전 | 1.11.3 |
| 커밋 | `17d09136309c63ec5c3ed8a14f152fa95fde9323` |
| 날짜 | 2027-01-01 |
| 실기기 환경 | macOS 27.2.1, 카카오톡 26.10.0, Python 3.15.3 |

### 자동 검사

[CI 실행](https://github.com/seunggabi/agent-kakao/actions/runs/53110563661)(`tests.yml`, push) 결과입니다.

| 작업 | Python | 결과 | 검사 단계 시간 | 라인 커버리지 |
|---|---|---|---|---|
| test (macos-latest) | 3.11.9 | 32 통과, 0 실패 | 72초 | 87% |
| test (windows-latest) | 3.11.9 | 32 통과, 0 실패 | 51초 | 82% |
| test (windows-latest) | 3.14.11 | 32 통과, 0 실패 | 44초 | 82% |
| linux-listen | 3.11.18 | 통과 | - | 측정 안 함 |
| docker, windows-exe | - | 통과 | - | - |
| fix-is-tested | - | 미실행(PR 전용) | - | - |

`tests/run_all.py`에서 제외한 검사는 2개입니다.

| 검사 | 이유 | 이번 기록 |
|---|---|---|
| xsignals_check.py | Xvfb가 있는 Linux가 필요합니다. | `linux-listen`에서 통과 |
| wine_listen_check.py | Wine이 필요합니다([Wine](WINE.md)). | 미실행 |

### 실기기(macOS)

42단계 중 통과 40, 보류 1, 실패 0, 미실행 1입니다. 전체 681초입니다. `self_update`는 Homebrew 설치 전용이라 실행하지 않았습니다. 첫 시험은 마지막 단계 `send_files`가 `focus_failed`로 실패했고 입력칸에 공백이 들어가 있어, 코드를 바꾸지 않고 처음부터 다시 돌려 통과했습니다. 원인을 몰라 이 단계는 `보류`입니다(#195). 이후 아무도 맥을 만지지 않을 때 이 단계만 돌려 세 번 연속 통과했지만, 첫 실패의 원인은 확정하지 못했습니다. 이제 macOS에서 단계가 실패하면 도중에 키가 눌렸는지 함께 적습니다.

| 단계 | 판정 | 초 |
|---|---|---|
| status | 통과 | 0.4 |
| doctor | 통과 | 1.2 |
| skills | 통과 | 0.4 |
| config_commands | 통과 | 2.3 |
| init | 통과 | 0.3 |
| folders | 통과 | 13.6 |
| unread | 통과 | 3.2 |
| read | 통과 | 16.9 |
| paging | 통과 | 7.4 |
| with_quotes | 통과 | 3.2 |
| history | 통과 | 9.6 |
| full_last | 통과 | 2.1 |
| recent | 통과 | 3.5 |
| missed | 통과 | 5.3 |
| search_none | 통과 | 0.2 |
| stats | 통과 | 0.2 |
| export | 통과 | 0.4 |
| digest | 통과 | 3.6 |
| todos | 통과 | 0.2 |
| style | 통과 | 0.1 |
| screenshot | 통과 | 2.0 |
| ocr | 통과 | 2.8 |
| files | 통과 | 0.3 |
| members_self | 통과 | 0.3 |
| self_update | 미실행 | 0.0 |
| mcp | 통과 | 64.0 |
| send_dry_run | 통과 | 2.0 |
| send_op | 통과 | 20.3 |
| edit_unsend | 통과 | 25.3 |
| reply | 통과 | 20.7 |
| full_long | 통과 | 23.2 |
| todos_dated | 통과 | 17.8 |
| selftest | 통과 | 25.0 |
| safe_mode | 통과 | 4.1 |
| room_actions | 통과 | 64.5 |
| schedule | 통과 | 33.7 |
| watch_self | 통과 | 28.8 |
| webhook_self | 통과 | 29.3 |
| stand_in_ask | 통과 | 33.7 |
| stand_in_watch | 통과 | 44.3 |
| stand_in_autoreply | 통과 | 57.5 |
| send_files | 보류 | 36.6 |

반응 달기(`react`)는 나와의 채팅에 없는 기능이라 전체 시험에 없습니다. #179의 수정은 1.11.2 때 실패하던 방에서 달기·떼기 4번으로 따로 확인했습니다.

### 실행하지 않는 명령·옵션

CLI 항목은 단계가 맡은 것 119개, 제외 37개(`SKIPS`)입니다. 단계가 맡은 항목 중 `self-update`는 이번에 실행되지 않았습니다.

| 사유 | 수 | 항목 |
|---|---|---|
| 방을 나가는 비가역 작업(`--preview`도 채널 필터를 누름) | 12 | `leave`, `leave-channels`와 각 옵션 |
| 나와의 채팅에 반응 기능이 없음 | 7 | `react`와 옵션(`--background-only` 제외) |
| 격리한 Wine 데스크톱에서 하는 별도 팝업 시험 | 4 | `listen`, `--source`, `--duration`, `--webhook` |
| 두 번째 Space(Windows는 다른 앱이 앞)와 포커스 관찰자가 필요 | 3 | `send`·`reply`·`react --background-only` |
| 개인 터미널·OS 자격 증명 저장소가 필요하거나, 저장 계정 교체·다른 기기 로그아웃 위험 | 3 | `login`, `--submit`, `--stdin` |
| 채널 방을 열어 읽음 처리하고 실험적 필터 클릭이 필요 | 2 | `channels`, `channels -n` |
| 키워드 규칙 하나로 충분하고, `--all`은 모든 메시지에 답함 | 2 | `autoreply --mention`, `--all` |
| GUI 승인 창 뒤에 숨기며 CLI로 되돌릴 수 없음 | 1 | `room hide` |
| macOS에서 고정 해제 불가 | 1 | `room pin` |
| 나와의 채팅에 모두에게서 삭제가 없음 | 1 | `unsend --everyone` |
| Windows에서 다른 사람의 메시지와 가려진 채팅 창이 필요 | 1 | `watch --on-signal` |

나와의 채팅으로는 볼 수 없어 실행하지 않는 동작은 3개(`NOT_RUN`)입니다. 새 메시지의 안 읽음 배지, 다른 사람이 보낸 사진·파일, 여러 방의 `recent`·`digest`입니다.

MCP는 `mcp` 단계에서 도구 28개를 호출했고, 9개(`MCP_SKIPPED`)는 MCP로 호출하지 않습니다.

| 사유 | 수 | 도구 |
|---|---|---|
| 같은 기능의 다른 단계에서 확인 | 7 | `kakao_send_file`, `kakao_schedule`, `kakao_edit`, `kakao_unsend`, `kakao_ask`, `kakao_wait`, `kakao_reply` |
| 방 설정을 바꿈 | 1 | `kakao_room` |
| 나와의 채팅에 반응 기능이 없음 | 1 | `kakao_react` |

### 모듈별 커버리지

위 CI 실행의 자동 검사 라인 커버리지(Python 3.11)입니다. 경로는 `agent_kakao/` 기준입니다. Windows 3.14는 `backends/winsignals.py`(88%)만 다릅니다. `backends/xsignals.py`의 0%는 그 검사를 커버리지를 재지 않는 `linux-listen`에서 돌리기 때문입니다.

| 모듈 | macOS | Windows |
|---|---|---|
| __init__.py | 100% | 100% |
| backends/__init__.py | 33% | 31% |
| backends/ax.py | 82% | 25% |
| backends/macboard.py | 97% | 97% |
| backends/macinput.py | 96% | 85% |
| backends/maclists.py | 94% | 94% |
| backends/maclogin.py | 92% | 66% |
| backends/macos.py | 91% | 91% |
| backends/macos_probe.py | 90% | 0% |
| backends/ocr.py | 91% | 90% |
| backends/vision.py | 90% | 24% |
| backends/windows.py | 89% | 89% |
| backends/winflash.py | 94% | 94% |
| backends/winlogin.py | 84% | 90% |
| backends/winocr.py | 27% | 95% |
| backends/winsignals.py | 89% | 89% |
| backends/xsignals.py | 0% | 0% |
| bridge.py | 97% | 97% |
| cli.py | 92% | 97% |
| core.py | 100% | 100% |
| errors.py | 100% | 100% |
| listen.py | 91% | 91% |
| login.py | 90% | 90% |
| logs.py | 100% | 100% |
| messages.py | 99% | 99% |
| reference.py | 89% | 89% |
| skills/__init__.py | 100% | 100% |
| stream.py | 93% | 93% |
| ui.py | 90% | 90% |
| win32.py | 100% | 100% |
| 전체 | 87% | 82% |

### 확인하지 않은 환경

Windows, PowerShell, Wine, 실제 X11의 실제 앱 확인은 하지 않았습니다. #186에서 합니다.
