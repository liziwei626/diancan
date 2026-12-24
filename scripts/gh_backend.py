#!/usr/bin/env python3
"""GitHub-only 后端：把用户请求当 Issue 处理，结果写回仓库。

用户无需任何令牌：网页把请求发成一个 GitHub Issue（带固定标题前缀），
本脚本由 Actions 在 issues 事件触发时执行：
    读仓库 data/store/*  →  执行  →  写回 data/store/*  →  在 Issue 里回评论并关闭

命令标题（Issue title 前缀，大小写不敏感）：
    [注册] username / email / password
    [登录] username / password
    [下单] username              （读取该用户购物车？不：下面用 [下单] username|recipeId:qty,recipeId:qty）
    [上下单] username|1:2,3:1
    [确认订单] 订单ID
    [取消订单] 订单ID
    [保存搭配] username|标题|1,2,3
    [取消搭配] 搭配ID
    [补全] 菜谱ID

同时支持 workflow_dispatch（本地/定时）与命令行：
    python scripts/gh_backend.py --issue-number 12
    python scripts/gh_backend.py --command "[注册] alice / a@b.com / 12345678"
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import secrets
import sys
import urllib.request
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("gh_backend")

STORE = os.path.join(ROOT, "data", "store")
USERS = os.path.join(STORE, "users")
ORDERS = os.path.join(STORE, "orders")
COMBOS = os.path.join(STORE, "combos")
QUEUE = os.path.join(ROOT, "data", "queue")

API = "https://api.github.com"
TOKEN = os.getenv("GITHUB_TOKEN") or os.getenv("GH_TOKEN") or ""
REPO = os.getenv("GITHUB_REPOSITORY", "")
EVENT_PATH = os.getenv("GITHUB_EVENT_PATH", "")

ADMIN = os.getenv("ADMIN_USERNAME") or "liziwei626"
ITERATIONS = 150000


# --------------------------------------------------------------------------- #
# 工具
# --------------------------------------------------------------------------- #
def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def pbkdf2(password: str, salt_hex: str, iterations: int = ITERATIONS) -> str:
    return hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), iterations, 32
    ).hex()


def load(path: str, default):
    if not os.path.exists(path):
        return default
    try:
        return json.load(open(path, encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return default


def save(path: str, obj) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")


def user_path(name: str) -> str:
    return os.path.join(USERS, name.lower() + ".json")


def find_user(name: str) -> dict | None:
    p = user_path(name)
    if os.path.exists(p):
        return load(p, None)
    for fn in os.listdir(USERS) if os.path.isdir(USERS) else []:
        if not fn.endswith(".json"):
            continue
        u = load(os.path.join(USERS, fn), None)
        if u and u.get("email") == name:
            return u
    return None


def ok(msg: str) -> str:
    return "✅ " + msg


def bad(msg: str) -> str:
    return "❌ " + msg


# --------------------------------------------------------------------------- #
# 命令处理
# --------------------------------------------------------------------------- #
def cmd_register(args: str) -> str:
    parts = [p.strip() for p in args.replace("／", "/").split("/")]
    if len(parts) < 3:
        return bad("格式：[注册] 用户名 / 邮箱 / 密码（密码至少 8 位）")
    uname, email, password = parts[0], parts[1], parts[2]
    if len(uname) < 3 or len(uname) > 64:
        return bad("用户名长度需 3~64")
    if len(password) < 8:
        return bad("密码至少 8 位")
    if find_user(uname):
        return bad(f"用户名 {uname} 已被占用")
    salt = secrets.token_hex(16)
    user = {
        "username": uname,
        "email": email,
        "salt": salt,
        "hash": pbkdf2(password, salt),
        "iterations": ITERATIONS,
        "role": "admin" if uname.lower() == ADMIN.lower() else "user",
        "created_at": now_iso(),
    }
    save(user_path(uname), user)
    return ok(f"注册成功：{uname}（角色 {user['role']}）。现在可以在网页用此账号登录。")


def cmd_login(args: str) -> str:
    parts = [p.strip() for p in args.replace("／", "/").split("/")]
    if len(parts) < 2:
        return bad("格式：[登录] 用户名 / 密码")
    u = find_user(parts[0])
    if not u or pbkdf2(parts[1], u["salt"], u.get("iterations", ITERATIONS)) != u["hash"]:
        return bad("用户名或密码错误")
    return ok(f"验证通过：{u['username']}（{u.get('role', 'user')}）。密码正确，可登录。")


def _order_items(spec: str) -> list[dict]:
    items = []
    for chunk in spec.split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        if ":" in chunk:
            rid, qty = chunk.split(":", 1)
        else:
            rid, qty = chunk, "1"
        items.append({"recipe_id": int(rid), "quantity": max(1, min(99, int(qty)))})

    return items


def cmd_order(args: str) -> str:
    parts = args.split("|", 1)
    if len(parts) < 2:
        return bad("格式：[下单] 用户名|菜谱ID:数量,菜谱ID:数量")
    uname, spec = parts[0].strip(), parts[1].strip()
    u = find_user(uname)
    if not u:
        return bad(f"用户 {uname} 不存在，请先注册")
    try:
        items = _order_items(spec)
    except ValueError:
        return bad("菜品格式错误，应为 1:2,3:1")
    if not items:
        return bad("至少点一道菜")
    oid = int(datetime.now().timestamp() * 1000)
    order = {
        "id": oid,
        "username": u["username"],
        "status": "pending",
        "created_at": now_iso(),
        "notified_at": None,
        "items": items,
    }
    save(os.path.join(ORDERS, f"{oid}.json"), order)
    return ok(f"下单成功，订单号 #{oid}，共 {sum(i['quantity'] for i in items)} 份。管理员会在后台确认。")


def cmd_order_status(args: str, status: str) -> str:
    oid = args.strip().lstrip("#")
    if not oid.isdigit():
        return bad("格式：[确认订单] 订单号")
    p = os.path.join(ORDERS, f"{oid}.json")
    o = load(p, None)
    if not o:
        return bad(f"订单 #{oid} 不存在")
    o["status"] = status
    o["handled_at"] = now_iso()
    o["handled_by"] = "github-actions"
    save(p, o)
    return ok(f"订单 #{oid} 已标记为 {status}")


def cmd_combo(args: str) -> str:
    parts = args.split("|")
    if len(parts) < 3:
        return bad("格式：[保存搭配] 用户名|标题|菜谱ID,菜谱ID")
    uname, title, spec = parts[0].strip(), parts[1].strip() or "我的搭配", parts[2].strip()
    u = find_user(uname)
    if not u:
        return bad(f"用户 {uname} 不存在")
    ids = [int(x) for x in spec.replace(" ", ",").split(",") if x.strip().isdigit()]
    if not ids:
        return bad("至少选一道菜")
    cid = int(datetime.now().timestamp() * 1000)
    combo = {
        "id": cid,
        "username": u["username"],
        "title": title,
        "items": [{"recipe_id": i} for i in ids],
        "created_at": now_iso(),
    }
    save(os.path.join(COMBOS, f"{cid}.json"), combo)
    return ok(f"搭配已保存：{title}（#{cid}，{len(ids)} 道菜）")


def cmd_queue(args: str) -> str:
    rid = args.strip().lstrip("#")
    if not rid.isdigit():
        return bad("格式：[补全] 菜谱ID")
    save(os.path.join(QUEUE, f"{rid}.json"),
         {"id": int(rid), "requested_by": "issue", "created_at": now_iso()})
    return ok(f"已加入补全队列：菜谱 #{rid}，约 15 分钟内自动补全详情")


def dispatch(text: str) -> str:
    text = (text or "").strip()
    if not text.startswith("["):
        return bad("未识别的指令。支持：[注册] [登录] [下单] [确认订单] [取消订单] [保存搭配] [补全]")
    end = text.find("]")
    if end < 0:
        return bad("指令格式错误：缺少 ]")
    cmd, rest = text[1:end].strip(), text[end + 1:].strip()
    if cmd == "注册":
        return cmd_register(rest)
    if cmd == "登录":
        return cmd_login(rest)
    if cmd == "下单":
        return cmd_order(rest)
    if cmd == "确认订单":
        return cmd_order_status(rest, "confirmed")
    if cmd == "取消订单":
        return cmd_order_status(rest, "cancelled")
    if cmd == "保存搭配":
        return cmd_combo(rest)
    if cmd == "补全":
        return cmd_queue(rest)
    return bad(f"未知指令：{cmd}")


# --------------------------------------------------------------------------- #
# GitHub Issue 交互
# --------------------------------------------------------------------------- #
def gh(method: str, path: str, payload: dict | None = None):
    if not (TOKEN and REPO):
        return None
    req = urllib.request.Request(
        f"{API}/repos/{REPO}{path}",
        method=method,
        data=json.dumps(payload).encode() if payload is not None else None,
        headers={
            "Authorization": f"Bearer {TOKEN}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode() or "{}")
    except Exception as exc:  # noqa: BLE001
        log.warning("GitHub API %s %s 失败: %s", method, path, exc)
        return None


def handle_issue(number: int) -> str:
    issue = gh("GET", f"/issues/{number}")
    if not issue:
        log.error("读取 Issue #%s 失败", number)
        return ""
    title = issue.get("title", "")
    reply = dispatch(title)
    gh("POST", f"/issues/{number}/comments", {"body": reply})
    if reply.startswith("✅"):
        gh("PATCH", f"/issues/{number}", {"state": "closed"})
    log.info("Issue #%s -> %s", number, reply[:60])
    return reply


# --------------------------------------------------------------------------- #
# 入口
# --------------------------------------------------------------------------- #
def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--issue-number", type=int)
    ap.add_argument("--command")
    arg = ap.parse_args()

    if arg.command:
        print(dispatch(arg.command))
        return 0
    if arg.issue_number:
        handle_issue(arg.issue_number)
        return 0
    # 事件驱动（Actions issues 事件）
    if EVENT_PATH and os.path.exists(EVENT_PATH):
        ev = load(EVENT_PATH, {})
        if ev.get("issue"):
            handle_issue(ev["issue"]["number"])
            return 0
    log.info("无输入，跳过")
    return 0


if __name__ == "__main__":
    sys.exit(main())