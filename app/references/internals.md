# 定制版内部结构

本项目使用 v3.0.0 的 Windows 源码，原作者与许可见 ../LICENSE。项目目录下 data/customized 是默认数据目录，可通过 WXKIT_HOME 改写。

- config.py 管理账号与路径。Windows 平台层提供 DPAPI、系统 OCR、进程和计划任务接口。项目使用已导入密钥读取源库，计划任务名为 wechat-reader-bruce-daemon。
- keys.py 按数据库相对路径保存密钥表，用 Windows DPAPI 保护文件。旧单钥匙会逐库验证，迁移时保留 keys.bin.bak。只有通过页认证的数据库才登记密钥。
- mirror.py 只读源文件，更新独立镜像。ingest.py 将消息与游标写入档案，保留此前捕获的撤回正文。daemon.py 负责增量同步、错误重试和可选后台任务。
- archive.py 使用 SQLite。msgs 保存消息，names、members 与 sessions 保存联系人和会话，voices 和 ocrs 存转写与识字数据。新增 ocrs 表由写入连接幂等建表。群聊面板的只读查询无需该表。
- query.py 处理同名联系人、别名、聊天查询和 OCR 搜索。spend.py 统计归档中的微信支付付款、退款与日报通知，pay.py 单独处理转账等消息。
- media.py 和 snsmedia.py 处理本地附件、转换与朋友圈缓存。OCR 通过 Windows 的微信组件执行。可选下载默认关闭。
- group_summary.py 兼容定制版 archive.db 和早期独立归档。面板与桌面 Agent 共用任务和摘要缓存，原消息通过选定归档中的 ID 定位。
