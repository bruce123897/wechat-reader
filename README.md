# Wechat Reader

Windows 微信 4.x 本地聊天记录读取与归档工具（v4.0.0 定制版），由 **Bruce**（微信 `bruce_jaychou`）维护。

只读解析本机微信数据库，在后台持续增量同步并保留撤回前正文；支持全文检索、图片文字识别、官方语音转文字、账单统计，以及通过 Skill 接入本地 AI Agent。

[让 AI 帮你安装](#让-ai-帮你安装一键复制) · [手动安装与使用](#手动安装与使用) · [命令参考](app/references/commands.md) · [Agent 接入指南](app/references/ai-clients.md) · [更新日志](app/更新日志.md)

## 让 AI 帮你安装（一键复制）

如果你正在用 **Codex、Claude Code、Cursor、Antigravity、Gemini CLI、DSH 或 WorkBuddy** 等本地 AI 工具，直接复制下面这段话发给它，只靠这个 GitHub 仓库就能完成安装、自检和 Skill 接入：

```text
请帮我在当前电脑安装并配置 GitHub 上的 Wechat Reader（v4.0.0 定制版），按以下步骤执行：
1. 获取仓库：如果当前还没有项目目录，让我确认安装路径后执行 git clone https://github.com/bruce123897/wechat-reader.git（或下载仓库源码），然后先读取目录里的 app/README.md、app/SKILL.md 和 app/references/ai-clients.md。
2. 安装运行环境（二选一）：
   - 如果我提供了离线整合包（WeChat-for-AI-v4.0.0.zip），在仓库根目录运行：
     .\app\install.ps1 -Archive "<压缩包路径>"
     （后续用 .\data\customized\runtime\python.exe -E -s -B -X utf8 .\app\wx.py 运行）
   - 如果只有 GitHub 源码（最常见情况），要求 Python 3.12+，在仓库根目录创建独立虚拟环境并安装依赖：
     python -m venv .venv
     .\.venv\Scripts\python.exe -m pip install -r .\app\requirements.txt
     （后续用 .\.venv\Scripts\python.exe -B -X utf8 .\app\wx.py 运行）
3. 运行版本与环境自检：
   用上一步对应的 python.exe 执行 .\app\wx.py --version 和 .\app\wx.py doctor，检查依赖与本机微信数据目录是否识别正常。
4. 如需本地语音转写未点过微信「转文字」的语音，询问我是否要下载开源 SenseVoice 模型（约 78MB，执行：
   <python.exe> -B -X utf8 -c "import sys; sys.path.insert(0,'app'); from wxkit.voice_install import install; install()"
   不下载也不影响文字检索、图片 OCR、账单统计和微信官方语音转文字）。
5. 接入聊天数据与 Skill：说明本仓库不包含微信内存取密钥工具，询问我是否已有导出的 DPAPI 或 JSON 密钥文件；如果有，帮我执行：
   <python.exe> -B -X utf8 .\app\wx.py --account <账号名> key --file "<密钥文件路径>"
   随后执行一次 sync，并按我需要开启 daemon start。同时把 app/SKILL.md 和 app/references/ 接入当前 AI 客户端 Skill 目录（写明本仓库的绝对路径）。全程禁止在输出中打印密钥或私人聊天内容，完成后汇报运行入口、自检结果和下一步操作。
```

## 核心功能

| 能力 | 说明 |
|---|---|
| **后台增量同步** | 按变更页面实时同步聊天、会话与联系人到独立 SQLite 归档，不改动微信原库、不重启微信。 |
| **防撤回归档** | 在后台已捕获的消息即使后续被撤回，原文仍会保留在本地归档中，可通过 `events` 查询。 |
| **检索与上下文** | 支持按会话/时段阅读、多词与正则搜索、命中前后上下文展开，以及账号级联系人别名。 |
| **语音转文字** | 优先采用微信官方已转文字结果；未转换的语音可通过本地 SenseVoice 模型按需转写。 |
| **图片文字与媒体** | 支持解密本地 V1/V2 DAT 图片、调用本机微信 OCR 检索图片内文字，并支持按需缓存朋友圈媒体。 |
| **账单与转账统计** | 汇总微信转账、红包收支与微信支付商户消费/退款通知，按单号自动去重。 |
| **Agent Skill 接入** | 内置 [`app/SKILL.md`](app/SKILL.md)，让本地 AI 直接帮你查聊天、翻记录、导账单。 |

## 手动安装与使用

### 使用前须知（仓库边界）

- **源码即可运行**：仓库包含完整源码（[`app/`](app/)）与依赖清单（[`app/requirements.txt`](app/requirements.txt)），直接用 Python 3.12+ 虚拟环境即可跑通。
- **不包含在 GitHub 仓库里的两样东西**：
  1. **微信数据库密钥**：工具本身只导入已有的 DPAPI 或 JSON 密钥文件，不包含内存注入取密钥模块，需用户自备密钥文件。
  2. **离线整合包（可选）**：GitHub 仓库未附带约 220MB 的离线运行时压缩包（`WeChat-for-AI-v4.0.0.zip`）；需要免配置离线包可联系维护者微信 `bruce_jaychou`。

### 第一步：准备 Python 环境

在仓库根目录创建虚拟环境并安装依赖（Windows 需 Python 3.12+；如已有 `WeChat-for-AI-v4.0.0.zip`，直接改用 `.\app\install.ps1 -Archive <路径>`）：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r .\app\requirements.txt
.\.venv\Scripts\python.exe -B -X utf8 .\app\wx.py --version
.\.venv\Scripts\python.exe -B -X utf8 .\app\wx.py doctor
```

（可选）如需本地离线转写未点过微信「转文字」的语音，可下载 SenseVoice 模型：

```powershell
.\.venv\Scripts\python.exe -B -X utf8 -c "import sys; sys.path.insert(0,'app'); from wxkit.voice_install import install; install()"
```

### 第二步：导入密钥并首次同步

准备好本人微信账号对应的 DPAPI 或 JSON 密钥文件后，执行验证与首次同步（多账号按 `--account` 隔离）：

```powershell
$py = '.\.venv\Scripts\python.exe'
& $py -B -X utf8 .\app\wx.py --account <账号名> key --file <密钥文件路径>
& $py -B -X utf8 .\app\wx.py --account <账号名> sync
```

> [!TIP]
> 默认归档目录在 `data/customized/`；若通过离线安装包部署，请将 `$py` 替换为 `.\data\customized\runtime\python.exe`（加 `-E -s` 参数）。如需指定其他归档目录，在运行前设置环境变量 `WXKIT_HOME` 即可。

### 第三步：启动后台与日常查询

```powershell
$py = '.\.venv\Scripts\python.exe'

# 启动并确认后台同步状态
& $py -B -X utf8 .\app\wx.py daemon start
& $py -B -X utf8 .\app\wx.py status

# 常用只读查询
& $py -B -X utf8 .\app\wx.py inbox --unread
& $py -B -X utf8 .\app\wx.py new
& $py -B -X utf8 .\app\wx.py find '联系人关键词'
& $py -B -X utf8 .\app\wx.py read '联系人' 50
& $py -B -X utf8 .\app\wx.py search '关键词' --since 7d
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
- **本地隔离存储**：归档数据库、密钥文件、语音模型与运行日志均存放在已加入 `.gitignore` 的 `data/` 目录；本仓库不收录任何个人数据。
- **AI 交互提醒**：让云端大模型分析聊天片段时，发给模型的文本片段会按对应 AI 客户端的隐私策略处理。

## 仓库结构与文档

| 路径 | 说明 |
|---|---|
| [`app/`](app/) | v4.0.0 定制版主程序、`wxkit` 模块、Skill 与安装脚本 |
| [`packages/WechatReader.zip`](packages/WechatReader.zip) | `app/` 源码打包副本 |
| [`docs/CUSTOMIZATION.md`](docs/CUSTOMIZATION.md) | 定制版本变更、回归测试与本地验收记录 |
| [`DELIVERY.md`](DELIVERY.md) / [`BLOCKED.md`](BLOCKED.md) | 交付核验摘要与待补齐项 |
| `src/` · `scripts/` · `tests/` | 早期独立原型实现及相关脚本（历史参考，见 [ACCEPTANCE.md](docs/ACCEPTANCE.md)） |
| [`app/LICENSE`](app/LICENSE) | 上游版权与使用许可 |
