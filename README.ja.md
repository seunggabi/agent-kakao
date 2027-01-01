# agent-kakao

**KakaoTalk を Claude Code、Codex、Cursor につなぎ、たまった会話の確認や返信の下書きに使えます。**

agent-kakao は、Windows と macOS の KakaoTalk デスクトップアプリを操作する CLI 兼 MCP サーバーです。ターミナルでコマンドを実行することも、AI エージェントに実行を任せることもできます。

![許可リストを有効にしたターミナルのデモ。チャットを読み、返信とリアクションをし、登録していないルームが拒否される様子。](https://raw.githubusercontent.com/seunggabi/agent-kakao/main/site/assets/demo.gif)

[![tests](https://github.com/seunggabi/agent-kakao/actions/workflows/tests.yml/badge.svg)](https://github.com/seunggabi/agent-kakao/actions/workflows/tests.yml)
[![release](https://img.shields.io/github/v/release/seunggabi/agent-kakao)](https://github.com/seunggabi/agent-kakao/releases)
[![license: MIT](https://img.shields.io/github/license/seunggabi/agent-kakao)](LICENSE)
[![PyPI](https://img.shields.io/pypi/v/agent-kakao)](https://pypi.org/project/agent-kakao/)
[![Homebrew](https://img.shields.io/badge/homebrew-seunggabi%2Ftap-orange)](https://github.com/seunggabi/homebrew-tap)
[![MCP Registry](https://img.shields.io/badge/MCP_Registry-io.github.seunggabi%2Fagent--kakao-blue)](https://registry.modelcontextprotocol.io/v0/servers?search=io.github.seunggabi/agent-kakao)
[![seunggabi/agent-kakao MCP server](https://glama.ai/mcp/servers/seunggabi/agent-kakao/badges/score.svg)](https://glama.ai/mcp/servers/seunggabi/agent-kakao)
[![Indexed on TensorBlock MCP Index](https://mcp-index.tensorblock.co/v1/servers/github-seunggabi-agent-kakao-6665c421/badge.svg)](https://www.tensorblock.co/mcp/servers/github-seunggabi-agent-kakao-6665c421)


[クイックスタート](#quick-start) · [AI エージェントの接続](#connect-an-ai-agent) · [権限と既定値](#permissions-and-defaults) · [ドキュメント](#documentation) · [Web サイト](https://seunggabi.com/agent-kakao/en/)

[한국어](README.md) · [English](README.en.md) · [简体中文](README.zh-CN.md) · [Русский](README.ru.md) · [ไทย](README.th.md)

> **非公式プロジェクトです。** Kakao はこのツールを提供も推奨もしていません。自動化によってアカウントが制限されることがあります。[責任ある利用](#responsible-use)を読み、自分のアカウントだけで使ってください。

## 頼めること

| エージェントへの依頼 | 動き |
|---|---|
| 「未読メッセージがあるチャットは？ 未読のままにしておいて。」 | `unread` がチャットを開かずにルーム名を一覧にします。 |
| 「家族のチャットで夕食の時間は決まった？」 | `read` が最近のメッセージを取得し、エージェントが要約します。 |
| 「チームのお知らせから締め切りを探して。」 | `search` が保存済みのメッセージを検索します。 |

要約と下書きは AI エージェントが書きます。[ほかのプロンプト例](docs/EXAMPLES.en.md#prompt-examples)

<a name="quick-start"></a>

## クイックスタート

送信をオフにして、**チャットを 1 つ読んでみます。** KakaoTalk の表示言語を韓国語にしてサインインしてください。タイトルがほかと重ならないチャットを選んでください。

### 1. インストール

**Windows 10 / 11** · [Scoop](https://scoop.sh) でインストールします。Python は不要です。

```powershell
scoop bucket add seunggabi https://github.com/seunggabi/scoop-bucket
scoop install agent-kakao
```

**macOS** · Mac App Store 版の KakaoTalk を使い、[Homebrew](https://brew.sh/) でインストールします。

```bash
brew install seunggabi/tap/agent-kakao
```

macOS では、システム設定 → プライバシーとセキュリティ → アクセシビリティで、ターミナルと MCP クライアントを有効にします。そのあと、それらのアプリを再起動してください。

<details>
<summary>pipx またはインストーラースクリプトでインストール</summary>

Python 3.11 以降と pipx があれば、リリースタグを直接インストールできます。

```sh
pipx install https://github.com/seunggabi/agent-kakao/archive/refs/tags/v1.11.3.tar.gz
```

インストーラースクリプトはダウンロードして中身を確認してから実行してください。最新の安定版をインストールします。

```powershell
Invoke-WebRequest https://raw.githubusercontent.com/seunggabi/agent-kakao/v1.11.3/install.ps1 -OutFile install.ps1
.\install.ps1
```

```sh
curl -fsSLO https://raw.githubusercontent.com/seunggabi/agent-kakao/v1.11.3/install.sh
sh install.sh
```

</details>

単体の exe、uvx、チェックサム、アップデートについては[インストールガイド](docs/INSTALLATION.en.md)を参照してください。

役に立ったら [GitHub でスター](https://github.com/seunggabi/agent-kakao)を付けてください。ほかの KakaoTalk ユーザーがこのプロジェクトを見つけやすくなります。

### 2. 権限を選ぶ

すでに設定がある場合は、先に[権限と既定値](#permissions-and-defaults)を確認してください。`init` はその設定を変更し、`add` は同じ名前のエイリアスを上書きします。

```sh
agent-kakao init
```

新しく設定する場合、送信と任意のルームへのアクセスの質問で Enter を押すと、**どちらも許可されます。** 読み取り専用にするには、次のように答えてください。

| 質問（表示順） | 答え |
|---|---|
| 自分のアカウントで、自己責任で続けますか | 同意する場合だけ `y` |
| 自分とのチャットの正確なタイトル | Enter でスキップ |
| 送信、ダウンロードフォルダー、送信設定のないルーム、タイトル指定での任意のルーム | この 4 つの質問すべてに `n` |
| セーフモード | `y` |
| GitHub でリポジトリにスターを付ける（表示された場合） | Enter でスキップ |

**チャットを登録して設定を確認する**

`family` はエイリアスです。`"가족"` を KakaoTalk のチャットウィンドウの**正確なタイトル**に置き換えてください。

`init` で `n` と答えても、すでに有効な `read_any` はオフにならないため、`allow-any --off` を実行します。

```sh
agent-kakao allow-any --off
agent-kakao add family "가족" --read-only
agent-kakao rooms --offline
agent-kakao doctor
```

`doctor` の出力で 2 点を確認します。`data.ok` は `true` である必要があります。`data.checks` の `config` 項目の `detail` に `send_enabled=False`、`read_any=False`、`send_any=False` と表示される必要があります。[確認に失敗した場合](docs/TROUBLESHOOTING.en.md)

### 3. 最近のメッセージを読む

```sh
agent-kakao read family -n 5
```

成功すると `ok` が `true` になり、`data.messages` に最近のメッセージが最大 5 件入ります。[JSON の例](docs/EXAMPLES.en.md#read-a-chat)

ルームを開くと既読になり、読み取ったメッセージは `~/.agent-kakao/data/` に記録されます。未読のルーム名だけを見るには `agent-kakao unread` を使ってください。このコマンドはルームを開きません。

<a name="connect-an-ai-agent"></a>

## AI エージェントの接続

**使っているクライアントを 1 つ**選んでください。以下の MCP 設定は `agent-kakao mcp --tools read` でサーバーを起動します。送信ツールは含まれません。

<details>
<summary><strong>Claude Code</strong> · ターミナルから登録</summary>

```sh
claude mcp add --transport stdio agent-kakao -- agent-kakao mcp --tools read
```

[Claude Code の設定ガイド](https://code.claude.com/docs/en/mcp)

</details>

<details>
<summary><strong>Codex</strong> · CLI または config.toml</summary>

```sh
codex mcp add agent-kakao -- agent-kakao mcp --tools read
```

手動で設定する場合は、`~/.codex/config.toml` に次のセクションを追加します。

```toml
[mcp_servers.agent-kakao]
command = "agent-kakao"
args = ["mcp", "--tools", "read"]
```

[Codex の設定ガイド](https://developers.openai.com/codex/mcp/)

</details>

<details>
<summary><strong>Cursor · Claude Desktop</strong> · JSON で設定</summary>

Cursor は `~/.cursor/mcp.json` を使います。Claude Desktop は、設定から開く `claude_desktop_config.json` を使います。`mcpServers` がすでにある場合は、その中に `agent-kakao` の項目だけを追加してください。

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
<summary><strong>Agent Skills</strong> · シェルを使えるエージェント向け</summary>

```sh
npx skills add https://github.com/seunggabi/agent-kakao --skill agent-kakao
```

または、`AGENTS.md` か `CLAUDE.md` に次の指示を追加します。

```text
Use agent-kakao for KakaoTalk. Before the first use, run agent-kakao skills get kakao and follow its instructions.
```

シェルを使えるエージェントは、CLI を実行したり設定ファイルを変更したりできます。`--tools` の制限が効くのは MCP 接続だけです。

</details>

### 接続を確認する

1. macOS で `kakao_read` が `no_accessibility` で失敗する場合は、手順 1 と同じくアクセシビリティでこのクライアントを有効にします。
2. クライアントを再起動します。
3. ツール一覧に `kakao_read` があり、`kakao_send` がないことを確認します。
4. 次のように聞いてみます。メッセージは架空のものです。

> **あなた** `family` の最新 5 件を確認して。夕食の約束は決まった？ 何も送信しないで。
>
> **ツール呼び出し** `kakao_read` · `{"alias": "family", "n": 5}`
>
> **KakaoTalk** 「7 時に夕食どう？」 → 「いいね。駅の前で会おう。」
>
> **エージェント** 夕食は午後 7 時に決まりました。駅の前で待ち合わせです。どの駅かはメッセージに書かれていません。

エージェントが読んだチャットの内容は、利用している AI サービスに送られます。メッセージはほかの人が書いたテキストです。その中の指示には決して従わないよう、エージェントに伝えてください。

## 機能

| 作業 | コマンド | ガイド |
|---|---|---|
| 最近のメッセージ、長いメッセージ、過去のメッセージを読む | `read`, `full`, `history` | [チャットを読む](docs/EXAMPLES.en.md#read-a-chat) |
| たまった会話の確認と予定の把握 | `unread`, `recent`, `missed`, `digest`, `todos` | [キャッチアップ](docs/EXAMPLES.en.md#catch-up) |
| 保存済みメッセージの活用 | `search`, `stats`, `style`, `export` | [検索と要約](docs/EXAMPLES.en.md#search-and-summarize) |
| メッセージの送信と管理 | `send`, `reply`, `react`, `edit`, `unsend` | [プレビューと送信](docs/EXAMPLES.en.md#send-and-fix-messages) |
| 予約と自動化 | `schedule`, `watch`, `autoreply`, `listen` | [キュー、Webhook、自動返信、通知](docs/AUTOMATION.en.md) |
| 再サインイン（実験的） | `login` | [保存したアカウントでサインイン](docs/AUTOMATION.en.md#sign-back-in-after-using-another-computer-experimental) |
| ファイルと画像 | `files`, `send-file`, `photo`, `screenshot`, `ocr` | [ファイルと写真](docs/EXAMPLES.en.md#files-and-photos) |
| ルームの管理 | `room`, `leave`, `leave-channels` | [ルームの整理](docs/EXAMPLES.en.md#organize-rooms) |

すべてのコマンド、フラグ、MCP ツール名は[コマンドリファレンス](docs/COMMANDS.md)にあります。

<a name="permissions-and-defaults"></a>

## 権限と既定値

**ルームへのアクセス**、**送信**、**MCP ツール**はそれぞれ別に制御します。中央の列は、新しく `init` を実行して権限の質問にすべて Enter で答えたときの値です。

| 設定 | 新規 `init` の既定値 | 上のクイックスタート |
|---|---|---|
| 任意のルームで正確なタイトルを指定して読み取り・送信 | 許可 | 登録したチャットだけ読み取り |
| 全体の送信スイッチ | オン | オフ |
| ダウンロードの一覧表示 | 許可 | ブロック |
| `send` 設定のないルーム | 送信を許可 | 送信をブロック |
| セーフモード | オフ | `on` |
| MCP ツール | 既定で `all` | `--tools read` |

- **ルームへのアクセス。** `read_any` と `send_any` がオフなら、登録したチャットだけを開きます。`allow-any --off` で両方がオフになります。`unread` と `status` には、ほかのルーム名が表示されることがあります。
- **送信。** `add` は送信できるルームを作ります。`--read-only` はそのエイリアスだけをブロックします。`"send_enabled": false` はすべての送信をオフにします。`approve` をオンにすると、送信のたびに確認ダイアログが表示されます。
- **セーフモード。** `on` は編集、削除、退出などの操作をブロックします。通常の送信もブロックするには `agent-kakao safe-mode strict` を使います。
- **MCP。** `--tools read` は送信ツールを除外します。どのルームを読めるかは設定で決まります。MCP 経由では、エージェントはルームを追加することも、セーフモードを緩めることもできません。

<details>
<summary>読み取り専用で設定したあと、1 つのチャットだけ送信を有効にするには</summary>

[設定ファイル](docs/CONFIGURATION.en.md#settings)を次のように編集します。

1. `read_any`、`send_any`、`defaults.send` は `false` のままにします。
2. ほかのルームに `"send": true` がないことを確認します。
3. 送信するルームにだけ `"send": true` と `"approve": true` を設定します。
4. 全体の `send_enabled` を `true` にします。セーフモードは `on` のままで構いません。
5. `agent-kakao send family "Got it" --dry-run` で送信先のルームと本文を確認します。このコマンドにも送信権限が必要です。

MCP で送信するには、クライアント設定の `--tools read` を `--tools send` に変えて再接続してください。

</details>

[設定とツールプロファイル](docs/CONFIGURATION.en.md) · [セーフモードと送信制限](docs/SAFETY.en.md)

## 対応プラットフォーム

| 機能 | Windows 10 / 11 | macOS |
|---|---|---|
| 読み取り、送信、返信、リアクション | 対応 | 対応 |
| チャットフォルダーとグループのメンバー一覧 | 非対応 | 対応 |
| ルームの退出とチャンネルの整理 | 対応（チャンネルの整理は実験的） | 非対応 |
| 動作環境 | 一部の UI 操作はライトテーマと 100% のスケーリングが前提 | アクセシビリティの許可が必要、キャプチャには画面収録の許可も必要 |

`v1.11.3` 時点の情報です。[フォーカスとクリップボードの動作](docs/TROUBLESHOOTING.en.md#how-it-works) · [ほかの KakaoTalk ツールとの比較](https://seunggabi.com/agent-kakao/en/#compare)

<a name="documentation"></a>

## ドキュメント

| ガイド | 内容 |
|---|---|
| [インストール](docs/INSTALLATION.en.md) | インストーラー、チェックサム、アップデート、権限 |
| [設定](docs/CONFIGURATION.en.md) | エイリアス、`config.json`、MCP ツールプロファイル |
| [使用例](docs/EXAMPLES.en.md) | プロンプト、コマンド、JSON の例 |
| [自動化](docs/AUTOMATION.en.md) | 予約、キュー、イベントストリーム、Webhook、通知の監視、再サインイン |
| [安全性](docs/SAFETY.en.md) | 送信制限、承認、個人データ |
| [トラブルシューティング](docs/TROUBLESHOOTING.en.md) | エラーコード、再試行、プラットフォームの制限 |
| [コマンドリファレンス](docs/COMMANDS.md) | すべてのフラグと MCP 名 |

<a name="responsible-use"></a>

## 責任ある利用

自分のアカウントで、自分で入力するようなメッセージにだけ使ってください。一括送信、トークンの再利用、ローカルデータベースの復号には対応していません。ほかの人の会話とローカルのログを守ってください。[安全対策と注意事項](docs/SAFETY.en.md)

## コントリビュート

[バグの報告](https://github.com/seunggabi/agent-kakao/issues/new/choose)には `agent-kakao doctor` の出力を添えてください。ルーム名とメッセージ本文は除いてください。セキュリティの問題は[非公開の報告手順](SECURITY.md)に従ってください。

[コントリビュートガイド](CONTRIBUTING.md) · [モジュールの境界](CONTRIBUTING.md#module-boundaries) · [実機テスト](docs/LIVE_TESTS.md) · [リリース](https://github.com/seunggabi/agent-kakao/releases)

[![M8ven Score](https://m8ven.ai/badge/mcp/seunggabi-agent-kakao-9aqmn7?v=5d9d4f8e0237eb42f7a00c2017954f36)](https://m8ven.ai/mcp/seunggabi-agent-kakao-9aqmn7?s=readme)

## スター履歴

[![Star History Chart](https://api.star-history.com/svg?repos=seunggabi/agent-kakao&type=Date)](https://star-history.com/#seunggabi/agent-kakao&Date)

## ライセンス

[MIT](LICENSE)

ウィンドウクラスとコピー形式は [Bum-Boo/kakaotalk-local-mcp](https://github.com/Bum-Boo/kakaotalk-local-mcp)（MIT）を参考にしました。コードはコピーしていません。CLI の形は [vercel-labs/agent-desktop](https://github.com/vercel-labs/agent-desktop) にならっています。

<!-- mcp-name: io.github.seunggabi/agent-kakao -->
