# Wechat Reader v4.0.0

定制版作者与维护者是 Bruce，微信 bruce_jaychou。原版作者和版权声明见 [LICENSE](LICENSE)，版本变更见 [更新日志](更新日志.md)。

Windows 微信 4.x 本地归档工具。v4.0.0 使用随离线包提供的 Python、语音模型和媒体组件，改进迁移到其他磁盘或 OneDrive 的微信数据目录识别。语音优先采用微信官方转文字结果，支持联系人别名、图片文字检索、微信支付通知统计及按需缓存朋友圈媒体。

## 项目内运行

在仓库根目录运行安装脚本，用 `-Archive` 指定原始 Windows 4.0.0 离线压缩包。脚本校验并安装包内组件，运行时和模型写入 `data/customized/`。仓库的 `packages/WechatReader.zip` 是源码包，离线组件由原始压缩包提供。

```powershell
& '.\app\install.ps1' -Archive 'D:\WeChat-for-AI-v4.0.0.zip'
& '.\data\customized\runtime\python.exe' -E -s -B -X utf8 '.\app\wx.py' --version
```

定制版默认归档数据位于项目 `data/customized/`，使用 `WXKIT_HOME` 选择已有的其他项目归档目录，如本机 Skill 使用的 `data/codex-v3/`。运行时和模型由两个目录共享。原有项目 venv 入口调用 `app/wx.py` 时会转交给新运行时。启用新账号同步时，先用 `wx.py --account ACCOUNT key --file PATH` 导入本人账号已有的 DPAPI 或 JSON 密钥文件，再以同一账号运行 `wx.py --account ACCOUNT sync`。

图片文字识别依赖本机可用的微信 OCR 组件。朋友圈媒体预存默认关闭，可通过 `wx config sns_prefetch true` 启用。语音和 ffmpeg 组件由离线包安装。运行 `wx doctor --report` 可在项目数据目录生成诊断文本。查询命令见 [命令参考](references/commands.md)，Agent 可读取 [SKILL.md](SKILL.md)。

[Codex、DSH、WorkBuddy 等本地 Agent 接入指南](references/ai-clients.md)
