# agent-kakao

**เชื่อม KakaoTalk กับ Claude Code, Codex หรือ Cursor เพื่อตามแชตที่พลาดไปและร่างคำตอบ**

agent-kakao เป็น CLI และ MCP server ที่ควบคุมแอป KakaoTalk บนเดสก์ท็อปทั้ง Windows และ macOS สั่งงานจาก terminal เองได้ หรือให้ AI agent สั่งแทนก็ได้

![เดโมใน terminal ที่เปิดใช้ allowlist อ่านแชต ตอบกลับ ส่งรีแอ็กชัน และเห็นห้องที่ไม่ได้ลงทะเบียนถูกปฏิเสธ](https://raw.githubusercontent.com/seunggabi/agent-kakao/main/site/assets/demo.gif)

[![tests](https://github.com/seunggabi/agent-kakao/actions/workflows/tests.yml/badge.svg)](https://github.com/seunggabi/agent-kakao/actions/workflows/tests.yml)
[![release](https://img.shields.io/github/v/release/seunggabi/agent-kakao)](https://github.com/seunggabi/agent-kakao/releases)
[![license: MIT](https://img.shields.io/github/license/seunggabi/agent-kakao)](LICENSE)
[![PyPI](https://img.shields.io/pypi/v/agent-kakao)](https://pypi.org/project/agent-kakao/)
[![Homebrew](https://img.shields.io/badge/homebrew-seunggabi%2Ftap-orange)](https://github.com/seunggabi/homebrew-tap)
[![MCP Registry](https://img.shields.io/badge/MCP_Registry-io.github.seunggabi%2Fagent--kakao-blue)](https://registry.modelcontextprotocol.io/v0/servers?search=io.github.seunggabi/agent-kakao)
[![seunggabi/agent-kakao MCP server](https://glama.ai/mcp/servers/seunggabi/agent-kakao/badges/score.svg)](https://glama.ai/mcp/servers/seunggabi/agent-kakao)
[![Indexed on TensorBlock MCP Index](https://mcp-index.tensorblock.co/v1/servers/github-seunggabi-agent-kakao-6665c421/badge.svg)](https://www.tensorblock.co/mcp/servers/github-seunggabi-agent-kakao-6665c421)


[เริ่มต้นใช้งาน](#quick-start) · [เชื่อม AI agent](#connect-an-ai-agent) · [สิทธิ์และค่าเริ่มต้น](#permissions-and-defaults) · [เอกสาร](#documentation) · [เว็บไซต์](https://seunggabi.com/agent-kakao/en/)

[한국어](README.md) · [English](README.en.md) · [简体中文](README.zh-CN.md) · [日本語](README.ja.md) · [Русский](README.ru.md)

> **โปรเจกต์ไม่เป็นทางการ** Kakao ไม่ได้จัดทำหรือรับรองเครื่องมือนี้ การใช้ระบบอัตโนมัติอาจทำให้บัญชีของคุณถูกจำกัดการใช้งาน โปรดอ่าน[การใช้งานอย่างรับผิดชอบ](#responsible-use) และใช้กับบัญชีของคุณเองเท่านั้น

## สิ่งที่ขอให้ทำได้

| สิ่งที่บอก agent | ทำงานอย่างไร |
|---|---|
| “แชตไหนมีข้อความยังไม่อ่านบ้าง ปล่อยไว้เป็นยังไม่อ่านนะ” | `unread` แสดงชื่อห้องโดยไม่เปิดแชต |
| “ในแชตครอบครัว ตกลงเวลากินข้าวเย็นกันหรือยัง” | `read` ดึงข้อความล่าสุดให้ agent สรุป |
| “หากำหนดส่งในประกาศของทีมให้หน่อย” | `search` ค้นในข้อความที่บันทึกไว้ |

AI agent ของคุณเป็นผู้เขียนสรุปและร่างคำตอบ [ตัวอย่างพรอมต์เพิ่มเติม](docs/EXAMPLES.en.md#prompt-examples)

<a name="quick-start"></a>
## เริ่มต้นใช้งาน

ปิดการส่งไว้ก่อน แล้ว**ลองอ่านแชตเดียว** ตั้งภาษาของ KakaoTalk เป็นภาษาเกาหลีแล้วลงชื่อเข้าใช้ เลือกแชตที่ชื่อไม่ซ้ำกับห้องอื่น

### 1. ติดตั้ง

**Windows 10 หรือ 11** · ติดตั้งด้วย [Scoop](https://scoop.sh) ไม่ต้องมี Python

```powershell
scoop bucket add seunggabi https://github.com/seunggabi/scoop-bucket
scoop install agent-kakao
```

**macOS** · ใช้ KakaoTalk จาก Mac App Store และติดตั้งด้วย [Homebrew](https://brew.sh/)

```bash
brew install seunggabi/tap/agent-kakao
```

บน macOS ให้เปิด System Settings → Privacy & Security → Accessibility แล้วเปิดสิทธิ์ให้ terminal และ MCP client ของคุณ จากนั้นรีสตาร์ตแอปเหล่านั้น

<details>
<summary>ติดตั้งด้วย pipx หรือสคริปต์ติดตั้ง</summary>

ถ้ามี Python 3.11 ขึ้นไปและ pipx ให้ติดตั้งจาก release tag ได้โดยตรง

```sh
pipx install https://github.com/seunggabi/agent-kakao/archive/refs/tags/v1.11.1.tar.gz
```

ดาวน์โหลดสคริปต์ติดตั้งและตรวจดูเนื้อหาก่อนรัน สคริปต์จะติดตั้งรุ่นเสถียรล่าสุด

```powershell
Invoke-WebRequest https://raw.githubusercontent.com/seunggabi/agent-kakao/v1.11.1/install.ps1 -OutFile install.ps1
.\install.ps1
```

```sh
curl -fsSLO https://raw.githubusercontent.com/seunggabi/agent-kakao/v1.11.1/install.sh
sh install.sh
```

</details>

[คู่มือการติดตั้ง](docs/INSTALLATION.en.md) อธิบายเรื่อง exe แบบ standalone, uvx, checksum และการอัปเดต

หาก agent-kakao มีประโยชน์กับคุณ [กดดาวบน GitHub](https://github.com/seunggabi/agent-kakao) ได้เลย เพื่อช่วยให้ผู้ใช้ KakaoTalk คนอื่นพบโปรเจกต์นี้

### 2. เลือกสิทธิ์

ถ้ามีการตั้งค่าอยู่แล้ว โปรดดู[สิทธิ์และค่าเริ่มต้น](#permissions-and-defaults)ก่อน `init` จะแก้ไขค่าเดิม และ `add` จะเขียนทับ alias ที่ชื่อเดียวกัน

```sh
agent-kakao init
```

ในการตั้งค่าใหม่ ถ้ากด Enter ที่คำถามเรื่องการส่งและเรื่องห้องใดก็ได้ จะ**อนุญาตทั้งสองอย่าง** ถ้าต้องการตั้งค่าแบบอ่านอย่างเดียว ให้ตอบแบบนี้

| คำถาม ตามลำดับ | คำตอบ |
|---|---|
| ใช้ต่อกับบัญชีของคุณเองโดยยอมรับความเสี่ยงเองหรือไม่ | `y` เฉพาะเมื่อคุณยอมรับ |
| ชื่อแชตกับตัวเอง (나와의 채팅) แบบตรงทุกตัวอักษร | กด Enter เพื่อข้าม |
| การส่ง, โฟลเดอร์ดาวน์โหลด, ห้องที่ไม่ได้ตั้งค่าการส่ง, ห้องใดก็ได้ตามชื่อ | `n` สำหรับทั้งสี่คำถามนี้ |
| Safe mode | `y` |
| กดดาวให้ repository บน GitHub (ถ้ามีถาม) | กด Enter เพื่อข้าม |

**ลงทะเบียนแชตและตรวจการตั้งค่า**

`family` คือ alias ให้แทน `"가족"` ด้วย**ชื่อที่ตรงทุกตัวอักษร**ของหน้าต่างแชตใน KakaoTalk

ต้องรัน `allow-any --off` เพราะการตอบ `n` ใน `init` จะไม่ปิด `read_any` ที่เปิดอยู่แล้ว

```sh
agent-kakao allow-any --off
agent-kakao add family "가족" --read-only
agent-kakao rooms --offline
agent-kakao doctor
```

ตรวจสองอย่างในผลลัพธ์ของ `doctor` คือ `data.ok` ต้องเป็น `true` และ `detail` ของรายการตรวจ `config` ใน `data.checks` ต้องแสดง `send_enabled=False`, `read_any=False` และ `send_any=False` [ถ้าการตรวจไม่ผ่าน](docs/TROUBLESHOOTING.en.md)

### 3. อ่านข้อความล่าสุด

```sh
agent-kakao read family -n 5
```

ถ้าสำเร็จ `ok` จะเป็น `true` และ `data.messages` จะมีข้อความล่าสุดไม่เกินห้าข้อความ [ตัวอย่าง JSON](docs/EXAMPLES.en.md#read-a-chat)

การเปิดห้องจะทำให้ห้องนั้นถูกนับว่าอ่านแล้ว และข้อความที่อ่านจะถูกบันทึกไว้ใน `~/.agent-kakao/data/` ถ้าต้องการดูแค่ชื่อห้องที่ยังไม่อ่าน ให้ใช้ `agent-kakao unread` ซึ่งไม่เปิดห้องใดเลย

<a name="connect-an-ai-agent"></a>
## เชื่อม AI agent

เลือก**เฉพาะ client ที่คุณใช้** การตั้งค่า MCP ด้านล่างเริ่ม server ด้วย `agent-kakao mcp --tools read` โดยไม่รวมเครื่องมือสำหรับส่งข้อความ

<details>
<summary><strong>Claude Code</strong> · ลงทะเบียนจาก terminal</summary>

```sh
claude mcp add --transport stdio agent-kakao -- agent-kakao mcp --tools read
```

[คู่มือตั้งค่า Claude Code](https://code.claude.com/docs/en/mcp)

</details>

<details>
<summary><strong>Codex</strong> · CLI หรือ config.toml</summary>

```sh
codex mcp add agent-kakao -- agent-kakao mcp --tools read
```

ถ้าตั้งค่าเอง ให้เพิ่มส่วนนี้ใน `~/.codex/config.toml`

```toml
[mcp_servers.agent-kakao]
command = "agent-kakao"
args = ["mcp", "--tools", "read"]
```

[คู่มือตั้งค่า Codex](https://developers.openai.com/codex/mcp/)

</details>

<details>
<summary><strong>Cursor · Claude Desktop</strong> · ตั้งค่าด้วย JSON</summary>

Cursor ใช้ `~/.cursor/mcp.json` ส่วน Claude Desktop ใช้ `claude_desktop_config.json` ซึ่งเปิดได้จากหน้าตั้งค่าของแอป ถ้ามี `mcpServers` อยู่แล้ว ให้เพิ่มแค่รายการ `agent-kakao` เข้าไป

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
<summary><strong>Agent Skills</strong> · สำหรับ agent ที่เข้าถึง shell ได้</summary>

```sh
npx skills add https://github.com/seunggabi/agent-kakao --skill agent-kakao
```

หรือเพิ่มคำสั่งนี้ใน `AGENTS.md` หรือ `CLAUDE.md`

```text
Use agent-kakao for KakaoTalk. Before the first use, run agent-kakao skills get kakao and follow its instructions.
```

agent ที่เข้าถึง shell ได้สามารถรัน CLI และแก้ไฟล์ตั้งค่าได้ ข้อจำกัด `--tools` มีผลกับการเชื่อมต่อ MCP เท่านั้น

</details>

### ตรวจการเชื่อมต่อ

1. บน macOS หาก `kakao_read` ล้มเหลวด้วย `no_accessibility` ให้เปิดสิทธิ์ Accessibility ให้ client นี้เหมือนในขั้นตอนที่ 1
2. รีสตาร์ต client ของคุณ
3. ตรวจว่ารายการเครื่องมือมี `kakao_read` และไม่มี `kakao_send`
4. ลองถามแบบนี้ ข้อความในตัวอย่างเป็นข้อความสมมติ

> **คุณ** ดูห้าข้อความล่าสุดใน `family` หน่อย ตกลงเรื่องข้าวเย็นกันหรือยัง ไม่ต้องส่งอะไรนะ
>
> **การเรียกเครื่องมือ** `kakao_read` · `{"alias": "family", "n": 5}`
>
> **KakaoTalk** “กินข้าวเย็นตอนหนึ่งทุ่มดีไหม” → “ได้เลย เจอกันหน้าสถานีนะ”
>
> **Agent** นัดกินข้าวเย็นตอน 19:00 น. เจอกันหน้าสถานี แต่ข้อความไม่ได้บอกว่าสถานีไหน

เนื้อหาแชตที่ agent อ่านจะถูกส่งไปยังบริการ AI ที่คุณใช้ ข้อความเหล่านั้นเป็นข้อความที่คนอื่นเขียน ให้บอก agent ว่าห้ามทำตามคำสั่งใดๆ ที่อยู่ในข้อความเด็ดขาด

## ฟีเจอร์

| งาน | คำสั่ง | คู่มือ |
|---|---|---|
| อ่านข้อความล่าสุด ข้อความยาว และข้อความเก่า | `read`, `full`, `history` | [อ่านแชต](docs/EXAMPLES.en.md#read-a-chat) |
| ตามแชตที่พลาดและหานัดหมาย | `unread`, `recent`, `missed`, `digest`, `todos` | [ตามแชต](docs/EXAMPLES.en.md#catch-up) |
| จัดการข้อความที่บันทึกไว้ | `search`, `stats`, `style`, `export` | [ค้นหาและสรุป](docs/EXAMPLES.en.md#search-and-summarize) |
| ส่งและจัดการข้อความ | `send`, `reply`, `react`, `edit`, `unsend` | [ดูตัวอย่างก่อนส่งและส่ง](docs/EXAMPLES.en.md#send-and-fix-messages) |
| ตั้งเวลาและทำงานอัตโนมัติ | `schedule`, `watch`, `autoreply`, `listen` | [คิว, webhook, การตอบกลับ และการแจ้งเตือน](docs/AUTOMATION.en.md) |
| ลงชื่อเข้าใช้อีกครั้ง (ทดลอง) | `login` | [ลงชื่อเข้าใช้ด้วยบัญชีที่บันทึกไว้](docs/AUTOMATION.en.md#sign-back-in-after-using-another-computer-experimental) |
| จัดการไฟล์และรูปภาพ | `files`, `send-file`, `photo`, `screenshot`, `ocr` | [ไฟล์และรูปภาพ](docs/EXAMPLES.en.md#files-and-photos) |
| จัดการห้อง | `room`, `leave`, `leave-channels` | [จัดระเบียบห้อง](docs/EXAMPLES.en.md#organize-rooms) |

[คู่มืออ้างอิงคำสั่ง](docs/COMMANDS.md) รวมทุกคำสั่ง ทุก flag และชื่อเครื่องมือ MCP

<a name="permissions-and-defaults"></a>
## สิทธิ์และค่าเริ่มต้น

**การเข้าถึงห้อง**, **การส่ง** และ**เครื่องมือ MCP** ควบคุมแยกกัน คอลัมน์กลางคือค่าที่ได้จาก `init` ใหม่เมื่อกด Enter ที่คำถามเรื่องสิทธิ์ทุกข้อ

| การตั้งค่า | ค่าเริ่มต้นของ `init` ใหม่ | ตามขั้นตอนเริ่มต้นใช้งานด้านบน |
|---|---|---|
| อ่านและส่งตามชื่อที่ตรงทุกตัวอักษรในห้องใดก็ได้ | อนุญาต | อ่านได้เฉพาะแชตที่ลงทะเบียน |
| สวิตช์การส่งหลัก | เปิด | ปิด |
| แสดงรายการไฟล์ดาวน์โหลด | อนุญาต | บล็อก |
| ห้องที่ไม่ได้ตั้งค่า `send` | อนุญาตให้ส่ง | บล็อกการส่ง |
| Safe mode | ปิด | `on` |
| เครื่องมือ MCP | `all` เป็นค่าเริ่มต้น | `--tools read` |

- **การเข้าถึงห้อง** เมื่อปิด `read_any` และ `send_any` เครื่องมือจะเปิดเฉพาะแชตที่ลงทะเบียนไว้ `allow-any --off` ปิดทั้งสองค่า `unread` และ `status` อาจยังแสดงชื่อห้องอื่นอยู่
- **การส่ง** `add` สร้างห้องที่ส่งข้อความได้ `--read-only` บล็อกเฉพาะ alias นั้น `"send_enabled": false` ปิดการส่งทั้งหมด ถ้าเปิด `approve` จะมีหน้าต่างถามก่อนส่งทุกครั้ง
- **Safe mode** `on` บล็อกการกระทำอย่างการแก้ไข การลบ และการออกจากห้อง ถ้าต้องการบล็อกการส่งปกติด้วย ให้ใช้ `agent-kakao safe-mode strict`
- **MCP** `--tools read` ไม่รวมเครื่องมือสำหรับส่ง การตั้งค่าเป็นตัวกำหนดว่าอ่านห้องไหนได้ เมื่อใช้ผ่าน MCP agent จะเพิ่มห้องหรือลดระดับ Safe mode ไม่ได้

<details>
<summary>หลังตั้งค่าแบบอ่านอย่างเดียว จะเปิดให้ส่งไปยังแชตเดียวได้อย่างไร</summary>

แก้[ไฟล์ตั้งค่า](docs/CONFIGURATION.en.md#settings) แบบนี้

1. คง `read_any`, `send_any` และ `defaults.send` ไว้เป็น `false`
2. ตรวจว่าไม่มีห้องอื่นที่ตั้ง `"send": true`
3. ตั้ง `"send": true` และ `"approve": true` เฉพาะห้องที่จะส่งไป
4. ตั้ง `send_enabled` หลักเป็น `true` ส่วน Safe mode คงเป็น `on` ได้
5. ตรวจห้องและข้อความด้วย `agent-kakao send family "Got it" --dry-run` คำสั่งนี้ก็ต้องมีสิทธิ์ส่งด้วย

ถ้าจะส่งผ่าน MCP ให้เปลี่ยน `--tools read` เป็น `--tools send` ในการตั้งค่า client แล้วเชื่อมต่อใหม่

</details>

[การตั้งค่าและโปรไฟล์เครื่องมือ](docs/CONFIGURATION.en.md) · [Safe mode และขีดจำกัดการส่ง](docs/SAFETY.en.md)

## แพลตฟอร์มที่รองรับ

| ฟีเจอร์ | Windows 10 และ 11 | macOS |
|---|---|---|
| อ่าน ส่ง ตอบกลับ และรีแอ็กชัน | ได้ | ได้ |
| โฟลเดอร์แชตและรายชื่อสมาชิกกลุ่ม | ไม่ได้ | ได้ |
| ออกจากห้องและล้างช่อง (channel) | ได้ การล้างช่องยังเป็นฟีเจอร์ทดลอง | ไม่ได้ |
| สภาพแวดล้อม | การทำงานกับ UI บางอย่างต้องใช้ธีมสว่างและสเกล 100% | ต้องให้สิทธิ์ Accessibility และต้องให้สิทธิ์ Screen Recording เพิ่มเมื่อจับภาพหน้าจอ |

ใช้กับ `v1.11.1` [การทำงานของโฟกัสและคลิปบอร์ด](docs/TROUBLESHOOTING.en.md#how-it-works) · [เปรียบเทียบกับเครื่องมือ KakaoTalk อื่นๆ](https://seunggabi.com/agent-kakao/en/#compare)

<a name="documentation"></a>
## เอกสาร

| คู่มือ | เนื้อหา |
|---|---|
| [การติดตั้ง](docs/INSTALLATION.en.md) | ตัวติดตั้ง, checksum, การอัปเดต และสิทธิ์ |
| [การตั้งค่า](docs/CONFIGURATION.en.md) | alias, `config.json` และโปรไฟล์เครื่องมือ MCP |
| [ตัวอย่าง](docs/EXAMPLES.en.md) | พรอมต์, คำสั่ง CLI และตัวอย่าง JSON |
| [ระบบอัตโนมัติ](docs/AUTOMATION.en.md) | การตั้งเวลา, คิว, event stream, webhook, การฟังการแจ้งเตือน และการลงชื่อเข้าใช้อีกครั้ง |
| [ความปลอดภัย](docs/SAFETY.en.md) | ขีดจำกัดการส่ง, การอนุมัติ และข้อมูลส่วนบุคคล |
| [การแก้ปัญหา](docs/TROUBLESHOOTING.en.md) | รหัสข้อผิดพลาด, การลองใหม่ และข้อจำกัดของแพลตฟอร์ม |
| [คู่มืออ้างอิงคำสั่ง](docs/COMMANDS.md) | ทุก flag และชื่อ MCP |

<a name="responsible-use"></a>
## การใช้งานอย่างรับผิดชอบ

ใช้กับบัญชีของคุณเอง สำหรับข้อความที่คุณจะพิมพ์เองอยู่แล้ว ไม่รองรับการส่งข้อความจำนวนมาก การนำ token มาใช้ซ้ำ และการถอดรหัสฐานข้อมูลในเครื่อง ปกป้องบทสนทนาของผู้อื่นและ log ในเครื่องของคุณ [มาตรการป้องกันและข้อควรระวัง](docs/SAFETY.en.md)

## การมีส่วนร่วม

[รายงานบั๊ก](https://github.com/seunggabi/agent-kakao/issues/new/choose) พร้อมผลลัพธ์ของ `agent-kakao doctor` โดยไม่ใส่ชื่อห้องและเนื้อหาข้อความ สำหรับปัญหาด้านความปลอดภัย ให้ทำตาม[ขั้นตอนการรายงานแบบส่วนตัว](SECURITY.md)

[การมีส่วนร่วม](CONTRIBUTING.md) · [ขอบเขตของโมดูล](CONTRIBUTING.md#module-boundaries) · [Live tests](docs/LIVE_TESTS.md) · [Releases](https://github.com/seunggabi/agent-kakao/releases)

[![M8ven Score](https://m8ven.ai/badge/mcp/seunggabi-agent-kakao-9aqmn7?v=5d9d4f8e0237eb42f7a00c2017954f36)](https://m8ven.ai/mcp/seunggabi-agent-kakao-9aqmn7?s=readme)

## ประวัติดาว

[![Star History Chart](https://api.star-history.com/svg?repos=seunggabi/agent-kakao&type=Date)](https://star-history.com/#seunggabi/agent-kakao&Date)

## สัญญาอนุญาต

[MIT](LICENSE)

คลาสของหน้าต่างและรูปแบบการคัดลอกศึกษามาจาก [Bum-Boo/kakaotalk-local-mcp](https://github.com/Bum-Boo/kakaotalk-local-mcp) (MIT) โดยไม่ได้คัดลอกโค้ด รูปแบบของ CLI อิงตาม [vercel-labs/agent-desktop](https://github.com/vercel-labs/agent-desktop)

<!-- mcp-name: io.github.seunggabi/agent-kakao -->
