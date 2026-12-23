#!/usr/bin/env python3
"""微信记录查询（wechat_query）—— 只读，给人和 AI Agent 日常使用。

数据来自 wechat_import.py 生成的 SQLite 库。本脚本以只读方式打开数据库，
不会修改任何内容。

库的位置：--db 参数 > 环境变量 WECHAT_DB > 默认 ./data/wechat.db

用法
    python3 scripts/wechat_query.py stats                          # 总览
    python3 scripts/wechat_query.py chats                          # 列出所有会话
    python3 scripts/wechat_query.py day 2026-11-09                 # 某一天的全部消息
    python3 scripts/wechat_query.py day 2026-11-09 --chat 项目组    # 某一天某个会话
    python3 scripts/wechat_query.py search 关键词 --from 2026-09-01 --to 2026-11-09
    python3 scripts/wechat_query.py chat 张三 --days 7              # 某人/某群最近 N 天
    python3 scripts/wechat_query.py recent 3                       # 最近 3 天
    python3 scripts/wechat_query.py who 2026-11-09                 # 这一天谁在说话

所有子命令都支持 --json，输出 JSON，方便程序读取。
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import sqlite3
import sys
from pathlib import Path


def db_path(arg: str | None) -> Path:
    return Path(arg or os.environ.get("WECHAT_DB") or "data/wechat.db").expanduser()


def con(path: Path) -> sqlite3.Connection:
    if not path.exists():
        sys.exit(f"还没有库：{path}\n先跑 python3 scripts/wechat_import.py，或用 --db / WECHAT_DB 指定库的位置")
    c = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    c.row_factory = sqlite3.Row
    return c


def hm(ts: int) -> str:
    return datetime.datetime.fromtimestamp(ts).strftime("%H:%M")


def row_dict(r) -> dict:
    return {
        "time": datetime.datetime.fromtimestamp(r["ts"]).strftime("%Y-%m-%d %H:%M:%S"),
        "day": r["day"],
        "chat_id": r["chat_id"],
        "chat_name": r["chat_name"],
        "sender_name": r["sender_name"],
        "text": r["text"] or "",
    }


def emit(a, payload, text_fn) -> None:
    if getattr(a, "json", False):
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        text_fn()


def print_rows(rows, show_day=False, limit=200) -> None:
    n = 0
    for r in rows:
        n += 1
        if n > limit:
            print("…… 还有更多，用 --limit 放宽")
            break
        day = (r["day"] + " ") if show_day else ""
        print(f"{day}{hm(r['ts'])} [{(r['chat_name'] or '')[:14]}] {(r['sender_name'] or '')[:10]}: {(r['text'] or '')[:160]}")


def cmd_day(a) -> None:
    c = con(a.dbp)
    sql = "select * from messages where day=? "
    args = [a.date]
    if a.chat:
        sql += "and chat_name like ? "
        args.append(f"%{a.chat}%")
    sql += "order by ts"
    rows = c.execute(sql, args).fetchall()
    by_chat: dict[str, list] = {}
    for r in rows:
        by_chat.setdefault(r["chat_name"], []).append(r)

    def text():
        if not rows:
            print(f"{a.date} 没有消息")
            return
        print(f"# {a.date} · {len(rows)} 条 · {len(by_chat)} 个会话")
        for name, msgs in sorted(by_chat.items(), key=lambda kv: -len(kv[1])):
            print(f"\n## {name}（{len(msgs)} 条，{hm(msgs[0]['ts'])}–{hm(msgs[-1]['ts'])}）")
            for m in msgs[: a.limit]:
                print(f"  {hm(m['ts'])} {(m['sender_name'] or '')[:8]}: {(m['text'] or '')[:140]}")
            if len(msgs) > a.limit:
                print(f"  …… 还有 {len(msgs)-a.limit} 条")

    emit(a, {"date": a.date, "total": len(rows),
             "chats": [{"chat_name": k, "count": len(v), "messages": [row_dict(m) for m in v]}
                       for k, v in sorted(by_chat.items(), key=lambda kv: -len(kv[1]))]}, text)


def cmd_search(a) -> None:
    c = con(a.dbp)
    like = f"%{a.q}%"
    sql = "select * from messages where (text like ? or chat_name like ? or sender_name like ?) "
    args = [like, like, like]
    if a.frm:
        sql += "and day >= ? "
        args.append(a.frm)
    if a.to:
        sql += "and day <= ? "
        args.append(a.to)
    if a.chat:
        sql += "and chat_name like ? "
        args.append(f"%{a.chat}%")
    sql += "order by ts desc"
    rows = c.execute(sql, args).fetchall()

    def text():
        print(f"# 「{a.q}」命中 {len(rows)} 条")
        print_rows(rows, show_day=True, limit=a.limit)

    emit(a, {"query": a.q, "total": len(rows), "messages": [row_dict(r) for r in rows[: a.limit]]}, text)


def cmd_chat(a) -> None:
    c = con(a.dbp)
    since = (datetime.date.today() - datetime.timedelta(days=a.days)).isoformat()
    rows = c.execute(
        "select * from messages where (chat_name like ? or chat_id like ?) and day>=? order by ts",
        (f"%{a.name}%", f"%{a.name}%", since)).fetchall()

    def text():
        if not rows:
            print(f"最近 {a.days} 天没有与「{a.name}」的消息")
            return
        print(f"# 「{a.name}」最近 {a.days} 天 {len(rows)} 条")
        print_rows(rows, show_day=True, limit=a.limit)

    emit(a, {"chat": a.name, "days": a.days, "total": len(rows),
             "messages": [row_dict(r) for r in rows[: a.limit]]}, text)


def cmd_recent(a) -> None:
    c = con(a.dbp)
    since = (datetime.date.today() - datetime.timedelta(days=a.days)).isoformat()
    rows = c.execute(
        "select * from messages where day>=? order by ts desc limit ?",
        (since, a.limit)).fetchall()

    def text():
        print(f"# 最近 {a.days} 天最新 {len(rows)} 条")
        print_rows(reversed(rows), show_day=True, limit=a.limit)

    emit(a, {"days": a.days, "total": len(rows), "messages": [row_dict(r) for r in reversed(rows)]}, text)


def cmd_who(a) -> None:
    c = con(a.dbp)
    d = a.date or datetime.date.today().isoformat()
    rows = c.execute(
        "select chat_name, sender_name, count(*) n from messages where day=? "
        "group by chat_name, sender_name order by n desc limit ?", (d, a.limit)).fetchall()

    def text():
        print(f"# {d} 说话最多的人/群")
        for r in rows:
            print(f"  {r['n']:>3}  {(r['sender_name'] or '')[:10]:<12} @ {(r['chat_name'] or '')[:20]}")

    emit(a, {"date": d, "speakers": [dict(r) for r in rows]}, text)


def cmd_chats(a) -> None:
    c = con(a.dbp)
    rows = c.execute(
        "select chat_id, chat_name, count(*) n, min(day) d0, max(day) d1 from messages "
        "group by chat_id order by n desc limit ?", (a.limit,)).fetchall()
    groups = {r[0]: r[1] for r in c.execute("select id, is_group from chats")}

    def text():
        print(f"# 会话 {len(rows)} 个")
        for r in rows:
            kind = "群聊" if groups.get(r["chat_id"]) else "单聊"
            print(f"  {r['n']:>6}  [{kind}] {r['chat_name']}  {r['d0']} → {r['d1']}")

    emit(a, {"chats": [{"chat_id": r["chat_id"], "chat_name": r["chat_name"],
                        "is_group": bool(groups.get(r["chat_id"])), "count": r["n"],
                        "from": r["d0"], "to": r["d1"]} for r in rows]}, text)


def cmd_stats(a) -> None:
    c = con(a.dbp)
    n = c.execute("select count(*) from messages").fetchone()[0]
    d0, d1 = c.execute("select min(day), max(day) from messages").fetchone()
    chats = c.execute("select count(distinct chat_id) from messages").fetchone()[0]
    top = c.execute("select chat_name, count(*) n from messages group by chat_name order by n desc limit 10").fetchall()

    def text():
        print(f"消息 {n} 条 · 会话 {chats} 个 · {d0} → {d1}")
        print("最活跃：")
        for r in top:
            print(f"  {r['n']:>5}  {r['chat_name']}")

    emit(a, {"messages": n, "chats": chats, "from": d0, "to": d1,
             "top": [{"chat_name": r["chat_name"], "count": r["n"]} for r in top]}, text)


def main() -> None:
    ap = argparse.ArgumentParser(description="只读查询已入库的微信聊天记录")
    ap.add_argument("--db", help="数据库路径，默认 $WECHAT_DB 或 ./data/wechat.db")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p):
        p.add_argument("--json", action="store_true", help="输出 JSON")
        return p

    p = common(sub.add_parser("day", help="某一天的消息，按会话分组"))
    p.add_argument("date"); p.add_argument("--chat"); p.add_argument("--limit", type=int, default=25)
    p.set_defaults(fn=cmd_day)

    p = common(sub.add_parser("search", help="按关键词搜索"))
    p.add_argument("q"); p.add_argument("--from", dest="frm"); p.add_argument("--to")
    p.add_argument("--chat"); p.add_argument("--limit", type=int, default=50); p.set_defaults(fn=cmd_search)

    p = common(sub.add_parser("chat", help="某人/某群最近 N 天"))
    p.add_argument("name"); p.add_argument("--days", type=int, default=7); p.add_argument("--limit", type=int, default=200)
    p.set_defaults(fn=cmd_chat)

    p = common(sub.add_parser("recent", help="最近 N 天最新的消息"))
    p.add_argument("days", type=int, nargs="?", default=3); p.add_argument("--limit", type=int, default=100)
    p.set_defaults(fn=cmd_recent)

    p = common(sub.add_parser("who", help="某一天谁在说话"))
    p.add_argument("date", nargs="?"); p.add_argument("--limit", type=int, default=15); p.set_defaults(fn=cmd_who)

    p = common(sub.add_parser("chats", help="列出所有会话"))
    p.add_argument("--limit", type=int, default=500); p.set_defaults(fn=cmd_chats)

    p = common(sub.add_parser("stats", help="总览")); p.set_defaults(fn=cmd_stats)

    a = ap.parse_args()
    a.dbp = db_path(a.db)
    a.fn(a)


if __name__ == "__main__":
    main()
