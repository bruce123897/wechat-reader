# 阻断与明确边界

当前定制版 v3.0.0 已通过一个账号的隔离真实单次同步。原生 OCR、WXGF 转换和 v3 后台长时间运行待验证，见 `docs/CUSTOMIZATION.md`。

1. 2026-11-17 用定制版复现第二个账号首次同步失败。现有 DPAPI 文件可以解开，但只有图片相关字段，缺少聊天数据库密钥。已查项目数据目录和旧工具对应目录，未发现其他可用候选文件。CLI 现在明确提示该原因。取得该账号有效的本机密钥文件后，使用 `wx --account ACCOUNT key --file PATH` 验证，再运行 `wx --account ACCOUNT sync` 并检查归档。

此前独立实现的历史边界如下。
2. WXGF 图像容器尚未完成可靠转换，返回 unsupported；普通图片/视频/文件及文字功能继续运行。后续验证成熟解码器，不能把容器字节冒充 JPEG。
3. 本次临时明文探针 data/probe/contact0.db、data/probe/message_0.db、data/probe/session.db 及 data/test-source 中失败测试残留，自动审批两次拒绝删除，原因是 `blocked by policy`。未继续绕过；文件仍在项目 data/ 内并被 Git 忽略。可由用户手工清理；统计证据与运行归档保留。
4. 写入范围执行偏差：首次 `.venv` pip 安装 cryptography/zstandard 时，未加 --no-cache-dir 且未设置 TEMP/TMP，因此默认用户 pip 缓存/临时目录可能发生范围外写入。包安装目标为项目虚拟环境；不能证明本轮所有写入均限项目。后续安装已使用 --no-cache-dir 和项目 data/tmp；未自行清理范围外缓存，未改动另一项目或共用文档。

语音曾因 pilk 参数与 PyAV19 API 不兼容失败，现已修复并锁定验证版本；真实源提取→SILK解码→本地转写通过。tiny模型准确度尚未人工评测；这是质量边界，不是运行阻断。
