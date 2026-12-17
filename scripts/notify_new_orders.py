#!/usr/bin/env python3
"""订单通知任务（GitHub Actions 定时运行）。

数据源：data/store/orders/*.json（由前端 JS 通过 GitHub Contents API 写入）
流程：
    1. 扫描 status == "pending" 且 notified_at 为空的订单
    2. 组装文本，通过 QQ 机器人 / 企业微信推送给管理员
    3. 成功后把 notified_at 写回订单文件

幂等：notified_at 去重，重复运行不会重复推送。

用法：
    python scripts/notify_new_orders.py                # 发送并回写
    python scripts/notify_new_orders.py --dry-run      # 只打印，不发送不回写
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import sys
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import logging  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("notify")

ORDERS_DIR = os.path.join(ROOT, "data", "store", "orders")

# 通知通道配置（环境变量）
CHANNEL = (os.getenv("NOTIFY_CHANNEL") or "none").strip().lower()
QQ_APPID = os.getenv("QQ_BOT_APPID") or ""
QQ_SECRET = os.getenv("QQ_BOT_SECRET") or ""
QQ_GROUP = os.getenv("QQ_GROUP_ID") or ""
WECOM_CORP = os.getenv("WECOM_CORP_ID") or ""
WECOM_AGENT = os.getenv("WECOM_AGENT_ID") or ""
WECOM_SECRET = os.getenv("WECOM_SECRET") or ""
WECOM_TO = os.getenv("WECOM_TO_USER") or "@all"


def load_orders() -> list[dict]:
    out = []
    for path in sorted(glob.glob(os.path.join(ORDERS_DIR, "*.json"))):
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            data["__path"] = path
            out.append(data)
        except Exception as exc:  # noqa: BLE001
            log.warning("跳过无法解析的订单文件 %s: %s", path, exc)
    return out


def build_text(order: dict) -> str:
    lines = [
        "🍳 新订单提醒",
        f"订单号：#{order.get('id')}",
        f"下单用户：{order.get('username') or '未知'}",
    ]
    created = order.get("created_at")
    if created:
        try:
            dt = datetime.fromisoformat(created.replace("Z", "+00:00"))
            lines.append(f"下单时间：{dt.astimezone().strftime('%Y-%m-%d %H:%M:%S')}")
        except Exception:  # noqa: BLE001
            lines.append(f"下单时间：{created}")
    lines.append("菜品清单：")
    total = 0
    for it in order.get("items") or []:
        title = it.get("recipe_title") or f"菜谱#{it.get('recipe_id')}"
        qty = it.get("quantity", 1)
        total += qty
        lines.append(f"  · {title} × {qty}")
    lines.append(f"合计：{total} 份")
    lines.append("请到 /admin/orders 确认或取消订单。")
    return "\n".join(lines)


def send_qq(text: str) -> bool:
    if not (QQ_APPID and QQ_SECRET and QQ_GROUP):
        log.warning("QQ 通道未配置，跳过")
        return False
    import requests

    try:
        r = requests.post(
            "https://bots.qq.com/app/getAppAccessToken",
            json={"appId": QQ_APPID, "clientSecret": QQ_SECRET},
            timeout=15,
        )
        r.raise_for_status()
        token = r.json().get("access_token")
        if not token:
            log.error("QQ token 获取失败: %s", r.text)
            return False
        import time as _t

        r2 = requests.post(
            f"https://bots.qq.com/v2/groups/{QQ_GROUP}/messages",
            headers={"Authorization": f"QQBot {token}", "Content-Type": "application/json"},
            json={
                "content": text,
                "msg_type": 0,
                "msg_id": f"order-{int(_t.time() * 1000)}",
                "msg_seq": int(_t.time()) % 100000,
            },
            timeout=15,
        )
        if r2.status_code >= 300:
            log.error("QQ 发送失败 %s: %s", r2.status_code, r2.text)
            return False
        log.info("QQ 通知已发送")
        return True
    except Exception as exc:  # noqa: BLE001
        log.error("QQ 发送异常: %s", exc)
        return False


def send_wecom(text: str) -> bool:
    if not (WECOM_CORP and WECOM_AGENT and WECOM_SECRET):
        log.warning("企业微信通道未配置，跳过")
        return False
    import requests

    try:
        r = requests.get(
            "https://qyapi.weixin.qq.com/cgi-bin/gettoken",
            params={"corpid": WECOM_CORP, "corpsecret": WECOM_SECRET},
            timeout=15,
        )
        r.raise_for_status()
        data = r.json()
        if data.get("errcode") != 0:
            log.error("企业微信 token 失败: %s", data)
            return False
        token = data["access_token"]
        r2 = requests.post(
            "https://qyapi.weixin.qq.com/cgi-bin/message/send",
            params={"access_token": token},
            json={
                "touser": WECOM_TO,
                "msgtype": "text",
                "agentid": int(WECOM_AGENT),
                "text": {"content": text},
                "safe": 0,
            },
            timeout=15,
        )
        r2.raise_for_status()
        d2 = r2.json()
        if d2.get("errcode") != 0:
            log.error("企业微信发送失败: %s", d2)
            return False
        log.info("企业微信通知已发送")
        return True
    except Exception as exc:  # noqa: BLE001
        log.error("企业微信发送异常: %s", exc)
        return False


def notify(text: str) -> bool:
    if CHANNEL == "qq":
        return send_qq(text)
    if CHANNEL == "wecom":
        return send_wecom(text)
    log.warning("NOTIFY_CHANNEL=%s，未发送", CHANNEL)
    return False


def main() -> int:
    p = argparse.ArgumentParser(description="订单通知")
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args()

    orders = load_orders()
    pending = [o for o in orders if o.get("status") == "pending" and not o.get("notified_at")]
    log.info("订单总数 %d，待通知 %d", len(orders), len(pending))
    if not pending:
        return 0

    sent = failed = 0
    for o in pending:
        text = build_text(o)
        if args.dry_run:
            log.info("[dry-run] 订单 #%s\n%s\n---", o.get("id"), text)
            continue
        if notify(text):
            o["notified_at"] = datetime.now(timezone.utc).isoformat()
            o.pop("__path", None)
            with open(o["__path"], "w", encoding="utf-8") as f:
                json.dump(o, f, ensure_ascii=False, indent=2)
                f.write("\n")
            sent += 1
            log.info("订单 #%s 已通知并回写", o.get("id"))
        else:
            failed += 1
            log.warning("订单 #%s 通知失败，保持待通知", o.get("id"))

    log.info("完成：成功 %d，失败 %d", sent, failed)
    return 0 if failed == 0 else 2


if __name__ == "__main__":
    sys.exit(main())