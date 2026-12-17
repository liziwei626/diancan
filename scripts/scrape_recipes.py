#!/usr/bin/env python3
"""三站菜谱采集：下厨房 / 豆果美食 / 香哈。

产出：
    data/recipes.json                  合并去重后的全部菜谱（前端直接读取）
    static/images/recipes/<sha1>.<ext>  菜谱封面图（数据库只存文件名）

说明：
    - 香哈使用 www.xiangha.cn（www.xiangha.com 对非浏览器 UA 返回 403）。
    - 下厨房/豆果在部分网络环境会被风控拦截，脚本会自动重试并跳过失败项，
      不影响其它来源；也可通过环境变量提供 Cookie / 代理提高成功率。
    - 只下载封面图（详情页展示用），避免仓库体积膨胀。

用法：
    python scripts/scrape_recipes.py --source all --pages 1 --limit 40
    python scripts/scrape_recipes.py --source xiangha --pages 2 --limit 60
    python scripts/scrape_recipes.py --merge-only
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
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
]

BASE_HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    "Connection": "keep-alive",
    "Upgrade-Insecure-Requests": "1",
}

SOURCE_CATEGORY = {"xiachufang": "下厨房", "douguo": "豆果美食", "xiangha": "香哈"}

# 香哈分类：slug -> 中文分类名（用于菜品分类与前端筛选）
XIANGHA_CATEGORIES: dict[str, str] = {
    "c-jiachang": "家常菜",
    "c-xiafan": "下饭菜",
    "c-kuaishoucai": "快手菜",
    "z-sucai": "素菜",
    "z-liangcai": "凉菜",
    "z-tanggeng": "汤羹",
    "zs-zhoupin": "粥品",
    "c-zaocan": "早餐",
    "c-wucan": "午餐",
    "c-wancan": "晚餐",
    "c-yexiao": "夜宵",
    "c-xiawucha": "下午茶",
    "c-sifangcai": "私房菜",
    "c-nongjiacai": "农家菜",
    "c-kaiweicai": "开胃菜",
    "c-yanke": "宴客菜",
    "c-lanrenshipu": "懒人食谱",
    "c-errenshijie": "二人世界",
    "c-shengri": "生日",
    "c-sushe": "宿舍",
    "s-roulei": "肉类",
    "s-dannai": "蛋奶",
    "s-yulei": "鱼类",
    "s-shuichan": "水产",
    "s-shucai": "蔬菜",
    "s-doulei": "豆类",
    "s-wugu": "五谷杂粮",
}


class Session:
    def __init__(self) -> None:
        self.s = requests.Session()
        self.s.headers.update(BASE_HEADERS)
        proxy = os.getenv("SCRAPE_PROXY")
        if proxy:
            self.s.proxies.update({"http": proxy, "https": proxy})

    def cookie_for(self, source: str) -> str | None:
        key = {"xiachufang": "XCF_COOKIE", "douguo": "DOUGUO_COOKIE", "xiangha": "XIANGHA_COOKIE"}.get(source)
        return os.getenv(key) if key else None

    def get(self, url: str, source: str, referer: str | None = None, tries: int = 3, timeout: int = 25):
        headers = {"User-Agent": random.choice(UA_POOL)}
        if referer:
            headers["Referer"] = referer
        ck = self.cookie_for(source)
        if ck:
            headers["Cookie"] = ck
        delay = 1.0
        for attempt in range(1, tries + 1):
            try:
                r = self.s.get(url, headers=headers, timeout=timeout)
                if r.status_code == 200:
                    if "image" in r.headers.get("Content-Type", ""):
                        return r.content
                    r.encoding = r.apparent_encoding or "utf-8"
                    return r.text
                if r.status_code in (403, 429, 503):
                    log.warning("[%s] %s -> %s（第 %d 次）", source, url, r.status_code, attempt)
                else:
                    log.debug("[%s] %s -> HTTP %s", source, url, r.status_code)
                    if r.status_code == 404:
                        return None
            except Exception as exc:  # noqa: BLE001
                log.warning("[%s] %s 异常: %s（第 %d 次）", source, url, exc, attempt)
            time.sleep(delay + random.uniform(0, 0.5))
            delay *= 2
        return None


# 站点配置：列表页 + 详情页选择器
SOURCES: dict[str, dict] = {
    "xiachufang": {
        "host": "https://www.xiachufang.com",
        "list_urls": [
            "https://www.xiachufang.com/category/40076/?page={page}",
            "https://www.xiachufang.com/category/40076/pop/?page={page}",
            "https://m.xiachufang.com/explore/",
            "https://m.xiachufang.com/category/40076/",
        ],
        "link_pat": r"/recipe/\d+/?$",
        "detail": {
            "title": ["h1.page-title", "h1.main-title", "h1"],
            "ing": ["div.ings li", "div.ingredients li", "table.ings tr"],
            "steps": ["div.steps li", "div.step", "ol.steps li"],
            "cover": ["div.cover img", "img.main-image", "div.recipe-cover img"],
            "desc": ["p.desc", "div.desc"],
        },
    },
    "douguo": {
        "host": "https://www.douguo.com",
        "list_urls": [
            "https://www.douguo.com/caipu/{page}",
            "https://m.douguo.com/caipu/{page}",
            "https://m.douguo.com/",
        ],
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
        "host": "https://www.xiangha.cn",
        "list_urls": [
            "https://www.xiangha.cn/caipu/c-jiachang/",
            "https://www.xiangha.cn/caipu/c-xiafan/",
            "https://www.xiangha.cn/caipu/c-kuaishoucai/",
            "https://www.xiangha.cn/caipu/z-sucai/",
            "https://www.xiangha.cn/caipu/z-tanggeng/",
            "https://www.xiangha.cn/caipu/c-zaocan/",
            "https://www.xiangha.cn/caipu/c-wancan/",
            "https://www.xiangha.cn/caipu/c-wucan/",
            "https://www.xiangha.cn/caipu/z-liangcai/",
            "https://www.xiangha.cn/caipu/c-errenshijie/",
        ],
        "link_pat": r"/caipu/\d+\.html$",
        "detail": {
            "title": ["h2.dish-title", "h1.dish-step-title", "h1"],
            "ing": [".rec_ing .cell a.link", ".rec_ing .cell"],
            "steps": ["#CookbookMake li p"],
            "cover": [".rec_pic .pic img", ".rec_pic .pic video", ".rec_pic img"],
            "desc": ["meta[name=description]"],
        },
    },
}


def clean(t: str | None) -> str:
    if not t:
        return ""
    return re.sub(r"\s+", " ", t.replace("\xa0", " ")).strip()


def first_sel(soup, sels):
    for s in sels:
        n = soup.select_one(s)
        if n:
            return n
    return None


def texts_sel(soup, sels):
    for s in sels:
        ns = soup.select(s)
        out = [clean(n.get_text(" ", strip=True)) for n in ns]
        out = [x for x in out if x]
        if out:
            return out
    return []


def parse_detail(html: str, url: str, source: str) -> dict | None:
    soup = BeautifulSoup(html, "lxml")
    cfg = SOURCES[source]["detail"]
    tnode = first_sel(soup, cfg["title"])
    title = clean(tnode.get_text(" ", strip=True)) if tnode else ""
    if source == "xiangha" and title.endswith("的做法"):
        title = title[: -len("的做法")]
    if not title:
        return None
    ings = texts_sel(soup, cfg["ing"])
    steps = texts_sel(soup, cfg["steps"])
    # 去掉步骤前的序号（如 "1."）
    steps = [re.sub(r"^\s*\d+[.、]\s*", "", s) for s in steps]
    if not ings or not steps:
        return None
    img_url = None
    cnode = first_sel(soup, cfg["cover"])
    if cnode is not None:
        img_url = (
            cnode.get("src")
            or cnode.get("data-src")
            or cnode.get("data-original")
            or cnode.get("poster")  # 视频菜谱用封面帧
        )
        if img_url:
            img_url = urljoin(url, img_url)
    if not img_url:
        og = soup.select_one('meta[property="og:image"]') or soup.select_one('meta[name="og:image"]')
        if og and og.get("content"):
            img_url = urljoin(url, og["content"])
    if not img_url:
        any_img = soup.select_one(".rec_pic img, .pic img, img[data-src]")
        if any_img is not None:
            img_url = any_img.get("data-src") or any_img.get("src")
            if img_url:
                img_url = urljoin(url, img_url)
    desc = None
    dnode = first_sel(soup, cfg["desc"])
    if dnode is not None:
        desc = clean(dnode.get("content") if dnode.name == "meta" else dnode.get_text(" ", strip=True)) or None
    return {
        "title": title,
        "source": source,
        "source_url": url,
        "ingredients": ings[:40],
        "steps": steps[:40],
        "description": desc,
        "image_remote": img_url,
    }


def download_cover(sess: Session, url: str | None, source: str, referer: str) -> str | None:
    if not url:
        return None
    if url.startswith("//"):
        url = "https:" + url
    if not url.startswith("http"):
        return None
    data = sess.get(url, source, referer=referer, tries=2)
    if not isinstance(data, (bytes, bytearray)) or len(data) < 1024:
        return None
    ext = os.path.splitext(urlparse(url).path)[1].lower()
    if ext not in (".jpg", ".jpeg", ".png", ".webp", ".gif"):
        ext = ".jpg"
    name = hashlib.sha1(url.encode()).hexdigest()[:16] + ext
    os.makedirs(IMAGE_DIR, exist_ok=True)
    with open(os.path.join(IMAGE_DIR, name), "wb") as f:
        f.write(data)
    return name


def collect_links(sess: Session, source: str, pages: int) -> list[str]:
    cfg = SOURCES[source]
    pat = re.compile(cfg["link_pat"])
    found, seen = [], set()
    urls = []
    if source == "xiangha":
        urls = cfg["list_urls"]
    else:
        for p in range(1, max(1, pages) + 1):
            for tpl in cfg["list_urls"]:
                urls.append(tpl.format(page=p))
    for url in urls:
        html = sess.get(url, source, tries=1)
        if not html:
            continue
        soup = BeautifulSoup(html, "lxml")
        got = 0
        for a in soup.find_all("a", href=True):
            full = urljoin(cfg["host"] + "/", a["href"])
            if pat.search(urlparse(full).path) and full not in seen:
                seen.add(full)
                found.append(full)
                got += 1
        log.info("[%s] %s 发现 %d 个链接", source, url, got)
        time.sleep(random.uniform(0.5, 1.0))
    log.info("[%s] 合计 %d 个详情链接", source, len(found))
    return found


def scrape_source(sess: Session, source: str, pages: int, limit: int, known: set[str] | None = None) -> list[dict]:
    links = collect_links(sess, source, pages)
    known = known or set()
    out = []
    for i, link in enumerate(links, 1):
        if len(out) >= limit:
            break
        if link in known:
            continue  # 已入库，跳过，保证每次都能推进到新菜谱
        html = sess.get(link, source, referer=SOURCES[source]["host"] + "/")
        if not html:
            continue
        item = parse_detail(html, link, source)
        if not item:
            log.warning("[%s] 解析失败: %s", source, link)
            continue
        item["image_path"] = download_cover(sess, item.pop("image_remote"), source, link)
        out.append(item)
        log.info("[%s] %d/%d ✓ %s（食材%d 步骤%d 图%s）", source, i, len(links), item["title"],
                 len(item["ingredients"]), len(item["steps"]), item["image_path"] or "无")
        time.sleep(random.uniform(0.6, 1.4))
    return out


def _thread_session() -> Session:
    local = threading.local()
    if not hasattr(local, "sess"):
        local.sess = Session()
    return local.sess


def scrape_xiangha_bulk(pages: int, new_pages: int, limit: int, known: set[str], workers: int = 6) -> list[dict]:
    """按分类批量抓取香哈菜谱（分类页 + 最新页 + 详情页），返回带 category 的条目。"""
    sess = Session()
    jobs: list[tuple[str, str]] = []
    for slug, name in XIANGHA_CATEGORIES.items():
        for p in range(1, max(1, pages) + 1):
            url = f"https://www.xiangha.cn/caipu/{slug}/" if p == 1 else f"https://www.xiangha.cn/caipu/{slug}/{p}/"
            jobs.append((url, name))
    # 最新菜谱分页（可持续翻页获取大量新菜谱）
    for p in range(1, max(0, new_pages) + 1):
        jobs.append((f"https://www.xiangha.cn/caipu/new/{p}/", "最新菜谱"))

    link_cat: dict[str, str] = {}
    for url, cat in jobs:
        html = sess.get(url, "xiangha", tries=1)
        if not html:
            continue
        soup = BeautifulSoup(html, "lxml")
        got = 0
        for a in soup.find_all("a", href=True):
            full = urljoin("https://www.xiangha.cn/", a["href"])
            if re.search(r"/caipu/\d+\.html$", urlparse(full).path):
                if full not in link_cat:
                    link_cat[full] = cat
                    got += 1
        log.info("[xiangha] %s 新增链接 %d（累计 %d）", cat, got, len(link_cat))

    targets = [(u, c) for u, c in link_cat.items() if u not in known][:limit]
    log.info("[xiangha] 待抓取 %d 条（已跳过 %d 条已入库）", len(targets), len(link_cat) - len([u for u, _ in targets]))

    out: list[dict] = []
    lock = threading.Lock()

    def work(pair: tuple[str, str]) -> dict | None:
        url, cat = pair
        s = _thread_session()
        html = s.get(url, "xiangha", referer="https://www.xiangha.cn/")
        if not html:
            return None
        item = parse_detail(html, url, "xiangha")
        if not item:
            return None
        item["category"] = cat if cat not in ("最新菜谱",) else guess_category(item.get("title", ""), item.get("ingredients", []))
        item["image_path"] = download_cover(s, item.pop("image_remote"), "xiangha", url)
        return item

    with ThreadPoolExecutor(max_workers=workers) as ex:
        futures = {ex.submit(work, t): t for t in targets}
        done = 0
        for fut in as_completed(futures):
            done += 1
            try:
                item = fut.result()
            except Exception as exc:  # noqa: BLE001
                log.warning("抓取异常: %s", exc)
                continue
            if item:
                with lock:
                    out.append(item)
            if done % 20 == 0:
                log.info("[xiangha] 进度 %d/%d，成功 %d", done, len(targets), len(out))
    log.info("[xiangha] 完成，成功 %d 条", len(out))
    return out


def guess_category(title: str, ings: list[str]) -> str:
    """根据标题/食材关键词推断分类（用于无分类来源或“最新菜谱”）。"""
    t = title or ""
    rules = [
        ("汤羹", ["汤", "羹", "煲"]),
        ("粥品", ["粥"]),
        ("凉菜", ["凉拌", "拌", "沙拉"]),
        ("烘焙", ["蛋糕", "面包", "吐司", "饼干", "曲奇", "蛋挞", "慕斯", "布丁", "派", "贝果", "马芬"]),
        ("甜品", ["甜品", "糖水", "西米露", "奶冻", "双皮奶", "冰"]),
        ("早餐", ["早餐", "馒头", "包子", "豆浆", "煎饼", "油条", "三明治"]),
        ("主食", ["米饭", "炒饭", "面条", "拌面", "饺子", "馄饨", "烙饼", "花卷", "焖饭"]),
        ("下饭菜", ["下饭", "回锅", "红烧", "干锅", "小炒"]),
        ("素菜", ["素", "青菜", "西兰花", "豆腐", "茄子", "土豆丝"]),
    ]
    for cat, kws in rules:
        for kw in kws:
            if kw in t:
                return cat
    ing_text = " ".join(ings or [])
    for cat, kws in rules:
        for kw in kws:
            if kw in ing_text:
                return cat
    return "家常菜"


def load_existing() -> list[dict]:
    if not os.path.exists(DATA_FILE):
        return []
    try:
        with open(DATA_FILE, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, list) else []
    except Exception:  # noqa: BLE001
        return []


def merge(existing: list[dict], new_items: list[dict]) -> list[dict]:
    by_key: dict[str, dict] = {}
    for item in existing + new_items:
        key = (item.get("source_url") or "").strip() or f"{item.get('source','')}|{item.get('title','')}"
        if key in by_key:
            merged = dict(by_key[key])
            for k, v in item.items():
                if v:
                    merged[k] = v
            by_key[key] = merged
        else:
            by_key[key] = dict(item)
    items = list(by_key.values())
    items.sort(key=lambda x: (x.get("source", ""), x.get("category", ""), x.get("title", "")))
    for i, it in enumerate(items, 1):
        it["id"] = i
        img = it.get("image_path")
        it["image_url"] = f"/static/images/recipes/{img}" if img else None
        it.setdefault("category", "其他")
        it.pop("image_remote", None)
    return items


def save(items: list[dict]) -> None:
    os.makedirs(os.path.dirname(DATA_FILE), exist_ok=True)
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=2)
    log.info("已写入 %s，共 %d 条菜谱", DATA_FILE, len(items))


def main() -> int:
    p = argparse.ArgumentParser(description="三站菜谱采集")
    p.add_argument("--source", default="all")
    p.add_argument("--pages", type=int, default=1)
    p.add_argument("--new-pages", type=int, default=0, dest="new_pages", help="香哈最新菜谱翻页数")
    p.add_argument("--limit", type=int, default=40)
    p.add_argument("--merge-only", action="store_true")
    args = p.parse_args()

    existing = load_existing()
    if args.merge_only:
        save(merge(existing, []))
        return 0

    targets = list(SOURCES) if args.source == "all" else [args.source]
    sess = Session()
    known = {x.get("source_url") for x in existing if x.get("source_url")}
    all_new: list[dict] = []
    for src in targets:
        if src not in SOURCES:
            log.error("未知来源: %s", src)
            continue
        try:
            if src == "xiangha":
                got = scrape_xiangha_bulk(args.pages, args.new_pages, args.limit, known)
            else:
                got = scrape_source(sess, src, args.pages, args.limit, known)
            log.info("[%s] 本次成功 %d 条", src, len(got))
            all_new.extend(got)
        except Exception as exc:  # noqa: BLE001
            log.error("[%s] 抓取异常: %s", src, exc)

    if not all_new and existing:
        log.warning("本次未抓到新数据，保留现有 %d 条，不覆盖", len(existing))
        save(merge(existing, []))
        return 0

    merged = merge(existing, all_new)
    save(merged)
    dist: dict[str, int] = {}
    for it in merged:
        dist[it.get("source", "?")] = dist.get(it.get("source", "?"), 0) + 1
    log.info("库存分布: %s", dist)
    return 0 if all_new else 2


if __name__ == "__main__":
    sys.exit(main())
