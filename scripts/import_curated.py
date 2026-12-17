#!/usr/bin/env python3
"""把 data/curated_recipes.json 中的精选菜谱导入 data/recipes.json。

用于补充被风控拦截、无法自动抓取的来源（下厨房 / 豆果美食）。
会自动下载封面图到 static/images/recipes/ 并合并去重。

用法：python scripts/import_curated.py
"""
from __future__ import annotations

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import logging  # noqa: E402

from scripts.scrape_recipes import Session, download_cover, load_existing, merge, save  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("curated")

CURATED = os.path.join(ROOT, "data", "curated_recipes.json")
REFERER = {
    "xiachufang": "https://www.xiachufang.com/",
    "douguo": "https://www.douguo.com/",
    "xiangha": "https://www.xiangha.cn/",
}


def main() -> int:
    if not os.path.exists(CURATED):
        log.error("缺少 %s", CURATED)
        return 1
    with open(CURATED, encoding="utf-8") as f:
        items = json.load(f)

    existing = load_existing()
    sess = Session()
    new_items = []
    for it in items:
        src = it.get("source", "xiachufang")
        img = download_cover(sess, it.get("image_remote"), src, REFERER.get(src, ""))
        entry = {
            "title": it["title"],
            "source": src,
            "source_url": it["source_url"],
            "category": it.get("category") or "其他",
            "ingredients": it.get("ingredients", []),
            "steps": it.get("steps", []),
            "description": it.get("description"),
            "image_path": img,
        }
        new_items.append(entry)
        log.info("导入 %s（图%s）", entry["title"], img or "无")

    merged = merge(existing, new_items)
    save(merged)
    dist: dict[str, int] = {}
    for x in merged:
        dist[x.get("source", "?")] = dist.get(x.get("source", "?"), 0) + 1
    log.info("库存分布: %s，总计 %d 条", dist, len(merged))
    return 0


if __name__ == "__main__":
    sys.exit(main())