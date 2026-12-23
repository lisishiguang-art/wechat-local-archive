# wechat-local-archive：本机微信聊天记录入库、查询与导出

把你自己 Mac 上微信 4.x 的聊天记录，解密后存进一个本地 SQLite 数据库，之后可以随时按日期、按人或群、按关键词查询，也可以按需导出成纯文本文件。全部在本机完成，不联网、不上传。

## 完整流程

1. **获取密钥**：微信的数据库是加密的，需要先拿到 64 位十六进制的数据库密钥，保存为项目目录下的 key.txt。做法见 [docs/获取密钥.md](docs/获取密钥.md)。
2. **解密并入库**：wechat_import.py 读取密钥，找到本机微信账号目录，把消息库解密到临时目录，整理后增量写进 data/wechat.db。临时解密文件在结束后自动删除。重复运行只会补进新消息。
3. **日常查询**：wechat_query.py 以只读方式查 data/wechat.db。人和 AI Agent 平时都只用这一步，见 [AGENTS.md](AGENTS.md)。
4. **按需导出纯文本**：wechat_export.py 从已入库的数据库按会话导出 txt、Markdown 或 JSON，不需要再碰密钥和微信库。

~~~
密钥 key.txt ──┐
               ├─> wechat_import.py ─> data/wechat.db ─┬─> wechat_query.py   （日常查询）
微信本机数据库 ─┘                                       └─> wechat_export.py  （按需导出文本）
~~~

## 环境要求

- macOS，已安装并登录过微信 4.x（Mac 版）
- Python 3.9 或更新，且自带的 SQLite 支持 FTS5（官方安装包一般都支持）
- 第三方包：pycryptodome、zstandard（只在入库和解密时需要）

## 快速上手

~~~bash
git clone <仓库地址> wechat-local-archive
cd wechat-local-archive
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# 1. 准备密钥：把 64 位十六进制密钥写进 key.txt，并限制权限
chmod 600 key.txt

# 2. 看看本机有哪些微信账号目录，然后入库
python3 scripts/wechat_import.py --list-accounts
python3 scripts/wechat_import.py

# 3. 查询
python3 scripts/wechat_query.py stats

# 4. 需要时导出文本
python3 scripts/wechat_export.py
~~~

## 日常命令

入库（只读微信库，写自己的库）：

~~~bash
python3 scripts/wechat_import.py                     # 增量入库
python3 scripts/wechat_import.py --since 2026-01-01   # 只收这一天之后的消息
python3 scripts/wechat_import.py --rebuild            # 清空重建
python3 scripts/wechat_import.py --status             # 看库里有多少条、覆盖哪段时间
python3 scripts/wechat_import.py --account <账号目录名>   # 本机有多个微信账号时指定一个
~~~

查询（只读）：

~~~bash
python3 scripts/wechat_query.py stats                          # 总览
python3 scripts/wechat_query.py chats                          # 列出所有会话
python3 scripts/wechat_query.py day 2026-11-09                 # 某一天
python3 scripts/wechat_query.py day 2026-11-09 --chat 项目组    # 某一天某个会话
python3 scripts/wechat_query.py search 关键词 --from 2026-09-01 --to 2026-11-09
python3 scripts/wechat_query.py chat 张三 --days 7              # 某人/某群最近 7 天
python3 scripts/wechat_query.py recent 3                       # 最近 3 天
python3 scripts/wechat_query.py who 2026-11-09                 # 这一天谁在说话
~~~

导出（只读数据库）：

~~~bash
python3 scripts/wechat_export.py                               # 全部会话 → ./export/
python3 scripts/wechat_export.py --chat 项目组                  # 只导出某个会话
python3 scripts/wechat_export.py --private-only                 # 只导出单聊
python3 scripts/wechat_export.py --from 2026-01-01 --to 2026-03-31
python3 scripts/wechat_export.py --format md                    # 导出 Markdown
~~~

路径都可以改：

| 用途 | 参数 | 环境变量 | 默认值 |
|---|---|---|---|
| 密钥文件 | --key | WECHAT_KEY | ./key.txt |
| 数据库 | --db | WECHAT_DB | ./data/wechat.db |
| 微信账号目录 | --db-storage | WECHAT_DB_STORAGE | 自动探测 |
| 导出目录 | --out | — | ./export |

## 目录结构

~~~
wechat-local-archive/
├── README.md
├── AGENTS.md                      给 AI Agent 的日常用法
├── LICENSE
├── requirements.txt
├── .gitignore                     排除数据库、密钥、导出结果
├── docs/
│   └── 获取密钥.md
├── scripts/
│   ├── wechat_import.py           解密并增量入库
│   ├── wechat_query.py            日常只读查询
│   ├── wechat_export.py           按会话导出纯文本
│   └── wechat_sqlcipher_decrypt.py  解密核心
└── tests/
    └── test_smoke.py              用合成数据测试，不需要真实微信
~~~

## 测试

~~~bash
python3 tests/test_smoke.py
~~~

## 已知限制

- 针对 Mac 版微信 4.x 的本地数据库格式；微信更新后数据库格式或密钥可能变化。
- 密钥和设备、账号、微信版本有关。微信更新、重装或换账号后，密钥可能失效，需要重新获取。
- 一个密钥只对应一个微信账号。多个账号要分别获取密钥、分别入库。
- 图片、视频、文件、语音只记录成「[图片]」「[视频]」这类标记，不保存内容本身。
- 撤回消息、部分系统消息和卡片可能无法还原成完整文字。

## 隐私与合规

- 只用于处理**你本人设备上、你本人账号**的聊天记录，用于个人备份、整理和检索。不要用它读取他人的账号或设备。
- 聊天记录里包含与你聊天的其他人的信息，请妥善保管，不要公开或转交他人。
- 数据库（data/）、密钥（key.txt）和导出结果（export/）都已写进 .gitignore，提交代码前请再确认没有把它们加进去。
- 本项目不包含任何网络功能，不会上传数据。
- 本项目与腾讯公司、微信没有关联，未获其授权或认可。

## 许可证

MIT，见 [LICENSE](LICENSE)。
