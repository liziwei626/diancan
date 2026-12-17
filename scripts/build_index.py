#!/usr/bin/env python3
"""阶段一：轻量索引。

只抓分类列表页 / 最新菜谱页，提取 菜谱ID、标题、封面、分类、详情链接，
不抓详情（食材与步骤按需补齐）。请求量 = 列表页数量，极小。

产出：data/index.json
    [{id, title, source, category, source_url, image_url, has_detail}, ...]

用法：
    python scripts/build_index.py --pages 12 --new-pages 300
    python scripts/build_index.py --pages 0 --new-pages 200     # 只翻最新
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urljoin, urlparse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import logging  # noqa: E402

from bs4 import BeautifulSoup  # noqa: E402

from scripts.scrape_recipes import XIANGHA_CATEGORIES, guess_category  # noqa: E402
from scripts.scrape_recipes import Session  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("index")

INDEX = os.path.join(ROOT, "data", "index.json")
LEGACY = os.path.join(ROOT, "data", "recipes.json")


def load_index() -> list[dict]:
    if os.path.exists(INDEX):
        try:
            d = json.load(open(INDEX, encoding="utf-8"))
            return d if isinstance(d, list) else []
        except Exception:  # noqa: BLE001
            pass
    # 首次：把已抓好的全量菜谱迁入索引（has_detail=true）
    if os.path.exists(LEGACY):
        try:
            d = json.load(open(LEGACY, encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return []
        return [
            {
                "id": x["id"],
                "title": x["title"],
                "source": x.get("source", "xiangha"),
                "category": x.get("category") or "其他",
                "source_url": x.get("source_url"),
                "image_url": x.get("image_url"),
                "has_detail": bool(x.get("ingredients") and x.get("steps")),
                "ingredients": x.get("ingredients"),
                "steps": x.get("steps"),
                "description": x.get("description"),
            }
            for x in d
        ]
    return []


def page_jobs(pages: int, new_pages: int) -> list[tuple[str, str]]:
    jobs = []
    for slug, name in XIANGHA_CATEGORIES.items():
        for p in range(1, max(0, pages) + 1):
            url = f"https://www.xiangha.cn/caipu/{slug}/" if p == 1 else f"https://www.xiangha.cn/caipu/{slug}/{p}/"
            jobs.append((url, name))
    for p in range(1, max(0, new_pages) + 1):
        jobs.append((f"https://www.xiangha.cn/caipu/new/{p}/", ""))
    return jobs


def extract(html: str, base: str) -> list[dict]:
    soup = BeautifulSoup(html, "lxml")
    out = []
    seen = set()
    for a in soup.find_all("a", href=True):
        full = urljoin(base, a["href"])
        m = re.search(r"/caipu/(\d+)\.html$", urlparse(full).path)
        if not m or full in seen:
            continue
        seen.add(full)
        title = (a.get("title") or a.get_text(" ", strip=True) or "").strip()
        # 标题清洗：去掉“的做法”“_香哈”等后缀
        title = re.sub(r"(的做法|做法|_香哈网|_香哈)$", "", title).strip()
        if not title or len(title) > 60:
            continue
        img = None
        im = a.find("img")
        if im is not None:
            img = im.get("data-src") or im.get("src")
            if img:
                img = urljoin(base, img)
        out.append({"id": int(m.group(1)), "title": title, "source_url": full, "image_url": img})
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pages", type=int, default=10, help="每个分类翻页数")
    ap.add_argument("--new-pages", type=int, default=200, dest="new_pages", help="最新菜谱翻页数")
    ap.add_argument("--workers", type=int, default=8)
    args = ap.parse_args()

    idx = load_index()
    by_id = {x["id"]: x for x in idx}
    jobs = page_jobs(args.pages, args.new_pages)
    log.info("索引页任务 %d 个，已有条目 %d", len(jobs), len(by_id))

    def fetch(job):
        url, cat = job
        s = Session()
        html = s.get(url, "xiangha", tries=1)
        return (url, cat, html)

    added = 0
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        for url, cat, html in ex.map(fetch, jobs):
            if not html:
                continue
            for it in extract(html, "https://www.xiangha.cn/"):
                if it["id"] in by_id:
                    # 已有条目：仅在缺失分类时补分类（不触发详情抓取）
                    cur = by_id[it["id"]]
                    if not cur.get("category") or cur["category"] == "其他":
                        cur["category"] = cat or guess_category(it["title"], [])
                    continue
                entry = {
                    "id": it["id"],
                    "title": it["title"],
                    "source": "xiangha",
                    "category": cat or guess_category(it["title"], []),
                    "source_url": it["source_url"],
                    "image_url": it["image_url"],
                    "has_detail": False,
                }
                by_id[it["id"]] = entry
                added += 1

    items = sorted(by_id.values(), key=lambda x: x["id"])
    os.makedirs(os.path.dirname(INDEX), exist_ok=True)
    json.dump(items, open(INDEX, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    with_detail = sum(1 for x in items if x.get("has_detail"))
    log.info("索引完成：新增 %d 条，总计 %d 条（含完整做法 %d 条）", added, len(items), with_detail)
    return 0


if __name__ == "__main__":
    sys.exit(main())