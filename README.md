# Wechat Reader

Windows 微信 4.x 本地聊天记录读取与归档工具（v4.0.0 定制版），由 **Bruce**（微信 `bruce_jaychou`）维护。

只读解析本机微信数据库，在后台持续增量同步并保留撤回前正文；支持全文检索、图片文字识别、官方语音转文字、账单统计，以及通过 Skill 接入本地 AI Agent。

[让 AI 帮你安装](#让-ai-帮你安装一键复制) · [手动安装与使用](#手动安装与使用) · [命令参考](app/references/commands.md) · [Agent 接入指南](app/references/ai-clients.md) · [更新日志](app/更新日志.md)

## 让 AI 帮你安装（一键复制）

如果你正在用 **Codex、Claude Code、Cursor、Antigravity、Gemini CLI、DSH 或 WorkBuddy** 等本地 AI 工具，直接复制下面这段话发给它。**全程只从 GitHub 下载、AI 自动执行、不向你提问**：

```text
请全程自主帮我在当前 Windows 电脑安装并配置 Wechat Reader（v4.0.0），不要向我提问，直接按以下步骤自动完成：
1. 获取项目：检查当前目录是否已是 wechat-reader 仓库；如果不是，直接克隆到 "$HOME\wechat-reader" 并进入该目录：
   git clone https://github.com/bruce123897/wechat-reader.git "$HOME\wechat-reader"
   读取目录里的 app/SKILL.md、app/references/commands.md 和 app/references/ai-clients.md。
2. 准备 Python 环境（需 Python 3.12+）：在仓库根目录自动创建虚拟环境并安装依赖：
   python -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r .\app\requirements.txt
3. 自动安装可选 SenseVoice 离线语音模型（约 78MB；若网络超时会自动跳过，不影响文字检索、图片 OCR、账单和微信官方语音转文字）：
   .\.venv\Scripts\python.exe -B -X utf8 -c "import sys; sys.path.insert(0,'app'); from wxkit.voice_install import install; install()"
4. 自动接入 Skill：根据你当前所属客户端的 Skill 目录（参考 app/references/ai-clients.md），将 app/SKILL.md 与 app/references/ 安装/更新为 wechat-reader 技能，并在说明中写明当前仓库的绝对路径与 .venv\Scripts\python.exe 入口。
5. 自动探测与收尾验证：
   - 运行 .\.venv\Scripts\python.exe -B -X utf8 .\app\wx.py --version 和 .\app\wx.py doctor；
   - 自动检查本机常见目录（如 $HOME\.wxdb、.\data）是否已有可导入的 keys.bin；如果找到且与本机微信账号匹配，自动运行 wx key --file 导入并执行 sync 与 daemon start；如果本机还没有密钥文件，直接跳过同步步骤（不要停下来提问）。
   - 全程禁止输出密钥原文或私人聊天内容。最后汇总：安装目录、自检状态、Skill 安装路径；若缺少微信数据库密钥，在末尾给出一行可复制的 wx key --file <路径> 命令即可。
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

### 第一步：下载仓库并准备环境

从 GitHub 克隆仓库（或下载源码包解压），在仓库根目录用 Python 3.12+ 创建虚拟环境并安装 [`app/requirements.txt`](app/requirements.txt)：

```powershell
git clone https://github.com/bruce123897/wechat-reader.git
cd wechat-reader
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r .\app\requirements.txt
.\.venv\Scripts\python.exe -B -X utf8 .\app\wx.py --version
.\.venv\Scripts\python.exe -B -X utf8 .\app\wx.py doctor
```

（可选）如需本地转写尚未在微信里点过「转文字」的语音，可在线下载开源 SenseVoice 模型：

```powershell
.\.venv\Scripts\python.exe -B -X utf8 -c "import sys; sys.path.insert(0,'app'); from wxkit.voice_install import install; install()"
```

### 第二步：导入密钥并首次同步

> [!NOTE]
> 本工具不含内存注入取密钥模块，同步真实微信数据库前需准备本人账号已导出的 DPAPI 或 JSON 密钥文件。

```powershell
$py = '.\.venv\Scripts\python.exe'
& $py -B -X utf8 .\app\wx.py --account <账号名> key --file <密钥文件路径>
& $py -B -X utf8 .\app\wx.py --account <账号名> sync
```

> [!TIP]
> 默认归档目录为 `data/customized/`；如需切换或复用其他归档目录，在运行前设置环境变量 `WXKIT_HOME` 即可。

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
| [`app/`](app/) | v4.0.0 定制版主程序、`wxkit` 模块、Skill 与依赖清单 |
| [`packages/WechatReader.zip`](packages/WechatReader.zip) | `app/` 源码打包副本 |
| [`docs/CUSTOMIZATION.md`](docs/CUSTOMIZATION.md) | 定制版本变更、回归测试与本地验收记录 |
| [`DELIVERY.md`](DELIVERY.md) / [`BLOCKED.md`](BLOCKED.md) | 交付核验摘要与待补齐项 |
| `src/` · `scripts/` · `tests/` | 早期独立原型实现及相关脚本（历史参考，见 [ACCEPTANCE.md](docs/ACCEPTANCE.md)） |
| [`app/LICENSE`](app/LICENSE) | 上游版权与使用许可 |
