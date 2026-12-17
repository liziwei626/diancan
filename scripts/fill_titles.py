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
    ap.add_argument("--start", type=int, default=1)
    args = ap.parse_args()

    items = json.load(open(INDEX, encoding="utf-8"))
    by_id = {x["id"]: x for x in items}
    todo = {k for k, v in by_id.items() if not v.get("title") or v["title"].startswith("菜谱 #")}
    log.info("索引 %d 条，待补标题 %d 条", len(items), len(todo))

    local = threading.local()

    def sess() -> Session:
        if not hasattr(local, "s"):
            local.s = Session()
        return local.s

    def fetch(page: int):
        html = sess().get(f"{BASE}/caipu/new/{page}/", "xiangha", tries=1, timeout=10)
        return page, html

    def persist():
        json.dump(items, open(INDEX, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))

    done_pages = 0
    filled = 0
    pages = range(args.start, args.start + args.pages)
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        for page, html in ex.map(fetch, pages):
            done_pages += 1
            if html:
                for it in extract(html):
                    cur = by_id.get(it["id"])
                    if cur is None or cur["id"] not in todo:
                        continue
                    cur["title"] = it["title"]
                    if it.get("img") and not cur.get("img"):
                        cur["img"] = it["img"]
                    if not cur.get("category") or cur["category"] == "其他":
                        cur["category"] = guess_category(it["title"], [])
                    todo.discard(cur["id"])
                    filled += 1
            if done_pages % 400 == 0:
                persist()
                log.info("进度 %d 页，已补 %d 条，剩余 %d", done_pages, filled, len(todo))

    persist()
    from collections import Counter
    dist = Counter(x.get("category") or "其他" for x in items)
    log.info("完成：处理 %d 页，补全 %d 条，剩余未补 %d 条", done_pages, filled, len(todo))
    log.info("分类分布 Top: %s", dist.most_common(6))
    return 0


if __name__ == "__main__":
    sys.exit(main())