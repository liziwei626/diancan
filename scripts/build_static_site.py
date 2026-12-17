#!/usr/bin/env python3
"""构建 GitHub Pages 可用的静态演示站。

- 复制 static/ 页面到输出目录，并把站点绝对路径改写为相对路径
  （Pages 项目站点发布在 /<repo>/ 子路径下，绝对路径会 404）
- 在 app.js 之前注入 demo-api.js（Pages 上用浏览器本地数据模拟 API）
- 从 data/seed_recipes.json 生成 data/recipes.json
- 复制 css/js/图片资源，写入 .nojekyll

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
SEED = os.path.join(ROOT, "data", "seed_recipes.json")

PAGES = [
    "index.html",
    "recipe.html",
    "login.html",
    "register.html",
    "cart.html",
    "orders.html",
    "admin.html",
]

OLD_SCRIPT_TAG = '<script src="/static/js/app.js"></script>'
NEW_SCRIPT_TAG = (
    '<script src="static/js/demo-api.js"></script>\n'
    '  <script src="static/js/app.js"></script>'
)

# (旧, 新) —— 覆盖 HTML 属性、JS 模板字符串、JS 对象字面量三种形态
REPLACEMENTS: list[tuple[str, str]] = [
    # 静态资源
    ('href="/static/', 'href="static/'),
    ('src="/static/', 'src="static/'),
    # 页面链接（模板字符串中的 href 属性）
    ('href="/recipe?id=', 'href="recipe.html?id='),
    ('href="/cart"', 'href="cart.html"'),
    ('href="/orders"', 'href="orders.html"'),
    ('href="/login"', 'href="login.html"'),
    ('href="/register"', 'href="register.html"'),
    ('href="/admin/orders"', 'href="admin.html"'),
    ('href="/"', 'href="index.html"'),
    # app.js 导航对象字面量
    ('href: "/cart"', 'href: "cart.html"'),
    ('href: "/orders"', 'href: "orders.html"'),
    ('href: "/"', 'href: "index.html"'),
    # JS 跳转
    ('location.href = "/login"', 'location.href = "login.html"'),
    ('location.href = "/orders"', 'location.href = "orders.html"'),
    ('location.href = "/"', 'location.href = "index.html"'),
]

# 改写后不允许再出现的绝对路径残留（fetch('/api/...') 由 shim 拦截，不受影响）
FORBIDDEN = ['href="/', 'src="/', 'location.href = "/']


def rewrite_text(text: str, name: str, force_demo: bool = False) -> str:
    if OLD_SCRIPT_TAG not in text:
        raise SystemExit(f"{name}: 未找到 app.js 引用标签，请检查源文件")
    prefix = '<script>window.FORCE_DEMO_API = true;</script>\n  ' if force_demo else ''
    text = text.replace(OLD_SCRIPT_TAG, prefix + NEW_SCRIPT_TAG)
    for old, new in REPLACEMENTS:
        text = text.replace(old, new)
    for pat in FORBIDDEN:
        if pat in text:
            raise SystemExit(f"{name}: 改写后仍包含绝对路径残留 {pat!r}")
    return text


def build_recipes_json() -> list[dict]:
    with open(SEED, "r", encoding="utf-8") as f:
        seed = json.load(f)
    items = []
    for i, r in enumerate(seed, 1):
        image_path = r.get("image_path")
        items.append(
            {
                "id": i,
                "title": r["title"],
                "source": r.get("source", "manual"),
                "source_url": r.get("source_url"),
                "ingredients": r.get("ingredients", []),
                "steps": r.get("steps", []),
                "description": r.get("description"),
                "image_url": f"static/images/recipes/{image_path}" if image_path else None,
                "created_at": None,
            }
        )
    return items


def main() -> int:
    parser = argparse.ArgumentParser(description="构建 GitHub Pages 静态演示站")
    parser.add_argument("--out", default="site", help="输出目录（默认 site）")
    parser.add_argument(
        "--force-demo", action="store_true",
        help="强制激活演示 API 模拟层（用于在 localhost 等非 github.io 域名下预览）",
    )
    args = parser.parse_args()

    out = os.path.abspath(args.out)
    if os.path.exists(out):
        shutil.rmtree(out)
    os.makedirs(os.path.join(out, "static", "js"))
    os.makedirs(os.path.join(out, "static", "css"))
    os.makedirs(os.path.join(out, "data"))

    # 1. 页面
    for page in PAGES:
        src = os.path.join(STATIC, page)
        if not os.path.exists(src):
            raise SystemExit(f"缺少页面文件: {src}")
        with open(src, "r", encoding="utf-8") as f:
            text = f.read()
        with open(os.path.join(out, page), "w", encoding="utf-8") as f:
            f.write(rewrite_text(text, page, force_demo=args.force_demo))

    # 2. CSS
    shutil.copyfile(
        os.path.join(STATIC, "css", "style.css"),
        os.path.join(out, "static", "css", "style.css"),
    )

    # 3. JS：demo-api 原样复制；app.js 做同样的路径改写
    shutil.copyfile(
        os.path.join(STATIC, "js", "demo-api.js"),
        os.path.join(out, "static", "js", "demo-api.js"),
    )
    with open(os.path.join(STATIC, "js", "app.js"), "r", encoding="utf-8") as f:
        app_js = f.read()
    for old, new in REPLACEMENTS:
        app_js = app_js.replace(old, new)
    with open(os.path.join(out, "static", "js", "app.js"), "w", encoding="utf-8") as f:
        f.write(app_js)

    # 4. 种子数据
    items = build_recipes_json()
    with open(os.path.join(out, "data", "recipes.json"), "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=2)

    # 5. 图片（如有）
    src_img = os.path.join(STATIC, "images", "recipes")
    dst_img = os.path.join(out, "static", "images", "recipes")
    os.makedirs(dst_img, exist_ok=True)
    if os.path.exists(src_img):
        for name in os.listdir(src_img):
            if name.startswith("."):
                continue
            shutil.copyfile(os.path.join(src_img, name), os.path.join(dst_img, name))

    # 6. 禁用 Jekyll 处理
    with open(os.path.join(out, ".nojekyll"), "w") as f:
        f.write("")

    count = len(PAGES) + 2 + 1  # 页面 + js + css
    print(f"构建完成: {out} ({count}+ 文件, {len(items)} 条菜谱)")
    return 0


if __name__ == "__main__":
    sys.exit(main())