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
import hashlib
import json
import os
import re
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
    ('href="/"', 'href="index.html"'),
    ('href: "/cart"', 'href: "cart.html"'),
    ('href: "/combo"', 'href: "combo.html"'),
    ('href: "/orders"', 'href: "orders.html"'),
    ('href: "/"', 'href: "index.html"'),
    ('location.href = "/login"', 'location.href = "login.html"'),
    ('location.href = "/cart"', 'location.href = "cart.html"'),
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


def norm_title(title: str) -> str:
    """把“同名不同做法”的菜名归一化，用于合并。"""
    t = re.sub(r"[（(【\[].*?[)）】\]]", "", title or "")
    t = re.sub(r"[\s·\-—_~～!！?？,，.。:：]+", "", t)
    for suf in ("的做法", "做法", "的家常做法", "家常版", "正宗", "图解", "视频", "教程"):
        t = t.replace(suf, "")
    return t.strip().lower()


def build_groups(items: list[dict]) -> tuple[dict, dict]:
    """按归一化菜名分组，返回 (gid -> 组成信息, gid -> 成员列表)。"""
    buckets: dict[str, list[dict]] = {}
    for it in items:
        title = it.get("title") or ""
        if not title or title.startswith("菜谱 #"):
            continue
        key = norm_title(title)
        if len(key) < 2:
            continue
        gid = hashlib.sha1(key.encode("utf-8")).hexdigest()[:10]
        it["g"] = gid
        buckets.setdefault(gid, []).append(it)

    groups: dict[str, dict] = {}
    for gid, members in buckets.items():
        groups[gid] = {
            "t": members[0]["title"],
            "n": len(members),
            "v": [
                {"id": m["id"], "title": m["title"], "img": m.get("img"), "d": m.get("d", 0)}
                for m in members
            ],
        }
        for m in members:
            m["n"] = len(members)
    return groups, buckets


def load_data() -> tuple[list[dict], dict]:
    """读取轻量索引 data/index.json + 详情表 data/details.json（兼容旧 recipes.json）。"""
    index_path = os.path.join(DATA, "index.json")
    details_path = os.path.join(DATA, "details.json")
    if os.path.exists(index_path):
        try:
            items = json.load(open(index_path, encoding="utf-8")) or []
        except Exception:  # noqa: BLE001
            items = []
        details = {}
        if os.path.exists(details_path):
            try:
                details = json.load(open(details_path, encoding="utf-8")) or {}
            except Exception:  # noqa: BLE001
                details = {}
        if isinstance(items, list) and items:
            print(f"使用 index.json：{len(items)} 条（详情 {len(details)} 条）")
            # 合并后台补全的标题/封面/分类
            titles_path = os.path.join(DATA, "titles.json")
            if os.path.exists(titles_path):
                try:
                    tt = json.load(open(titles_path, encoding="utf-8"))
                except Exception:  # noqa: BLE001
                    tt = {}
                merged = 0
                for it in items:
                    t = tt.get(str(it["id"]))
                    if not t:
                        continue
                    if not it.get("title") or str(it.get("title")).startswith("菜谱 #"):
                        it["title"] = t.get("t") or it.get("title")
                        merged += 1
                    if not it.get("img") and t.get("m"):
                        it["img"] = t["m"]
                    if (not it.get("category") or it.get("category") == "其他") and t.get("c"):
                        it["category"] = t["c"]
                if merged:
                    print(f"合并 titles.json：补标题 {merged} 条")
            return items, details

    if os.path.exists(RECIPES_JSON):
        legacy = json.load(open(RECIPES_JSON, encoding="utf-8")) or []
        details = {}
        items = []
        for x in legacy:
            if x.get("ingredients") and x.get("steps"):
                details[str(x["id"])] = {
                    "ingredients": x["ingredients"],
                    "steps": x["steps"],
                    "description": x.get("description"),
                }
            items.append({
                "id": x.get("id"),
                "title": x.get("title"),
                "category": x.get("category") or "其他",
                "source": x.get("source", "manual"),
                "source_url": x.get("source_url"),
                "img": x.get("image_path"),
            })
        print(f"使用 recipes.json 回退：{len(items)} 条")
        return items, details

    print("未找到索引数据，回退到 seed_recipes.json")
    seed = json.load(open(SEED_JSON, encoding="utf-8"))
    items = []
    for i, r in enumerate(seed, 1):
        items.append({
            "id": i,
            "title": r["title"],
            "category": r.get("category", "其他"),
            "source": r.get("source", "manual"),
            "source_url": r.get("source_url"),
            "img": r.get("image_path"),
        })
    return items, {}


def copy_store_defaults(out: str) -> None:
    """把仓库里已有的用户/订单/搭配数据一并带上，并生成聚合 db.json。"""
    db: dict = {"users": {}, "orders": {}, "combos": {}}
    for sub, key in (("users", "users"), ("orders", "orders"), ("combos", "combos")):
        src = os.path.join(DATA, "store", sub)
        if not os.path.isdir(src):
            continue
        dst = os.path.join(out, "data", "store", sub)
        os.makedirs(dst, exist_ok=True)
        for name in os.listdir(src):
            if not name.endswith(".json"):
                continue
            shutil.copyfile(os.path.join(src, name), os.path.join(dst, name))
            try:
                obj = json.load(open(os.path.join(src, name), encoding="utf-8"))
            except Exception:  # noqa: BLE001
                continue
            if key == "users":
                if obj.get("username"):
                    db["users"][str(obj["username"]).lower()] = obj
            elif obj.get("id") is not None:
                db[key][str(obj["id"])] = obj
    os.makedirs(os.path.join(out, "data", "store"), exist_ok=True)
    with open(os.path.join(out, "data", "store", "db.json"), "w", encoding="utf-8") as f:
        json.dump(db, f, ensure_ascii=False, indent=2)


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

    items, details = load_data()
    # Pages 部署在 /<repo>/ 子路径下，绝对路径会 404；本地图片统一存文件名，远端图保留 URL
    for it in items:
        img = it.get("img") or it.get("image_url")
        if isinstance(img, str):
            img = img.replace("/static/images/recipes/", "").lstrip("/")
        it["img"] = img
        it.pop("image_url", None)
        it["d"] = 1 if (str(it["id"]) in details) else 0
        # 香哈条目可反推来源与链接，去掉冗余字段以压缩体积
        if it.get("source") == "xiangha" and (it.get("source_url") or "").endswith(f"/caipu/{it['id']}.html"):
            it.pop("source", None)
            it.pop("source_url", None)

    def _titled(x: dict) -> bool:
        t = x.get("title") or ""
        return bool(t) and not t.startswith("菜谱 #")

    # 有标题的排前面：首屏分片即是有内容的菜谱，浏览体验优先
    items.sort(key=lambda x: (0 if _titled(x) else 1, x["id"]))
    titled_count = sum(1 for x in items if _titled(x))

    # 同名菜合并：同名不同做法归为一组，详情页展示“做法1/做法2/…”
    groups, _buckets = build_groups(items)
    variants = {gid: g for gid, g in groups.items() if g["n"] > 1}

    # 索引分片：首片先加载，其余按需（避免一次性下载几十 MB）
    shard_dir = os.path.join(out, "data", "index")
    os.makedirs(shard_dir, exist_ok=True)
    SHARD_SIZE = 5000
    shards = []
    for i in range(0, len(items), SHARD_SIZE):
        chunk = items[i:i + SHARD_SIZE]
        name = f"shard-{i // SHARD_SIZE:03d}.json"
        with open(os.path.join(shard_dir, name), "w", encoding="utf-8") as f:
            json.dump(chunk, f, ensure_ascii=False, separators=(",", ":"))
        shards.append({
            "file": name,
            "count": len(chunk),
            "from": chunk[0]["id"] if chunk else 0,
            "to": chunk[-1]["id"] if chunk else 0,
        })

    cat_counter: dict[str, int] = {}
    for it in items:
        c = it.get("category") or "其他"
        cat_counter[c] = cat_counter.get(c, 0) + 1
    manifest = {
        "total": len(items),
        "titled_count": titled_count,
        "group_count": len(groups),
        "detail_count": len(details),
        "shard_size": SHARD_SIZE,
        "shards": shards,
        "categories": [{"name": k, "count": v} for k, v in sorted(cat_counter.items(), key=lambda kv: -kv[1])],
    }
    with open(os.path.join(out, "data", "index", "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, separators=(",", ":"))
    with open(os.path.join(out, "data", "details.json"), "w", encoding="utf-8") as f:
        json.dump(details, f, ensure_ascii=False, separators=(",", ":"))
    with open(os.path.join(out, "data", "variants.json"), "w", encoding="utf-8") as f:
        json.dump(variants, f, ensure_ascii=False, separators=(",", ":"))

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