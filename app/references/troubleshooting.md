# 项目配置与排错

使用项目 `data/customized/runtime/python.exe -E -s -B` 运行 `app/wx.py`。文中的 wx 指项目命令入口。

- 归档缺失时确认电脑版微信已登录，并选择正确账号。使用 wx key --file PATH 导入本人已有密钥。wx key 逐库验证后再运行 wx sync。密钥和原始报错保留在本机，报告只提供通过数量和脱敏信息。
- 消息过旧时看 wx status 中的最后同步时间和错误。定制版日志在 data/customized/logs，既有独立归档另有自己的后台。同名联系人先查看 wx find 的候选，或用 wx alias 设置账号级别名。
- 图片搜索默认包含已完成 OCR 的消息，使用 --no-img 可只查正文。微信 OCR 不可用时通过 wx doctor 检查本机组件。较旧、未下载或缺图片密钥的媒体可能尚无识别结果。关键内容打开原图核对。
- 语音模型和组件由原始 4.0.0 离线包安装。缺失时用 `app/install.ps1 -Archive PATH` 补齐。图片转换可用 `wx config ffmpeg PATH` 指定本机组件。`wx doctor --report` 在项目数据目录生成诊断文本。
- 朋友圈媒体可按动态编号查找本地缓存，需要时通过 wx sns tid:编号 --download 获取缺失媒体。自动预存由 sns_prefetch 控制。
