#!/usr/bin/env python3
"""阶段二：按需补全详情（抓取 / 解析解耦，recipe-scrapers 兜底）。

- 队列：data/queue/*.json（前端点“抓取完整做法”写入）
- 抓取：详情 HTML 以 gzip 存 data/raw/xiangha/<id>.html.gz
- 解析：优先 recipe-scrapers，失败回退 BeautifulSoup 选择器
- 写入：data/details.json（{id: {ingredients, steps, description}}）+ 回填 index 的标题/封面
- --reparse：离线重解析全部 raw HTML（改版只重跑解析，零网络请求）

用法：
    python scripts/enrich.py --limit 60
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
DETAILS = os.path.join(ROOT, "data", "details.json")
QUEUE = os.path.join(ROOT, "data", "queue")
RAW = os.path.join(ROOT, "data", "raw", "xiangha")


def load(path: str, default):
    if not os.path.exists(path):
        return default
    try:
        return json.load(open(path, encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return default


def save(path: str, obj) -> None:
    json.dump(obj, open(path, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))


def parse_with_recipe_scrapers(html: str, url: str) -> dict | None:
    """优先用 recipe-scrapers 的离线解析（只解析 HTML，不发请求）。"""
    try:
        from recipe_scrapers import scrape_html  # type: ignore
    except Exception:  # noqa: BLE001
        return None
    try:
        scraper = scrape_html(html, org_url=url, online=False)
        ings = [str(x).strip() for x in (scraper.ingredients() or []) if str(x).strip()]
        steps = [str(x).strip() for x in (scraper.instructions_list() or []) if str(x).strip()]
        if not ings or not steps:
            return None
        try:
            title = scraper.title() or ""
        except Exception:  # noqa: BLE001
            title = ""
        try:
            img = scraper.image() or None
        except Exception:  # noqa: BLE001
            img = None
        try:
            desc = scraper.description() or None
        except Exception:  # noqa: BLE001
            desc = None
        return {"title": title, "ingredients": ings[:40], "steps": steps[:40], "description": desc, "cover": img}
    except Exception as exc:  # noqa: BLE001
        log.debug("recipe-scrapers 解析失败，回退 BS4: %s", exc)
        return None


def parse_with_bs4(html: str) -> dict | None:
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
    return {"title": title, "ingredients": ings[:40], "steps": steps[:40], "description": desc, "cover": cover}


def parse_html(html: str, url: str) -> dict | None:
    return parse_with_recipe_scrapers(html, url) or parse_with_bs4(html)


def raw_path(rid: int) -> str:
    os.makedirs(RAW, exist_ok=True)
    return os.path.join(RAW, f"{rid}.html.gz")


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
    ap.add_argument("--limit", type=int, default=60)
    ap.add_argument("--ids", default=None)
    ap.add_argument("--reparse", action="store_true")
    args = ap.parse_args()

    index = load(INDEX, [])
    by_id = {x["id"]: x for x in index}
    details = load(DETAILS, {})
    sess = Session()
    done = 0

    def apply(rid: int, parsed: dict | None, entry: dict | None, fetch_cover: bool) -> bool:
        if not parsed:
            return False
        details[str(rid)] = {
            "ingredients": parsed["ingredients"],
            "steps": parsed["steps"],
            "description": parsed.get("description"),
        }
        if entry is not None:
            if not entry.get("title") or entry["title"].startswith("菜谱 #"):
                entry["title"] = parsed.get("title") or entry.get("title")
            if not entry.get("img") and parsed.get("cover"):
                if fetch_cover:
                    name = download_cover(sess, parsed["cover"], "xiangha", entry.get("source_url", ""))
                    if name:
                        entry["img"] = name
                else:
                    entry["img"] = parsed["cover"]
        return True

    if args.reparse:
        files = sorted(glob.glob(os.path.join(RAW, "*.html.gz")))
        log.info("重解析 %d 个 HTML（不联网）", len(files))
        for p in files:
            rid = int(os.path.basename(p).split(".")[0])
            html = gzip.open(p, "rt", encoding="utf-8").read()
            entry = by_id.get(rid)
            if apply(rid, parse_html(html, entry.get("source_url", "") if entry else ""), entry, False):
                done += 1
        save(DETAILS, details)
        save(INDEX, index)
        log.info("重解析完成：%d 条", done)
        return 0

    ids = [int(x) for x in args.ids.split(",")] if args.ids else queue_ids(args.limit)
    log.info("待补全 %d 条", len(ids))
    for rid in ids[: args.limit]:
        entry = by_id.get(rid)
        if entry is None:
            entry = {
                "id": rid,
                "title": f"菜谱 #{rid}",
                "category": "其他",
                "source": "xiangha",
                "source_url": f"https://www.xiangha.cn/caipu/{rid}.html",
                "img": None,
            }
            by_id[rid] = entry
            index.append(entry)
        html = None
        rp = raw_path(rid)
        if os.path.exists(rp):
            html = gzip.open(rp, "rt", encoding="utf-8").read()
        if html is None:
            html = sess.get(entry["source_url"], "xiangha", referer="https://www.xiangha.cn/")
            if not html:
                log.warning("抓取失败 #%s", rid)
                continue
            with gzip.open(rp, "wt", encoding="utf-8") as f:
                f.write(html)
        if apply(rid, parse_html(html, entry["source_url"]), entry, True):
            done += 1
            d = details[str(rid)]
            log.info("补全 #%s %s（食材%d 步骤%d）", rid, entry["title"], len(d["ingredients"]), len(d["steps"]))
        drop_queue(rid)

    save(DETAILS, details)
    save(INDEX, index)
    log.info("本次补全 %d 条；索引 %d 条，详情 %d 条", done, len(index), len(details))
    return 0 if done else 2


if __name__ == "__main__":
    sys.exit(main())