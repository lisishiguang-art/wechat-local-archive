#!/usr/bin/env python3
"""微信 4.x 本机数据库解密（SQLCipher 4 / WCDB）。

用法：
    python3 wechat_sqlcipher_decrypt.py <64位hex主钥> <源.db> <目标.db>

事实（2026-11-18 用「旧明文库」逐字节对照验过）：
  · 库文件前 16 字节是盐（salt）
  · 加密钥匙 = PBKDF2-HMAC-SHA512(主钥, 盐, 256000) → 32 字节
  · 每页 AES-256-CBC；页尾 80 字节 = IV(16) + HMAC-SHA512(64)；可用页 4016
  · 第 1 页数据从第 16 字节开始，解密后要补回 "SQLite format 3\\0"

为什么放仓库里：老的解密脚本在 /tmp，重启就没了（2026-11-18 实测被清，
微信入库因此断在 11-13）。只读源库，不碰微信目录。
"""
from __future__ import annotations

import hashlib
import os
import sys

from Crypto.Cipher import AES

PAGE_SZ = 4096
KEY_SZ = 32
SALT_SZ = 16
IV_SZ = 16
RESERVE_SZ = 80
KDF_ITER = 256000
SQLITE_HDR = b"SQLite format 3\x00"


def derive(enc_key: bytes, salt: bytes) -> bytes:
    return hashlib.pbkdf2_hmac("sha512", enc_key, salt, KDF_ITER, dklen=KEY_SZ)


def decrypt_page(enc_key: bytes, page: bytes, pgno: int) -> bytes:
    iv = page[PAGE_SZ - RESERVE_SZ: PAGE_SZ - RESERVE_SZ + IV_SZ]
    cipher = AES.new(enc_key, AES.MODE_CBC, iv)
    body = page[SALT_SZ: PAGE_SZ - RESERVE_SZ] if pgno == 1 else page[: PAGE_SZ - RESERVE_SZ]
    out = cipher.decrypt(body)
    if pgno == 1:
        return SQLITE_HDR + out + b"\x00" * RESERVE_SZ
    return out + b"\x00" * RESERVE_SZ


def decrypt(src: str, dst: str, key_hex: str) -> int:
    master = bytes.fromhex(key_hex.strip())
    if len(master) != KEY_SZ:
        print("KEY_BAD 主钥不是 32 字节", file=sys.stderr)
        return 2
    size = os.path.getsize(src)
    with open(src, "rb") as f:
        page1 = f.read(PAGE_SZ)
    if len(page1) < PAGE_SZ:
        print(f"SRC_TOO_SMALL {src}", file=sys.stderr)
        return 2
    enc_key = derive(master, page1[:SALT_SZ])
    head = decrypt_page(enc_key, page1, 1)
    if head[:16] != SQLITE_HDR:
        print(f"DECRYPT_FAIL {src}（主钥对不上这个库）", file=sys.stderr)
        return 3
    total = size // PAGE_SZ
    tmp = dst + ".part"
    os.makedirs(os.path.dirname(dst) or ".", exist_ok=True)
    with open(src, "rb") as fin, open(tmp, "wb") as fout:
        for pgno in range(1, total + 1):
            page = fin.read(PAGE_SZ)
            if len(page) < PAGE_SZ:
                break
            fout.write(decrypt_page(enc_key, page, pgno))
    os.replace(tmp, dst)
    os.chmod(dst, 0o600)
    return 0


def main() -> int:
    if len(sys.argv) == 2 and sys.argv[1] in ("-h", "--help"):
        print("用法: wechat_sqlcipher_decrypt.py <64位hex主钥> <src.db> <dst.db>")
        return 0
    if len(sys.argv) != 4:
        print("用法: wechat_sqlcipher_decrypt.py <key> <src.db> <dst.db>", file=sys.stderr)
        return 2
    return decrypt(sys.argv[2], sys.argv[3], sys.argv[1])


if __name__ == "__main__":
    sys.exit(main())
