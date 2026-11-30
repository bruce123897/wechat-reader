# 本地 Agent 接入指南

Wechat Reader 4.0.0 通过 `SKILL.md` 和 Windows 本地 CLI 接入 Agent。选择能访问微信电脑上的项目目录并运行终端命令的会话。

1. 把仓库或 v3 安装包解压到固定目录，然后按 [安装说明](../README.md) 安装压缩包自带的项目运行环境。已有运行环境时先运行 `app/wx.py --version` 核对版本。
2. 在所用客户端加载 `app/SKILL.md`。如客户端安装 Skill 时复制文件夹，把 `app` 下的 `SKILL.md` 与 `references/` 放在同一个 Skill 目录，并在 Skill 中指明实际项目根目录，方便调用项目里的 Python 和 `app/wx.py`。
3. 用 `--version` 确认是 4.0.0，再做一次只读查询。需要可共享的已有归档时，在同一个终端调用中设置 `WXKIT_HOME`。报告版本和查询状态即可。

| 客户端 | 接入方式 |
|---|---|
| Codex | 更新当前实际加载的 `wechat-reader` Skill，打开新会话后调用。此电脑使用 `~/.codex/skills/wechat-reader/`。 |
| DeepSeek Harness（DSH） | 更新 `DSH_HOME/skills/wechat-reader/` 中的现有入口，默认主目录为 `~/.dsh`。从项目启动时也可以使用 `.dsh/skills/`。 |
| WorkBuddy | 在技能管理中导入本地 Skill，选择 Wechat Reader 的本机目录作为工作目录。 |
| Qwen Code、Kimi Code、Claude Code、Cursor、Gemini CLI、GitHub Copilot | 从当前客户端的 Skill 入口导入。也可以在本地会话中指定 `app/SKILL.md`，让 Agent 按该文件调用命令。 |

给本地 Agent 的安装指令可以写成「请读取这个目录的 `app/SKILL.md` 和 `app/references/ai-clients.md`，把当前客户端中的 `wechat-reader` 更新到 4.0.0，运行新版 CLI 的 `--version` 和一次只读查询，报告更新的路径和验证状态。」

新版密钥命令使用 `key --file PATH` 导入已有密钥。读取聊天和语音在本机执行。让云端 Agent 分析聊天片段时，片段会按该客户端的设置交给模型处理。
