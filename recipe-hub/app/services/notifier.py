"""管理员订单通知服务。

支持两种通道：
- QQ 官方机器人（q.qq.com）：POST /v2/groups/{group_id}/messages
- 企业微信自建应用：POST /cgi-bin/message/send

由 GitHub Actions 的 notify 任务在独立进程中调用，避免在 Web 请求链路中阻塞。
"""
from __future__ import annotations

import logging
import time
from typing import Any

import requests

from ..config import settings

logger = logging.getLogger("recipe_hub.notifier")

_TIMEOUT = 15


# --------------------------------------------------------------------------- #
# 文本组装
# --------------------------------------------------------------------------- #
def build_order_message(order: Any) -> str:
    """组装一条新订单通知文本。

    order 需具备: id, created_at, user (有 username), items (每项有 recipe_title, quantity)
    """
    lines: list[str] = []
    lines.append("🍳 新订单提醒")
    lines.append(f"订单号：#{order.id}")
    username = getattr(getattr(order, "user", None), "username", None) or "未知用户"
    lines.append(f"下单用户：{username}")
    created = getattr(order, "created_at", None)
    if created is not None:
        try:
            lines.append(f"下单时间：{created.strftime('%Y-%m-%d %H:%M:%S')}")
        except Exception:
            lines.append(f"下单时间：{created}")
    lines.append("菜品清单：")
    total = 0
    for it in getattr(order, "items", []) or []:
        title = getattr(it, "recipe_title", None) or f"菜谱#{getattr(it, 'recipe_id', '?')}"
        qty = getattr(it, "quantity", 1)
        total += qty
        lines.append(f"  · {title} × {qty}")
    lines.append(f"合计：{total} 份")
    lines.append("请到后台 /admin/orders 确认或取消订单。")
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# QQ 官方机器人
# --------------------------------------------------------------------------- #
def _qq_access_token() -> str | None:
    url = f"{settings.QQ_API_BASE}/app/getAppAccessToken"
    try:
        resp = requests.post(
            url,
            json={"appId": settings.QQ_BOT_APPID, "clientSecret": settings.QQ_BOT_SECRET},
            timeout=_TIMEOUT,
        )
        resp.raise_for_status()
        data = resp.json()
        return data.get("access_token")
    except Exception as exc:  # noqa: BLE001
        logger.error("获取 QQ access_token 失败: %s", exc)
        return None


def send_qq(message: str) -> bool:
    """向 QQ 群发送主动消息。

    注意：QQ 群聊主动消息每月仅 4 条（官方限制），本通道只宜做低频提醒。
    """
    if not (settings.QQ_BOT_APPID and settings.QQ_BOT_SECRET and settings.QQ_GROUP_ID):
        logger.warning("QQ 通道未配置完整，跳过发送")
        return False

    token = _qq_access_token()
    if not token:
        return False

    url = f"{settings.QQ_API_BASE}/v2/groups/{settings.QQ_GROUP_ID}/messages"
    # msg_seq 用于同一 msg_id 下的消息去重/排序；用时间戳保证每次唯一
    payload = {
        "content": message,
        "msg_type": 0,
        "msg_id": f"order-{int(time.time() * 1000)}",
        "msg_seq": int(time.time()) % 100000,
    }
    try:
        resp = requests.post(
            url,
            json=payload,
            headers={"Authorization": f"QQBot {token}", "Content-Type": "application/json"},
            timeout=_TIMEOUT,
        )
        if resp.status_code >= 300:
            logger.error("QQ 发送失败 %s: %s", resp.status_code, resp.text)
            return False
        logger.info("QQ 通知发送成功")
        return True
    except Exception as exc:  # noqa: BLE001
        logger.error("QQ 发送异常: %s", exc)
        return False


# --------------------------------------------------------------------------- #
# 企业微信自建应用
# --------------------------------------------------------------------------- #
def _wecom_access_token() -> str | None:
    url = f"{settings.WECOM_API_BASE}/cgi-bin/gettoken"
    params = {"corpid": settings.WECOM_CORP_ID, "corpsecret": settings.WECOM_SECRET}
    try:
        resp = requests.get(url, params=params, timeout=_TIMEOUT)
        resp.raise_for_status()
        data = resp.json()
        if data.get("errcode") != 0:
            logger.error("获取企业微信 token 失败: %s", data)
            return None
        return data.get("access_token")
    except Exception as exc:  # noqa: BLE001
        logger.error("获取企业微信 token 异常: %s", exc)
        return None


def send_wecom(message: str) -> bool:
    """向企业微信应用推送文本消息（管理员个人微信可收到）。"""
    if not (settings.WECOM_CORP_ID and settings.WECOM_SECRET and settings.WECOM_AGENT_ID):
        logger.warning("企业微信通道未配置完整，跳过发送")
        return False

    token = _wecom_access_token()
    if not token:
        return False

    url = f"{settings.WECOM_API_BASE}/cgi-bin/message/send"
    params = {"access_token": token}
    payload = {
        "touser": settings.WECOM_TO_USER,
        "msgtype": "text",
        "agentid": int(settings.WECOM_AGENT_ID),
        "text": {"content": message},
        "safe": 0,
    }
    try:
        resp = requests.post(url, params=params, json=payload, timeout=_TIMEOUT)
        resp.raise_for_status()
        data = resp.json()
        if data.get("errcode") != 0:
            logger.error("企业微信发送失败: %s", data)
            return False
        logger.info("企业微信通知发送成功")
        return True
    except Exception as exc:  # noqa: BLE001
        logger.error("企业微信发送异常: %s", exc)
        return False


# --------------------------------------------------------------------------- #
# 统一入口
# --------------------------------------------------------------------------- #
def send_notification(message: str) -> bool:
    """根据 NOTIFY_CHANNEL 选择通道发送。返回是否发送成功。"""
    channel = (settings.NOTIFY_CHANNEL or "none").lower()
    if channel == "qq":
        return send_qq(message)
    if channel == "wecom":
        return send_wecom(message)
    logger.warning("NOTIFY_CHANNEL=%s，未发送任何通知", channel)
    return False
