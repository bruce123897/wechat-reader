# WeChat for AI

**让 AI Agent 直接读电脑上的微信聊天记录。**

维护者：Bruce ｜ 微信：bruce_jaychou ｜ 版本 2.3.0

装不上、用不了、想要新功能，或者想聊聊怎么让 AI 帮你处理微信和生意，都可以加我。转发请保留作者信息。

在本机离线读取你自己的微信电脑版聊天记录，支持文字、语音（自动转文字）、图片、视频、文件。数据全程在你自己电脑上，不联网、不上传。

## 安装（一次性，约 5 分钟）

**前提**：电脑版微信 4.x 已安装并登录过。

1. 解压到任意目录
2. **双击 `安装.bat`**（推荐）。它会自动完成所有步骤，中途不要关窗口；装完窗口会停住给你看结果，不会一闪而过。

   > 不想用 .bat 也可以打开 PowerShell 输入：
   > ```
   > powershell -ExecutionPolicy Bypass -File install.ps1
   > ```

3. 到「密钥」这一步，脚本会自动重启一次微信来获取密钥：已经登录过的会自动重新登录、无需你操作；全新设备请在弹出的微信窗口里扫码登录。
4. 看到「✅ WeChat for AI 安装完成」就好了。语音模型那一步就算没下成功也不影响文字和图片，可以以后再装。

装好后 `wx` 命令在任何终端里都能用。

## 常用命令

```
wx new              最近的新消息
wx read 张三        读某人的聊天记录
wx find 关键词      搜索聊天记录
wx doctor           自检（看是否一切正常）
```

## 如果网络不好

安装时如果下载卡住，加代理参数：
```
powershell -ExecutionPolicy Bypass -File install.ps1 -Proxy http://127.0.0.1:7890
```

## 作为 AI 技能使用

把本文件夹放到 `~/.claude/skills/wechat-reader/`，Claude Code 会自动加载。AI 可以直接用 `wx` 命令读取和搜索你的聊天记录。

## 群聊总结面板

在仓库根目录启动面板，然后打开 [本机群聊总结](http://127.0.0.1:8765/)。

```powershell
python -B app/wxkit/group_summary.py
```

搜索并选中一个群聊，再切换近 1、3 或 7 天。已有摘要会先显示。面板可见时每 10 秒检查当前群的归档变化，并显示「归档最新」和「摘要截至」时间。新消息写入归档后会自动更新摘要，同一视图的自动生成至少间隔 60 秒，合并短时间内的多条变化。摘要生成后可点开每条要点的原消息和上下文。面板默认通过已登录的 Codex CLI 调用 Codex，选中范围内的正文会随请求发送给 Codex。

也可直接在你选用的 Agent 里调用 Wechat Reader Skill，例如请它「总结某个群最近三天」。Agent 会完成查找、整理和提交，结果同时保存在面板的摘要缓存中。[Skill 调用说明](SKILL.md#群聊总结)

WorkBuddy 和 DeepSeek Harness 可共用仓库中的 [群聊总结 Skill](../.agents/skills/wechat-reader-summary/SKILL.md)。在 WorkBuddy 的「技能 → 添加技能 → 上传技能」导入 `wechat-reader-summary` 技能包，并为任务选择本机 Wechat Reader 项目目录。DeepSeek Harness 从本仓库启动后可在技能列表选择 `wechat-reader-summary`。然后在对应 Agent 的对话中输入「用 wechat-reader-summary 总结某群最近三天」，该 Agent 会完成流程并把结果写入同一面板缓存。

如需给面板配置其他 Agent，在启动前设置环境变量 `WX_SUMMARY_AGENT_COMMAND`，值为 JSON 字符串数组，首项为可执行文件，其余为参数。适配程序从 UTF-8 标准输入读取含 `instructions`、`task`、`schema`、`data` 的 JSON，从标准输出返回符合 schema 的摘要 JSON。大范围可能分成多次调用，`task` 区分提取和合并。

面板默认读取项目内的定制版归档，尚无定制版归档时读取项目的独立版归档。多份归档可用 `--archive` 指定。摘要按群和时间范围缓存。已有归档的最新消息决定可总结的范围。
