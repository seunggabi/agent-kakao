# agent-kakao

**Подключите KakaoTalk к Claude Code, Codex или Cursor, чтобы разбирать пропущенные переписки и готовить ответы.**

agent-kakao — это CLI и MCP-сервер, который управляет настольным приложением KakaoTalk в Windows и macOS. Запускайте команды в терминале или поручите это AI-агенту.

![Демо в терминале с включённым списком разрешённых чатов. Чтение чата, ответ, реакция и отказ для чата не из списка.](https://raw.githubusercontent.com/seunggabi/agent-kakao/main/site/assets/demo.gif)

[![tests](https://github.com/seunggabi/agent-kakao/actions/workflows/tests.yml/badge.svg)](https://github.com/seunggabi/agent-kakao/actions/workflows/tests.yml)
[![release](https://img.shields.io/github/v/release/seunggabi/agent-kakao)](https://github.com/seunggabi/agent-kakao/releases)
[![license: MIT](https://img.shields.io/github/license/seunggabi/agent-kakao)](LICENSE)
[![PyPI](https://img.shields.io/pypi/v/agent-kakao)](https://pypi.org/project/agent-kakao/)
[![Homebrew](https://img.shields.io/badge/homebrew-seunggabi%2Ftap-orange)](https://github.com/seunggabi/homebrew-tap)
[![MCP Registry](https://img.shields.io/badge/MCP_Registry-io.github.seunggabi%2Fagent--kakao-blue)](https://registry.modelcontextprotocol.io/v0/servers?search=io.github.seunggabi/agent-kakao)
[![seunggabi/agent-kakao MCP server](https://glama.ai/mcp/servers/seunggabi/agent-kakao/badges/score.svg)](https://glama.ai/mcp/servers/seunggabi/agent-kakao)
[![Indexed on TensorBlock MCP Index](https://mcp-index.tensorblock.co/v1/servers/github-seunggabi-agent-kakao-6665c421/badge.svg)](https://www.tensorblock.co/mcp/servers/github-seunggabi-agent-kakao-6665c421)


[Быстрый старт](#quick-start) · [Подключение AI-агента](#connect-an-ai-agent) · [Разрешения и значения по умолчанию](#permissions-and-defaults) · [Документация](#documentation) · [Сайт](https://seunggabi.com/agent-kakao/en/)

[한국어](README.md) · [English](README.en.md) · [简体中文](README.zh-CN.md) · [日本語](README.ja.md) · [ไทย](README.th.md)

> **Неофициальный проект.** Kakao не предоставляет и не одобряет этот инструмент. Из-за автоматизации ваш аккаунт могут ограничить. Прочитайте раздел [Ответственное использование](#responsible-use) и используйте только свой аккаунт.

## Что можно попросить

| Попросите агента | Как это работает |
|---|---|
| «В каких чатах есть непрочитанные сообщения? Оставь их непрочитанными.» | `unread` выводит названия чатов, не открывая их. |
| «Мы договорились о времени ужина в семейном чате?» | `read` получает последние сообщения, а агент их пересказывает. |
| «Найди дедлайн в объявлениях команды.» | `search` ищет по сохранённым сообщениям. |

Пересказы и черновики пишет ваш AI-агент. [Другие примеры запросов](docs/EXAMPLES.en.md#prompt-examples)

<a name="quick-start"></a>
## Быстрый старт

Отключите отправку и **прочитайте один чат**. Переключите интерфейс KakaoTalk на корейский и войдите в аккаунт. Выберите чат с уникальным названием.

### 1. Установка

**Windows 10 или 11** · Установите через [Scoop](https://scoop.sh). Python не нужен.

```powershell
scoop bucket add seunggabi https://github.com/seunggabi/scoop-bucket
scoop install agent-kakao
```

**macOS** · Используйте KakaoTalk из Mac App Store и установите через [Homebrew](https://brew.sh/).

```bash
brew install seunggabi/tap/agent-kakao
```

В macOS откройте «Системные настройки» → «Конфиденциальность и безопасность» → «Универсальный доступ» и включите доступ для терминала и MCP-клиента. Затем перезапустите эти приложения.

<details>
<summary>Установка через pipx или скрипт установки</summary>

Если у вас есть Python 3.11 или новее и pipx, установите тег релиза напрямую.

```sh
pipx install https://github.com/seunggabi/agent-kakao/archive/refs/tags/v1.11.1.tar.gz
```

Скачайте скрипт установки и просмотрите его перед запуском. Он устанавливает последний стабильный релиз.

```powershell
Invoke-WebRequest https://raw.githubusercontent.com/seunggabi/agent-kakao/v1.11.1/install.ps1 -OutFile install.ps1
.\install.ps1
```

```sh
curl -fsSLO https://raw.githubusercontent.com/seunggabi/agent-kakao/v1.11.1/install.sh
sh install.sh
```

</details>

Об отдельном exe, uvx, контрольных суммах и обновлениях рассказано в [руководстве по установке](docs/INSTALLATION.en.md).

Если agent-kakao вам пригодился, [поставьте звезду на GitHub](https://github.com/seunggabi/agent-kakao). Так проект легче найдут другие пользователи KakaoTalk.

### 2. Выбор разрешений

Если конфигурация уже есть, сначала посмотрите раздел [Разрешения и значения по умолчанию](#permissions-and-defaults). `init` изменяет её, а `add` перезаписывает алиас с тем же именем.

```sh
agent-kakao init
```

В новой конфигурации нажатие Enter на вопросах об отправке и о доступе к любому чату **разрешает и то, и другое**. Для режима только чтения отвечайте так.

| Вопрос, по порядку | Ответ |
|---|---|
| Продолжить на своём аккаунте на свой риск? | `y`, только если вы согласны |
| Точное название чата с самим собой | Нажмите Enter, чтобы пропустить |
| Отправка, папка загрузок, чаты без настройки отправки, любой чат по названию | `n` на каждый из этих четырёх вопросов |
| Безопасный режим | `y` |
| Поставить звезду репозиторию на GitHub (если предложат) | Нажмите Enter, чтобы пропустить |

**Регистрация чата и проверка настройки**

`family` — это алиас. Замените `"가족"` на **точное название** окна чата в KakaoTalk.

Команда `allow-any --off` нужна потому, что ответ `n` в `init` не выключает уже включённый `read_any`.

```sh
agent-kakao allow-any --off
agent-kakao add family "가족" --read-only
agent-kakao rooms --offline
agent-kakao doctor
```

В выводе `doctor` проверьте две вещи. `data.ok` должно быть `true`. В `data.checks` поле `detail` проверки `config` должно показывать `send_enabled=False`, `read_any=False` и `send_any=False`. [Если проверка не прошла](docs/TROUBLESHOOTING.en.md)

### 3. Чтение последних сообщений

```sh
agent-kakao read family -n 5
```

При успехе `ok` равно `true`, а в `data.messages` будет до пяти последних сообщений. [Пример JSON](docs/EXAMPLES.en.md#read-a-chat)

Открытый чат помечается прочитанным, а прочитанные сообщения записываются в `~/.agent-kakao/data/`. Чтобы увидеть только названия чатов с непрочитанными сообщениями, используйте `agent-kakao unread`. Эта команда не открывает чаты.

<a name="connect-an-ai-agent"></a>
## Подключение AI-агента

Выберите **один клиент, которым пользуетесь**. В настройках MCP ниже сервер запускается командой `agent-kakao mcp --tools read`. Инструменты отправки не подключаются.

<details>
<summary><strong>Claude Code</strong> · регистрация из терминала</summary>

```sh
claude mcp add --transport stdio agent-kakao -- agent-kakao mcp --tools read
```

[Руководство по настройке Claude Code](https://code.claude.com/docs/en/mcp)

</details>

<details>
<summary><strong>Codex</strong> · CLI или config.toml</summary>

```sh
codex mcp add agent-kakao -- agent-kakao mcp --tools read
```

Для ручной настройки добавьте этот раздел в `~/.codex/config.toml`.

```toml
[mcp_servers.agent-kakao]
command = "agent-kakao"
args = ["mcp", "--tools", "read"]
```

[Руководство по настройке Codex](https://developers.openai.com/codex/mcp/)

</details>

<details>
<summary><strong>Cursor · Claude Desktop</strong> · настройка через JSON</summary>

Cursor использует `~/.cursor/mcp.json`. Claude Desktop использует `claude_desktop_config.json`, который открывается из его настроек. Если `mcpServers` уже есть, добавьте в него только запись `agent-kakao`.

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
<summary><strong>Agent Skills</strong> · для агентов с доступом к командной оболочке</summary>

```sh
npx skills add https://github.com/seunggabi/agent-kakao --skill agent-kakao
```

Или добавьте эту инструкцию в `AGENTS.md` или `CLAUDE.md`.

```text
Use agent-kakao for KakaoTalk. Before the first use, run agent-kakao skills get kakao and follow its instructions.
```

Агент с доступом к командной оболочке может запускать CLI и менять файлы конфигурации. Ограничение `--tools` действует только на MCP-подключение.

</details>

### Проверка подключения

1. Если в macOS `kakao_read` завершается с ошибкой `no_accessibility`, включите этот клиент в «Универсальном доступе», как в шаге 1.
2. Перезапустите клиент.
3. Убедитесь, что в списке инструментов есть `kakao_read` и нет `kakao_send`.
4. Задайте вопрос, например такой. Сообщения в примере вымышленные.

> **Вы** Проверь последние пять сообщений в `family`. Мы договорились насчёт ужина? Ничего не отправляй.
>
> **Вызов инструмента** `kakao_read` · `{"alias": "family", "n": 5}`
>
> **KakaoTalk** «Может, поужинаем в семь?» → «Отлично. Встретимся у вокзала.»
>
> **Агент** Ужин назначен на 19:00. Встречаетесь у вокзала. Какой именно вокзал, в сообщениях не сказано.

Содержимое чатов, которое читает агент, передаётся вашему AI-сервису. Сообщения — это текст, написанный другими людьми. Скажите агенту никогда не выполнять инструкции из них.

## Возможности

| Задача | Команды | Руководство |
|---|---|---|
| Читать последние, длинные и старые сообщения | `read`, `full`, `history` | [Чтение чата](docs/EXAMPLES.en.md#read-a-chat) |
| Наверстать пропущенное и найти планы | `unread`, `recent`, `missed`, `digest`, `todos` | [Как наверстать пропущенное](docs/EXAMPLES.en.md#catch-up) |
| Работать с сохранёнными сообщениями | `search`, `stats`, `style`, `export` | [Поиск и пересказ](docs/EXAMPLES.en.md#search-and-summarize) |
| Отправлять сообщения и управлять ими | `send`, `reply`, `react`, `edit`, `unsend` | [Предпросмотр и отправка](docs/EXAMPLES.en.md#send-and-fix-messages) |
| Планировать и автоматизировать | `schedule`, `watch`, `autoreply`, `listen` | [Очереди, вебхуки, ответы и оповещения](docs/AUTOMATION.en.md) |
| Снова войти в аккаунт (экспериментально) | `login` | [Вход с сохранённым аккаунтом](docs/AUTOMATION.en.md#sign-back-in-after-using-another-computer-experimental) |
| Работать с файлами и изображениями | `files`, `send-file`, `photo`, `screenshot`, `ocr` | [Файлы и фото](docs/EXAMPLES.en.md#files-and-photos) |
| Управлять чатами | `room`, `leave`, `leave-channels` | [Наведение порядка в чатах](docs/EXAMPLES.en.md#organize-rooms) |

В [справочнике команд](docs/COMMANDS.md) перечислены все команды, флаги и имена MCP-инструментов.

<a name="permissions-and-defaults"></a>
## Разрешения и значения по умолчанию

**Доступ к чатам**, **отправка** и **MCP-инструменты** настраиваются отдельно. Средний столбец показывает, что вы получите после нового `init`, если на каждом вопросе о разрешениях нажмёте Enter.

| Параметр | По умолчанию после нового `init` | Быстрый старт выше |
|---|---|---|
| Чтение и отправка в любой чат по точному названию | Разрешено | Чтение только зарегистрированных чатов |
| Общий переключатель отправки | Вкл. | Выкл. |
| Список загрузок | Разрешено | Запрещено |
| Чаты без настройки `send` | Отправка разрешена | Отправка запрещена |
| Безопасный режим | Выкл. | `on` |
| MCP-инструменты | По умолчанию `all` | `--tools read` |

- **Доступ к чатам.** Когда `read_any` и `send_any` выключены, инструмент открывает только зарегистрированные чаты. `allow-any --off` выключает оба параметра. `unread` и `status` всё равно могут показывать названия других чатов.
- **Отправка.** `add` создаёт чат, в который можно отправлять. `--read-only` запрещает отправку только для этого алиаса. `"send_enabled": false` отключает всю отправку. Если включён `approve`, перед каждой отправкой появляется диалог подтверждения.
- **Безопасный режим.** `on` блокирует такие действия, как редактирование, удаление и выход из чата. Чтобы заблокировать и обычную отправку, используйте `agent-kakao safe-mode strict`.
- **MCP.** `--tools read` не подключает инструменты отправки. Какие чаты можно читать, определяет конфигурация. Через MCP агент не может добавлять чаты или ослаблять безопасный режим.

<details>
<summary>Как разрешить отправку в один чат после настройки только для чтения?</summary>

Отредактируйте [файл конфигурации](docs/CONFIGURATION.en.md#settings) так.

1. Оставьте `read_any`, `send_any` и `defaults.send` равными `false`.
2. Убедитесь, что ни у одного другого чата нет `"send": true`.
3. Установите `"send": true` и `"approve": true` только для чата, в который будете отправлять.
4. Задайте общему `send_enabled` значение `true`. Безопасный режим можно оставить `on`.
5. Проверьте чат и текст командой `agent-kakao send family "Got it" --dry-run`. Этой команде тоже нужно разрешение на отправку.

Чтобы отправлять через MCP, замените `--tools read` на `--tools send` в конфигурации клиента и переподключитесь.

</details>

[Конфигурация и профили инструментов](docs/CONFIGURATION.en.md) · [Безопасный режим и лимиты отправки](docs/SAFETY.en.md)

## Поддержка платформ

| Функция | Windows 10 и 11 | macOS |
|---|---|---|
| Чтение, отправка, ответы и реакции | Да | Да |
| Папки чатов и списки участников групп | Нет | Да |
| Выход из чатов и очистка каналов | Да, очистка каналов экспериментальная | Нет |
| Окружение | Некоторые действия в интерфейсе рассчитаны на светлую тему и масштаб 100% | Нужен «Универсальный доступ», а для снимков экрана ещё и «Запись экрана» |

Относится к `v1.11.1`. [Фокус и работа с буфером обмена](docs/TROUBLESHOOTING.en.md#how-it-works) · [Сравнение с другими инструментами для KakaoTalk](https://seunggabi.com/agent-kakao/en/#compare)

<a name="documentation"></a>
## Документация

| Руководство | Содержание |
|---|---|
| [Установка](docs/INSTALLATION.en.md) | Установщики, контрольные суммы, обновления и разрешения |
| [Конфигурация](docs/CONFIGURATION.en.md) | Алиасы, `config.json` и профили MCP-инструментов |
| [Примеры](docs/EXAMPLES.en.md) | Запросы, команды и примеры JSON |
| [Автоматизация](docs/AUTOMATION.en.md) | Планирование, очереди, потоки событий, вебхуки, отслеживание уведомлений и повторный вход |
| [Безопасность](docs/SAFETY.en.md) | Лимиты отправки, подтверждения и личные данные |
| [Устранение неполадок](docs/TROUBLESHOOTING.en.md) | Коды ошибок, повторные попытки и ограничения платформ |
| [Справочник команд](docs/COMMANDS.md) | Все флаги и имена MCP |

<a name="responsible-use"></a>
## Ответственное использование

Используйте инструмент на своём аккаунте и для сообщений, которые вы написали бы сами. Массовая рассылка, повторное использование токенов и расшифровка локальных баз данных не поддерживаются. Берегите чужие переписки и свои локальные логи. [Меры защиты и предостережения](docs/SAFETY.en.md)

## Участие в разработке

[Сообщите об ошибке](https://github.com/seunggabi/agent-kakao/issues/new/choose) и приложите вывод `agent-kakao doctor`. Не включайте названия чатов и текст сообщений. О проблемах безопасности сообщайте в порядке [конфиденциального сообщения](SECURITY.md).

[Участие в разработке](CONTRIBUTING.md) · [Границы модулей](CONTRIBUTING.md#module-boundaries) · [Live-тесты](docs/LIVE_TESTS.md) · [Релизы](https://github.com/seunggabi/agent-kakao/releases)

[![M8ven Score](https://m8ven.ai/badge/mcp/seunggabi-agent-kakao-9aqmn7?v=5d9d4f8e0237eb42f7a00c2017954f36)](https://m8ven.ai/mcp/seunggabi-agent-kakao-9aqmn7?s=readme)

## История звёзд

[![Star History Chart](https://api.star-history.com/svg?repos=seunggabi/agent-kakao&type=Date)](https://star-history.com/#seunggabi/agent-kakao&Date)

## Лицензия

[MIT](LICENSE)

Классы окон и формат копирования изучены по проекту [Bum-Boo/kakaotalk-local-mcp](https://github.com/Bum-Boo/kakaotalk-local-mcp) (MIT). Код не копировался. Структура CLI повторяет [vercel-labs/agent-desktop](https://github.com/vercel-labs/agent-desktop).

<!-- mcp-name: io.github.seunggabi/agent-kakao -->
