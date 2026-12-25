#!/usr/bin/env python3
"""GitHub Actions 定时任务：轮询 data/store/orders/*.json 新订单并推送给管理员（QQ / 企业微信）。

纯文件模式（无任何外部服务器）：
    1. 读 data/store/orders/*.json 中 status=pending 且 notified_at 为空的订单
    2. 组装文本，按 NOTIFY_CHANNEL（qq|wecom）推送
    3. 成功的写回 notified_at，供后续 commit（幂等去重）

用法：
    python scripts/notify_new_orders.py
    python scripts/notify_new_orders.py --dry-run
    python scripts/notify_new_orders.py --mark-notified   # 仅把 pending 订单标记为已通知
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import requests  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("recipe_hub.notify")

ORDERS = os.path.join(ROOT, "data", "store", "orders")
DB_JSON = os.path.join(ROOT, "data", "store", "db.json")
_TIMEOUT = 15


def _env(name: str, default: str = "") -> str:
    return (os.getenv(name) or default).strip()


# ---------------------------- 消息 ---------------------------- #
def build_message(o: dict) -> str:
    lines = ["🍳 新订单提醒", f"订单号：#{o['id']}", f"下单用户：{o.get('username') or '未知用户'}"]
    created = o.get("created_at")
    if created:
        lines.append(f"下单时间：{str(created)[:19].replace('T', ' ')}")
    lines.append("菜品清单：")
    total = 0
    for it in o.get("items", []):
        qty = it.get("quantity", 1)
        total += qty
        title = it.get("recipe_title") or it.get("title") or f"菜谱#{it.get('recipe_id')}"
        lines.append(f"  · {title} × {qty}")
    lines.append(f"合计：{total} 份")
    lines.append("请到 GitHub 仓库提交 [确认订单] 或 [取消订单] Issue 处理。")
    return "\n".join(lines)


# ---------------------------- QQ 官方机器人 ---------------------------- #
def send_qq(message: str) -> bool:
    appid, secret, group = _env("QQ_BOT_APPID"), _env("QQ_BOT_SECRET"), _env("QQ_GROUP_ID")
    if not (appid and secret and group):
        logger.warning("QQ 通道未配置完整，跳过发送")
        return False
    base = _env("QQ_API_BASE", "https://bots.qq.com")
    try:
        r = requests.post(
            f"{base}/app/getAppAccessToken",
            json={"appId": appid, "clientSecret": secret},
            timeout=_TIMEOUT,
        )
        r.raise_for_status()
        token = r.json().get("access_token")
        if not token:
            logger.error("获取 QQ access_token 失败")
            return False
        resp = requests.post(
            f"{base}/v2/groups/{group}/messages",
            json={
                "content": message,
                "msg_type": 0,
                "msg_id": f"order-{int(time.time() * 1000)}",
                "msg_seq": int(time.time()) % 100000,
            },
            headers={"Authorization": f"QQBot {token}", "Content-Type": "application/json"},
            timeout=_TIMEOUT,
        )
        if resp.status_code >= 300:
            logger.error("QQ 发送失败 %s: %s", resp.status_code, resp.text[:200])
            return False
        logger.info("QQ 通知发送成功")
        return True
    except Exception as exc:  # noqa: BLE001
        logger.error("QQ 发送异常: %s", exc)
        return False


# ---------------------------- 企业微信自建应用 ---------------------------- #
def send_wecom(message: str) -> bool:
    corp, secret, agent = _env("WECOM_CORP_ID"), _env("WECOM_SECRET"), _env("WECOM_AGENT_ID")
    if not (corp and secret and agent):
        logger.warning("企业微信通道未配置完整，跳过发送")
        return False
    base = _env("WECOM_API_BASE", "https://qyapi.weixin.qq.com")
    try:
        r = requests.get(
            f"{base}/cgi-bin/gettoken",
            params={"corpid": corp, "corpsecret": secret},
            timeout=_TIMEOUT,
        )
        r.raise_for_status()
        data = r.json()
        if data.get("errcode") != 0:
            logger.error("获取企业微信 token 失败: %s", data)
            return False
        token = data["access_token"]
        resp = requests.post(
            f"{base}/cgi-bin/message/send",
            params={"access_token": token},
            json={
                "touser": _env("WECOM_TO_USER", "@all"),
                "msgtype": "text",
                "agentid": int(agent),
                "text": {"content": message},
                "safe": 0,
            },
            timeout=_TIMEOUT,
        )
        resp.raise_for_status()
        data2 = resp.json()
        if data2.get("errcode") != 0:
            logger.error("企业微信发送失败: %s", data2)
            return False
        logger.info("企业微信通知发送成功")
        return True
    except Exception as exc:  # noqa: BLE001
        logger.error("企业微信发送异常: %s", exc)
        return False


def send_notification(message: str) -> bool:
    channel = _env("NOTIFY_CHANNEL", "none").lower()
    if channel == "qq":
        return send_qq(message)
    if channel == "wecom":
        return send_wecom(message)
    logger.warning("NOTIFY_CHANNEL=%s，未发送任何通知", channel or "none")
    return False


# ---------------------------- 订单读写 ---------------------------- #
def load_orders() -> list[tuple[str, dict]]:
    if not os.path.isdir(ORDERS):
        return []
    out = []
    for fn in sorted(os.listdir(ORDERS)):
        if not fn.endswith(".json"):
            continue
        p = os.path.join(ORDERS, fn)
        try:
            out.append((p, json.load(open(p, encoding="utf-8"))))
        except Exception:  # noqa: BLE001
            continue
    return out


def save_order(path: str, o: dict) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(o, f, ensure_ascii=False, indent=2)
        f.write("\n")


def rebuild_db() -> None:
    """同步聚合文件 data/store/db.json，供网页直读。"""
    db: dict = {"updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "users": {}, "orders": {}, "combos": {}}
    users = os.path.join(ROOT, "data", "store", "users")
    combos = os.path.join(ROOT, "data", "store", "combos")
    if os.path.isdir(users):
        for fn in sorted(os.listdir(users)):
            if fn.endswith(".json"):
                try:
                    u = json.load(open(os.path.join(users, fn), encoding="utf-8"))
                    if u.get("username"):
                        db["users"][str(u["username"]).lower()] = u
                except Exception:  # noqa: BLE001
                    pass
    for path, o in load_orders():
        if o.get("id") is not None:
            db["orders"][str(o["id"])] = o
    if os.path.isdir(combos):
        for fn in sorted(os.listdir(combos)):
            if fn.endswith(".json"):
                try:
                    c = json.load(open(os.path.join(combos, fn), encoding="utf-8"))
                    if c.get("id") is not None:
                        db["combos"][str(c["id"])] = c
                except Exception:  # noqa: BLE001
                    pass
    with open(DB_JSON, "w", encoding="utf-8") as f:
        json.dump(db, f, ensure_ascii=False, indent=2)
        f.write("\n")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="只打印，不发送、不写文件")
    ap.add_argument("--mark-notified", action="store_true", help="不发送，只把 pending 订单标记为已通知")
    args = ap.parse_args()

    pending = [
        (p, o) for p, o in load_orders()
        if o.get("status") == "pending" and not o.get("notified_at")
    ]
    if not pending:
        logger.info("没有需要通知的新订单")
        return 0
    logger.info("发现 %s 个待通知订单", len(pending))

    if args.dry_run:
        for _, o in pending:
            print("----")
            print(build_message(o))
        return 0

    sent = failed = 0
    for path, o in pending:
        if args.mark_notified:
            ok = True
        else:
            ok = send_notification(build_message(o))
        if ok:
            o["notified_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
            save_order(path, o)
            sent += 1
        else:
            failed += 1
            logger.warning("订单 #%s 通知失败，下次重试", o.get("id"))
    if sent:
        rebuild_db()
    logger.info("本次完成：成功 %s，失败 %s", sent, failed)
    return 0 if failed == 0 else 2


if __name__ == "__main__":
    sys.exit(main())
