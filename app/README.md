# Wechat Reader v3.0.0

原作者 Jayden（小林），微信 LinlinlinJiaQ。本仓库维护者 Bruce。原版许可见 [LICENSE](LICENSE)，版本变更见 [更新日志](更新日志.md)。

Windows 微信 4.x 本地归档工具。v3.0.0 支持给联系人设置别名、检索本地已识别的图片文字、统计微信支付通知、按需缓存朋友圈媒体。群聊总结面板和跨 Agent Skill 继续使用项目归档。

## 项目内运行

从仓库根目录运行安装脚本准备依赖，之后通过项目解释器调用 CLI。

```powershell
& 'D:\项目\wechat-reader\app\install.ps1'
& 'D:\项目\wechat-reader\data\customized\venv\Scripts\python.exe' -B 'D:\项目\wechat-reader\app\wx.py' --version
```

定制版默认运行数据位于项目 `data/customized/`。需要启用定制版同步时，可先用 `wx.py --account ACCOUNT key --file PATH` 导入本人账号的已有 DPAPI 或 JSON 密钥文件，再以同一账号运行 `wx.py --account ACCOUNT sync`。命令均由上面的项目解释器运行。v3 按数据库验证已有密钥，旧版本的单钥匙格式可读取并迁移。同步只写项目归档和镜像。

图片文字识别依赖本机可用的微信 OCR 组件。朋友圈媒体预存和可选组件自动下载默认关闭，可分别通过 `wx config sns_prefetch true` 和 `wx config extras_autoinstall true` 启用。查询命令见 [命令参考](references/commands.md)，Agent 可读取 [SKILL.md](SKILL.md)。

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
