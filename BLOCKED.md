# 阻断与明确边界

2026-11-30 本次 Windows v4.0.0 升级阻断为无。离线运行环境自检、8 项回归、双账号同步查询和归档完整性通过。本项目后台运行中，已验证连续成功轮次。原生 OCR、具体 WXGF 样本及语音准确度属于后续功能验收范围，见 `docs/CUSTOMIZATION.md`。

升级后的暂存源码目录 `data/upgrade-v4/source` 和空安装临时目录 `data/customized/tmp/v4-install` 的清理被自动审批以 `blocked by policy` 拒绝，目录保留在 Git 忽略的数据范围内。升级、同步和发布可继续。

1. 2026-11-17 曾因第二账号旧文件只有图片密钥导致首次同步失败，CLI 已明确提示缺少聊天数据库密钥。2026-11-23 该账号已有归档，完整性为 `ok`；本次发布验证范围为现有归档和安装代码。

此前独立实现的历史边界如下。
2. WXGF 图像容器尚未完成可靠转换，返回 unsupported；普通图片/视频/文件及文字功能继续运行。后续验证成熟解码器，不能把容器字节冒充 JPEG。
3. 本次临时明文探针 data/probe/contact0.db、data/probe/message_0.db、data/probe/session.db 及 data/test-source 中失败测试残留，自动审批两次拒绝删除，原因是 `blocked by policy`。未继续绕过；文件仍在项目 data/ 内并被 Git 忽略。可由用户手工清理；统计证据与运行归档保留。
4. 写入范围执行偏差：首次 `.venv` pip 安装 cryptography/zstandard 时，未加 --no-cache-dir 且未设置 TEMP/TMP，因此默认用户 pip 缓存/临时目录可能发生范围外写入。包安装目标为项目虚拟环境；不能证明本轮所有写入均限项目。后续安装已使用 --no-cache-dir 和项目 data/tmp；未自行清理范围外缓存，未改动另一项目或共用文档。

语音曾因 pilk 参数与 PyAV19 API 不兼容失败，现已修复并锁定验证版本；真实源提取→SILK解码→本地转写通过。tiny模型准确度尚未人工评测；这是质量边界，不是运行阻断。
