"""菜谱采集脚本：从下厨房 / 豆果美食 / 香哈 采集文字菜谱与图片。

用法:
    python scripts/scrape_recipes.py --source xiachufang --pages 2 --limit 30
    python scripts/scrape_recipes.py --source all --pages 1 --limit 20
    python scripts/scrape_recipes.py --seed            # 仅载入 data/seed_recipes.json

设计说明:
- 采集到的图片下载到 static/images/recipes/<hash>.jpg，数据库保存相对文件名。
- 由于 Render 免费版无持久磁盘，图片随仓库一起提交（见 workflow），
  或用 GitHub Release 归档，数据库存相对路径即可。
- 各站点结构会变化，选择器集中在 SOURCES 中，便于维护；采集失败会记录并跳过，不影响整体流程。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from urllib.parse import urljoin

# 允许直接运行
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import logging  # noqa: E402

import requests  # noqa: E402
from bs4 import BeautifulSoup  # noqa: E402

from app.config import settings  # noqa: E402
from app.database import SessionLocal, init_db  # noqa: E402
from app.models import Recipe  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("recipe_hub.scraper")

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/122.0 Safari/537.36"
    ),
    "Accept-Language": "zh-CN,zh;q=0.9",
}

# 每个来源的列表页 URL 模板与选择器（按站点实际结构调整）
SOURCES = {
    "xiachufang": {
        "list_url": "https://www.xiachufang.com/category/{page}/",
        "item_selector": "a.recipe-link, div.normal-recipe a, li a[href*='/recipe/']",
        "detail": {
            "title": "h1.page-title, h1",
            "ingredients": "div.ings li, div.ingredients li, table.ings tr",
            "steps": "div.steps li, ol.steps li, div.step",
            "image": "div.cover img, img.main-image, img",
            "description": "p.desc, div.desc",
        },
    },
    "douguo": {
        "list_url": "https://www.douguo.com/caipu/{page}.html",
        "item_selector": "a[href*='/caipu/'], div.recipe-list a",
        "detail": {
            "title": "h1, div.title",
            "ingredients": "div.materials li, ul.materials li, div.ing li",
            "steps": "div.steps li, ol.steps li, div.step-content",
            "image": "div.img img, img.main_img, img",
            "description": "div.summary, p.desc",
        },
    },
    "xiangha": {
        "list_url": "https://www.xiangha.com/caipu/{page}.html",
        "item_selector": "a[href*='/caipu/'], div.recipe-list a",
        "detail": {
            "title": "h1, div.title",
            "ingredients": "div.materials li, ul.materials li, div.ing li",
            "steps": "div.steps li, ol.steps li, div.step",
            "image": "div.img img, img.main_img, img",
            "description": "div.summary, p.desc",
        },
    },
}

_session = requests.Session()
_session.headers.update(HEADERS)


def _get(url: str) -> str | None:
    try:
        resp = _session.get(url, timeout=20)
        resp.raise_for_status()
        resp.encoding = resp.apparent_encoding or "utf-8"
        return resp.text
    except Exception as exc:  # noqa: BLE001
        logger.warning("请求失败 %s: %s", url, exc)
        return None


def _texts(soup: BeautifulSoup, selector: str) -> list[str]:
    out: list[str] = []
    for node in soup.select(selector):
        t = node.get_text(" ", strip=True)
        if t:
            out.append(t)
    return out


def _first_text(soup: BeautifulSoup, selector: str) -> str | None:
    node = soup.select_one(selector)
    return node.get_text(" ", strip=True) if node else None


def _download_image(img_url: str) -> str | None:
    """下载图片到 static/images/recipes/，返回相对文件名。"""
    if not img_url:
        return None
    try:
        resp = _session.get(img_url, timeout=30)
        resp.raise_for_status()
        ext = os.path.splitext(img_url.split("?")[0])[1].lower() or ".jpg"
        if ext not in (".jpg", ".jpeg", ".png", ".webp", ".gif"):
            ext = ".jpg"
        name = hashlib.md5(img_url.encode("utf-8")).hexdigest() + ext
        os.makedirs(settings.IMAGE_DIR, exist_ok=True)
        path = os.path.join(settings.IMAGE_DIR, name)
        if not os.path.exists(path):
            with open(path, "wb") as f:
                f.write(resp.content)
        return name
    except Exception as exc:  # noqa: BLE001
        logger.warning("下载图片失败 %s: %s", img_url, exc)
        return None


def parse_detail(url: str, cfg: dict) -> dict | None:
    html = _get(url)
    if not html:
        return None
    soup = BeautifulSoup(html, "lxml")
    d = cfg["detail"]

    title = _first_text(soup, d["title"])
    if not title:
        return None
    ingredients = _texts(soup, d["ingredients"])
    steps = _texts(soup, d["steps"])

    img_node = soup.select_one(d["image"])
    img_url = None
    if img_node and img_node.get("src"):
        img_url = urljoin(url, img_node["src"])
    image_path = _download_image(img_url) if img_url else None

    return {
        "title": title,
        "source_url": url,
        "ingredients": ingredients,
        "steps": steps,
        "description": _first_text(soup, d["description"]),
        "image_path": image_path,
    }


def scrape_source(source: str, pages: int, limit: int) -> int:
    cfg = SOURCES[source]
    db = SessionLocal()
    created = 0
    seen: set[str] = set()
    try:
        for page in range(1, pages + 1):
            if created >= limit:
                break
            list_url = cfg["list_url"].format(page=page)
            html = _get(list_url)
            if not html:
                continue
            soup = BeautifulSoup(html, "lxml")
            links = []
            for a in soup.select(cfg["item_selector"]):
                href = a.get("href")
                if not href:
                    continue
                full = urljoin(list_url, href)
                if full not in seen:
                    seen.add(full)
                    links.append(full)

            for link in links:
                if created >= limit:
                    break
                # 去重：相同 source_url 已存在则跳过
                if db.query(Recipe).filter(Recipe.source_url == link).first():
                    continue
                data = parse_detail(link, cfg)
                if not data:
                    continue
                recipe = Recipe(
                    title=data["title"],
                    source=source,
                    source_url=data["source_url"],
                    ingredients=json.dumps(data["ingredients"], ensure_ascii=False),
                    steps=json.dumps(data["steps"], ensure_ascii=False),
                    description=data["description"],
                    image_path=data["image_path"],
                )
                db.add(recipe)
                db.commit()
                created += 1
                logger.info("采集成功 [%s] %s", source, data["title"])
                time.sleep(1)  # 温和限速
    finally:
        db.close()
    return created


def load_seed() -> int:
    from app.seed import load_seed_recipes

    init_db()
    db = SessionLocal()
    try:
        return load_seed_recipes(db)
    finally:
        db.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="菜谱采集")
    parser.add_argument("--source", default="all", help="xiachufang/douguo/xiangha/all")
    parser.add_argument("--pages", type=int, default=1)
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--seed", action="store_true", help="仅载入本地示例数据")
    args = parser.parse_args()

    init_db()
    if args.seed:
        n = load_seed()
        logger.info("载入示例菜谱 %s 条", n)
        return 0

    targets = list(SOURCES.keys()) if args.source == "all" else [args.source]
    total = 0
    for src in targets:
        if src not in SOURCES:
            logger.warning("未知来源: %s", src)
            continue
        try:
            n = scrape_source(src, args.pages, args.limit)
            total += n
            logger.info("来源 %s 采集 %s 条", src, n)
        except Exception as exc:  # noqa: BLE001
            logger.error("来源 %s 采集异常: %s", src, exc)
    logger.info("合计采集 %s 条", total)
    return 0


if __name__ == "__main__":
    sys.exit(main())
