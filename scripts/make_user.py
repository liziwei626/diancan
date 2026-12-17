#!/usr/bin/env python3
"""在 data/store/users/ 生成或覆盖一个用户文件（PBKDF2 哈希，与前端算法一致）。

前端 github-store.js 使用：
    PBKDF2-SHA256, iterations=150000, salt=16 bytes, keylen=32, hex 编码

用法：
    python scripts/make_user.py --username liziwei626 --password diancan2026 --role admin
    python scripts/make_user.py --username alice --password secret123 --email a@b.com
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import secrets
import sys
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
USERS_DIR = os.path.join(ROOT, "data", "store", "users")
ORDERS_DIR = os.path.join(ROOT, "data", "store", "orders")
ITERATIONS = 150000


def make_user(username: str, password: str, email: str | None, role: str) -> dict:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), ITERATIONS, 32)
    return {
        "username": username,
        "email": email or f"{username}@example.com",
        "salt": salt,
        "hash": dk.hex(),
        "iterations": ITERATIONS,
        "role": role,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }


def main() -> int:
    p = argparse.ArgumentParser(description="生成/覆盖用户文件")
    p.add_argument("--username", required=True)
    p.add_argument("--password", required=True)
    p.add_argument("--email", default=None)
    p.add_argument("--role", default="user", choices=["user", "admin"])
    args = p.parse_args()

    if len(args.password) < 8:
        print("密码至少 8 位", file=sys.stderr)
        return 1

    os.makedirs(USERS_DIR, exist_ok=True)
    os.makedirs(ORDERS_DIR, exist_ok=True)
    with open(os.path.join(ORDERS_DIR, ".gitkeep"), "w") as f:
        f.write("")

    user = make_user(args.username, args.password, args.email, args.role)
    path = os.path.join(USERS_DIR, args.username.lower() + ".json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(user, f, ensure_ascii=False, indent=2)
        f.write("\n")

    print(f"已写入 {path}")
    print(f"  用户名: {user['username']}  角色: {user['role']}  邮箱: {user['email']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())