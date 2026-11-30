# 现有源码定制记录

## v4.0.0 离线升级（2026-11-30）

从用户提供的 Windows 压缩包 `WeChat-for-AI-v4.0.0.zip` 集成运行时隔离、离线依赖、语音模型、组件检查、微信文档目录识别和本地诊断报告。原压缩包 CRC 通过，SHA-256 为 `2826b1b35f1291355ba637ebacdfebd5178b3950da2eec2a89082e36445f435e`。采用包内当前许可文件，保留原版权声明。定制版名称和维护者沿用本项目设置。

运行时安装到项目 `data/customized/runtime`，共享语音模型安装到 `data/customized/models/sensevoice`。账号归档继续按 `WXKIT_HOME` 隔离。旧项目 venv 通过 `app/wx.py` 自动转交新运行时，因此已有 Skill 的命令入口可以继续调用。项目密钥命令沿用 `key --file PATH`，安装脚本只准备项目离线组件。依赖版本及组件哈希分别记录在 `app/runtime-lock.json` 和 `app/runtime-manifest.txt`，运行时、模型及私人数据由 `data/` 的 Git 排除规则隔离。

离线安装后 7 项组件自检通过，Python 为 3.12.16。实际执行 ffmpeg 成功，SenseVoice 模型加载成功。8 项回归覆盖旧归档和官方转写优先、联系人别名与支付通知、图片密钥错误、受污染 Python 环境、迁移文档路径识别、缺模型故障与恢复、同步成功后清除旧错误状态。

两个本机账号执行 `--account ACCOUNT sync` 和只读聚合查询均退出 0，归档 `PRAGMA quick_check` 为 `ok`，升级前已归档的撤回内容哈希对照一致。首次手动同步遇到正在写入的数据，保留断点后重跑成功。首次后台运行遇到旧镜像 malformed，自动重建后恢复同步；修复了恢复后仍展示旧错误的状态问题。历史错误计数和本地日志继续记录故障。后台新启动后验证连续成功轮次和新鲜心跳。诊断报告保存在项目运行数据目录。

验收命令如下，均使用项目内的绝对路径。

```powershell
& 'D:\项目\wechat-reader\app\install.ps1' -Archive 'D:\WeChat-for-AI-v4.0.0.zip'
& 'D:\项目\wechat-reader\data\customized\runtime\python.exe' -E -s -B -X utf8 'D:\项目\wechat-reader\app\wx.py' --version
& 'D:\项目\wechat-reader\data\customized\runtime\python.exe' -E -s -B -X utf8 -m unittest discover -s app/tests -v
$env:WXKIT_HOME = 'D:\项目\wechat-reader\data\codex-v3'
& 'D:\项目\wechat-reader\data\customized\runtime\python.exe' -E -s -B -X utf8 'D:\项目\wechat-reader\app\wx.py' --account ACCOUNT sync
& 'D:\项目\wechat-reader\data\customized\runtime\python.exe' -E -s -B -X utf8 'D:\项目\wechat-reader\app\wx.py' doctor --report
```

`ACCOUNT` 使用本机账号选择结果。本轮逐账号手动同步发生在本项目后台启动前，持续同步通过 `daemon start` 验证。原生 OCR、具体 WXGF 媒体样本和语音准确度未在此次升级中重新验收。

本次发布隐私检查覆盖 133 个文件及包内条目，结果为零发现；仓库检查覆盖 86 个文件并验证原有历史完整。48 个源码包条目与工作区源码一致，运行时和模型安装后的 SHA-256 与离线组件清单一致。GitHub 私有状态经 API 核验。

## v3.1.1 已安装版本发布（2026-11-23）

基于用户解压的 `D:\WeChat-for-AI-v3.1.1\wechat-reader` 更新同步、镜像、入库和语音处理。保留项目的账号隔离、已有密钥导入、Windows 计划任务名称、默认关闭组件下载及朋友圈预取的设置；原许可与作者署名保留。未运行原版安装器。

准备阶段曾在隔离归档上验证迁移前后消息数和撤回标记数一致。发布时重新核对实际安装目录，与升级准备目录清单的 20 个文件 SHA-256 全部一致。CLI 报告 3.1.1；4 项 `app/tests` 回归通过。两个现有归档以 `mode=ro` 打开，`PRAGMA quick_check` 均为 `ok`，语音结果来源字段存在。

发布核验采用项目内 Python 与 `app/wx.py`，操作限于源码发布和必要说明更新。后台状态文件的心跳陈旧，对应 PID 已退出，当前持续同步待验。环境仍有旧版 `pilk` 解码组件，`silk-python` 尚未安装，新版语音代码支持旧解码组件回退，本次语音端到端待验。现有源码安装脚本按 `app/requirements.txt` 安装依赖；历史全量上游安装器的行为以其实现为准。

复现命令（在仓库根目录运行）如下。

```powershell
& 'D:\项目\wechat-reader\data\customized\venv\Scripts\python.exe' -B -X utf8 'D:\项目\wechat-reader\app\wx.py' --version
& 'D:\项目\wechat-reader\data\customized\venv\Scripts\python.exe' -B -X utf8 -m unittest discover -s app/tests -v
```

发布隐私检查覆盖 Git 管理及待新增文件、安装包内部文件共 123 项，核对本机已知账号标识和密钥，并检查凭据格式及运行数据路径，结果为零发现。安装包的 43 个文件与 `app/` 源码逐字节一致，CRC 通过，原许可字节保持一致。GitHub 现有仓库的私有状态在推送前通过 API 核验。

## v3.0.0 更新

2026-11-15 从用户提供的 `D:\WeChat-for-AI-v3.0.0.zip` 集成 Windows 版。压缩包 CRC 校验通过，SHA-256 为 `be3192362af449890040dc7690e3dca01741c67d3bf2c22a5ca8a6a5033a7f01`。保留原许可和作者署名。

集成联系人别名、OCR 入库与查询、付款通知统计、图片转换及同步重试。项目安装脚本仅准备项目 venv，代码通过明确指定的密钥文件进行逐库验证。未集成取钥匙的进程挂钩、原版安装器或 macOS 捕获组件。自动下载可选组件与朋友圈媒体预存默认关闭。运行数据沿用项目隔离目录。

使用 `data/customized/venv/Scripts/python.exe` 运行 v3 CLI。

- 真实隔离验收以已有项目 DPAPI 密钥运行 `wx.py key --file PATH`，22 个数据库验证成功。随后 `wx.py sync` 退出码 0，隔离归档有 267,170 条消息，`PRAGMA quick_check` 为 `ok`。群聊面板的数据读取层识别了新版定制归档，并读到真实群聊和时间范围。验收临时目录已清理。
- `python -B -X utf8 -m unittest discover -s app/tests` 通过 11 项，包含旧结构增量建 OCR 表、已入队图片文字的搜索与排除、联系人别名及支付通知统计。现有面板自动刷新测试通过。验证覆盖 OCR 结果检索，原生 OCR 实际识别和 WXGF 转换尚未验收。
- 旧工具、正在使用的归档和计划任务没有迁移或切换。仓库保留本地提交。

2026-11-17 排查第二个账号首次同步。用项目解释器执行 `-B -X utf8 -m unittest discover -s app/tests -v`，3 项通过，包含图片密钥文件无法导入聊天归档的回归。只读核验已有归档账号的密钥，所有同步目标库通过。对第二个账号在 `WXKIT_HOME=data/codex-v3` 运行 `wx.py --account ACCOUNT key --file PATH`，确认旧文件只有图片密钥，命令明确报错并以状态码 1 退出，未创建归档。待该账号有效的聊天数据库密钥。

## v2.3.0 历史记录

- 当前源码入口：`app/wx.py`，功能代码位于 `app/wxkit/`；基线版本 2.3.0。
- 维护者：Bruce；微信：bruce_jaychou。
- 已修改 README、Skill metadata、CLI 签名和支持联系信息、安装脚本、计划任务说明及相关注释。
- 原许可文件位于 `app/LICENSE`，字节保持不变。
- 默认数据目录改为本仓库 `data/customized/`，仍可通过 WXKIT_HOME 显式设置；计划任务名称为 wechat-reader-bruce-daemon。不覆盖在用工具的默认数据或任务。
- 本次只运行 CLI 帮助，不读取聊天、不抓取密钥、不启动同步，不执行安装脚本。
- 首次用系统 Python 检查帮助时因缺少 Crypto 依赖失败；随后使用本机已有运行环境，以 `-B` 禁止字节码写入后通过，帮助中维护者和微信号均正确。未向该已有环境安装或修改依赖。
- 28 份 Python 文件的 AST 检查是两项目 app 合计；本项目 PowerShell 安装脚本语法解析 0 错误。
- 尚未在独立定制环境完成完整安装和真实同步验证；此前 `src/` 独立实现的 51 项测试不作为本定制副本的验收结果。

## 群聊总结面板历史验收（功能已移除）

后续按用户要求移除面板、摘要命令和独立摘要 Skill。已确认原面板端口无监听，移除仓库的摘要导入包。现有摘要缓存作为本地历史数据保留。

Codex 全局 `wechat-reader` 更新为 3.0.0 入口，原 Skill 文件备份在项目的 `data/skill-update/`。新版通过绝对路径调用项目 CLI，数据目录为 `data/codex-v3/`。首次同步和归档完整性检查通过，也从独立工作目录验证了 CLI 查询。两个 v3 CLI 回归测试通过。

2026-11-11 实现通过 Skill 创建任务、分段读取、提交摘要和原文定位。Python 标准库提供本机面板和 CLI。归档以只读方式打开，面板任务及摘要保存在项目 `data/` 下。

`python -B -m unittest discover -s app/tests` 的六项测试通过。使用合成消息实测 HTTP 交接，包括群搜索、创建任务、CLI 读取和提交、摘要及原文上下文。另在更新后的真实独立版归档上验证 1、3、7 天可读取并分段，正文未用于本轮摘要测试。真实定制版归档仍待验证。

面板选群或切换时间后自动读取缓存和生成摘要。默认使用已登录的 Codex CLI，也可通过 `WX_SUMMARY_AGENT_COMMAND` 配置其他 Agent。复用同一范围的进行中任务，生成失败时保留上次摘要。八项测试通过，合成数据已通过真实登录的 Codex Agent 完成 HTTP 自动生成、缓存复用和原消息回跳。

提速版减少重复归档读取，扩大 Codex 单段输入，长范围最多并行提取三个分段，并在当前面板进程中复用内容相同的分段摘要。最终合并和原消息引用校验继续覆盖完整窗口。九项测试通过。短合成样本单次对照为 12.62 秒与 11.69 秒。三段真实 Codex 合成验证中，提取阶段实际并行耗时 11.56 秒，三段各自耗时之和为 30.20 秒，含合并共 23.06 秒。另以真实归档只测分段数量，所测群聊的近 1／3／7 天从 2／5／11 段降到 1／3／6 段。

面板打开期间每 10 秒检查可见的当前群，显示归档最新消息与摘要覆盖进度。同一视图的自动生成至少间隔 60 秒，后台标签页暂停检查。九项 Python 测试及一项面板自动刷新测试通过。已重启本项目独立归档后台，确认真实增量入库成功。
