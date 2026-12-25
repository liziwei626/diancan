#!/usr/bin/env python3
"""GitHub-only 后端：把用户请求当 Issue 处理，结果写回仓库（无需任何外部服务器/令牌）。

网页把操作提交成一个 GitHub Issue（固定标题前缀），本脚本由 Actions 在
issues 事件触发时执行：
    读仓库 data/store/*  →  执行  →  写回 data/store/*  →  在 Issue 里回评论并关闭

支持两种输入形式：
    1) 标题指令 + JSON body（网页表单生成，推荐）：
         title: [注册] alice
         body : {"email":"a@b.com","salt":"...","hash":"...","iterations":150000}
         title: [下单] alice
         body : {"items":[{"recipe_id":1,"quantity":2,"recipe_title":"西红柿炒蛋"}]}
         title: [保存搭配] alice
         body : {"title":"周末餐","items":[{"recipe_id":1,"title":"西红柿炒蛋"}]}
    2) 纯标题命令（命令行 / 手动 Issue）：
         [注册] username / email / password
         [注册] username|email|salt|hash[|iterations]
         [登录] username / password
         [下单] username|1:2,3:1
         [确认订单] 订单ID         （仅管理员 GitHub 账号可执行）
         [取消订单] 订单ID         （仅管理员 GitHub 账号可执行）
         [保存搭配] username|标题|1,2,3
         [补全] 菜谱ID

本地调试：
    python scripts/gh_backend.py --command "[注册] alice / a@b.com / 12345678"
    python scripts/gh_backend.py --issue-number 12
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import re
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
DB_JSON = os.path.join(STORE, "db.json")
QUEUE = os.path.join(ROOT, "data", "queue")

API = "https://api.github.com"
TOKEN = os.getenv("GITHUB_TOKEN") or os.getenv("GH_TOKEN") or ""
REPO = os.getenv("GITHUB_REPOSITORY", "")
EVENT_PATH = os.getenv("GITHUB_EVENT_PATH", "")

ADMIN = os.getenv("ADMIN_USERNAME") or "liziwei626"
ITERATIONS = 150000
USERNAME_RE = re.compile(r"^[\w\u4e00-\u9fa5.-]{3,64}$")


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


def _json_obj(text: str) -> dict | None:
    if not text or not text.strip():
        return None
    cand = text.strip()
    # 兼容被 ```json 代码块包起来的 body（用户手动编辑后可能留下围栏）
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cand, re.S)
    if m:
        cand = m.group(1)
    try:
        val = json.loads(cand)
    except Exception:  # noqa: BLE001
        return None
    return val if isinstance(val, dict) else None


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
        if u and str(u.get("email", "")).lower() == name.lower():
            return u
    return None


def ok(msg: str) -> str:
    return "✅ " + msg


def bad(msg: str) -> str:
    return "❌ " + msg


def rebuild_db() -> dict:
    """把 data/store 下的用户/订单/搭配汇总为一份 db.json，供前端一次读取。"""
    db: dict = {"updated_at": now_iso(), "users": {}, "orders": {}, "combos": {}}
    if os.path.isdir(USERS):
        for fn in sorted(os.listdir(USERS)):
            if not fn.endswith(".json"):
                continue
            u = load(os.path.join(USERS, fn), None)
            if u and u.get("username"):
                db["users"][str(u["username"]).lower()] = u
    for key, folder in (("orders", ORDERS), ("combos", COMBOS)):
        if not os.path.isdir(folder):
            continue
        for fn in sorted(os.listdir(folder)):
            if not fn.endswith(".json"):
                continue
            o = load(os.path.join(folder, fn), None)
            if o and o.get("id") is not None:
                db[key][str(o["id"])] = o
    save(DB_JSON, db)
    return db


# --------------------------------------------------------------------------- #
# 命令处理
# --------------------------------------------------------------------------- #
def cmd_register(args: str, body: str = "", actor: str = "") -> str:
    """注册。优先用网页端算好的 salt/hash（明文密码不经过 Issue）。"""
    payload = _json_obj(body)
    iters = ITERATIONS
    if payload and payload.get("salt") and payload.get("hash"):
        uname = args.strip()
        email = str(payload.get("email") or "").strip()
        salt = str(payload["salt"]).strip()
        pwd_hash = str(payload["hash"]).strip()
        try:
            iters = int(payload.get("iterations") or ITERATIONS)
        except (TypeError, ValueError):
            iters = ITERATIONS
    elif "|" in args:
        parts = [p.strip() for p in args.split("|")]
        if len(parts) < 4:
            return bad("格式：[注册] 用户名|邮箱|salt|hash[|iterations]")
        uname, email, salt, pwd_hash = parts[0], parts[1], parts[2], parts[3]
        if len(parts) > 4 and parts[4].isdigit():
            iters = int(parts[4])
    else:
        parts = [p.strip() for p in args.replace("／", "/").split("/")]
        if len(parts) < 3:
            return bad("格式：[注册] 用户名 / 邮箱 / 密码（密码至少 8 位）")
        uname, email, password = parts[0], parts[1], parts[2]
        if len(password) < 8:
            return bad("密码至少 8 位")
        salt = secrets.token_hex(16)
        pwd_hash = pbkdf2(password, salt, iters)

    if not USERNAME_RE.match(uname):
        return bad("用户名需 3~64 位，仅允许中英文、数字与 . _ -")
    if not email:
        email = f"{uname}@users.noreply.github.com"
    if find_user(uname):
        return bad(f"用户名 {uname} 已被占用")
    for fn in os.listdir(USERS) if os.path.isdir(USERS) else []:
        if not fn.endswith(".json"):
            continue
        u = load(os.path.join(USERS, fn), None)
        if u and str(u.get("email", "")).lower() == email.lower():
            return bad(f"邮箱 {email} 已被占用")

    user = {
        "username": uname,
        "email": email,
        "salt": salt,
        "hash": pwd_hash,
        "iterations": iters,
        "role": "admin" if uname.lower() == ADMIN.lower() else "user",
        "github_login": actor or uname,
        "created_at": now_iso(),
    }
    save(user_path(uname), user)
    rebuild_db()
    return ok(f"注册成功：{uname}（角色 {user['role']}）。回到网站用此账号登录即可。")


def cmd_login(args: str) -> str:
    parts = [p.strip() for p in args.replace("／", "/").split("/")]
    if len(parts) < 2:
        return bad("格式：[登录] 用户名 / 密码")
    u = find_user(parts[0])
    if not u or pbkdf2(parts[1], u["salt"], u.get("iterations", ITERATIONS)) != u["hash"]:
        return bad("用户名或密码错误")
    return ok(f"验证通过：{u['username']}（{u.get('role', 'user')}）。")


def _parse_items(spec: str) -> list[dict]:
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


def cmd_order(args: str, body: str = "", actor: str = "") -> str:
    payload = _json_obj(body)
    if payload and isinstance(payload.get("items"), list):
        uname = args.strip()
        items = []
        for it in payload["items"]:
            try:
                rid = int(it.get("recipe_id"))
                qty = max(1, min(99, int(it.get("quantity") or 1)))
            except (TypeError, ValueError):
                continue
            title = it.get("recipe_title") or it.get("title")
            entry = {"recipe_id": rid, "quantity": qty}
            if title:
                entry["recipe_title"] = str(title)
            items.append(entry)
    else:
        parts = args.split("|", 1)
        if len(parts) < 2:
            return bad("格式：[下单] 用户名|菜谱ID:数量,菜谱ID:数量")
        uname, spec = parts[0].strip(), parts[1].strip()
        try:
            items = _parse_items(spec)
        except ValueError:
            return bad("菜品格式错误，应为 1:2,3:1")

    u = find_user(uname)
    if not u:
        return bad(f"用户 {uname} 不存在，请先注册（先提交 [注册] Issue）")
    if actor and u.get("github_login") and actor.lower() != str(u["github_login"]).lower():
        return bad(f"身份不符：{uname} 绑定的 GitHub 账号不是 {actor}，请用注册时的 GitHub 账号提交")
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
    rebuild_db()
    total = sum(i["quantity"] for i in items)
    return ok(f"下单成功，订单号 #{oid}，共 {total} 份。管理员确认后状态会更新。")


def cmd_order_status(args: str, status: str, actor: str = "") -> str:
    if actor and actor.lower() != ADMIN.lower():
        return bad(f"需要管理员权限（仅 {ADMIN} 的 GitHub 账号可执行）")
    oid = args.strip().lstrip("#")
    if not oid.isdigit():
        return bad("格式：[确认订单] 订单号")
    p = os.path.join(ORDERS, f"{oid}.json")
    o = load(p, None)
    if not o:
        return bad(f"订单 #{oid} 不存在")
    o["status"] = status
    o["handled_at"] = now_iso()
    o["handled_by"] = actor or "github-actions"
    save(p, o)
    rebuild_db()
    label = "已确认" if status == "confirmed" else "已取消"
    return ok(f"订单 #{oid} {label}")


def cmd_combo(args: str, body: str = "", actor: str = "") -> str:
    payload = _json_obj(body)
    if payload and payload.get("items"):
        uname = args.strip()
        title = str(payload.get("title") or "我的搭配").strip() or "我的搭配"
        items = []
        for it in payload["items"]:
            try:
                rid = int(it.get("recipe_id"))
            except (TypeError, ValueError):
                continue
            entry = {"recipe_id": rid}
            if it.get("title"):
                entry["title"] = str(it["title"])
            items.append(entry)
    else:
        parts = args.split("|")
        if len(parts) < 3:
            return bad("格式：[保存搭配] 用户名|标题|菜谱ID,菜谱ID")
        uname, title, spec = parts[0].strip(), parts[1].strip() or "我的搭配", parts[2].strip()
        items = [
            {"recipe_id": int(x)}
            for x in spec.replace(" ", ",").split(",")
            if x.strip().isdigit()
        ]

    u = find_user(uname)
    if not u:
        return bad(f"用户 {uname} 不存在")
    if actor and u.get("github_login") and actor.lower() != str(u["github_login"]).lower():
        return bad(f"身份不符：{uname} 绑定的 GitHub 账号不是 {actor}")
    if not items:
        return bad("至少选一道菜")
    cid = int(datetime.now().timestamp() * 1000)
    combo = {
        "id": cid,
        "username": u["username"],
        "title": title,
        "items": items,
        "created_at": now_iso(),
    }
    save(os.path.join(COMBOS, f"{cid}.json"), combo)
    rebuild_db()
    return ok(f"搭配已保存：{title}（#{cid}，{len(items)} 道菜）")


def cmd_queue(args: str) -> str:
    rid = args.strip().lstrip("#")
    if not rid.isdigit():
        return bad("格式：[补全] 菜谱ID")
    save(
        os.path.join(QUEUE, f"{rid}.json"),
        {"id": int(rid), "requested_by": "issue", "created_at": now_iso()},
    )
    return ok(f"已加入补全队列：菜谱 #{rid}，约 15 分钟内自动补全食材与步骤")


def dispatch(text: str, body: str = "", actor: str = "") -> str:
    text = (text or "").strip()
    if not text.startswith("["):
        return bad("未识别的指令。支持：[注册] [下单] [确认订单] [取消订单] [保存搭配] [补全]")
    end = text.find("]")
    if end < 0:
        return bad("指令格式错误：缺少 ]")
    cmd, rest = text[1:end].strip(), text[end + 1:].strip()
    if cmd == "注册":
        return cmd_register(rest, body, actor)
    if cmd == "登录":
        return cmd_login(rest)
    if cmd == "下单":
        return cmd_order(rest, body, actor)
    if cmd == "确认订单":
        return cmd_order_status(rest, "confirmed", actor)
    if cmd == "取消订单":
        return cmd_order_status(rest, "cancelled", actor)
    if cmd == "保存搭配":
        return cmd_combo(rest, body, actor)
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


def handle_issue(number: int, reply_file: str = "") -> str:
    """阶段一：读取 Issue → 执行 → 把回复写到 reply_file（先不评论，等数据提交后再评论）。"""
    issue = gh("GET", f"/issues/{number}")
    if not issue:
        log.error("读取 Issue #%s 失败", number)
        return ""
    title = (issue.get("title") or "").strip()
    # 普通 Issue 不理会，避免误回复
    if not title.startswith("["):
        log.info("Issue #%s 非指令（标题不以 [ 开头），跳过", number)
        return ""
    body = issue.get("body") or ""
    actor = ((issue.get("user") or {}).get("login") or "")
    reply = dispatch(title, body, actor)
    if reply_file:
        with open(reply_file, "w", encoding="utf-8") as f:
            f.write(reply)
    log.info("Issue #%s -> %s", number, reply[:60])
    return reply


def finish_issue(number: int, reply_file: str) -> None:
    """阶段二：数据已提交后，在 Issue 里回评论并（成功时）关闭。"""
    reply = ""
    if reply_file and os.path.exists(reply_file):
        reply = open(reply_file, encoding="utf-8").read().strip()
    if not reply:
        log.warning("Issue #%s 没有回复内容，跳过评论", number)
        return
    gh("POST", f"/issues/{number}/comments", {"body": reply})
    if reply.startswith("✅"):
        gh("PATCH", f"/issues/{number}", {"state": "closed"})
    log.info("Issue #%s 已回复并%s", number, "关闭" if reply.startswith("✅") else "保持打开")


# --------------------------------------------------------------------------- #
# 入口
# --------------------------------------------------------------------------- #
def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--issue-number", type=int)
    ap.add_argument("--reply-file", default="")
    ap.add_argument("--finish-issue", type=int)
    ap.add_argument("--command")
    ap.add_argument("--body", default="")
    ap.add_argument("--actor", default="")
    ap.add_argument("--rebuild-db", action="store_true")
    arg = ap.parse_args()

    if arg.rebuild_db:
        db = rebuild_db()
        print(f"db.json 已重建：用户 {len(db['users'])}，订单 {len(db['orders'])}，搭配 {len(db['combos'])}")
        return 0
    if arg.command:
        print(dispatch(arg.command, arg.body, arg.actor))
        return 0
    if arg.finish_issue:
        finish_issue(arg.finish_issue, arg.reply_file)
        return 0
    if arg.issue_number:
        handle_issue(arg.issue_number, arg.reply_file)
        return 0
    # 事件驱动（Actions issues 事件）
    if EVENT_PATH and os.path.exists(EVENT_PATH):
        ev = load(EVENT_PATH, {})
        if ev.get("issue"):
            handle_issue(ev["issue"]["number"], arg.reply_file)
            return 0
    log.info("无输入，跳过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
