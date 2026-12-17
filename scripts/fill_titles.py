#!/usr/bin/env python3
"""为仅含 ID 的索引条目批量补标题 / 封面 / 分类（不抓详情）。

来源：香哈「最新菜谱」分页 https://www.xiangha.cn/caipu/new/{page}/
每页 24 条，1 次请求即可拿到 24 条的标题、封面、链接。

用法：
    python scripts/fill_titles.py --pages 8000 --workers 12
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urljoin, urlparse
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import logging  # noqa: E402

from bs4 import BeautifulSoup  # noqa: E402

from scripts.scrape_recipes import Session, guess_category  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("titles")

INDEX = os.path.join(ROOT, "data", "index.json")
TITLES = os.path.join(ROOT, "data", "titles.json")
STATE = os.path.join(ROOT, "data", "index", "backfill_state.json")
BASE = "https://www.xiangha.cn"


def extract(html: str) -> list[dict]:
    soup = BeautifulSoup(html, "lxml")
    out, seen = [], set()
    for a in soup.find_all("a", href=True):
        full = urljoin(BASE + "/", a["href"])
        m = re.search(r"/caipu/(\d+)\.html$", urlparse(full).path)
        if not m or full in seen:
            continue
        seen.add(full)
        title = (a.get("title") or a.get_text(" ", strip=True) or "").strip()
        title = re.sub(r"(的做法|做法|_香哈网|_香哈)$", "", title).strip()
        if not title or len(title) > 60:
            continue
        img = None
        im = a.find("img")
        if im is not None:
            img = im.get("data-src") or im.get("src")
            if img:
                img = urljoin(BASE + "/", img)
        out.append({"id": int(m.group(1)), "title": title, "img": img})
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pages", type=int, default=8000)
    ap.add_argument("--workers", type=int, default=12)
    ap.add_argument("--start", type=int, default=0, help="起始页（0 = 读取 backfill_state.json）")
    args = ap.parse_args()

    items = json.load(open(INDEX, encoding="utf-8"))
    by_id = {x["id"]: x for x in items}
    titles = {}
    if os.path.exists(TITLES):
        try:
            titles = json.load(open(TITLES, encoding="utf-8"))
        except Exception:  # noqa: BLE001
            titles = {}
    state = {}
    if os.path.exists(STATE):
        try:
            state = json.load(open(STATE, encoding="utf-8"))
        except Exception:  # noqa: BLE001
            state = {}
    start = args.start or int(state.get("next_page") or 1)
    todo = {
        k for k, v in by_id.items()
        if (not v.get("title") or v["title"].startswith("菜谱 #")) and str(k) not in titles
    }
    log.info("索引 %d 条，待补标题 %d 条，从第 %d 页开始", len(items), len(todo), start)

    local = threading.local()

    def sess() -> Session:
        if not hasattr(local, "s"):
            local.s = Session()
        return local.s

    def fetch(page: int):
        html = sess().get(f"{BASE}/caipu/new/{page}/", "xiangha", tries=1, timeout=10)
        return page, html

    def persist(next_page: int):
        json.dump(titles, open(TITLES, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
        os.makedirs(os.path.dirname(STATE), exist_ok=True)
        json.dump(
            {"next_page": next_page, "updated": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())},
            open(STATE, "w", encoding="utf-8"),
        )

    done_pages = 0
    filled = 0
    pages = range(start, start + args.pages)
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        for page, html in ex.map(fetch, pages):
            done_pages += 1
            if html:
                for it in extract(html):
                    if it["id"] not in todo:
                        continue
                    titles[str(it["id"])] = {
                        "t": it["title"],
                        "m": it["img"],
                        "c": guess_category(it["title"], []),
                    }
                    todo.discard(it["id"])
                    filled += 1
            if done_pages % 200 == 0:
                persist(start + done_pages)
                log.info("进度 %d 页（下一页 %d），已补 %d 条，剩余 %d",
                         done_pages, start + done_pages, filled, len(todo))

    persist(start + done_pages)
    log.info("完成：处理 %d 页，补全 %d 条，剩余 %d；下次从第 %d 页继续",
             done_pages, filled, len(todo), start + done_pages)
    return 0


if __name__ == "__main__":
    sys.exit(main())