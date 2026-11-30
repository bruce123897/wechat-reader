# Wechat Reader

Windows 微信 4.x 本地聊天记录读取与归档工具（v4.0.0 定制版），由 **Bruce**（微信 `bruce_jaychou`）维护。

只读解析本机微信数据库，在后台持续增量同步并保留撤回前正文；支持全文检索、图片文字识别、官方语音转文字、账单统计，以及通过 Skill 接入本地 AI Agent。

[让 AI 帮你安装](#让-ai-帮你安装一键复制) · [手动安装与使用](#手动安装与使用) · [命令参考](app/references/commands.md) · [Agent 接入指南](app/references/ai-clients.md) · [更新日志](app/更新日志.md)

## 让 AI 帮你安装（一键复制）

如果你正在用 **Codex、Claude Code、Cursor、Antigravity、Gemini CLI、DSH 或 WorkBuddy** 等本地 AI 工具，直接复制下面这段话发给它，让它按仓库说明自动完成部署、自检和 Skill 接入：

```text
请帮我安装并配置当前电脑上的 Wechat Reader（v4.0.0 定制版），按以下步骤执行：
1. 先定位或引导我确认 Wechat Reader 仓库目录（如尚未下载，先确认安装路径后从 https://github.com/bruce123897/wechat-reader.git 克隆），然后读取仓库里的 app/README.md、app/SKILL.md 和 app/references/ai-clients.md。
2. 检查离线安装包（例如 D:\WeChat-for-AI-v4.0.0.zip）：如果找不到，先向我询问压缩包路径；找到后在仓库根目录运行：
   .\app\install.ps1 -Archive "<离线安装包路径>"
   把独立 Python 3.12 运行时、SenseVoice 模型和媒体组件安装到项目内的 data/customized/（不要干扰系统 Python 或其他已装工具）。
3. 用项目内 Python 验证版本与环境自检：
   .\data\customized\runtime\python.exe -E -s -B -X utf8 .\app\wx.py --version
   .\data\customized\runtime\python.exe -E -s -B -X utf8 .\app\wx.py doctor
4. 询问我是否已有微信密钥文件（DPAPI 或 JSON）；如果有，指导或帮我执行：
   .\data\customized\runtime\python.exe -E -s -B -X utf8 .\app\wx.py --account <账号名> key --file "<密钥文件路径>"
   随后执行一次 sync，并按我需要决定是否运行 daemon start 开启后台增量同步。全程不要在输出中打印密钥原文或私人聊天内容。
5. 将当前目录下的 app/SKILL.md 和 app/references/ 接入到我正在使用的 AI 客户端 Skill 目录（在说明中写明本仓库的绝对路径以便调用），最后再跑一次 --version 和 status 汇报安装路径、运行状态和可执行的下一步命令。
```

## 核心功能

| 能力 | 说明 |
|---|---|
| **后台增量同步** | 按变更页面实时同步聊天、会话与联系人到独立 SQLite 归档，不改动微信原库、不重启微信。 |
| **防撤回归档** | 在后台已捕获的消息即使后续被撤回，原文仍会保留在本地归档中，可通过 `events` 查询。 |
| **检索与上下文** | 支持按会话/时段阅读、多词与正则搜索、命中前后上下文展开，以及账号级联系人别名。 |
| **语音转文字** | 优先采用微信官方已转文字结果；未转换的语音由本地离线 SenseVoice 模型按需转写。 |
| **图片文字与媒体** | 支持解密本地 V1/V2 DAT 图片、调用本机微信 OCR 检索图片内文字，并支持按需缓存朋友圈媒体。 |
| **账单与转账统计** | 汇总微信转账、红包收支与微信支付商户消费/退款通知，按单号自动去重。 |
| **Agent Skill 接入** | 内置 [`app/SKILL.md`](app/SKILL.md)，让本地 AI 直接帮你查聊天、翻记录、导账单。 |

## 手动安装与使用

当前主线代码位于 [`app/`](app/)，配套源码包位于 [`packages/WechatReader.zip`](packages/WechatReader.zip)。更细的环境参数可看 [app/README.md](app/README.md)。

### 第一步：安装离线运行环境

准备好 `WeChat-for-AI-v4.0.0.zip` 离线压缩包后，在仓库根目录打开 PowerShell 运行安装脚本（会把独立 Python 3.12、SenseVoice 模型和 ffmpeg 装到项目内 `data/customized/`，不联网、不改系统环境）：

```powershell
.\app\install.ps1 -Archive 'D:\WeChat-for-AI-v4.0.0.zip'
```

### 第二步：导入密钥并首次同步

准备好本人微信账号对应的 DPAPI 或 JSON 密钥文件后，执行验证与首次同步（多账号按 `--account` 隔离）：

```powershell
$py = '.\data\customized\runtime\python.exe'
& $py -E -s -B -X utf8 .\app\wx.py --account <账号名> key --file <密钥文件路径>
& $py -E -s -B -X utf8 .\app\wx.py --account <账号名> sync
```

> [!TIP]
> 默认归档目录在 `data/customized/`；如果要指定其他归档目录（例如已有 Skill 使用的 `data/codex-v3/`），在运行命令前设置环境变量 `WXKIT_HOME` 即可。

### 第三步：启动后台与日常查询

```powershell
$py = '.\data\customized\runtime\python.exe'

# 启动并确认后台同步状态
& $py -E -s -B -X utf8 .\app\wx.py daemon start
& $py -E -s -B -X utf8 .\app\wx.py status

# 常用只读查询
& $py -E -s -B -X utf8 .\app\wx.py inbox --unread
& $py -E -s -B -X utf8 .\app\wx.py new
& $py -E -s -B -X utf8 .\app\wx.py find '联系人关键词'
& $py -E -s -B -X utf8 .\app\wx.py read '联系人' 50
& $py -E -s -B -X utf8 .\app\wx.py search '关键词' --since 7d
```

### 常用命令速览

完整参数与时间写法（如 `2h`、`3d`、`今天`、`"10-17 14:00"`）见 [命令参考](app/references/commands.md)。

| 命令 | 用途 |
|---|---|
| `wx new` / `wx inbox --unread` | 查看上次读取后的新消息或当前未读会话 |
| `wx find` / `wx alias` | 按备注、昵称、微信号或 wxid 查人，或设置常用别名 |
| `wx read` / `wx search` / `wx msg` | 阅读会话、全文搜索（含图片 OCR 文字）或按编号看原文 |
| `wx pay` / `wx spend` | 统计转账红包净额或微信支付商户付款/退款记录 |
| `wx events --kind recall` | 查看撤回、进退群等系统事件与已保存的撤回原文 |
| `wx media` / `wx sns` / `wx fav` | 导出聊天图片/视频/文件、查询或下载朋友圈与收藏内容 |
| `wx export` / `wx doctor --report` | 导出聊天记录（md/txt/json/csv/html）或生成本地诊断报告 |

## 隐私与安全边界

- **只读不写原库**：只读解析微信本地数据，不发送消息、不改动微信客户端文件，也不主动注入微信进程抓内存。
- **本地隔离存储**：归档数据库、密钥文件、语音模型与运行日志均存放在已加入 `.gitignore` 的 `data/` 目录；本仓库保持私有。
- **AI 交互提醒**：让云端大模型分析聊天片段时，发给模型的文本片段会按对应 AI 客户端的隐私策略处理。

## 仓库结构与文档

| 路径 | 说明 |
|---|---|
| [`app/`](app/) | v4.0.0 定制版主程序、`wxkit` 模块、Skill 与离线安装脚本 |
| [`packages/WechatReader.zip`](packages/WechatReader.zip) | v4.0.0 源码发布包 |
| [`docs/CUSTOMIZATION.md`](docs/CUSTOMIZATION.md) | 定制版本变更、回归测试与本地验收记录 |
| [`DELIVERY.md`](DELIVERY.md) / [`BLOCKED.md`](BLOCKED.md) | 交付核验摘要与待补齐项 |
| `src/` · `scripts/` · `tests/` | 早期独立原型实现及相关脚本（历史参考，见 [ACCEPTANCE.md](docs/ACCEPTANCE.md)） |
| [`app/LICENSE`](app/LICENSE) | 上游版权与使用许可 |
