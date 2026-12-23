#!/usr/bin/env python3
"""微信聊天记录入库（wechat_import）—— 只读微信库，写自己的 SQLite 库。

做什么
    1. 读取密钥文件（64 位十六进制主钥）
    2. 找到本机微信 4.x 的账号数据目录（自动探测，或用 --db-storage / --account 指定）
    3. 用同目录下的 wechat_sqlcipher_decrypt.py 把 contact.db 和 message_*.db
       解密到一个临时目录（tempfile.mkdtemp），入库结束后在 finally 中删除
    4. 按 (会话, 消息ID, 时间) 指纹去重，增量写进 SQLite：
       messages + chats + FTS5 trigram 全文索引

用法
    python3 scripts/wechat_import.py                    # 增量入库（默认全部历史）
    python3 scripts/wechat_import.py --since 2026-01-01 # 只收这一天之后的消息
    python3 scripts/wechat_import.py --rebuild          # 清空重建
    python3 scripts/wechat_import.py --status           # 只看库的情况，不动库
    python3 scripts/wechat_import.py --list-accounts    # 列出本机找到的微信账号目录

路径（都可以用参数或环境变量改）
    密钥    --key         或 WECHAT_KEY   默认 ./key.txt
    输出库  --db          或 WECHAT_DB    默认 ./data/wechat.db
    账号目录 --db-storage 或 WECHAT_DB_STORAGE；否则在默认位置自动探测

失败时
    非 0 退出，并在 stderr 打出 WECHAT_IMPORT_FAIL <原因>。
"""
from __future__ import annotations

import argparse
import datetime
import glob
import hashlib
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

try:
    import zstandard as zstd
except ImportError:  # pragma: no cover
    zstd = None

HERE = Path(__file__).resolve().parent
DECRYPTOR = HERE / "wechat_sqlcipher_decrypt.py"
MAC_GLOB = "~/Library/Containers/com.tencent.xinWeChat/Data/Documents/xwechat_files/*/db_storage"


def die(msg: str) -> None:
    print(f"WECHAT_IMPORT_FAIL {msg}", file=sys.stderr)
    sys.exit(2)


def default_key() -> Path:
    return Path(os.environ.get("WECHAT_KEY") or "key.txt").expanduser()


def default_db() -> Path:
    return Path(os.environ.get("WECHAT_DB") or "data/wechat.db").expanduser()


def find_accounts() -> list[Path]:
    return sorted(Path(p) for p in glob.glob(os.path.expanduser(MAC_GLOB)) if Path(p).is_dir())


def pick_account(db_storage: str | None, account: str | None) -> Path:
    if db_storage:
        p = Path(db_storage).expanduser()
        if not p.is_dir():
            die(f"账号目录不存在: {p}")
        return p
    found = find_accounts()
    env = os.environ.get("WECHAT_DB_STORAGE")
    if not db_storage and env and not account:
        p = Path(env).expanduser()
        if not p.is_dir():
            die(f"WECHAT_DB_STORAGE 指向的目录不存在: {p}")
        return p
    if account:
        found = [p for p in found if p.parent.name == account or p.parent.name.startswith(account)]
    if not found:
        die("没有找到微信账号数据目录。请确认本机微信 4.x 已登录过，或用 --db-storage 指定 db_storage 目录")
    if len(found) > 1:
        names = ", ".join(p.parent.name for p in found)
        die(f"找到多个微信账号目录（{names}），请用 --account <目录名> 指定一个")
    return found[0]


def read_key(path: Path) -> str:
    if not path.exists():
        die(f"密钥文件不存在: {path}（用 --key 指定，或先完成密钥提取）")
    key = path.read_text(encoding="utf-8").strip()
    m = re.search(r"\b[0-9a-fA-F]{64}\b", key)
    if not m:
        die("密钥文件格式不对：应为 64 位十六进制字符串")
    return m.group(0)


def decrypt(key: str, src: Path, dst: Path) -> None:
    if not DECRYPTOR.exists():
        die(f"解密脚本缺失: {DECRYPTOR.name}")
    r = subprocess.run([sys.executable, str(DECRYPTOR), key, str(src), str(dst)],
                       capture_output=True, text=True)
    if r.returncode != 0:
        die(f"解密 {src.name} 失败: {r.stderr.strip()[-300:]}")


def decrypt_all(key: str, base: Path, plain: Path) -> list[Path]:
    csrc = base / "contact" / "contact.db"
    if csrc.exists():
        decrypt(key, csrc, plain / "contact.db")
    msg_dir = base / "message"
    out: list[Path] = []
    for f in sorted(msg_dir.glob("message_*.db")):
        if not re.fullmatch(r"message_\d+\.db", f.name):
            continue  # 跳过 message_fts.db、message_resource.db 等非消息库
        dst = plain / f.name
        decrypt(key, f, dst)
        out.append(dst)
    if not out:
        die(f"在 {base / 'message'} 下没有找到 message_N.db")
    return out


def load_contacts(contact_db: Path) -> dict[str, str]:
    disp: dict[str, str] = {}
    if not contact_db.exists():
        return disp
    con = sqlite3.connect(str(contact_db))
    con.text_factory = bytes
    try:
        for u, nick, rem in con.execute("select username, nick_name, remark from contact"):
            uid = (u or b"").decode("utf8", "ignore")
            n = (rem or b"").decode("utf8", "ignore") or (nick or b"").decode("utf8", "ignore")
            if uid and n:
                disp[uid] = n
    except sqlite3.OperationalError:
        pass
    con.close()
    return disp


PREFIX = re.compile(r"^[A-Za-z][A-Za-z0-9_\-]{3,40}:\s*")


def text_of(b) -> str:
    """把消息内容转成可读文字；非文字消息记成 [图片] 这类标记。"""
    if not b:
        return ""
    if isinstance(b, str):
        b = b.encode("utf8")
    b = bytes(b)
    if b[:4] == b"\x28\xb5\x2f\xfd":
        if zstd is None:
            return "[zstd未安装]"
        try:
            b = zstd.ZstdDecompressor().decompress(b)
        except Exception:
            try:
                b = zstd.ZstdDecompressor().decompress(b, max_output_size=64 * 1024 * 1024)
            except Exception:
                return "[解压失败]"
    try:
        s = b.decode("utf8")
    except Exception:
        return "[非文字]"
    s = PREFIX.sub("", s)
    if s.lstrip().startswith("<"):
        m = re.search(r"<title>(.*?)</title>", s, re.S)
        if m:
            return "[卡片] " + re.sub(r"\s+", " ", m.group(1)).strip()
        if "<img" in s:
            return "[图片]"
        if "<videomsg" in s:
            return "[视频]"
        if "<voipmsg" in s:
            return "[语音通话]"
        if "emoji" in s:
            return "[表情]"
        if "红包" in s:
            return "[红包]"
        return "[卡片]"
    return re.sub(r"\s+", " ", s).strip()


SCHEMA = """
CREATE TABLE IF NOT EXISTS chats(
  id TEXT PRIMARY KEY, name TEXT, is_group INTEGER, last_ts INTEGER
);
CREATE TABLE IF NOT EXISTS messages(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  chat_id TEXT NOT NULL, chat_name TEXT NOT NULL,
  sender_id TEXT, sender_name TEXT,
  ts INTEGER NOT NULL, day TEXT NOT NULL,
  kind INTEGER, text TEXT,
  uniq TEXT UNIQUE
);
CREATE INDEX IF NOT EXISTS idx_msg_day ON messages(day);
CREATE INDEX IF NOT EXISTS idx_msg_chat ON messages(chat_id, ts);
CREATE INDEX IF NOT EXISTS idx_msg_ts ON messages(ts);
CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(
  text, chat_name, sender_name, content='messages', content_rowid='id', tokenize='trigram'
);
CREATE TRIGGER IF NOT EXISTS messages_ai AFTER INSERT ON messages BEGIN
  INSERT INTO messages_fts(rowid, text, chat_name, sender_name)
  VALUES (new.id, new.text, new.chat_name, new.sender_name);
END;
CREATE TRIGGER IF NOT EXISTS messages_ad AFTER DELETE ON messages BEGIN
  INSERT INTO messages_fts(messages_fts, rowid, text, chat_name, sender_name)
  VALUES('delete', old.id, old.text, old.chat_name, old.sender_name);
END;
"""


def open_db(out_db: Path, rebuild: bool) -> sqlite3.Connection:
    if rebuild and out_db.exists():
        out_db.unlink()
    out_db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(out_db))
    try:
        con.executescript(SCHEMA)
    except sqlite3.OperationalError as e:
        die(f"建表失败（当前 Python 的 SQLite 需要支持 FTS5 trigram）: {e}")
    os.chmod(out_db, 0o600)
    return con


def import_plain(plain_files: list[Path], disp: dict[str, str], out_db: Path,
                 since_ts: int, rebuild: bool) -> tuple[int, int, int]:
    con = open_db(out_db, rebuild)
    inserted = seen = 0
    md5map: dict[str, str] = {}
    for f in plain_files:
        mc = sqlite3.connect(str(f))
        mc.text_factory = bytes
        try:
            names = {r[0]: r[1].decode("utf8", "ignore")
                     for r in mc.execute("select rowid, user_name from Name2Id")}
        except sqlite3.OperationalError:
            names = {}
        for uid, nm in names.items():
            md5map[hashlib.md5(nm.encode()).hexdigest()] = nm
        tabs = [r[0].decode() for r in mc.execute(
            "select name from sqlite_master where type='table' and name like 'Msg_%'")]
        for t in tabs:
            chat = md5map.get(t[4:], t[4:])
            chat_name = disp.get(chat, chat)
            is_group = 1 if chat.endswith("@chatroom") else 0
            try:
                rows = mc.execute(
                    f'select local_id, server_id, real_sender_id, create_time, local_type, message_content '
                    f'from "{t}" where create_time >= ? order by create_time', (since_ts,)).fetchall()
            except sqlite3.OperationalError:
                continue
            if not rows:
                continue
            batch = []
            for local_id, server_id, sid, ts, kind, content in rows:
                ts = int(ts)
                sid_uid = names.get(sid, "")
                sid_name = disp.get(sid_uid, sid_uid or str(sid))
                uniq = hashlib.md5(f"{chat}|{server_id or local_id}|{ts}".encode()).hexdigest()
                day = datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d")
                batch.append((chat, chat_name, sid_uid, sid_name, ts, day, kind, text_of(content), uniq))
            cur = con.executemany(
                "INSERT OR IGNORE INTO messages(chat_id, chat_name, sender_id, sender_name, ts, day, kind, text, uniq) "
                "VALUES (?,?,?,?,?,?,?,?,?)", batch)
            inserted += cur.rowcount
            seen += len(batch)
            last_ts = max(int(r[3]) for r in rows)
            con.execute(
                "INSERT INTO chats(id,name,is_group,last_ts) VALUES(?,?,?,?) "
                "ON CONFLICT(id) DO UPDATE SET name=excluded.name, last_ts=max(chats.last_ts, excluded.last_ts)",
                (chat, chat_name, is_group, last_ts))
        mc.close()
    con.commit()
    if rebuild:
        con.execute("INSERT INTO messages_fts(messages_fts) VALUES('rebuild')")
        con.commit()
    total = con.execute("select count(*) from messages").fetchone()[0]
    con.close()
    return inserted, seen, total


def import_all(args) -> None:
    out_db = Path(args.db).expanduser()
    key = read_key(Path(args.key).expanduser())
    base = pick_account(args.db_storage, args.account)
    if args.since:
        since = datetime.datetime.strptime(args.since, "%Y-%m-%d")
        since_ts = int(since.timestamp())
    else:
        since_ts = 0
    tmp = Path(tempfile.mkdtemp(prefix="wechat_plain_"))
    os.chmod(tmp, 0o700)
    try:
        files = decrypt_all(key, base, tmp)
        disp = load_contacts(tmp / "contact.db")
        inserted, seen, total = import_plain(files, disp, out_db, since_ts, args.rebuild)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"WECHAT_IMPORT_OK inserted={inserted} scanned={seen} total={total} db={out_db}")


def status(db: str) -> None:
    out_db = Path(db).expanduser()
    if not out_db.exists():
        print(f"还没有库：{out_db}（先跑 python3 scripts/wechat_import.py）")
        return
    con = sqlite3.connect(f"file:{out_db}?mode=ro", uri=True)
    n = con.execute("select count(*) from messages").fetchone()[0]
    a, b = con.execute("select min(day), max(day) from messages").fetchone()
    cols = con.execute("select count(distinct chat_id) from messages").fetchone()[0]
    con.close()
    print(f"库：{out_db}")
    print(f"消息 {n} 条 · 会话 {cols} 个 · {a} → {b}")


def main() -> None:
    ap = argparse.ArgumentParser(description="把本机微信 4.x 的聊天记录解密并增量入库到 SQLite（只读微信库）")
    ap.add_argument("--key", default=str(default_key()), help="密钥文件，默认 ./key.txt 或 $WECHAT_KEY")
    ap.add_argument("--db", default=str(default_db()), help="输出库，默认 ./data/wechat.db 或 $WECHAT_DB")
    ap.add_argument("--db-storage", help="微信账号的 db_storage 目录；不填则自动探测")
    ap.add_argument("--account", help="本机有多个微信账号目录时，用目录名指定一个")
    ap.add_argument("--since", help="只收这一天（含）之后的消息，格式 YYYY-MM-DD；默认全部")
    ap.add_argument("--rebuild", action="store_true", help="清空输出库后重新导入")
    ap.add_argument("--status", action="store_true", help="只看输出库的情况")
    ap.add_argument("--list-accounts", action="store_true", help="列出本机找到的微信账号目录")
    args = ap.parse_args()
    if args.list_accounts:
        found = find_accounts()
        if not found:
            print("没有找到微信账号目录")
        for p in found:
            print(p.parent.name, "\t", p)
        return
    if args.status:
        status(args.db)
        return
    import_all(args)


if __name__ == "__main__":
    main()
