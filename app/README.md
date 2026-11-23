# Wechat Reader v3.1.1

定制版作者与维护者是 Bruce，微信 bruce_jaychou。原版作者和版权声明见 [LICENSE](LICENSE)，版本变更见 [更新日志](更新日志.md)。

Windows 微信 4.x 本地归档工具。v3.1.1 按实际变化同步聊天、会话和朋友圈，减少后台读盘。语音优先采用微信官方转文字结果，支持联系人别名、图片文字检索、微信支付通知统计及按需缓存朋友圈媒体。

## 项目内运行

从仓库根目录或安装包解压后的 `WechatReader` 目录运行安装脚本准备依赖，之后通过项目解释器调用 CLI。

```powershell
& '.\app\install.ps1'
& '.\data\customized\venv\Scripts\python.exe' -B '.\app\wx.py' --version
```

定制版默认运行数据位于项目 `data/customized/`。需要启用定制版同步时，可先用 `wx.py --account ACCOUNT key --file PATH` 导入本人账号的已有 DPAPI 或 JSON 密钥文件，再以同一账号运行 `wx.py --account ACCOUNT sync`。命令均由上面的项目解释器运行。v3 按数据库验证已有密钥，旧版本的单钥匙格式可读取并迁移。同步只写项目归档和镜像。

图片文字识别依赖本机可用的微信 OCR 组件。朋友圈媒体预存和可选组件自动下载默认关闭，可分别通过 `wx config sns_prefetch true` 和 `wx config extras_autoinstall true` 启用。查询命令见 [命令参考](references/commands.md)，Agent 可读取 [SKILL.md](SKILL.md)。

[Codex、DSH、WorkBuddy 等本地 Agent 接入指南](references/ai-clients.md)
