#!/usr/bin/env python3
"""回填 data/recipes.json 中缺失的 category。

做法：扫描香哈各分类页（不抓详情，速度快），建立“菜谱URL -> 分类”映射，
再更新已有条目中 category 为空或为“其他”的记录。

用法：python scripts/backfill_categories.py [--pages 3]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from urllib.parse import urljoin, urlparse
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import logging  # noqa: E402

from bs4 import BeautifulSoup  # noqa: E402

from scripts.scrape_recipes import XIANGHA_CATEGORIES, Session, guess_category  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("backfill")

DATA = os.path.join(ROOT, "data", "recipes.json")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pages", type=int, default=3)
    args = ap.parse_args()

    sess = Session()
    url2cat: dict[str, str] = {}
    for slug, name in XIANGHA_CATEGORIES.items():
        for p in range(1, args.pages + 1):
            url = f"https://www.xiangha.cn/caipu/{slug}/" if p == 1 else f"https://www.xiangha.cn/caipu/{slug}/{p}/"
            html = sess.get(url, "xiangha", tries=1)
            if not html:
                continue
            soup = BeautifulSoup(html, "lxml")
            n = 0
            for a in soup.find_all("a", href=True):
                full = urljoin("https://www.xiangha.cn/", a["href"])
                if re.search(r"/caipu/\d+\.html$", urlparse(full).path) and full not in url2cat:
                    url2cat[full] = name
                    n += 1
            time.sleep(0.2)
        log.info("分类 %s 完成（映射累计 %d）", name, len(url2cat))

    data = json.load(open(DATA, encoding="utf-8"))
    updated = 0
    guessed = 0
    for it in data:
        cur = it.get("category") or "其他"
        if cur == "其他":
            c = url2cat.get(it.get("source_url"))
            if c:
                it["category"] = c
                updated += 1
        elif cur == "最新菜谱":
            c = url2cat.get(it.get("source_url"))
            it["category"] = c if c else guess_category(it.get("title", ""), it.get("ingredients", []))
            if not c:
                guessed += 1
    json.dump(data, open(DATA, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    log.info("回填完成：映射更新 %d 条，关键词归类 %d 条，映射表 %d 条", updated, guessed, len(url2cat))
    return 0


if __name__ == "__main__":
    sys.exit(main())