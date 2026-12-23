#!/usr/bin/env python3
"""冒烟测试：用合成的临时 SQLite 库验证查询、导出和解密核心，不依赖真实微信数据。

运行：python3 tests/test_smoke.py
"""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

import wechat_import  # noqa: E402

TODAY = datetime.date.today()


def ts_on(day: datetime.date, hour: int, minute: int = 0) -> int:
    return int(datetime.datetime(day.year, day.month, day.day, hour, minute).timestamp())


def build_archive(path: Path) -> None:
    con = sqlite3.connect(str(path))
    con.executescript(wechat_import.SCHEMA)
    d0 = TODAY - datetime.timedelta(days=1)
    d5 = TODAY - datetime.timedelta(days=5)
    rows = [
        ("g1@chatroom", "项目组", "u_a", "小王", ts_on(d0, 9), "大家早上好"),
        ("g1@chatroom", "项目组", "u_b", "小李", ts_on(d0, 10), "今天讨论排期"),
        ("g1@chatroom", "项目组", "u_a", "小王", ts_on(d5, 11), "上周的排期"),
        ("u_c", "张三", "u_c", "张三", ts_on(d0, 20), "晚上有空吗"),
        ("u_c", "张三", "me", "我", ts_on(d0, 21), "有空"),
        ("u_d", "李四", "u_d", "李四", ts_on(TODAY - datetime.timedelta(days=40), 8), "很久以前的消息"),
    ]
    con.executemany("INSERT OR IGNORE INTO chats(id,name,is_group,last_ts) VALUES(?,?,?,?)", [
        ("g1@chatroom", "项目组", 1, 0), ("u_c", "张三", 0, 0), ("u_d", "李四", 0, 0)])
    for i, (cid, cname, sid, sname, ts, text) in enumerate(rows):
        day = datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d")
        con.execute("INSERT INTO messages(chat_id,chat_name,sender_id,sender_name,ts,day,kind,text,uniq) "
                    "VALUES(?,?,?,?,?,?,?,?,?)", (cid, cname, sid, sname, ts, day, 1, text, f"u{i}"))
    con.commit()
    con.close()


class Smoke(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.db = self.dir / "wechat.db"
        build_archive(self.db)
        self.d0 = (TODAY - datetime.timedelta(days=1)).isoformat()

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, script: str, *args: str, env_db: bool = False):
        env = dict(os.environ)
        env.pop("WECHAT_DB", None)
        cmd = [sys.executable, str(SCRIPTS / script)]
        if env_db:
            env["WECHAT_DB"] = str(self.db)
        else:
            cmd += ["--db", str(self.db)]
        cmd += list(args)
        return subprocess.run(cmd, capture_output=True, text=True, env=env, cwd=self.dir)

    # ---- 帮助 ----
    def test_help(self):
        for s in ["wechat_import.py", "wechat_query.py", "wechat_export.py"]:
            r = subprocess.run([sys.executable, str(SCRIPTS / s), "--help"], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, s + r.stderr)

    # ---- 查询 ----
    def test_stats(self):
        r = self.run_cli("wechat_query.py", "stats", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        d = json.loads(r.stdout)
        self.assertEqual(d["messages"], 6)
        self.assertEqual(d["chats"], 3)

    def test_stats_env(self):
        r = self.run_cli("wechat_query.py", "stats", env_db=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("消息 6 条", r.stdout)

    def test_day(self):
        r = self.run_cli("wechat_query.py", "day", self.d0, "--json")
        d = json.loads(r.stdout)
        self.assertEqual(d["total"], 4)
        self.assertEqual(d["chats"][0]["chat_name"], "项目组")
        r = self.run_cli("wechat_query.py", "day", self.d0, "--chat", "张三")
        self.assertIn("晚上有空吗", r.stdout)
        self.assertNotIn("排期", r.stdout)

    def test_search(self):
        r = self.run_cli("wechat_query.py", "search", "排期", "--json")
        d = json.loads(r.stdout)
        self.assertEqual(d["total"], 2)
        r = self.run_cli("wechat_query.py", "search", "排期", "--from", self.d0, "--json")
        self.assertEqual(json.loads(r.stdout)["total"], 1)

    def test_chat_recent_who_chats(self):
        r = self.run_cli("wechat_query.py", "chat", "张三", "--days", "7", "--json")
        self.assertEqual(json.loads(r.stdout)["total"], 2)
        r = self.run_cli("wechat_query.py", "chat", "李四", "--days", "7", "--json")
        self.assertEqual(json.loads(r.stdout)["total"], 0)
        r = self.run_cli("wechat_query.py", "recent", "7", "--json")
        self.assertEqual(json.loads(r.stdout)["total"], 5)
        r = self.run_cli("wechat_query.py", "who", self.d0, "--json")
        self.assertTrue(json.loads(r.stdout)["speakers"])
        r = self.run_cli("wechat_query.py", "chats", "--json")
        chats = {c["chat_name"]: c for c in json.loads(r.stdout)["chats"]}
        self.assertTrue(chats["项目组"]["is_group"])
        self.assertFalse(chats["张三"]["is_group"])

    def test_query_is_readonly(self):
        before = self.db.read_bytes()
        self.run_cli("wechat_query.py", "stats")
        self.assertEqual(before, self.db.read_bytes())

    def test_missing_db(self):
        r = subprocess.run([sys.executable, str(SCRIPTS / "wechat_query.py"), "--db",
                            str(self.dir / "nope.db"), "stats"], capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("还没有库", r.stderr + r.stdout)

    # ---- 导出 ----
    def test_export_txt(self):
        out = self.dir / "export"
        r = self.run_cli("wechat_export.py", "--out", str(out), "--quiet")
        self.assertEqual(r.returncode, 0, r.stderr)
        s = json.loads((out / "_summary.json").read_text(encoding="utf-8"))
        self.assertEqual(s["chats"], 3)
        self.assertEqual(s["messages"], 6)
        self.assertEqual(s["private_chats"], 2)
        self.assertEqual(s["group_chats"], 1)
        g = (out / "群聊" / "项目组.txt").read_text(encoding="utf-8")
        self.assertIn("今天讨论排期", g)
        self.assertIn("小王", g)
        self.assertTrue((out / "单聊" / "张三.txt").exists())

    def test_export_filters_and_formats(self):
        out = self.dir / "export_private"
        r = self.run_cli("wechat_export.py", "--out", str(out), "--private-only", "--format", "md", "--quiet")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse((out / "群聊").exists())
        self.assertTrue((out / "单聊" / "张三.md").exists())
        out2 = self.dir / "export_json"
        r = self.run_cli("wechat_export.py", "--out", str(out2), "--chat", "项目组",
                         "--from", self.d0, "--format", "json", "--quiet")
        self.assertEqual(r.returncode, 0, r.stderr)
        d = json.loads((out2 / "群聊" / "项目组.json").read_text(encoding="utf-8"))
        self.assertEqual(d["count"], 2)

    # ---- 入库逻辑（用合成的明文库，不需要真实微信） ----
    def test_import_plain(self):
        plain = self.dir / "plain"
        plain.mkdir()
        contact = sqlite3.connect(str(plain / "contact.db"))
        contact.execute("create table contact(username text, nick_name text, remark text)")
        contact.executemany("insert into contact values(?,?,?)",
                            [("g9@chatroom", "测试群", ""), ("u_x", "昵称X", "备注X")])
        contact.commit(); contact.close()

        msg = sqlite3.connect(str(plain / "message_0.db"))
        t_group = "Msg_" + hashlib.md5(b"g9@chatroom").hexdigest()
        t_priv = "Msg_" + hashlib.md5(b"u_x").hexdigest()
        msg.execute("create table Name2Id(user_name text)")
        msg.execute("insert into Name2Id(rowid, user_name) values(1, 'g9@chatroom')")
        msg.execute("insert into Name2Id(rowid, user_name) values(2, 'u_x')")
        for t in (t_group, t_priv):
            msg.execute(f'create table "{t}"(local_id integer, server_id integer, real_sender_id integer, '
                        f'create_time integer, local_type integer, message_content blob)')
        t1 = ts_on(TODAY, 8)
        msg.execute(f'insert into "{t_group}" values(1, 101, 2, ?, 1, ?)', (t1, "wxid_example01:\n大家好".encode()))
        msg.execute(f'insert into "{t_priv}" values(1, 201, 2, ?, 1, ?)', (t1 + 60, "在吗".encode()))
        msg.execute(f'insert into "{t_priv}" values(2, 202, 2, ?, 3, ?)',
                    (t1 + 120, b'<?xml version="1.0"?><msg><img /></msg>'))
        msg.commit(); msg.close()

        out = self.dir / "imported.db"
        disp = wechat_import.load_contacts(plain / "contact.db")
        ins, seen, total = wechat_import.import_plain([plain / "message_0.db"], disp, out, 0, False)
        self.assertEqual((ins, total), (3, 3))
        # 再导一次：去重，不重复插入
        ins2, _, total2 = wechat_import.import_plain([plain / "message_0.db"], disp, out, 0, False)
        self.assertEqual((ins2, total2), (0, 3))
        con = sqlite3.connect(str(out))
        got = {(r[0], r[1], r[2]) for r in con.execute("select chat_name, sender_name, text from messages")}
        kinds = dict(con.execute("select id, is_group from chats"))
        con.close()
        self.assertIn(("测试群", "备注X", "大家好"), got)
        self.assertIn(("备注X", "备注X", "[图片]"), got)
        self.assertEqual(kinds["g9@chatroom"], 1)
        self.assertEqual(kinds["u_x"], 0)

    # ---- 解密核心：合成一个加密页再解开 ----
    def test_decrypt_roundtrip(self):
        try:
            from Crypto.Cipher import AES
        except ImportError:
            self.skipTest("pycryptodome 未安装")
        import wechat_sqlcipher_decrypt as dec
        key = bytes(range(32))
        salt = bytes(range(16, 32))
        enc_key = dec.derive(key, salt)
        plain_body = bytearray(os.urandom(dec.PAGE_SZ - dec.SALT_SZ - dec.RESERVE_SZ))
        iv = os.urandom(16)
        ct = AES.new(enc_key, AES.MODE_CBC, iv).encrypt(bytes(plain_body))
        page = salt + ct + iv + os.urandom(64)
        src = self.dir / "enc.db"
        src.write_bytes(page)
        dst = self.dir / "dec.db"
        self.assertEqual(dec.decrypt(str(src), str(dst), key.hex()), 0)
        out = dst.read_bytes()
        self.assertEqual(out[:16], dec.SQLITE_HDR)
        self.assertEqual(out[16:16 + len(plain_body)], bytes(plain_body))
        # 解密核心只在第 1 页补回文件头，不校验密钥；错的密钥会解出乱码而不是报错
        wrong = self.dir / "wrong.db"
        self.assertEqual(dec.decrypt(str(src), str(wrong), bytes(32).hex()), 0)
        self.assertNotEqual(wrong.read_bytes()[16:], out[16:])
        # 密钥长度不对应当报错
        self.assertEqual(dec.decrypt(str(src), str(wrong), "abcd"), 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
