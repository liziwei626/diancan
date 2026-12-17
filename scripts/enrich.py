#!/usr/bin/env python3
"""阶段二：按需补全详情（抓取 / 解析解耦）。

- 队列来源：data/queue/*.json（前端点“抓取完整做法”时写入，或手工放文件）
- 抓取：把详情页 HTML 以 gzip 存到 data/raw/xiangha/<id>.html.gz
- 解析：从 raw HTML 解析出食材/步骤，写入 data/index.json（has_detail=true）
- --reparse：不联网，直接把已有 raw HTML 全部重新解析一遍（改版/改逻辑后使用）

用法：
    python scripts/enrich.py --limit 40
    python scripts/enrich.py --ids 100108217,78027071
    python scripts/enrich.py --reparse
"""
from __future__ import annotations

import argparse
import glob
import gzip
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import logging  # noqa: E402

from bs4 import BeautifulSoup  # noqa: E402

from scripts.scrape_recipes import Session, download_cover  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("enrich")

INDEX = os.path.join(ROOT, "data", "index.json")
QUEUE = os.path.join(ROOT, "data", "queue")
RAW = os.path.join(ROOT, "data", "raw", "xiangha")


def load_index() -> list[dict]:
    if os.path.exists(INDEX):
        return json.load(open(INDEX, encoding="utf-8"))
    return []


def save_index(items: list[dict]) -> None:
    json.dump(items, open(INDEX, "w", encoding="utf-8"), ensure_ascii=False, indent=2)


def parse_html(html: str, url: str) -> dict | None:
    soup = BeautifulSoup(html, "lxml")
    t = soup.select_one("h2.dish-title") or soup.select_one("h1.dish-step-title") or soup.select_one("h1")
    title = (t.get_text(" ", strip=True) if t else "").strip()
    title = re.sub(r"的做法$", "", title)
    ings = [n.get_text(" ", strip=True) for n in soup.select(".rec_ing .cell a.link, .rec_ing .cell")]
    ings = [re.sub(r"\s+", " ", x).strip() for x in ings if x.strip()]
    steps = []
    for li in soup.select("#CookbookMake li p"):
        txt = re.sub(r"\s+", " ", li.get_text(" ", strip=True)).strip()
        txt = re.sub(r"^\d+[.、]\s*", "", txt)
        if txt:
            steps.append(txt)
    if not ings or not steps:
        return None
    cover = None
    c = soup.select_one(".rec_pic .pic img, .rec_pic .pic video, .rec_pic img")
    if c is not None:
        cover = c.get("src") or c.get("data-src") or c.get("poster")
    desc = None
    d = soup.select_one("meta[name=description]")
    if d is not None:
        desc = (d.get("content") or "").strip() or None
    return {
        "title": title,
        "ingredients": ings[:40],
        "steps": steps[:40],
        "description": desc,
        "cover": cover,
    }


def raw_path(rid: int) -> str:
    os.makedirs(RAW, exist_ok=True)
    return os.path.join(RAW, f"{rid}.html.gz")


def fetch_one(sess: Session, rid: int, url: str) -> str | None:
    html = sess.get(url, "xiangha", referer="https://www.xiangha.cn/")
    if not html:
        return None
    with gzip.open(raw_path(rid), "wt", encoding="utf-8") as f:
        f.write(html)
    return html


def apply_parse(entry: dict, parsed: dict, sess: Session | None = None, rid: int | None = None) -> bool:
    if not parsed:
        return False
    entry["ingredients"] = parsed["ingredients"]
    entry["steps"] = parsed["steps"]
    entry["description"] = parsed.get("description")
    entry["has_detail"] = True
    if not entry.get("title") and parsed.get("title"):
        entry["title"] = parsed["title"]
    # 索引阶段未下载封面的，补一张
    if not entry.get("image_url") and parsed.get("cover"):
        if sess is not None and rid is not None:
            name = download_cover(sess, parsed["cover"], "xiangha", entry.get("source_url", ""))
            if name:
                entry["image_url"] = f"/static/images/recipes/{name}"
        else:
            entry["image_url"] = parsed["cover"]
    return True


def queue_ids(limit: int) -> list[int]:
    if not os.path.isdir(QUEUE):
        return []
    ids = []
    for p in sorted(glob.glob(os.path.join(QUEUE, "*.json"))):
        try:
            d = json.load(open(p, encoding="utf-8"))
            ids.append(int(d.get("id") or os.path.basename(p).split(".")[0]))
        except Exception:  # noqa: BLE001
            continue
        if len(ids) >= limit:
            break
    return ids


def drop_queue(rid: int) -> None:
    p = os.path.join(QUEUE, f"{rid}.json")
    if os.path.exists(p):
        os.remove(p)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=40)
    ap.add_argument("--ids", default=None, help="逗号分隔的菜谱ID")
    ap.add_argument("--reparse", action="store_true", help="不联网，重解析全部 raw HTML")
    args = ap.parse_args()

    items = load_index()
    by_id = {x["id"]: x for x in items}
    sess = Session()
    done = 0

    if args.reparse:
        files = sorted(glob.glob(os.path.join(RAW, "*.html.gz")))
        log.info("重解析 %d 个 HTML", len(files))
        for p in files:
            rid = int(os.path.basename(p).split(".")[0])
            entry = by_id.get(rid)
            if entry is None:
                continue
            html = gzip.open(p, "rt", encoding="utf-8").read()
            if apply_parse(entry, parse_html(html, entry.get("source_url", ""))):
                done += 1
        save_index(items)
        log.info("重解析完成：%d 条", done)
        return 0

    ids = [int(x) for x in args.ids.split(",")] if args.ids else queue_ids(args.limit)
    log.info("待补全 %d 条", len(ids))
    for rid in ids[: args.limit]:
        entry = by_id.get(rid)
        if entry is None or not entry.get("source_url"):
            drop_queue(rid)
            continue
        html = fetch_one(sess, rid, entry["source_url"])
        if not html:
            log.warning("抓取失败 #%s", rid)
            continue
        if apply_parse(entry, parse_html(html, entry["source_url"]), sess, rid):
            done += 1
            log.info("补全 #%s %s（食材%d 步骤%d）", rid, entry["title"], len(entry["ingredients"]), len(entry["steps"]))
        drop_queue(rid)

    save_index(items)
    log.info("本次补全 %d 条，索引共 %d 条（完整 %d）", done, len(items), sum(1 for x in items if x.get("has_detail")))
    return 0 if done else 2


if __name__ == "__main__":
    sys.exit(main())