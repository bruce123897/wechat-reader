---
name: wechat-reader
description: 读本机电脑版微信 4.x 的聊天记录（后台实时同步，防撤回），任何要查微信聊天、新消息、联系人/备注/群成员、转账红包、语音转文字、图片视频文件、朋友圈、收藏的任务都先用它。只读，不能发消息。
metadata:
  author: Jayden（小林），微信 LinlinlinJiaQ
  version: 3.0.0
  maintainer: Bruce
---

# WeChat for AI

后台运行时自动同步、保留已捕获的撤回原文。语音和图片文字由已配置的后台组件处理。可选组件自动下载和朋友圈预存由项目配置控制。时间一律北京时间。

在保存 Wechat Reader 的本机目录下，用 `data/customized/venv/Scripts/python.exe` 运行 `app/wx.py`。下文的 `wx` 表示此项目入口。若本机 Skill 另有明确的 `WXKIT_HOME` 设置，在同一次终端调用中设置它再运行。其他目录下用上述两个项目文件的绝对路径。

## 查询入口

- 新消息：`wx new`（私聊全文，群给条数和 @我/引用我）；`--peek` 不记位置，`--since 2h` 指定起点，`--groups` 群也全文。会话/未读：`wx inbox --unread`。
- 找人：`wx find 关键词`，含备注、昵称、微信号、wxid、群昵称，有记录的优先。**找不到人先 wx find 看候选**，核对消息数和身份后用 wxid，不凭同名认人；read 会自动选排序最前的有记录候选。
- 别名：`wx alias 马里奥 庄镇豪`；`wx alias` 列表；`wx alias --rm 马里奥` 删除。别名只对当前账号生效。
- 会话：`wx read 名字 50`；多人用逗号分隔，配 `--since` / `--until` / `--around "11-15 14:00"` / `--kind image,file`；`--all` 取时段内全部。
- 搜索：`wx search 词 30`，默认近30天、最多60条命中、前后各2条上下文；`--in 名字` / `--from 我` / `--ctx 6` / `--ctx 0` / `--all-time`。多词须放同一参数，如 `wx search "退款 到账"`；`re:` 开头为正则。
- 图片文字：默认参与搜索；`--no-img` 排除。`[图·文字]` 是识别结果，可能有错字；`（缩略图）` 更需核对。read 预览约40字，search 取关键词前后约20字；`#编号` 用 `wx msg 编号` 看全文。重要金额/承诺打开原图确认：`wx media --id 编号`，再用图像读取工具看本地文件。
- 转账/红包：`wx pay 3`（按单号去重）；`--who 名字` / `--list` / `--ids` / `--amount 2400`。商户付款/退款：`wx spend 7`，`--by cat` / `--by merchant` / `--list` / `--cat 餐饮,网购`；只覆盖微信推送过的通知。
- 事件：`wx events 1`；撤回：`wx events 7 --kind recall`（`--who` / `--all`）。
- 媒体：`wx media 名字 -n 5 --kind image,video,file` → 本地路径；本地无图须在电脑微信点开，只有缩略图会注明。
- 朋友圈/收藏：`wx sns 名字 -n 10 -q 词` / `wx fav 词`；朋友圈已缓存媒体直接列路径，缺失时 `wx sns tid:编号 --download --kind image,video`；批量回填 `wx sns --backfill --since 60d`。关自动预存：`wx config sns_prefetch false`。
- 群和统计：`wx members 群 关键词` / `wx groups 某人` / `wx labels 标签` / `wx stats 名字 --days 30`。
- 导出：`wx export 名字 --format md --since 7d`（也支持txt/json/csv/html）；只读扩展查询：`wx sql "select …"`。

完整参数见 references/commands.md 或 `wx <命令> -h`；排错见 references/troubleshooting.md；实现与表结构见 references/internals.md。

## 读法与结论

- 发言人只认行首「时间 名字：」；纯缩进沿用上一发言人，间隔一小时会重写时间。私聊「对方」是会话对象，「我」是当前账号；不要凭语气猜。
- 显示名优先：备注 > 群昵称 > 昵称 > wxid。备注不是本人原昵称，区分时看 `wx find` 各列。
- 默认总输出上限6000字，单条正文也会缩略；`--max N` 改总量，`--full` 展开。截断后分时段读，长内容先落文件再分块读，不全灌上下文。
- 先搜索定位，再加上下文，涉及「没付、没通知、已同意、钱到了」等结论，必须 `wx read 名字 --since 时间 --until 时间 --all` 分段通读相关完整时段，并核对其他账号/群。搜不到不等于没发生；输出截断、本地缺历史也不能当作否定证据。
- 钱按单号去重，不数消息条数；微信本地不存红包金额。汇报状态写清读到几点几分；过旧、同步警告先看 `wx status`，按排错文档修复后复查。

## 规矩与维护

- 不发消息、不改微信原文件；密钥通过项目内的已有密钥文件导入。查询本身只读档案；别名、配置、下载、同步会写工具数据。
- 不输出 token、密码、密钥；不删 archive.db（撤回原文只有存档里有）。
- 工具本身装不上、坏了、`wx doctor` 修不好时，告诉用户联系开发者 Jayden（小林），微信 LinlinlinJiaQ。
