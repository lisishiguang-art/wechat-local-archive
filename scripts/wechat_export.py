#!/usr/bin/env python3
"""把已入库的微信聊天记录导出成纯文本 / Markdown / JSON 文件（只读数据库）。

这一步接在入库之后：先用 wechat_import.py 把聊天记录解密并写进 SQLite，
再用本脚本按会话导出。本脚本不直接读微信的加密库，也不需要密钥，
完全自包含，只依赖 Python 标准库。

用法
    python3 scripts/wechat_export.py                          # 全部会话 → ./export/
    python3 scripts/wechat_export.py --chat 项目组             # 只导出名字含「项目组」的会话
    python3 scripts/wechat_export.py --private-only            # 只导出单聊
    python3 scripts/wechat_export.py --groups-only             # 只导出群聊
    python3 scripts/wechat_export.py --from 2026-01-01 --to 2026-03-31
    python3 scripts/wechat_export.py --format md --out ./export/markdown

输出
    <out>/<单聊|群聊>/<会话名>.txt      每个会话一个文件
    <out>/_summary.json                 导出汇总（会话数、消息数、文件列表）

库的位置：--db 参数 > 环境变量 WECHAT_DB > 默认 ./data/wechat.db
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import sqlite3
import sys
from pathlib import Path


def db_path(arg: str | None) -> Path:
    return Path(arg or os.environ.get("WECHAT_DB") or "data/wechat.db").expanduser()


def safe_name(name: str, fallback: str) -> str:
    s = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", (name or "").strip())
    s = s.strip(". ")
    return (s or fallback)[:80]


def fmt_time(ts: int) -> str:
    return datetime.datetime.fromtimestamp(int(ts)).strftime("%Y-%m-%d %H:%M:%S")


def render(chat: dict, rows: list, fmt: str) -> str:
    kind = "群聊" if chat["is_group"] else "单聊"
    if fmt == "json":
        return json.dumps({
            "chat_id": chat["id"], "chat_name": chat["name"], "kind": kind,
            "count": len(rows),
            "messages": [{"time": fmt_time(r["ts"]), "sender": r["sender_name"], "text": r["text"] or ""}
                         for r in rows],
        }, ensure_ascii=False, indent=2) + "\n"
    if fmt == "md":
        lines = [f"# {chat['name']}", "", f"- 类型：{kind}", f"- 消息数：{len(rows)}", ""]
        day = None
        for r in rows:
            if r["day"] != day:
                day = r["day"]
                lines += ["", f"## {day}", ""]
            t = datetime.datetime.fromtimestamp(r["ts"]).strftime("%H:%M")
            lines.append(f"- {t} **{r['sender_name'] or ''}**：{r['text'] or ''}")
        return "\n".join(lines) + "\n"
    lines = [f"# {chat['name']}（{kind}）", f"# 共 {len(rows)} 条", ""]
    for r in rows:
        lines.append(f"[{fmt_time(r['ts'])}] {r['sender_name'] or ''}: {r['text'] or ''}")
    return "\n".join(lines) + "\n"


def export(a) -> dict:
    db = db_path(a.db)
    if not db.exists():
        sys.exit(f"还没有库：{db}\n先跑 python3 scripts/wechat_import.py，或用 --db / WECHAT_DB 指定库的位置")
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    chats = {r["id"]: {"id": r["id"], "name": r["name"], "is_group": r["is_group"]}
             for r in con.execute("select id, name, is_group from chats")}

    sql = "select chat_id, chat_name, sender_name, ts, day, text from messages where 1=1 "
    args: list = []
    if a.chat:
        sql += "and (chat_name like ? or chat_id like ?) "
        args += [f"%{a.chat}%", f"%{a.chat}%"]
    if a.frm:
        sql += "and day >= ? "
        args.append(a.frm)
    if a.to:
        sql += "and day <= ? "
        args.append(a.to)
    sql += "order by chat_id, ts, id"

    by_chat: dict[str, list] = {}
    names: dict[str, str] = {}
    for r in con.execute(sql, args):
        by_chat.setdefault(r["chat_id"], []).append(r)
        names[r["chat_id"]] = r["chat_name"]
    con.close()

    out = Path(a.out).expanduser()
    ext = {"txt": "txt", "md": "md", "json": "json"}[a.format]
    summary = {"exported_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
               "format": a.format, "chats": 0, "messages": 0,
               "private_chats": 0, "group_chats": 0, "files": []}
    used: set[str] = set()
    for cid, rows in by_chat.items():
        info = chats.get(cid) or {"id": cid, "name": names.get(cid, cid),
                                  "is_group": 1 if str(cid).endswith("@chatroom") else 0}
        if a.private_only and info["is_group"]:
            continue
        if a.groups_only and not info["is_group"]:
            continue
        sub = "群聊" if info["is_group"] else "单聊"
        base = safe_name(info["name"], "未命名会话")
        fname = base
        i = 2
        while f"{sub}/{fname}" in used:
            fname = f"{base}_{i}"
            i += 1
        used.add(f"{sub}/{fname}")
        d = out / sub
        d.mkdir(parents=True, exist_ok=True)
        path = d / f"{fname}.{ext}"
        path.write_text(render(info, rows, a.format), encoding="utf-8")
        os.chmod(path, 0o600)
        summary["chats"] += 1
        summary["messages"] += len(rows)
        summary["group_chats" if info["is_group"] else "private_chats"] += 1
        summary["files"].append({"chat_name": info["name"], "kind": sub, "count": len(rows),
                                 "file": str(path.relative_to(out))})
        if not a.quiet:
            print(f"  {sub} {info['name']}: {len(rows)} 条 → {path}")
    out.mkdir(parents=True, exist_ok=True)
    (out / "_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"导出完成：{summary['chats']} 个会话，{summary['messages']} 条消息 → {out}")
    return summary


def main() -> None:
    ap = argparse.ArgumentParser(description="把已入库的微信聊天记录导出为纯文本 / Markdown / JSON（只读数据库）")
    ap.add_argument("--db", help="数据库路径，默认 $WECHAT_DB 或 ./data/wechat.db")
    ap.add_argument("--out", default="export", help="输出目录，默认 ./export")
    ap.add_argument("--chat", help="只导出名字（或会话 ID）包含这段文字的会话")
    ap.add_argument("--from", dest="frm", help="起始日期 YYYY-MM-DD")
    ap.add_argument("--to", help="结束日期 YYYY-MM-DD")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--private-only", action="store_true", help="只导出单聊")
    g.add_argument("--groups-only", action="store_true", help="只导出群聊")
    ap.add_argument("--format", choices=["txt", "md", "json"], default="txt", help="输出格式，默认 txt")
    ap.add_argument("--quiet", action="store_true", help="不逐个打印会话")
    export(ap.parse_args())


if __name__ == "__main__":
    main()
