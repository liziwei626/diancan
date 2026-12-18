"""菜谱库：轻量索引 + 按需详情（文件存储，启动时载入内存）。

数据源（仓库内）：
    data/index.json     20 万条轻量索引 {id,title,category,source,source_url,img}
    data/details.json   {id: {ingredients,steps,description}}     已补全详情
    data/titles.json    后台补全的 {id: {t,m,c}}                  合并进索引

设计：
    - 菜谱数据只读，放文件不进数据库；账号/购物车/订单/搭配走 Postgres
    - 分组（同名不同做法）在内存中按归一化菜名计算，与 Pages 构建共用同一实现
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from collections import Counter

from .config import settings

XCF_HOST = "https://www.xiangha.cn"


def norm_title(title: str) -> str:
    """把“同名不同做法”的菜名归一化，用于合并。"""
    t = re.sub(r"[（(【\[].*?[)）】\]]", "", title or "")
    t = re.sub(r"[\s·\-—_~～!！?？,，.。:：]+", "", t)
    for suf in ("的做法", "做法", "的家常做法", "家常版", "正宗", "图解", "视频", "教程"):
        t = t.replace(suf, "")
    return t.strip().lower()


class RecipeStore:
    def __init__(self) -> None:
        self.entries: list[dict] = []
        self.by_id: dict[int, dict] = {}
        self.details: dict[str, dict] = {}
        self.groups: dict[str, dict] = {}
        self.g_of: dict[int, str] = {}
        self.n_of: dict[int, int] = {}
        self._cat_counter: Counter | None = None
        self.loaded = False

    # ---------- 载入 ----------
    def load(self) -> None:
        if self.loaded:
            return
        base = settings.BASE_DIR
        idx_path = os.path.join(base, "data", "index.json")
        det_path = os.path.join(base, "data", "details.json")
        titles_path = os.path.join(base, "data", "titles.json")

        items: list[dict] = []
        if os.path.exists(idx_path):
            items = json.load(open(idx_path, encoding="utf-8")) or []
        else:
            legacy = os.path.join(base, "data", "recipes.json")
            if os.path.exists(legacy):
                items = [
                    {
                        "id": x.get("id"),
                        "title": x.get("title"),
                        "category": x.get("category") or "其他",
                        "source": x.get("source", "xiangha"),
                        "source_url": x.get("source_url"),
                        "img": x.get("image_path"),
                    }
                    for x in json.load(open(legacy, encoding="utf-8"))
                ]
        if not items:
            seed = os.path.join(base, "data", "seed_recipes.json")
            if os.path.exists(seed):
                items = [
                    {"id": i, "title": r["title"], "category": "其他", "source": "manual",
                     "source_url": r.get("source_url"), "img": r.get("image_path")}
                    for i, r in enumerate(json.load(open(seed, encoding="utf-8")), 1)
                ]

        titles = {}
        if os.path.exists(titles_path):
            try:
                titles = json.load(open(titles_path, encoding="utf-8")) or {}
            except Exception:  # noqa: BLE001
                titles = {}

        cat_intern = sys.intern
        for it in items:
            rid = it["id"]
            t = titles.get(str(rid))
            if t:
                if not it.get("title") or str(it.get("title")).startswith("菜谱 #"):
                    it["title"] = t.get("t") or it.get("title")
                if not it.get("img") and t.get("m"):
                    it["img"] = t["m"]
                if (not it.get("category") or it.get("category") == "其他") and t.get("c"):
                    it["category"] = t["c"]
            it["category"] = cat_intern(it.get("category") or "其他")
            it["source"] = cat_intern(it.get("source") or "xiangha")
            if it["source"] == "xiangha" and not it.get("source_url"):
                it["source_url"] = f"{XCF_HOST}/caipu/{rid}.html"
            img = it.get("img")
            if img and not str(img).startswith("http"):
                it["img"] = img.replace("/static/images/recipes/", "")

        self.details = {}
        if os.path.exists(det_path):
            try:
                self.details = json.load(open(det_path, encoding="utf-8")) or {}
            except Exception:  # noqa: BLE001
                self.details = {}

        self.entries = items
        self.by_id = {x["id"]: x for x in items}
        self._build_groups()
        self.loaded = True

    def _build_groups(self) -> None:
        buckets: dict[str, list[dict]] = {}
        for it in self.entries:
            title = it.get("title") or ""
            if not title or str(title).startswith("菜谱 #"):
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
                "t": members[0].get("title") or "",
                "n": len(members),
                "v": [{"id": m["id"], "title": m.get("title") or "", "img": m.get("img")} for m in members],
            }
            for m in members:
                m["n"] = len(members)
        self.groups = groups
        self.g_of = {m["id"]: gid for gid, grp in groups.items() for m in grp["v"]}
        self.n_of = {m["id"]: grp["n"] for gid, grp in groups.items() for m in grp["v"]}

    # ---------- 形态 ----------
    @staticmethod
    def image_url(img) -> str | None:
        if not img:
            return None
        img = str(img)
        if img.startswith("http"):
            return img
        return f"/static/images/recipes/{img}"

    def summary(self, e: dict) -> dict:
        return {
            "id": e["id"],
            "title": e.get("title") or f"菜谱 #{e['id']}",
            "source": e.get("source") or "xiangha",
            "category": e.get("category") or "其他",
            "source_url": e.get("source_url"),
            "image_url": self.image_url(e.get("img")),
            "has_detail": str(e["id"]) in self.details,
            "g": e.get("g"),
            "n": e.get("n", 1),
        }

    def full(self, e: dict) -> dict:
        d = self.details.get(str(e["id"])) or {}
        return {
            **self.summary(e),
            "has_detail": bool(d),
            "ingredients": d.get("ingredients", []),
            "steps": d.get("steps", []),
            "description": d.get("description"),
        }

    def variant_entry(self, v: dict, index: int) -> dict:
        rid = v["id"]
        d = self.details.get(str(rid)) or {}
        e = self.by_id.get(rid) or {}
        return {
            "index": index,
            "id": rid,
            "title": v.get("title") or e.get("title") or f"菜谱 #{rid}",
            "image_url": self.image_url(v.get("img") or e.get("img")),
            "has_detail": bool(d),
            "ingredients": d.get("ingredients", []),
            "steps": d.get("steps", []),
            "description": d.get("description"),
            "source_url": e.get("source_url") or f"{XCF_HOST}/caipu/{rid}.html",
        }

    # ---------- 查询 ----------
    def categories(self) -> dict:
        if self._cat_counter is None:
            c = Counter(e.get("category") or "其他" for e in self.entries)
            self._cat_counter = c
        return {
            "total": len(self.entries),
            "titled_count": sum(1 for e in self.entries
                                if e.get("title") and not str(e["title"]).startswith("菜谱 #")),
            "group_count": len(self.groups),
            "detail_count": len(self.details),
            "items": [{"name": k, "count": v} for k, v in self._cat_counter.most_common()],
        }

    def list(self, page: int, size: int, category="", q="", source="", detail="") -> dict:
        filtered = self.entries
        if source:
            filtered = [e for e in filtered if e.get("source") == source]
        if category:
            filtered = [e for e in filtered if e.get("category") == category]
        if q:
            ql = q.lower()
            filtered = [e for e in filtered if ql in (e.get("title") or "").lower()]
        if detail == "missing":
            filtered = [e for e in filtered if str(e["id"]) not in self.details]
        elif detail == "ready":
            filtered = [e for e in filtered if str(e["id"]) in self.details]

        if q or category or detail or source:
            dedup: dict = {}
            for e in filtered:
                k = e.get("g") or ("id" + str(e["id"]))
                if k not in dedup:
                    dedup[k] = e
            arr = list(dedup.values())
            total = len(arr)
        else:
            arr = [e for e in filtered
                   if e.get("title") and not str(e["title"]).startswith("菜谱 #")]
            total = len(self.groups)
        s = (page - 1) * size
        return {
            "total": total,
            "page": page,
            "page_size": size,
            "items": [self.summary(e) for e in arr[s:s + size]],
        }

    def get(self, rid: int) -> dict | None:
        e = self.by_id.get(rid)
        if not e:
            return None
        out = self.full(e)
        gid = e.get("g") or self.g_of.get(rid)
        if gid:
            grp = self.groups.get(gid)
            if grp and grp["n"] > 1:
                out["group"] = {"title": grp["t"], "total": grp["n"]}
                out["variants"] = [self.variant_entry(v, i + 1) for i, v in enumerate(grp["v"])]
        return out

    def search_ingredient(self, ing: str, page: int, size: int) -> dict:
        ing_l = ing.lower()
        hit = []
        for e in self.entries:
            d = self.details.get(str(e["id"]))
            if d and any(ing_l in str(x).lower() for x in d.get("ingredients", [])):
                hit.append(e)
        s = (page - 1) * size
        return {
            "total": len(hit),
            "page": page,
            "page_size": size,
            "items": [self.summary(e) for e in hit[s:s + size]],
        }

    def title_for(self, rid: int) -> str | None:
        e = self.by_id.get(rid)
        return (e.get("title") if e else None) or None


store = RecipeStore()