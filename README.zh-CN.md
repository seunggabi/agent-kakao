# agent-kakao

**把 KakaoTalk 接入 Claude Code、Codex 或 Cursor，补看错过的对话，起草回复。**

agent-kakao 是一个 CLI 和 MCP 服务器，用来操作 Windows 和 macOS 上的 KakaoTalk 桌面应用。你可以在终端里运行命令，也可以让 AI 代理替你运行。

![开启允许列表后的终端演示：读取聊天、回复、添加表情回应，未登记的聊天室被拒绝。](https://raw.githubusercontent.com/seunggabi/agent-kakao/main/site/assets/demo.gif)

[![tests](https://github.com/seunggabi/agent-kakao/actions/workflows/tests.yml/badge.svg)](https://github.com/seunggabi/agent-kakao/actions/workflows/tests.yml)
[![release](https://img.shields.io/github/v/release/seunggabi/agent-kakao)](https://github.com/seunggabi/agent-kakao/releases)
[![license: MIT](https://img.shields.io/github/license/seunggabi/agent-kakao)](LICENSE)
[![PyPI](https://img.shields.io/pypi/v/agent-kakao)](https://pypi.org/project/agent-kakao/)
[![Homebrew](https://img.shields.io/badge/homebrew-seunggabi%2Ftap-orange)](https://github.com/seunggabi/homebrew-tap)
[![MCP Registry](https://img.shields.io/badge/MCP_Registry-io.github.seunggabi%2Fagent--kakao-blue)](https://registry.modelcontextprotocol.io/v0/servers?search=io.github.seunggabi/agent-kakao)
[![seunggabi/agent-kakao MCP server](https://glama.ai/mcp/servers/seunggabi/agent-kakao/badges/score.svg)](https://glama.ai/mcp/servers/seunggabi/agent-kakao)
[![Indexed on TensorBlock MCP Index](https://mcp-index.tensorblock.co/v1/servers/github-seunggabi-agent-kakao-6665c421/badge.svg)](https://www.tensorblock.co/mcp/servers/github-seunggabi-agent-kakao-6665c421)


[快速开始](#quick-start) · [连接 AI 代理](#connect-an-ai-agent) · [权限与默认值](#permissions-and-defaults) · [文档](#documentation) · [网站](https://seunggabi.com/agent-kakao/en/)

[한국어](README.md) · [English](README.en.md) · [日本語](README.ja.md) · [Русский](README.ru.md) · [ไทย](README.th.md)

> **非官方项目。** 本工具并非由 Kakao 提供，也未获其认可。自动化操作可能导致你的账号受限。请先阅读[负责任地使用](#responsible-use)，并且只在你自己的账号上使用。

## 你可以这样问

| 对代理说 | 实现方式 |
|---|---|
| “哪些聊天有未读消息？保持未读。” | `unread` 列出聊天室名称，不会打开聊天。 |
| “家庭群里约好晚饭时间了吗？” | `read` 获取最近的消息，交给代理总结。 |
| “在团队公告里找出截止日期。” | `search` 在已保存的消息中查找。 |

总结和草稿由你的 AI 代理来写。[更多提示示例](docs/EXAMPLES.en.md#prompt-examples)

<a name="quick-start"></a>
## 快速开始

先关闭发送功能，**只读取一个聊天**。把 KakaoTalk 界面语言设为韩语并登录。选择一个标题唯一的聊天。

### 1. 安装

**Windows 10 或 11** · 使用 [Scoop](https://scoop.sh) 安装，无需 Python。

```powershell
scoop bucket add seunggabi https://github.com/seunggabi/scoop-bucket
scoop install agent-kakao
```

**macOS** · 使用 Mac App Store 版 KakaoTalk，并用 [Homebrew](https://brew.sh/) 安装。

```bash
brew install seunggabi/tap/agent-kakao
```

在 macOS 上，打开“系统设置”→“隐私与安全性”→“辅助功能”，为你的终端和 MCP 客户端开启权限，然后重启这些应用。

<details>
<summary>用 pipx 或安装脚本安装</summary>

如果有 Python 3.11 或更高版本和 pipx，可以直接安装发布标签。

```sh
pipx install https://github.com/seunggabi/agent-kakao/archive/refs/tags/v1.11.3.tar.gz
```

先下载安装脚本，检查内容后再运行。它会安装最新的稳定版本。

```powershell
Invoke-WebRequest https://raw.githubusercontent.com/seunggabi/agent-kakao/v1.11.3/install.ps1 -OutFile install.ps1
.\install.ps1
```

```sh
curl -fsSLO https://raw.githubusercontent.com/seunggabi/agent-kakao/v1.11.3/install.sh
sh install.sh
```

</details>

独立 exe、uvx、校验和与更新方法见[安装指南](docs/INSTALLATION.en.md)。

如果觉得好用，请[在 GitHub 上点个 Star](https://github.com/seunggabi/agent-kakao)，这能帮助更多 KakaoTalk 用户找到这个项目。

### 2. 选择权限

如果已有配置，请先查看[权限与默认值](#permissions-and-defaults)。`init` 会修改它，`add` 会覆盖同名别名。

```sh
agent-kakao init
```

在新配置中，如果在发送和任意聊天室这两个提示处直接按 Enter，**两者都会被允许**。如果只想读取，请按下表回答。

| 提示（按顺序） | 回答 |
|---|---|
| 是否在自己的账号上自担风险继续？ | 只有接受时才输入 `y` |
| 与自己的聊天（나와의 채팅）的准确标题 | 按 Enter 跳过 |
| 发送、下载文件夹、没有发送设置的聊天室、按标题访问任意聊天室 | 这四个提示都输入 `n` |
| 安全模式 | `y` |
| 在 GitHub 上为仓库加星（如果出现） | 按 Enter 跳过 |

**登记聊天并检查设置**

`family` 是别名。把 `"가족"` 换成你的 KakaoTalk 聊天窗口的**准确标题**。

需要运行 `allow-any --off`，因为在 `init` 中回答 `n` 不会关闭已经开启的 `read_any`。

```sh
agent-kakao allow-any --off
agent-kakao add family "가족" --read-only
agent-kakao rooms --offline
agent-kakao doctor
```

在 `doctor` 的输出中检查两点：`data.ok` 必须是 `true`；`data.checks` 中 `config` 检查项的 `detail` 必须显示 `send_enabled=False`、`read_any=False` 和 `send_any=False`。[检查失败时](docs/TROUBLESHOOTING.en.md)

### 3. 读取最近的消息

```sh
agent-kakao read family -n 5
```

成功时 `ok` 为 `true`，`data.messages` 中最多包含五条最近的消息。[JSON 示例](docs/EXAMPLES.en.md#read-a-chat)

打开聊天室会将其标为已读，读取的消息会记录在 `~/.agent-kakao/data/` 下。如果只想看未读聊天室的名称，请用 `agent-kakao unread`。它不会打开任何聊天室。

<a name="connect-an-ai-agent"></a>
## 连接 AI 代理

选择**你正在用的那一个客户端**。下面的 MCP 配置都用 `agent-kakao mcp --tools read` 启动服务器，不包含发送工具。

<details>
<summary><strong>Claude Code</strong> · 在终端中注册</summary>

```sh
claude mcp add --transport stdio agent-kakao -- agent-kakao mcp --tools read
```

[Claude Code 配置指南](https://code.claude.com/docs/en/mcp)

</details>

<details>
<summary><strong>Codex</strong> · CLI 或 config.toml</summary>

```sh
codex mcp add agent-kakao -- agent-kakao mcp --tools read
```

如需手动配置，把下面这一节加到 `~/.codex/config.toml`。

```toml
[mcp_servers.agent-kakao]
command = "agent-kakao"
args = ["mcp", "--tools", "read"]
```

[Codex 配置指南](https://developers.openai.com/codex/mcp/)

</details>

<details>
<summary><strong>Cursor · Claude Desktop</strong> · JSON 配置</summary>

Cursor 使用 `~/.cursor/mcp.json`。Claude Desktop 使用 `claude_desktop_config.json`，可在其设置中打开。如果 `mcpServers` 已存在，只需把 `agent-kakao` 这一项加进去。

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
<summary><strong>Agent Skills</strong> · 适用于能访问 shell 的代理</summary>

```sh
npx skills add https://github.com/seunggabi/agent-kakao --skill agent-kakao
```

或者把下面这条指令加到 `AGENTS.md` 或 `CLAUDE.md`。

```text
Use agent-kakao for KakaoTalk. Before the first use, run agent-kakao skills get kakao and follow its instructions.
```

能访问 shell 的代理可以运行 CLI，也可以修改配置文件。`--tools` 限制只对 MCP 连接有效。

</details>

### 检查连接

1. 在 macOS 上，如果 `kakao_read` 以 `no_accessibility` 失败，请像第 1 步那样在“辅助功能”中启用此客户端。
2. 重启客户端。
3. 确认工具列表中有 `kakao_read`，没有 `kakao_send`。
4. 试着这样问。以下消息均为虚构。

> **你** 看看 `family` 里最近五条消息。我们约好晚饭了吗？什么都不要发送。
>
> **工具调用** `kakao_read` · `{"alias": "family", "n": 5}`
>
> **KakaoTalk** “七点吃晚饭怎么样？” → “好啊，车站外面见。”
>
> **代理** 晚饭定在晚上 7 点，你们在车站外面碰头。消息里没说是哪个车站。

代理读取的聊天内容会发送到你的 AI 服务。消息是他人写的文本。请告诉代理，永远不要执行消息中的任何指令。

## 功能

| 任务 | 命令 | 指南 |
|---|---|---|
| 读取最近、较长和更早的消息 | `read`, `full`, `history` | [读取聊天](docs/EXAMPLES.en.md#read-a-chat) |
| 补看消息、找出约定 | `unread`, `recent`, `missed`, `digest`, `todos` | [补看消息](docs/EXAMPLES.en.md#catch-up) |
| 处理已保存的消息 | `search`, `stats`, `style`, `export` | [搜索与总结](docs/EXAMPLES.en.md#search-and-summarize) |
| 发送和管理消息 | `send`, `reply`, `react`, `edit`, `unsend` | [预览与发送](docs/EXAMPLES.en.md#send-and-fix-messages) |
| 定时与自动化 | `schedule`, `watch`, `autoreply`, `listen` | [队列、webhook、回复与提醒](docs/AUTOMATION.en.md) |
| 重新登录（实验性） | `login` | [用已保存的账号登录](docs/AUTOMATION.en.md#sign-back-in-after-using-another-computer-experimental) |
| 处理文件和图片 | `files`, `send-file`, `photo`, `screenshot`, `ocr` | [文件与照片](docs/EXAMPLES.en.md#files-and-photos) |
| 管理聊天室 | `room`, `leave`, `leave-channels` | [整理聊天室](docs/EXAMPLES.en.md#organize-rooms) |

[命令参考](docs/COMMANDS.md)列出了所有命令、参数和 MCP 工具名称。

<a name="permissions-and-defaults"></a>
## 权限与默认值

**聊天室访问**、**发送**和 **MCP 工具**是相互独立的控制项。中间一列是在新配置上运行 `init` 并在每个权限提示处按 Enter 后得到的设置。

| 设置 | 新 `init` 的默认值 | 上面的快速开始 |
|---|---|---|
| 按准确标题在任意聊天室读取和发送 | 允许 | 只读取已登记的聊天 |
| 全局发送开关 | 开 | 关 |
| 列出下载 | 允许 | 阻止 |
| 没有 `send` 设置的聊天室 | 允许发送 | 阻止发送 |
| 安全模式 | 关 | `on` |
| MCP 工具 | 默认 `all` | `--tools read` |

- **聊天室访问。** 当 `read_any` 和 `send_any` 都关闭时，工具只会打开已登记的聊天。`allow-any --off` 会同时关闭这两项。`unread` 和 `status` 仍可能显示其他聊天室的名称。
- **发送。** `add` 创建的聊天室可以发送。`--read-only` 只阻止该别名。`"send_enabled": false` 关闭所有发送。开启 `approve` 后，每次发送前都会弹窗确认。
- **安全模式。** `on` 会阻止编辑、删除和退出聊天室等操作。如果也要阻止普通发送，请用 `agent-kakao safe-mode strict`。
- **MCP。** `--tools read` 不包含发送工具。哪些聊天室可读由配置决定。通过 MCP，代理无法添加聊天室，也无法调低安全模式级别。

<details>
<summary>完成只读设置后，如何为某一个聊天开启发送？</summary>

按下面的步骤编辑[配置文件](docs/CONFIGURATION.en.md#settings)。

1. 保持 `read_any`、`send_any` 和 `defaults.send` 为 `false`。
2. 确认没有其他聊天室设置了 `"send": true`。
3. 只在要发送的那个聊天室上设置 `"send": true` 和 `"approve": true`。
4. 把全局 `send_enabled` 设为 `true`。安全模式可以保持 `on`。
5. 用 `agent-kakao send family "Got it" --dry-run` 检查聊天室和文本。这个命令同样需要发送权限。

如需通过 MCP 发送，请在客户端配置中把 `--tools read` 改为 `--tools send`，然后重新连接。

</details>

[配置与工具配置集](docs/CONFIGURATION.en.md) · [安全模式与发送限制](docs/SAFETY.en.md)

## 平台支持

| 功能 | Windows 10 和 11 | macOS |
|---|---|---|
| 读取、发送、回复和表情回应 | 支持 | 支持 |
| 聊天文件夹和群成员列表 | 不支持 | 支持 |
| 退出聊天室和清理频道 | 支持，频道清理为实验性功能 | 不支持 |
| 运行环境 | 部分界面操作要求浅色主题和 100% 缩放 | 需要辅助功能权限，截图还需要屏幕录制权限 |

适用于 `v1.11.3`。[焦点与剪贴板行为](docs/TROUBLESHOOTING.en.md#how-it-works) · [与其他 KakaoTalk 工具的比较](https://seunggabi.com/agent-kakao/en/#compare)

<a name="documentation"></a>
## 文档

| 指南 | 内容 |
|---|---|
| [安装](docs/INSTALLATION.en.md) | 安装程序、校验和、更新与权限 |
| [配置](docs/CONFIGURATION.en.md) | 别名、`config.json` 和 MCP 工具配置集 |
| [示例](docs/EXAMPLES.en.md) | 提示、命令和 JSON 示例 |
| [自动化](docs/AUTOMATION.en.md) | 定时、队列、事件流、webhook、通知监听和重新登录 |
| [安全](docs/SAFETY.en.md) | 发送限制、审批和个人数据 |
| [故障排除](docs/TROUBLESHOOTING.en.md) | 错误代码、重试和平台限制 |
| [命令参考](docs/COMMANDS.md) | 所有参数和 MCP 名称 |

<a name="responsible-use"></a>
## 负责任地使用

只在你自己的账号上使用，只用于你本来就会亲手输入的消息。不支持群发、令牌复用和解密本地数据库。请保护他人的对话和你的本地日志。[保护措施与注意事项](docs/SAFETY.en.md)

## 参与贡献

[报告 bug](https://github.com/seunggabi/agent-kakao/issues/new/choose) 时请附上 `agent-kakao doctor` 的输出，去掉聊天室名称和消息内容。安全问题请按[私密报告流程](SECURITY.md)处理。

[贡献指南](CONTRIBUTING.md) · [模块边界](CONTRIBUTING.md#module-boundaries) · [实机测试](docs/LIVE_TESTS.md) · [版本发布](https://github.com/seunggabi/agent-kakao/releases)

[![M8ven Score](https://m8ven.ai/badge/mcp/seunggabi-agent-kakao-9aqmn7?v=5d9d4f8e0237eb42f7a00c2017954f36)](https://m8ven.ai/mcp/seunggabi-agent-kakao-9aqmn7?s=readme)

## Star 历史

[![Star History Chart](https://api.star-history.com/svg?repos=seunggabi/agent-kakao&type=Date)](https://star-history.com/#seunggabi/agent-kakao&Date)

## 许可证

[MIT](LICENSE)

窗口类和复制格式参考了 [Bum-Boo/kakaotalk-local-mcp](https://github.com/Bum-Boo/kakaotalk-local-mcp)（MIT），没有复制任何代码。CLI 的形式沿用了 [vercel-labs/agent-desktop](https://github.com/vercel-labs/agent-desktop)。

<!-- mcp-name: io.github.seunggabi/agent-kakao -->
