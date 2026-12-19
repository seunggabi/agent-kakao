# Detect Wine KakaoTalk pop-ups on Linux

[한국어](WINE.md) · [Automation](AUTOMATION.en.md) · [README](../README.en.md)

This guide covers detecting alert pop-ups of KakaoTalk running under Wine on Linux with `listen`.

`listen` is an experimental feature in the next release; install from source for now. Run the commands below from a repository checkout. `listen` never opens KakaoTalk or sends keys; it only reports new pop-up candidates. It does not change focus or the clipboard, and it stores no chats or login details. If KakaoTalk is not running, it waits until it starts.

## Output

- **stdout:** one JSON line per pop-up candidate (NDJSON). The only fields are `type`, `source`, `timestamp` and `untrusted`.
- **stderr:** `status` at start and whenever the running state changes, `heartbeat` about every 10 seconds, `error` for errors and `summary` at the end.
- Room names, senders, message text and window titles are never read. KakaoTalk 26.10 for Windows draws its alert text itself, so there is no readable text anyway.

```json
{"type":"status","source":"x11","running":true}
{"type":"popup","source":"x11","timestamp":"2026-12-17T00:00:00.000+00:00","untrusted":true}
```

How to read `popup` and `running`:

- `running` means the KakaoTalk process is visible. It is true on the login screen too.
- On Windows, only always-on-top alert windows count as `popup`.
- On Linux X11 that distinction is not available, so KakaoTalk's menus, emoticon picker and tooltips can also show up as `popup`.
- With Wine in a separate PID namespace, such as Flatpak, and with Wine's Wayland driver, `running` can be true while no `popup` ever arrives. Wayland-only sessions are not supported.
- When several Wine environments run on X11, other KakaoTalk windows of the same user can be picked up too.
- It cannot tell how many messages arrived or whether a login succeeded.
- macOS is not supported (`unsupported_platform`).

## 1. Run on Linux

Open the repository root on the same X11 desktop as the user running KakaoTalk, and run it there. It needs Python 3.11 or later and the system libX11; no Windows Python is needed.

```sh
python3 -m agent_kakao.cli listen --duration 60
```

- On Linux the default source is `x11` (`--source auto|x11|win32`).
- Without `--duration`, it runs until Ctrl+C or SIGTERM.

## 2. Run inside Wine

Run Windows Python in the same Wine environment as KakaoTalk, and the `win32` source observes the window-show events of the KakaoTalk process. Used together with step 1, each pop-up arrives twice, so pick one path.

1. Extract the 64-bit embeddable ZIP from the [official Python Windows releases](https://www.python.org/downloads/windows/) to a trusted location.
2. Set `AGENT_KAKAO_WINE_PYTHON` to the absolute Linux path of the `python.exe` inside it. Skip this if you extracted it to `build/wine-python/python.exe` in the checkout.
3. Keep `WINEPREFIX` the same as in the KakaoTalk shortcut. In a default setup that is `~/.wine`.

```sh
export AGENT_KAKAO_WINE_PYTHON="$HOME/win-python/python.exe"
./tools/wine-agent-kakao listen --duration 60
```

- The launcher only connects the repository source to Windows Python. It does not start KakaoTalk or sign in. Wine may initialize or update the environment you point it at.
- `./tools/wine-agent-kakao mcp --tools read` also starts a read-only MCP server. Reading chats over MCP can open KakaoTalk windows or mark chats read.

## 3. Send to a webhook

By default the output stays local. With `--webhook`, the same JSON as stdout, and nothing else, is POSTed to that address.

```sh
python3 -m agent_kakao.cli listen --webhook http://127.0.0.1:8765/kakao
```

- The address must be HTTPS, or HTTP to this PC (loopback). It cannot contain a user name or password.
- With `AGENT_KAKAO_WEBHOOK_SECRET` set, requests are signed the [same way as existing webhooks](AUTOMATION.en.md#live-feed).
- Use `X-Agent-Kakao-Delivery` to spot requests repeated by retries.
- The in-memory queue and the retry count are capped, and the originals to resend are never written to disk.

## 4. Keep running after the terminal closes

In an Ubuntu graphical session, run it as a transient user service. Status and pop-up times go to the user journal.

```sh
systemd-run --user --collect --unit=agent-kakao-listen \
  --property=PartOf=graphical-session.target \
  --property=Restart=on-failure --property=RestartSec=5s \
  --working-directory="$PWD" /usr/bin/python3 -m agent_kakao.cli listen
journalctl --user -u agent-kakao-listen -f -o cat
```

- Ctrl+C only stops following the log. To stop detection, run `systemctl --user stop agent-kakao-listen`.
- When the graphical session ends, the service stops too, and it does not start again at the next login.

## Signals that can be missed

- The graphical session must stay up and must not go to sleep.
- Signals can be missed while the screen is locked, the tray is hidden, alerts are off, several alerts are grouped, a pop-up is reused, or the session ends. Missed alerts are never filled in by opening windows or marking chats read.
- On X11 the process is checked about once a second, so a window shown very briefly right after minimizing can be missed. Up to 4,096 windows are tracked, and window-manager frames are searched up to four levels deep. If the X server connection drops, the listener may exit too.
- X11 window properties and process names cannot prove that an app is genuine. Never send messages or change permissions automatically because of a pop-up.

## Reproduction test without a login

```sh
python3 tests/wine_listen_check.py
```

It needs Linux, Wine, Xvfb, xauth, dbus-run-session and Windows embeddable Python, but no real KakaoTalk or account. In a temporary Wine environment just for the test, it runs a mock program and both listeners, and checks that each source detects three pop-ups while the main window is minimized. It does not check the format of real KakaoTalk alerts.
