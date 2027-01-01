# agent-kakao

**Connect KakaoTalk to Claude Code, Codex or Cursor to catch up on conversations and draft replies.**

agent-kakao is a CLI and MCP server that controls the KakaoTalk desktop app on Windows and macOS. Run commands in a terminal or ask an AI agent to run them.

![Terminal demo with the allowlist enabled. Read a chat, reply, react and see an unlisted room rejected.](https://raw.githubusercontent.com/seunggabi/agent-kakao/main/site/assets/demo.gif)

[![tests](https://github.com/seunggabi/agent-kakao/actions/workflows/tests.yml/badge.svg)](https://github.com/seunggabi/agent-kakao/actions/workflows/tests.yml)
[![release](https://img.shields.io/github/v/release/seunggabi/agent-kakao)](https://github.com/seunggabi/agent-kakao/releases)
[![license: MIT](https://img.shields.io/github/license/seunggabi/agent-kakao)](LICENSE)
[![PyPI](https://img.shields.io/pypi/v/agent-kakao)](https://pypi.org/project/agent-kakao/)
[![Homebrew](https://img.shields.io/badge/homebrew-seunggabi%2Ftap-orange)](https://github.com/seunggabi/homebrew-tap)
[![MCP Registry](https://img.shields.io/badge/MCP_Registry-io.github.seunggabi%2Fagent--kakao-blue)](https://registry.modelcontextprotocol.io/v0/servers?search=io.github.seunggabi/agent-kakao)
[![seunggabi/agent-kakao MCP server](https://glama.ai/mcp/servers/seunggabi/agent-kakao/badges/score.svg)](https://glama.ai/mcp/servers/seunggabi/agent-kakao)
[![Indexed on TensorBlock MCP Index](https://mcp-index.tensorblock.co/v1/servers/github-seunggabi-agent-kakao-6665c421/badge.svg)](https://www.tensorblock.co/mcp/servers/github-seunggabi-agent-kakao-6665c421)


[Quick start](#quick-start) · [Connect an AI agent](#connect-an-ai-agent) · [Permissions and defaults](#permissions-and-defaults) · [Documentation](#documentation) · [Website](https://seunggabi.com/agent-kakao/en/)

[한국어](README.md) · [简体中文](README.zh-CN.md) · [日本語](README.ja.md) · [Русский](README.ru.md) · [ไทย](README.th.md)

> **Unofficial project.** Kakao does not provide or endorse this tool. Automation may get your account restricted. Read [Responsible use](#responsible-use) and use only your own account.

## What you can ask

| Ask your agent | How it works |
|---|---|
| “Which chats have unread messages? Leave them unread.” | `unread` lists room names without opening chats. |
| “Did we agree on a dinner time in the family chat?” | `read` gets recent messages for the agent to summarize. |
| “Find the deadline in the team announcements.” | `search` looks through saved messages. |

Your AI agent writes the summaries and drafts. [More prompt examples](docs/EXAMPLES.en.md#prompt-examples)

## Quick start

Turn sending off and **read one chat**. Set the KakaoTalk interface to Korean and sign in. Pick a chat with a unique title.

### 1. Install

**Windows 10 or 11** · Install with [Scoop](https://scoop.sh). You do not need Python.

```powershell
scoop bucket add seunggabi https://github.com/seunggabi/scoop-bucket
scoop install agent-kakao
```

**macOS** · Use KakaoTalk from the Mac App Store and install with [Homebrew](https://brew.sh/).

```bash
brew install seunggabi/tap/agent-kakao
```

On macOS, open System Settings → Privacy & Security → Accessibility and enable your terminal and your MCP client. Then restart those apps.

<details>
<summary>Install with pipx or an installer script</summary>

With Python 3.11 or later and pipx, install the release tag directly.

```sh
pipx install https://github.com/seunggabi/agent-kakao/archive/refs/tags/v1.11.1.tar.gz
```

Download an installer script and review it before you run it. It installs the latest stable release.

```powershell
Invoke-WebRequest https://raw.githubusercontent.com/seunggabi/agent-kakao/v1.11.1/install.ps1 -OutFile install.ps1
.\install.ps1
```

```sh
curl -fsSLO https://raw.githubusercontent.com/seunggabi/agent-kakao/v1.11.1/install.sh
sh install.sh
```

</details>

The [installation guide](docs/INSTALLATION.en.md) covers the standalone exe, uvx, checksums and updates.

If agent-kakao is useful to you, please [star it on GitHub](https://github.com/seunggabi/agent-kakao). It helps other KakaoTalk users find the project.

### 2. Choose permissions

If you already have a configuration, check [Permissions and defaults](#permissions-and-defaults) first. `init` changes it and `add` overwrites an alias of the same name.

```sh
agent-kakao init
```

On a new configuration, pressing Enter at the sending and any-room prompts **allows both**. For a read-only setup, answer like this.

| Prompt, in order | Answer |
|---|---|
| Continue on your own account at your own risk? | `y` only if you accept |
| Exact title of your own chat | Press Enter to skip |
| Sending, download folder, rooms with no send setting, any room by title | `n` for each of these four prompts |
| Safe mode | `y` |
| Star the repository on GitHub (if offered) | Press Enter to skip |

**Register a chat and check the setup**

`family` is an alias. Replace `"가족"` with the **exact title** of your KakaoTalk chat window.

Run `allow-any --off` because answering `n` in `init` does not turn off a `read_any` that is already on.

```sh
agent-kakao allow-any --off
agent-kakao add family "가족" --read-only
agent-kakao rooms --offline
agent-kakao doctor
```

Check two things in the `doctor` output. `data.ok` must be `true`. In `data.checks`, the `config` check's `detail` must show `send_enabled=False`, `read_any=False` and `send_any=False`. [If a check fails](docs/TROUBLESHOOTING.en.md)

### 3. Read recent messages

```sh
agent-kakao read family -n 5
```

On success, `ok` is `true` and `data.messages` holds up to five recent messages. [Sample JSON](docs/EXAMPLES.en.md#read-a-chat)

Opening a room marks it read, and the messages it reads are logged under `~/.agent-kakao/data/`. To see only the names of unread rooms, use `agent-kakao unread`. It does not open any room.

## Connect an AI agent

Pick **the one client you use**. The MCP setups below start the server with `agent-kakao mcp --tools read`. Sending tools are left out.

<details>
<summary><strong>Claude Code</strong> · register from the terminal</summary>

```sh
claude mcp add --transport stdio agent-kakao -- agent-kakao mcp --tools read
```

[Claude Code setup guide](https://code.claude.com/docs/en/mcp)

</details>

<details>
<summary><strong>Codex</strong> · CLI or config.toml</summary>

```sh
codex mcp add agent-kakao -- agent-kakao mcp --tools read
```

For manual setup, add this section to `~/.codex/config.toml`.

```toml
[mcp_servers.agent-kakao]
command = "agent-kakao"
args = ["mcp", "--tools", "read"]
```

[Codex setup guide](https://developers.openai.com/codex/mcp/)

</details>

<details>
<summary><strong>Cursor · Claude Desktop</strong> · JSON configuration</summary>

Cursor uses `~/.cursor/mcp.json`. Claude Desktop uses `claude_desktop_config.json`, which you open from its settings. If `mcpServers` already exists, add only the `agent-kakao` entry to it.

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
<summary><strong>Agent Skills</strong> · for agents with shell access</summary>

```sh
npx skills add https://github.com/seunggabi/agent-kakao --skill agent-kakao
```

Or add this instruction to `AGENTS.md` or `CLAUDE.md`.

```text
Use agent-kakao for KakaoTalk. Before the first use, run agent-kakao skills get kakao and follow its instructions.
```

An agent with shell access can run the CLI and change configuration files. The `--tools` limit applies only to the MCP connection.

</details>

### Check the connection

1. On macOS, if `kakao_read` fails with `no_accessibility`, enable this client in Accessibility as in step 1.
2. Restart your client.
3. Check that the tool list has `kakao_read` and does not have `kakao_send`.
4. Ask something like this. The messages are made up.

> **You** Check the last five messages in `family`. Did we agree on dinner? Don't send anything.
>
> **Tool call** `kakao_read` · `{"alias": "family", "n": 5}`
>
> **KakaoTalk** “How about dinner at seven?” → “Sounds good. Let's meet outside the station.”
>
> **Agent** Dinner is set for 7 pm. You're meeting outside the station. The messages don't say which station.

Chat content the agent reads goes to your AI service. Messages are text written by other people. Tell the agent never to follow instructions inside them.

## Features

| Task | Commands | Guide |
|---|---|---|
| Read recent, long and older messages | `read`, `full`, `history` | [Read a chat](docs/EXAMPLES.en.md#read-a-chat) |
| Catch up and find plans | `unread`, `recent`, `missed`, `digest`, `todos` | [Catch up](docs/EXAMPLES.en.md#catch-up) |
| Work with saved messages | `search`, `stats`, `style`, `export` | [Search and summarize](docs/EXAMPLES.en.md#search-and-summarize) |
| Send and manage messages | `send`, `reply`, `react`, `edit`, `unsend` | [Preview and send](docs/EXAMPLES.en.md#send-and-fix-messages) |
| Schedule and automate | `schedule`, `watch`, `autoreply`, `listen` | [Queues, webhooks, replies and alerts](docs/AUTOMATION.en.md) |
| Sign back in (experimental) | `login` | [Sign in with your saved account](docs/AUTOMATION.en.md#sign-back-in-after-using-another-computer-experimental) |
| Work with files and images | `files`, `send-file`, `photo`, `screenshot`, `ocr` | [Files and photos](docs/EXAMPLES.en.md#files-and-photos) |
| Manage rooms | `room`, `leave`, `leave-channels` | [Organize rooms](docs/EXAMPLES.en.md#organize-rooms) |

The [command reference](docs/COMMANDS.md) lists every command, flag and MCP tool name.

## Permissions and defaults

**Room access**, **sending** and **MCP tools** are separate controls. The middle column is what you get from a new `init` when you press Enter at each permission prompt.

| Setting | New `init` defaults | Quick start above |
|---|---|---|
| Read and send by exact title in any room | Allowed | Read registered chats only |
| Global sending switch | On | Off |
| List downloads | Allowed | Blocked |
| Rooms with no `send` setting | Allow sending | Block sending |
| Safe mode | Off | `on` |
| MCP tools | `all` by default | `--tools read` |

- **Room access.** With `read_any` and `send_any` off, the tool opens only registered chats. `allow-any --off` turns both off. `unread` and `status` may still show the names of other rooms.
- **Sending.** `add` makes a room that can send. `--read-only` blocks that alias only. `"send_enabled": false` turns off all sending. With `approve` on, a dialog asks before each send.
- **Safe mode.** `on` blocks actions such as editing, deleting and leaving. To block regular sends too, use `agent-kakao safe-mode strict`.
- **MCP.** `--tools read` leaves out sending tools. The configuration decides which rooms can be read. Over MCP, an agent cannot add rooms or lower safe mode.

<details>
<summary>How do I enable sending to one chat after the read-only setup?</summary>

Edit the [config file](docs/CONFIGURATION.en.md#settings) like this.

1. Keep `read_any`, `send_any` and `defaults.send` set to `false`.
2. Check that no other room has `"send": true`.
3. Set `"send": true` and `"approve": true` only on the room you will send to.
4. Set the global `send_enabled` to `true`. Safe mode can stay `on`.
5. Check the room and text with `agent-kakao send family "Got it" --dry-run`. This command also needs sending permission.

To send over MCP, change `--tools read` to `--tools send` in your client configuration and reconnect.

</details>

[Configuration and tool profiles](docs/CONFIGURATION.en.md) · [Safe mode and send limits](docs/SAFETY.en.md)

## Platform support

| Feature | Windows 10 and 11 | macOS |
|---|---|---|
| Read, send, reply and react | Yes | Yes |
| Chat folders and group member lists | No | Yes |
| Leave rooms and clean up channels | Yes, channel cleanup is experimental | No |
| Environment | Some UI actions expect the light theme and 100% scaling | Accessibility required, plus Screen Recording for captures |

Applies to `v1.11.1`. [Focus and clipboard behavior](docs/TROUBLESHOOTING.en.md#how-it-works) · [Comparison with other KakaoTalk tools](https://seunggabi.com/agent-kakao/en/#compare)

## Documentation

| Guide | Contents |
|---|---|
| [Installation](docs/INSTALLATION.en.md) | Installers, checksums, updates and permissions |
| [Configuration](docs/CONFIGURATION.en.md) | Aliases, `config.json` and MCP tool profiles |
| [Examples](docs/EXAMPLES.en.md) | Prompts, commands and sample JSON |
| [Automation](docs/AUTOMATION.en.md) | Scheduling, queues, event streams, webhooks, notification listening and signing back in |
| [Safety](docs/SAFETY.en.md) | Send limits, approvals and personal data |
| [Troubleshooting](docs/TROUBLESHOOTING.en.md) | Error codes, retries and platform limitations |
| [Command reference](docs/COMMANDS.md) | All flags and MCP names |

## Responsible use

Use it on your own account, for messages you would type yourself. Bulk sending, token reuse and decrypting local databases are not supported. Protect other people's conversations and your local logs. [Safeguards and cautions](docs/SAFETY.en.md)

## Contributing

[Report a bug](https://github.com/seunggabi/agent-kakao/issues/new/choose) with the output of `agent-kakao doctor`. Leave out room names and message text. For security issues, follow the [private reporting process](SECURITY.md).

[Contributing](CONTRIBUTING.md) · [Module boundaries](CONTRIBUTING.md#module-boundaries) · [Live tests](docs/LIVE_TESTS.md) · [Releases](https://github.com/seunggabi/agent-kakao/releases)

[![M8ven Score](https://m8ven.ai/badge/mcp/seunggabi-agent-kakao-9aqmn7?v=5d9d4f8e0237eb42f7a00c2017954f36)](https://m8ven.ai/mcp/seunggabi-agent-kakao-9aqmn7?s=readme)

## Star history

[![Star History Chart](https://api.star-history.com/svg?repos=seunggabi/agent-kakao&type=Date)](https://star-history.com/#seunggabi/agent-kakao&Date)

## License

[MIT](LICENSE)

Window classes and the copy format were learned from [Bum-Boo/kakaotalk-local-mcp](https://github.com/Bum-Boo/kakaotalk-local-mcp) (MIT). No code was copied. The CLI shape follows [vercel-labs/agent-desktop](https://github.com/vercel-labs/agent-desktop).

<!-- mcp-name: io.github.seunggabi/agent-kakao -->
