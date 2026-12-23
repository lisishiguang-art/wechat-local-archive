# 给 AI Agent 的说明

你接入这个项目后，**平时只做一件事：用 scripts/wechat_query.py 查询已经入库的聊天记录。**

## 日常查询命令

在项目根目录运行（数据库不在默认位置时，加 --db <路径>，或设置环境变量 WECHAT_DB）：

~~~bash
python3 scripts/wechat_query.py stats                          # 先看总览：多少条、多少会话、时间范围
python3 scripts/wechat_query.py chats                          # 列出所有会话名称
python3 scripts/wechat_query.py day 2026-11-09                 # 某一天的全部消息，按会话分组
python3 scripts/wechat_query.py day 2026-11-09 --chat 项目组    # 某一天某个会话
python3 scripts/wechat_query.py search 关键词 --from 2026-09-01 --to 2026-11-09
python3 scripts/wechat_query.py chat 张三 --days 7              # 某人/某群最近 7 天
python3 scripts/wechat_query.py recent 3                       # 最近 3 天
python3 scripts/wechat_query.py who 2026-11-09                 # 这一天谁在说话
~~~

需要程序读取结果时，在任意子命令后加 --json。

## 数据需要更新时

如果查询结果显示数据停在较早的日期，可以运行一次增量入库（需要本机已有密钥文件）：

~~~bash
python3 scripts/wechat_import.py
~~~

只有在使用者明确要求导出文件时，才运行：

~~~bash
python3 scripts/wechat_export.py --out ./export
~~~

## 必须遵守

1. **只读**：查询和导出都以只读方式打开数据库。不要修改、删除或重建数据库；--rebuild 只能在使用者明确要求时使用。
2. **不外传**：绝不把数据库（data/wechat.db 等）、密钥文件（key.txt 等）、解密出的明文库或导出结果上传、发送、提交到 Git，或交给其他人或服务。
3. **不打印密钥**：不要读取或输出密钥文件的内容。
4. **少引用原文**：回答问题时只引用完成任务所需的聊天内容，不整段复制私人聊天。
5. **只处理本人数据**：这套工具只用于使用者本人设备、本人账号的数据。
6. **提交前检查**：如果要提交代码，先确认 git status 里没有 .db、key 文件或导出目录。
