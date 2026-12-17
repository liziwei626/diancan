#!/usr/bin/env python3
"""构建 GitHub Pages 站点。

产出：
    site/*.html                  页面（绝对路径改写为相对路径，适配 /<repo>/ 子路径）
    site/static/js/github-store.js  GitHub 存储层（JS 直连 Contents API）
    site/data/recipes.json       菜谱数据（优先使用爬虫产出的真实数据）
    site/static/images/recipes/  菜谱图片

用法: python scripts/build_static_site.py --out site
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIC = os.path.join(ROOT, "static")
DATA = os.path.join(ROOT, "data")
RECIPES_JSON = os.path.join(DATA, "recipes.json")
SEED_JSON = os.path.join(DATA, "seed_recipes.json")

PAGES = [
    "index.html",
    "recipe.html",
    "login.html",
    "register.html",
    "cart.html",
    "orders.html",
    "admin.html",
    "combo.html",
    "setup.html",
]

STORE_TAG = '<script src="static/js/github-store.js"></script>\n  <script src="static/js/app.js"></script>'
OLD_SCRIPT_TAG = '<script src="/static/js/app.js"></script>'

REPLACEMENTS: list[tuple[str, str]] = [
    ('href="/static/', 'href="static/'),
    ('src="/static/', 'src="static/'),
    ('href="/recipe?id=', 'href="recipe.html?id='),
    ('href="/cart"', 'href="cart.html"'),
    ('href="/combo"', 'href="combo.html"'),
    ('href="/orders"', 'href="orders.html"'),
    ('href="/login"', 'href="login.html"'),
    ('href="/register"', 'href="register.html"'),
    ('href="/admin/orders"', 'href="admin.html"'),
    ('href="/setup"', 'href="setup.html"'),
    ('href="/"', 'href="index.html"'),
    ('href: "/cart"', 'href: "cart.html"'),
    ('href: "/combo"', 'href: "combo.html"'),
    ('href: "/orders"', 'href: "orders.html"'),
    ('href: "/setup"', 'href: "setup.html"'),
    ('href: "/"', 'href: "index.html"'),
    ('location.href = "/login"', 'location.href = "login.html"'),
    ('location.href = "/cart"', 'location.href = "cart.html"'),
    ('location.href = "/setup"', 'location.href = "setup.html"'),
    ('location.href = "/orders"', 'location.href = "orders.html"'),
    ('location.href = "/combo"', 'location.href = "combo.html"'),
    ('location.href = "/"', 'location.href = "index.html"'),
]

FORBIDDEN = ['href="/', 'src="/', 'location.href = "/']


def rewrite_text(text: str, name: str) -> str:
    if OLD_SCRIPT_TAG not in text:
        raise SystemExit(f"{name}: 未找到 app.js 引用标签，请检查源文件")
    text = text.replace(OLD_SCRIPT_TAG, STORE_TAG)
    for old, new in REPLACEMENTS:
        text = text.replace(old, new)
    for pat in FORBIDDEN:
        if pat in text:
            raise SystemExit(f"{name}: 改写后仍包含绝对路径残留 {pat!r}")
    return text


def load_recipes() -> list[dict]:
    """优先使用“索引+按需详情”的 data/index.json；否则用全量 data/recipes.json。"""
    index_path = os.path.join(DATA, "index.json")
    for path in (index_path, RECIPES_JSON):
        if not os.path.exists(path):
            continue
        try:
            data = json.load(open(path, encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        if isinstance(data, list) and data:
            n_full = sum(1 for x in data if x.get("has_detail") or (x.get("ingredients") and x.get("steps")))
            print(f"使用 {os.path.basename(path)}：{len(data)} 条（含完整做法 {n_full} 条）")
            return data

    print("未找到 data/recipes.json，回退到 seed_recipes.json")
    with open(SEED_JSON, "r", encoding="utf-8") as f:
        seed = json.load(f)
    items = []
    for i, r in enumerate(seed, 1):
        img = r.get("image_path")
        items.append({
            "id": i,
            "title": r["title"],
            "source": r.get("source", "manual"),
            "source_url": r.get("source_url"),
            "ingredients": r.get("ingredients", []),
            "steps": r.get("steps", []),
            "description": r.get("description"),
            "image_url": f"/static/images/recipes/{img}" if img else None,
            "created_at": None,
        })
    return items


def copy_store_defaults(out: str) -> None:
    """把仓库里已有的用户/订单数据一并带上（若存在）。"""
    for sub in ("users", "orders"):
        src = os.path.join(DATA, "store", sub)
        if not os.path.isdir(src):
            continue
        dst = os.path.join(out, "data", "store", sub)
        os.makedirs(dst, exist_ok=True)
        for name in os.listdir(src):
            if name.endswith(".json"):
                shutil.copyfile(os.path.join(src, name), os.path.join(dst, name))


def main() -> int:
    p = argparse.ArgumentParser(description="构建 GitHub Pages 站点")
    p.add_argument("--out", default="site")
    args = p.parse_args()

    out = os.path.abspath(args.out)
    if os.path.exists(out):
        shutil.rmtree(out)
    os.makedirs(os.path.join(out, "static", "js"))
    os.makedirs(os.path.join(out, "static", "css"))
    os.makedirs(os.path.join(out, "data"))

    for page in PAGES:
        src = os.path.join(STATIC, page)
        if not os.path.exists(src):
            raise SystemExit(f"缺少页面文件: {src}")
        with open(src, "r", encoding="utf-8") as f:
            text = f.read()
        with open(os.path.join(out, page), "w", encoding="utf-8") as f:
            f.write(rewrite_text(text, page))

    shutil.copyfile(os.path.join(STATIC, "css", "style.css"),
                    os.path.join(out, "static", "css", "style.css"))

    # github-store.js 原样复制（内部逻辑不依赖站点绝对路径）
    shutil.copyfile(os.path.join(STATIC, "js", "github-store.js"),
                    os.path.join(out, "static", "js", "github-store.js"))

    with open(os.path.join(STATIC, "js", "app.js"), "r", encoding="utf-8") as f:
        app_js = f.read()
    for old, new in REPLACEMENTS:
        app_js = app_js.replace(old, new)
    with open(os.path.join(out, "static", "js", "app.js"), "w", encoding="utf-8") as f:
        f.write(app_js)

    items = load_recipes()
    # Pages 部署在 /<repo>/ 子路径下，绝对路径会 404，统一改成相对路径
    for it in items:
        u = it.get("image_url")
        if isinstance(u, str) and u.startswith("/"):
            it["image_url"] = u.lstrip("/")
    with open(os.path.join(out, "data", "recipes.json"), "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=2)
    # 同时提供 index.json（前端优先读取该文件）
    with open(os.path.join(out, "data", "index.json"), "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=2)

    src_img = os.path.join(STATIC, "images", "recipes")
    dst_img = os.path.join(out, "static", "images", "recipes")
    os.makedirs(dst_img, exist_ok=True)
    n_img = 0
    if os.path.exists(src_img):
        for name in os.listdir(src_img):
            if name.startswith("."):
                continue
            shutil.copyfile(os.path.join(src_img, name), os.path.join(dst_img, name))
            n_img += 1

    copy_store_defaults(out)

    with open(os.path.join(out, ".nojekyll"), "w") as f:
        f.write("")

    by_src: dict[str, int] = {}
    for it in items:
        by_src[it.get("source", "?")] = by_src.get(it.get("source", "?"), 0) + 1
    print(f"构建完成: {out}")
    print(f"  菜谱 {len(items)} 条 {by_src}，图片 {n_img} 个，页面 {len(PAGES)} 个")
    return 0


if __name__ == "__main__":
    sys.exit(main())