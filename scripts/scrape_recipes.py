#!/usr/bin/env python3
"""三站真实菜谱爬虫：下厨房 / 豆果美食 / 香哈。

输出（便于 GitHub Pages 直接消费，也便于 Actions 提交回仓库）：
    data/recipes.json                 合并去重后的全部菜谱
    static/images/recipes/<sha1>.<ext> 菜谱图片（数据库只存文件名）

抓取策略（优先级从高到低，最大化抗改版能力）：
    1. JSON-LD（schema.org/Recipe）—— 三站详情页普遍内嵌，最稳定
    2. Microdata（itemprop="recipeIngredient"/"recipeInstructions"）
    3. CSS 选择器兜底（每站多套备选）

反爬应对：
    - 随机 UA + 完整浏览器头
    - 可选 Cookie（环境变量）：XCF_COOKIE / DOUGUO_COOKIE / XIANGHA_COOKIE
    - 可选代理：SCRAPE_PROXY（http://user:pass@host:port）
    - 指数退避重试、请求间隔随机抖动、保守并发

用法：
    python scripts/scrape_recipes.py --source all --pages 3 --limit 40
    python scripts/scrape_recipes.py --source xiachufang --pages 2 --limit 30
    python scripts/scrape_recipes.py --merge-only      # 仅合并去重，不抓取
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
import sys
import time
from urllib.parse import urljoin, urlparse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import logging  # noqa: E402

import requests  # noqa: E402
from bs4 import BeautifulSoup  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("scraper")

DATA_FILE = os.path.join(ROOT, "data", "recipes.json")
IMAGE_DIR = os.path.join(ROOT, "static", "images", "recipes")

UA_POOL = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:122.0) Gecko/20100101 Firefox/122.0",
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_2 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.2 Mobile/15E148 Safari/604.1",
]

BASE_HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    "Accept-Encoding": "gzip, deflate, br",
    "Connection": "keep-alive",
    "Upgrade-Insecure-Requests": "1",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Cache-Control": "max-age=0",
}


class Session:
    """带重试、限速、可选代理/Cookie 的会话。"""

    def __init__(self) -> None:
        self.s = requests.Session()
        self.s.headers.update(BASE_HEADERS)
        proxy = os.getenv("SCRAPE_PROXY")
        if proxy:
            self.s.proxies.update({"http": proxy, "https": proxy})
            log.info("使用代理 %s", proxy.split("@")[-1])

    def cookie_for(self, source: str) -> str | None:
        return os.getenv({"xiachufang": "XCF_COOKIE", "douguo": "DOUGUO_COOKIE", "xiangha": "XIANGHA_COOKIE"}.get(source, "")) or None

    def get(self, url: str, source: str, referer: str | None = None, binary: bool = False, tries: int = 4):
        headers = {"User-Agent": random.choice(UA_POOL)}
        if referer:
            headers["Referer"] = referer
        cookie = self.cookie_for(source)
        if cookie:
            headers["Cookie"] = cookie
        delay = 1.0
        for attempt in range(1, tries + 1):
            try:
                r = self.s.get(url, headers=headers, timeout=25)
                if r.status_code == 200:
                    if binary:
                        return r.content
                    r.encoding = r.apparent_encoding or "utf-8"
                    return r.text
                if r.status_code in (403, 429, 503):
                    log.warning("[%s] %s -> %s（第 %d 次）", source, url, r.status_code, attempt)
                else:
                    log.warning("[%s] %s -> HTTP %s", source, url, r.status_code)
                    return None
            except Exception as exc:  # noqa: BLE001
                log.warning("[%s] %s 异常: %s（第 %d 次）", source, url, exc, attempt)
            time.sleep(delay + random.uniform(0, 0.6))
            delay *= 2
        return None


# --------------------------------------------------------------------------- #
# 站点配置：列表页与详情页选择器（每站多套备选，抗改版）
# --------------------------------------------------------------------------- #
SOURCES: dict[str, dict] = {
    "xiachufang": {
        "host": "www.xiachufang.com",
        # 分类页（家常菜/下饭菜/热门），任一可用即可
        "list_urls": [
            "https://www.xiachufang.com/category/40076/?page={page}",
            "https://www.xiachufang.com/category/900/?page={page}",
            "https://www.xiachufang.com/explore/?page={page}",
        ],
        "link_sel": ["a.recipe-link", "div.normal-recipe a", "li.clearfix a[href*='/recipe/']", "a[href*='/recipe/']"],
        "link_pat": r"/recipe/\d+/?$",
        "detail": {
            "title": ["h1.page-title", "h1.main-title", "h1"],
            "ing": ["div.ings li", "div.ingredients li", "table.ings tr", "div.recipe-ingredients li"],
            "steps": ["div.steps li", "div.step", "ol.steps li", "div.recipe-steps li"],
            "cover": ["div.cover img", "img.main-image", "div.recipe-cover img"],
            "desc": ["p.desc", "div.desc", "div.recipe-desc"],
        },
    },
    "douguo": {
        "host": "www.douguo.com",
        "list_urls": [
            "https://www.douguo.com/caipu/{page}",
            "https://www.douguo.com/caipu/",
        ],
        "link_sel": ["a[href*='/cookbook/']", "div.recipe-list a", "ul.list a[href*='/cookbook/']"],
        "link_pat": r"/cookbook/\d+\.html$",
        "detail": {
            "title": ["h1.title", "div.title h1", "h1"],
            "ing": ["div.materials li", "ul.materials li", "div.ing li", "div.stuff li"],
            "steps": ["div.steps li", "ol.steps li", "div.step-content", "div.make li"],
            "cover": ["div.img img", "img.main_img", "div.recipe-img img"],
            "desc": ["div.summary", "p.desc", "div.intro"],
        },
    },
    "xiangha": {
        "host": "www.xiangha.com",
        "list_urls": [
            "https://www.xiangha.com/caipu/",
            "https://www.xiangha.com/caipu/p{page}/",
        ],
        "link_sel": ["a[href*='/caipu/']", "div.recipe-list a", "ul.list a[href*='/caipu/']"],
        "link_pat": r"/caipu/\d+\.html$",
        "detail": {
            "title": ["h1.title", "div.title h1", "h1"],
            "ing": ["div.materials li", "ul.materials li", "div.ing li", "div.recipe-ing li"],
            "steps": ["div.steps li", "ol.steps li", "div.step", "div.make li"],
            "cover": ["div.img img", "img.main_img", "div.recipe-img img"],
            "desc": ["div.summary", "p.desc", "div.intro"],
        },
    },
}


# --------------------------------------------------------------------------- #
# 解析工具
# --------------------------------------------------------------------------- #
def clean(text: str | None) -> str:
    if not text:
        return ""
    return re.sub(r"\s+", " ", text.replace("\xa0", " ")).strip()


def scan_jsonld(soup: BeautifulSoup) -> dict | None:
    """从 JSON-LD 中提取 schema.org/Recipe。"""
    for tag in soup.find_all("script", type=lambda v: v and "ld+json" in v):
        raw = tag.string or tag.get_text()
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except Exception:  # noqa: BLE001
            continue
        nodes = data if isinstance(data, list) else [data]
        # 展开 @graph
        expanded: list = []
        for n in nodes:
            if isinstance(n, dict) and "@graph" in n:
                expanded.extend(n["@graph"])
            else:
                expanded.append(n)
        for n in expanded:
            if not isinstance(n, dict):
                continue
            types = n.get("@type")
            types = types if isinstance(types, list) else [types]
            if any(isinstance(t, str) and "Recipe" in t for t in types):
                return n
    return None


def from_jsonld(node: dict, url: str, source: str) -> dict | None:
    title = clean(node.get("name"))
    if not title:
        return None

    ings: list[str] = []
    for raw in node.get("recipeIngredient") or []:
        if isinstance(raw, str):
            ings.append(clean(raw))
        elif isinstance(raw, dict):
            ings.append(clean(raw.get("name") or ""))

    steps: list[str] = []
    for ins in node.get("recipeInstructions") or []:
        if isinstance(ins, str):
            steps.append(clean(ins))
        elif isinstance(ins, dict):
            if ins.get("@type") == "HowToSection":
                for sub in ins.get("itemListElement") or []:
                    if isinstance(sub, dict):
                        steps.append(clean(sub.get("text") or sub.get("name") or ""))
                    elif isinstance(sub, str):
                        steps.append(clean(sub))
            else:
                steps.append(clean(ins.get("text") or ins.get("name") or ""))

    image = node.get("image")
    img_url = None
    if isinstance(image, str):
        img_url = image
    elif isinstance(image, list) and image:
        first = image[0]
        img_url = first if isinstance(first, str) else (first or {}).get("url")
    elif isinstance(image, dict):
        img_url = image.get("url")

    desc = clean(node.get("description"))

    ings = [x for x in ings if x]
    steps = [x for x in steps if x]
    if not ings and not steps:
        return None

    return {
        "title": title,
        "source": source,
        "source_url": url,
        "ingredients": ings,
        "steps": steps,
        "description": desc or None,
        "image_remote": img_url,
        "cook_time": clean(node.get("totalTime") or "") or None,
        "servings": clean(str(node.get("recipeYield") or "")) or None,
    }


def first_sel(soup: BeautifulSoup, selectors: list[str]):
    for sel in selectors:
        node = soup.select_one(sel)
        if node:
            return node
    return None


def texts_sel(soup: BeautifulSoup, selectors: list[str]) -> list[str]:
    for sel in selectors:
        nodes = soup.select(sel)
        if nodes:
            out = [clean(n.get_text(" ", strip=True)) for n in nodes]
            out = [x for x in out if x]
            if out:
                return out
    return []


def from_microdata(soup: BeautifulSoup, url: str, source: str) -> dict | None:
    title_node = soup.select_one('[itemprop="name"]') or soup.select_one("h1")
    title = clean(title_node.get_text(" ", strip=True)) if title_node else ""
    if not title:
        return None
    ings = [clean(n.get_text(" ", strip=True)) for n in soup.select('[itemprop="recipeIngredient"]')]
    steps = []
    for n in soup.select('[itemprop="recipeInstructions"]'):
        txt = clean(n.get_text(" ", strip=True))
        if txt:
            steps.append(txt)
    ings = [x for x in ings if x]
    steps = [x for x in steps if x]
    if not ings and not steps:
        return None
    img = soup.select_one('[itemprop="image"]')
    img_url = None
    if img:
        img_url = img.get("src") or img.get("content")
    return {
        "title": title,
        "source": source,
        "source_url": url,
        "ingredients": ings,
        "steps": steps,
        "description": None,
        "image_remote": urljoin(url, img_url) if img_url else None,
        "cook_time": None,
        "servings": None,
    }


def from_selectors(soup: BeautifulSoup, url: str, source: str) -> dict | None:
    cfg = SOURCES[source]["detail"]
    title_node = first_sel(soup, cfg["title"])
    title = clean(title_node.get_text(" ", strip=True)) if title_node else ""
    if not title:
        return None
    ings = texts_sel(soup, cfg["ing"])
    steps = texts_sel(soup, cfg["steps"])
    if not ings and not steps:
        return None
    cover = first_sel(soup, cfg["cover"])
    img_url = None
    if cover is not None:
        img_url = cover.get("src") or cover.get("data-src") or cover.get("data-original")
        if img_url:
            img_url = urljoin(url, img_url)
    desc_node = first_sel(soup, cfg["desc"])
    return {
        "title": title,
        "source": source,
        "source_url": url,
        "ingredients": ings,
        "steps": steps,
        "description": clean(desc_node.get_text(" ", strip=True)) if desc_node else None,
        "image_remote": img_url,
        "cook_time": None,
        "servings": None,
    }


def parse_detail(html: str, url: str, source: str) -> dict | None:
    soup = BeautifulSoup(html, "lxml")
    node = scan_jsonld(soup)
    if node:
        got = from_jsonld(node, url, source)
        if got:
            return got
    got = from_microdata(soup, url, source)
    if got:
        return got
    return from_selectors(soup, url, source)


# --------------------------------------------------------------------------- #
# 图片
# --------------------------------------------------------------------------- #
def download_image(sess: Session, url: str, source: str, referer: str) -> str | None:
    if not url:
        return None
    if url.startswith("//"):
        url = "https:" + url
    if not url.startswith("http"):
        return None
    data = sess.get(url, source, referer=referer, binary=True, tries=3)
    if not data or len(data) < 1024:
        return None
    ext = os.path.splitext(urlparse(url).path)[1].lower()
    if ext not in (".jpg", ".jpeg", ".png", ".webp", ".gif"):
        ext = ".jpg"
    name = hashlib.sha1(url.encode()).hexdigest()[:16] + ext
    os.makedirs(IMAGE_DIR, exist_ok=True)
    path = os.path.join(IMAGE_DIR, name)
    if not os.path.exists(path):
        with open(path, "wb") as f:
            f.write(data)
    return name


# --------------------------------------------------------------------------- #
# 抓取流程
# --------------------------------------------------------------------------- #
def collect_links(sess: Session, source: str, pages: int) -> list[str]:
    cfg = SOURCES[source]
    found: list[str] = []
    seen: set[str] = set()
    pat = re.compile(cfg["link_pat"])

    for page in range(1, max(1, pages) + 1):
        html = None
        for tpl in cfg["list_urls"]:
            url = tpl.format(page=page)
            html = sess.get(url, source)
            if html:
                log.info("[%s] 列表页可用: %s", source, url)
                break
        if not html:
            log.warning("[%s] 第 %d 页所有列表入口均失败", source, page)
            continue

        soup = BeautifulSoup(html, "lxml")
        for sel in cfg["link_sel"]:
            for a in soup.select(sel):
                href = a.get("href")
                if not href:
                    continue
                full = urljoin(f"https://{cfg['host']}/", href)
                if pat.search(urlparse(full).path) and full not in seen:
                    seen.add(full)
                    found.append(full)
            if found:
                break
        time.sleep(random.uniform(0.8, 1.6))

    log.info("[%s] 列表共发现 %d 个详情链接", source, len(found))
    return found


def scrape_source(sess: Session, source: str, pages: int, limit: int) -> list[dict]:
    links = collect_links(sess, source, pages)
    out: list[dict] = []
    for i, link in enumerate(links, 1):
        if len(out) >= limit:
            break
        html = sess.get(link, source, referer=f"https://{SOURCES[source]['host']}/")
        if not html:
            continue
        item = parse_detail(html, link, source)
        if not item:
            log.warning("[%s] 解析失败: %s", source, link)
            continue
        item["image_path"] = download_image(sess, item.pop("image_remote"), source, link)
        out.append(item)
        log.info("[%s] %d/%d ✓ %s（食材 %d，步骤 %d，图 %s）",
                 source, i, len(links), item["title"], len(item["ingredients"]),
                 len(item["steps"]), item["image_path"] or "无")
        time.sleep(random.uniform(1.0, 2.2))
    return out


# --------------------------------------------------------------------------- #
# 合并落盘
# --------------------------------------------------------------------------- #
def load_existing() -> list[dict]:
    if not os.path.exists(DATA_FILE):
        return []
    try:
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except Exception:  # noqa: BLE001
        log.warning("现有 data/recipes.json 无法解析，将重建")
        return []


def merge(existing: list[dict], new_items: list[dict]) -> list[dict]:
    by_key: dict[str, dict] = {}
    for item in existing + new_items:
        key = (item.get("source_url") or "").strip()
        if not key:
            key = f"{item.get('source','')}|{item.get('title','')}"
        if key in by_key:
            # 新数据优先（可能补全了图片/步骤）
            merged = dict(by_key[key])
            for k, v in item.items():
                if v:
                    merged[k] = v
            by_key[key] = merged
        else:
            by_key[key] = item

    items = list(by_key.values())
    for i, item in enumerate(items, 1):
        item["id"] = i
        img = item.get("image_path")
        item["image_url"] = f"/static/images/recipes/{img}" if img else None
    items.sort(key=lambda x: (x.get("source", ""), x.get("title", "")))
    for i, item in enumerate(items, 1):
        item["id"] = i
    return items


def save(items: list[dict]) -> None:
    os.makedirs(os.path.dirname(DATA_FILE), exist_ok=True)
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=2)
    log.info("已写入 %s，共 %d 条菜谱", DATA_FILE, len(items))


def main() -> int:
    p = argparse.ArgumentParser(description="三站菜谱采集")
    p.add_argument("--source", default="all", help="all / xiachufang / douguo / xiangha")
    p.add_argument("--pages", type=int, default=3, help="每站列表页数")
    p.add_argument("--limit", type=int, default=40, help="每站最多入库条数")
    p.add_argument("--merge-only", action="store_true", help="仅合并去重，不抓取")
    args = p.parse_args()

    existing = load_existing()

    if args.merge_only:
        save(merge(existing, []))
        return 0

    targets = list(SOURCES) if args.source == "all" else [args.source]
    sess = Session()
    all_new: list[dict] = []

    for src in targets:
        if src not in SOURCES:
            log.error("未知来源: %s", src)
            continue
        try:
            got = scrape_source(sess, src, args.pages, args.limit)
            log.info("[%s] 本次成功 %d 条", src, len(got))
            all_new.extend(got)
        except Exception as exc:  # noqa: BLE001
            log.error("[%s] 抓取异常: %s", src, exc)

    merged = merge(existing, all_new)
    save(merged)

    by_src: dict[str, int] = {}
    for it in merged:
        by_src[it.get("source", "?")] = by_src.get(it.get("source", "?"), 0) + 1
    log.info("库存分布: %s", by_src)

    # 若本次一条未抓到，以退出码 2 提示（便于 Actions 显式感知）
    return 0 if all_new else 2


if __name__ == "__main__":
    sys.exit(main())