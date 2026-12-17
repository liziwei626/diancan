#!/usr/bin/env python3
"""阶段一：轻量索引（支持 sitemap 批量发现，可扩到 20 万条）。

发现渠道（从省请求到花请求）：
1. sitemap.xml 分片：每个分片 1 万条 URL，1 次请求 ≈ 1 万条索引  ← 主力
2. 分类列表页 / 最新页：带标题、封面、分类                      ← 补充元数据

产出：
    data/index.json     [{id, title, category, source, source_url, img}]  轻量（详情不在这里）
    data/details.json   {id: {ingredients, steps, description}}           按需补全的详情

用法：
    python scripts/build_index.py --sitemap-shards 20 --pages 8 --new-pages 300
    python scripts/build_index.py --sitemap-shards 0 --pages 4            # 只补元数据
"""
from __future__ import annotations

import argparse
import gzip
import io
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

from scripts.scrape_recipes import XIANGHA_CATEGORIES, Session, guess_category  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("index")

INDEX = os.path.join(ROOT, "data", "index.json")
DETAILS = os.path.join(ROOT, "data", "details.json")
LEGACY = os.path.join(ROOT, "data", "recipes.json")
SITEMAP = "https://www.xiangha.cn/sitemap.xml"
SHARD_BASE = "https://xml.xiangha.cn/sitemap/pc/caipu/"


def load_json(path: str, default):
    if not os.path.exists(path):
        return default
    try:
        return json.load(open(path, encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return default


def migrate() -> tuple[list[dict], dict]:
    """把旧的 index.json / recipes.json 迁移为「轻量索引 + 详情表」。"""
    idx = load_json(INDEX, None)
    details = load_json(DETAILS, {})
    out: list[dict] = []
    if isinstance(idx, list) and idx and "ingredients" in idx[0]:
        for x in idx:
            if x.get("ingredients") and x.get("steps"):
                details[str(x["id"])] = {
                    "ingredients": x["ingredients"],
                    "steps": x["steps"],
                    "description": x.get("description"),
                }
            out.append({
                "id": x["id"],
                "title": x.get("title") or "",
                "category": x.get("category") or "其他",
                "source": x.get("source", "xiangha"),
                "source_url": x.get("source_url"),
                "img": (x.get("image_url") or "").replace("/static/images/recipes/", "") or None,
            })
        return out, details
    if isinstance(idx, list):
        return idx, details
    # 从 recipes.json 迁移
    legacy = load_json(LEGACY, [])
    for x in legacy:
        if x.get("ingredients") and x.get("steps"):
            details[str(x["id"])] = {
                "ingredients": x["ingredients"],
                "steps": x["steps"],
                "description": x.get("description"),
            }
        out.append({
            "id": x["id"],
            "title": x.get("title") or "",
            "category": x.get("category") or "其他",
            "source": x.get("source", "xiangha"),
            "source_url": x.get("source_url"),
            "img": (x.get("image_url") or "").replace("/static/images/recipes/", "") or None,
        })
    return out, details


def sitemap_shard_urls(n: int) -> list[str]:
    s = Session()
    xml = s.get(SITEMAP, "xiangha", tries=2) or ""
    shards = sorted(set(re.findall(r"https://xml\.xiangha\.cn/sitemap/pc/caipu/dish\d+\.xml\.gz", xml)),
                    key=lambda u: int(re.search(r"dish(\d+)", u).group(1)))
    return shards[:n]


def ids_from_shard(url: str) -> list[int]:
    s = Session()
    raw = s.s.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=60).content
    try:
        xml = gzip.decompress(raw).decode("utf-8", "ignore")
    except OSError:
        xml = raw.decode("utf-8", "ignore")
    return [int(m) for m in re.findall(r"/caipu/(\d+)\.html", xml)]


def page_jobs(pages: int, new_pages: int) -> list[tuple[str, str]]:
    jobs = []
    for slug, name in XIANGHA_CATEGORIES.items():
        for p in range(1, max(0, pages) + 1):
            url = f"https://www.xiangha.cn/caipu/{slug}/" if p == 1 else f"https://www.xiangha.cn/caipu/{slug}/{p}/"
            jobs.append((url, name))
    for p in range(1, max(0, new_pages) + 1):
        jobs.append((f"https://www.xiangha.cn/caipu/new/{p}/", ""))
    return jobs


def extract_list(html: str) -> list[dict]:
    soup = BeautifulSoup(html, "lxml")
    out, seen = [], set()
    for a in soup.find_all("a", href=True):
        full = urljoin("https://www.xiangha.cn/", a["href"])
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
                img = urljoin("https://www.xiangha.cn/", img)
        out.append({"id": int(m.group(1)), "title": title, "img": img})
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sitemap-shards", type=int, default=0, dest="shards", help="使用前 N 个 sitemap 分片（每片1万条）")
    ap.add_argument("--pages", type=int, default=0, help="每个分类翻页数")
    ap.add_argument("--new-pages", type=int, default=0, dest="new_pages", help="最新菜谱翻页数")
    ap.add_argument("--target", type=int, default=0, help="索引目标条数（0 表示不限制）")
    ap.add_argument("--workers", type=int, default=8)
    args = ap.parse_args()

    items, details = migrate()
    by_id = {x["id"]: x for x in items}
    log.info("起始索引 %d 条，详情 %d 条", len(by_id), len(details))

    # ---- 1. sitemap 批量 ID（1 请求 ≈ 1 万条）----
    if args.shards > 0:
        shard_urls = sitemap_shard_urls(args.shards)
        log.info("sitemap 分片 %d 个", len(shard_urls))
        for su in shard_urls:
            try:
                ids = ids_from_shard(su)
            except Exception as exc:  # noqa: BLE001
                log.warning("分片失败 %s: %s", su, exc)
                continue
            added = 0
            for rid in ids:
                if rid in by_id:
                    continue
                by_id[rid] = {
                    "id": rid,
                    "title": "",
                    "category": "其他",
                    "source": "xiangha",
                    "source_url": f"https://www.xiangha.cn/caipu/{rid}.html",
                    "img": None,
                }
                added += 1
                if args.target and len(by_id) >= args.target:
                    break
            log.info("%s 新增 %d 条，累计 %d", os.path.basename(su), added, len(by_id))
            if args.target and len(by_id) >= args.target:
                log.info("达到目标 %d 条，停止发现", args.target)
                break

    # ---- 2. 列表页补标题/封面/分类（省请求、带元数据）----
    jobs = page_jobs(args.pages, args.new_pages)
    if jobs:
        log.info("列表页任务 %d 个", len(jobs))

        def fetch(job):
            url, cat = job
            s = Session()
            return url, cat, s.get(url, "xiangha", tries=1)

        with ThreadPoolExecutor(max_workers=args.workers) as ex:
            for _url, cat, html in ex.map(fetch, jobs):
                if not html:
                    continue
                for it in extract_list(html):
                    cur = by_id.get(it["id"])
                    if cur is None:
                        if args.target and len(by_id) >= args.target:
                            continue
                        cur = {
                            "id": it["id"],
                            "title": it["title"],
                            "category": cat or guess_category(it["title"], []),
                            "source": "xiangha",
                            "source_url": f"https://www.xiangha.cn/caipu/{it['id']}.html",
                            "img": it["img"],
                        }
                        by_id[it["id"]] = cur
                    else:
                        if not cur.get("title") and it["title"]:
                            cur["title"] = it["title"]
                        if not cur.get("img") and it.get("img"):
                            cur["img"] = it["img"]
                        if (not cur.get("category") or cur["category"] == "其他") and cat:
                            cur["category"] = cat

    # 没有标题的补一个占位标题，保证前端可用
    for x in by_id.values():
        if not x.get("title"):
            x["title"] = f"菜谱 #{x['id']}"

    ordered = sorted(by_id.values(), key=lambda x: x["id"])
    os.makedirs(os.path.dirname(INDEX), exist_ok=True)
    json.dump(ordered, open(INDEX, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    json.dump(details, open(DETAILS, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    log.info("索引完成：%d 条（详情 %d 条），index.json %.1f MB",
             len(ordered), len(details), os.path.getsize(INDEX) / 1024 / 1024)
    return 0


if __name__ == "__main__":
    sys.exit(main())