/* GitHub 存储层（真实数据持久化到 GitHub 仓库）
 *
 * 设计：
 *   - 菜谱数据：直接读静态文件 data/recipes.json（Actions 爬虫产出）
 *   - 用户 / 订单：通过 GitHub Contents API 读写真实文件
 *       data/store/users/<username>.json    用户账号（PBKDF2 密码哈希）
 *       data/store/orders/<orderId>.json    订单
 *   - 购物车：localStorage（临时态，下单时一次性写入 GitHub）
 *
 * 需要在 /setup 页面填入 Fine-grained PAT（仅本仓库 Contents: Read and write）。
 * 令牌仅保存在当前浏览器 localStorage，不上传任何第三方。
 */
(function () {
  "use strict";

  var API = "https://api.github.com";
  var realFetch = window.fetch ? window.fetch.bind(window) : null;

  // ---------------- 配置 ----------------
  function cfg() {
    try {
      return JSON.parse(localStorage.getItem("gh_store") || "null");
    } catch (e) {
      return null;
    }
  }
  function saveCfg(obj) {
    localStorage.setItem("gh_store", JSON.stringify(obj));
  }
  window.GHStore = {
    get: cfg,
    set: function (owner, repo, branch, token) {
      saveCfg({ owner: owner, repo: repo, branch: branch || "main", token: token });
    },
    clear: function () {
      localStorage.removeItem("gh_store");
    },
  };

  function ready() {
    var c = cfg();
    return !!(c && c.owner && c.repo && c.token);
  }
  function encPath(p) {
    return p.split("/").map(encodeURIComponent).join("/");
  }

  // ---------------- 基础工具 ----------------
  function b64encodeUtf8(str) {
    var bytes = new TextEncoder().encode(str);
    var bin = "";
    for (var i = 0; i < bytes.length; i++) bin += String.fromCharCode(bytes[i]);
    return btoa(bin);
  }
  function b64decodeUtf8(b64) {
    var bin = atob(b64.replace(/\s/g, ""));
    var bytes = new Uint8Array(bin.length);
    for (var i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
    return new TextDecoder().decode(bytes);
  }

  async function pbkdf2(password, saltHex, iterations) {
    var salt = hexToBytes(saltHex);
    var key = await crypto.subtle.importKey(
      "raw", new TextEncoder().encode(password), { name: "PBKDF2" }, false, ["deriveBits"]
    );
    var bits = await crypto.subtle.deriveBits(
      { name: "PBKDF2", salt: salt, iterations: iterations || 150000, hash: "SHA-256" },
      key, 256
    );
    return bytesToHex(new Uint8Array(bits));
  }
  function bytesToHex(bytes) {
    return Array.prototype.map.call(bytes, function (b) {
      return b.toString(16).padStart(2, "0");
    }).join("");
  }
  function hexToBytes(hex) {
    var out = new Uint8Array(hex.length / 2);
    for (var i = 0; i < out.length; i++) out[i] = parseInt(hex.substr(i * 2, 2), 16);
    return out;
  }
  function randHex(n) {
    var b = new Uint8Array(n);
    crypto.getRandomValues(b);
    return bytesToHex(b);
  }
  function nowISO() { return new Date().toISOString(); }

  // ---------------- GitHub Contents API ----------------
  async function ghFetch(path, init) {
    var c = cfg();
    var headers = {
      Authorization: "Bearer " + c.token,
      Accept: "application/vnd.github+json",
      "X-GitHub-Api-Version": "2022-11-28",
    };
    if (init && init.headers) Object.assign(headers, init.headers);
    var url = API + "/repos/" + c.owner + "/" + c.repo + path;
    var r = await realFetch(url, Object.assign({}, init, { headers: headers }));
    return r;
  }

  async function readFile(path) {
    var c = cfg();
    var r = await ghFetch("/contents/" + encPath(path) + "?ref=" + encodeURIComponent(c.branch));
    if (r.status === 404) return null;
    if (!r.ok) throw new Error("读取失败 " + r.status + " " + (await r.text()));
    var j = await r.json();
    return { sha: j.sha, data: JSON.parse(b64decodeUtf8(j.content)) };
  }

  async function writeFile(path, data, message, retry) {
    var c = cfg();
    retry = retry === undefined ? 2 : retry;
    var existing = await readFile(path);
    var body = {
      message: message,
      content: b64encodeUtf8(JSON.stringify(data, null, 2)),
      branch: c.branch,
    };
    if (existing) body.sha = existing.sha;
    var r = await ghFetch("/contents/" + encPath(path), {
      method: "PUT",
      body: JSON.stringify(body),
    });
    if (r.status === 409 && retry > 0) {
      return writeFile(path, data, message, retry - 1); // 并发冲突重试
    }
    if (!r.ok) throw new Error("写入失败 " + r.status + " " + (await r.text()));
    return true;
  }

  async function listDir(path) {
    var c = cfg();
    var r = await ghFetch("/contents/" + encPath(path) + "?ref=" + encodeURIComponent(c.branch));
    if (r.status === 404) return [];
    if (!r.ok) throw new Error("列目录失败 " + r.status);
    var j = await r.json();
    return Array.isArray(j) ? j : [];
  }

  // ---------------- 会话 / 购物车（本地） ----------------
  function session() {
    try { return JSON.parse(localStorage.getItem("session_user") || "null"); } catch (e) { return null; }
  }
  function setSession(u) {
    if (u) localStorage.setItem("session_user", JSON.stringify(u));
    else localStorage.removeItem("session_user");
  }
  function cartKey() {
    var s = session();
    return s ? "cart_" + s.username : null;
  }
  function getCart() {
    var k = cartKey();
    if (!k) return {};
    try { return JSON.parse(localStorage.getItem(k) || "{}"); } catch (e) { return {}; }
  }
  function setCart(c) {
    var k = cartKey();
    if (k) localStorage.setItem(k, JSON.stringify(c));
  }

  // ---------------- 菜谱（分片索引 + 按需详情） ----------------
  var RECIPES = null;
  var MANIFEST = null;
  var LOADED = 0;
  var ALL_PROMISE = null;
  var DETAILS = null;
  var DETAILS_PROMISE = null;
  var VARIANTS = null;
  var VARIANTS_PROMISE = null;

  async function ensureVariants() {
    if (VARIANTS) return VARIANTS;
    if (!VARIANTS_PROMISE) {
      VARIANTS_PROMISE = (async function () {
        try {
          var r = await realFetch("data/variants.json", { cache: "no-cache" });
          VARIANTS = r.ok ? await r.json() : {};
        } catch (e) {
          VARIANTS = {};
        }
        return VARIANTS;
      })();
    }
    return VARIANTS_PROMISE;
  }

  function normalize(x) {
    var img = x.img || x.image_url || null;
    if (img && img.charAt(0) === "/") img = img.replace(/^\//, "");
    if (img && img.indexOf("http") !== 0 && img.indexOf("static/") !== 0) {
      img = "static/images/recipes/" + img;
    }
    x.img = img;
    x.image_url = img;
    if (!x.source) x.source = "xiangha";
    if (!x.source_url) x.source_url = "https://www.xiangha.cn/caipu/" + x.id + ".html";
    if (typeof x.has_detail === "undefined") {
      x.has_detail = x.d === 1 || !!(x.ingredients && x.ingredients.length);
    }
    if (!x.title) x.title = "菜谱 #" + x.id;
    return x;
  }

  async function recipes() {
    if (RECIPES) return RECIPES;
    var m = await realFetch("data/index/manifest.json", { cache: "no-cache" });
    if (m.ok) {
      MANIFEST = await m.json();
      RECIPES = [];
      await loadShard(0);
      return RECIPES;
    }
    var r = await realFetch("data/index.json", { cache: "no-cache" });
    if (!r.ok) r = await realFetch("data/recipes.json", { cache: "no-cache" });
    var data = await r.json();
    RECIPES = data.map(normalize);
    return RECIPES;
  }

  async function loadShard(i) {
    if (!MANIFEST || i >= MANIFEST.shards.length || i < LOADED) return;
    var sh = MANIFEST.shards[i];
    var r = await realFetch("data/index/" + sh.file, { cache: "no-cache" });
    if (!r.ok) return;
    var arr = await r.json();
    for (var k = 0; k < arr.length; k++) RECIPES.push(normalize(arr[k]));
    LOADED = Math.max(LOADED, i + 1);
  }

  async function ensureCount(n) {
    while (MANIFEST && RECIPES.length < n && LOADED < MANIFEST.shards.length) {
      await loadShard(LOADED);
    }
  }

  async function ensureAll() {
    if (!MANIFEST) return RECIPES;
    if (!ALL_PROMISE) {
      ALL_PROMISE = (async function () {
        for (var i = LOADED; i < MANIFEST.shards.length; i++) await loadShard(i);
      })();
    }
    return ALL_PROMISE;
  }

  async function ensureDetails() {
    if (DETAILS) return DETAILS;
    if (!DETAILS_PROMISE) {
      DETAILS_PROMISE = (async function () {
        try {
          var r = await realFetch("data/details.json", { cache: "no-cache" });
          DETAILS = r.ok ? await r.json() : {};
        } catch (e) {
          DETAILS = {};
        }
        return DETAILS;
      })();
    }
    return DETAILS_PROMISE;
  }

  function summary(entry, details) {
    var d = details && (details[entry.id] || details[String(entry.id)]);
    var has = !!d || entry.has_detail === true;
    return {
      id: entry.id,
      title: entry.title,
      source: entry.source || "xiangha",
      category: entry.category || "其他",
      source_url: entry.source_url,
      image_url: entry.img || entry.image_url || null,
      has_detail: has,
    };
  }

  function withDetail(entry, details) {
    var d = details && (details[entry.id] || details[String(entry.id)]);
    return {
      id: entry.id,
      title: entry.title,
      source: entry.source || "xiangha",
      category: entry.category || "其他",
      source_url: entry.source_url,
      image_url: entry.img || entry.image_url || null,
      has_detail: !!d,
      ingredients: d ? d.ingredients : [],
      steps: d ? d.steps : [],
      description: d ? d.description : null,
    };
  }

  function findRecipe(list, id) {
    for (var i = 0; i < list.length; i++) if (list[i].id === id) return list[i];
    return null;
  }

  // ---------------- 响应封装 ----------------
  function jsonResponse(body, status) {
    return new Response(JSON.stringify(body === undefined ? null : body), {
      status: status || 200,
      headers: { "Content-Type": "application/json" },
    });
  }
  function result(status, detail) { return { __status: status, __body: { detail: detail } }; }
  function ok(body, status) { return { __status: status || 200, __body: body }; }
  function needsToken() { return result(401, "请先在 /setup 页面配置 GitHub 存储令牌"); }

  // ---------------- 路由处理 ----------------
  async function handle(method, path, query, body) {
    var m;

    if (path === "/api/health") {
      return ok({ status: "ok", app: "菜谱小站", storage: ready() ? "github" : "unconfigured" });
    }

    // ---- 配置状态 ----
    if (path === "/api/store/status") {
      var c = cfg();
      return ok({
        configured: ready(),
        owner: c ? c.owner : null,
        repo: c ? c.repo : null,
        branch: c ? c.branch : null,
      });
    }

    // ---- 分类统计（无需令牌；优先用 manifest，瞬时返回） ----
    var R = await recipes();
    if (path === "/api/categories" && method === "GET") {
      if (MANIFEST) {
        return ok({
          total: MANIFEST.total,
          group_count: MANIFEST.group_count || MANIFEST.titled_count,
          titled_count: MANIFEST.titled_count,
          detail_count: MANIFEST.detail_count,
          items: MANIFEST.categories,
        });
      }
      var Dm = await ensureDetails();
      var counter = {};
      R.forEach(function (r) {
        var c = r.category || "其他";
        counter[c] = (counter[c] || 0) + 1;
      });
      var arr = Object.keys(counter).map(function (k) {
        return { name: k, count: counter[k] };
      }).sort(function (a, b) { return b.count - a.count; });
      return ok({ total: R.length, detail_count: Object.keys(Dm).length, items: arr });
    }

    if (path === "/api/recipes" && method === "GET") {
      var q = (query.get("q") || "").toLowerCase();
      var src = query.get("source") || "";
      var cat = query.get("category") || "";
      var detail = query.get("detail") || ""; // missing | ready
      var page = Math.max(1, Number(query.get("page") || 1));
      var size = Math.max(1, Number(query.get("page_size") || 20));
      // 有筛选条件时需要全量索引；纯浏览按页拉分片
      if (q || cat || detail) await ensureAll();
      else await ensureCount(page * size);
      var list = R.filter(function (r) {
        if (!q && !cat && !detail && (!r.title || r.title.indexOf("菜谱 #") === 0)) return false;
        if (src && r.source !== src) return false;
        if (cat && (r.category || "其他") !== cat) return false;
        if (detail === "missing" && r.has_detail) return false;
        if (detail === "ready" && !r.has_detail) return false;
        if (q && (r.title || "").toLowerCase().indexOf(q) < 0) return false;
        return true;
      });
      var totalCount = MANIFEST
        ? (q || cat || detail ? null : (MANIFEST.group_count || MANIFEST.titled_count || MANIFEST.total))
        : null;
      // 同名菜合并：同一组只展示一张卡片
      var seen = {};
      var deduped = [];
      list.forEach(function (r) {
        var k = r.g || ("id" + r.id);
        if (seen[k]) return;
        seen[k] = 1;
        deduped.push(r);
      });
      list = deduped;
      if (totalCount === null) totalCount = list.length;
      var s = (page - 1) * size;
      var items = list.slice(s, s + size).map(function (x) {
        return {
          id: x.id, title: x.title, source: x.source, category: x.category,
          source_url: x.source_url, image_url: x.img, has_detail: !!x.has_detail,
          g: x.g || null, n: x.n || 1,
        };
      });
      return ok({ total: totalCount, page: page, page_size: size, items: items });
    }
    if (path === "/api/recipes/search") {
      var ing = (query.get("ingredient") || "").toLowerCase();
      var page2 = Math.max(1, Number(query.get("page") || 1));
      var size2 = Math.max(1, Number(query.get("page_size") || 20));
      await ensureAll();
      var Ds = await ensureDetails();
      var hit = R.filter(function (r) {
        var dd = Ds[r.id] || Ds[String(r.id)];
        return dd && (dd.ingredients || []).some(function (x) {
          return String(x).toLowerCase().indexOf(ing) >= 0;
        });
      });
      var s2 = (page2 - 1) * size2;
      var items2 = hit.slice(s2, s2 + size2).map(function (x) {
        return {
          id: x.id, title: x.title, source: x.source, category: x.category,
          source_url: x.source_url, image_url: x.img, has_detail: true,
        };
      });
      return ok({ total: hit.length, page: page2, page_size: size2, items: items2 });
    }
    m = path.match(/^\/api\/recipes\/(\d+)$/);
    if (m) {
      var rid = Number(m[1]);
      var one = findRecipe(R, rid);
      if (!one) {
        await ensureAll();
        one = findRecipe(R, rid);
      }
      if (!one) return result(404, "菜谱不存在");
      var Dt = await ensureDetails();
      var out = withDetail(one, Dt);
      if (one.g) {
        var V = await ensureVariants();
        var grp = V[one.g];
        if (grp && grp.n > 1) {
          out.group = { title: grp.t, total: grp.n };
          out.variants = grp.v.map(function (v, i) {
            var dd = Dt[v.id] || Dt[String(v.id)];
            var vimg = v.img || null;
            if (vimg && vimg.indexOf("http") !== 0) vimg = "static/images/recipes/" + vimg;
            return {
              index: i + 1,
              id: v.id,
              title: v.title,
              image_url: vimg,
              has_detail: !!dd,
              ingredients: dd ? dd.ingredients : [],
              steps: dd ? dd.steps : [],
              description: dd ? dd.description : null,
              source_url: "https://www.xiangha.cn/caipu/" + v.id + ".html",
            };
          });
        }
      }
      return ok(out);
    }

    // ---- 以下均需存储令牌 ----
    if (!ready()) return needsToken();

    // ---- 认证 ----
    if (path === "/api/auth/me" && method === "GET") {
      return ok(session());
    }
    if (path === "/api/auth/register" && method === "POST") {
      var uname = String(body.username || "").trim();
      if (uname.length < 3) return result(400, "用户名至少 3 个字符");
      if (String(body.password || "").length < 8) return result(400, "密码至少 8 个字符");
      if (!/^[\w\u4e00-\u9fa5.-]{3,64}$/.test(uname)) return result(400, "用户名含非法字符");
      var upath = "data/store/users/" + uname.toLowerCase() + ".json";
      var exists = await readFile(upath);
      if (exists) return result(400, "用户名已被占用");

      // 邮箱唯一性：扫描已有用户
      var userFiles = await listDir("data/store/users");
      for (var i = 0; i < userFiles.length; i++) {
        var uf = await readFile("data/store/users/" + userFiles[i].name);
        if (uf && uf.data.email === body.email) return result(400, "邮箱已被占用");
      }

      var salt = randHex(16);
      var hash = await pbkdf2(body.password, salt);
      var user = {
        username: uname,
        email: body.email,
        salt: salt,
        hash: hash,
        iterations: 150000,
        role: "user",
        created_at: nowISO(),
      };
      await writeFile(upath, user, "feat(user): register " + uname);
      var pub = { username: uname, email: body.email, role: "user", created_at: user.created_at };
      setSession(pub);
      return ok(pub, 201);
    }
    if (path === "/api/auth/login" && method === "POST") {
      var idf = String(body.username || "").trim();
      if (!idf) return result(400, "请输入用户名");
      var lp = "data/store/users/" + idf.toLowerCase() + ".json";
      var uf2 = await readFile(lp);
      if (!uf2) {
        // 允许用邮箱登录：扫描
        var ufiles = await listDir("data/store/users");
        for (var k = 0; k < ufiles.length; k++) {
          var cand = await readFile("data/store/users/" + ufiles[k].name);
          if (cand && cand.data.email === idf) { uf2 = cand; break; }
        }
      }
      if (!uf2) return result(401, "用户名或密码错误");
      var u = uf2.data;
      var calc = await pbkdf2(body.password || "", u.salt, u.iterations || 150000);
      if (calc !== u.hash) return result(401, "用户名或密码错误");
      var pub2 = { username: u.username, email: u.email, role: u.role || "user", created_at: u.created_at };
      setSession(pub2);
      return ok(pub2);
    }
    if (path === "/api/auth/logout" && method === "POST") {
      setSession(null);
      return ok({ detail: "已登出" });
    }

    // ---- 购物车（本地，多用户隔离） ----
    var me = session();
    if (path.indexOf("/api/cart") === 0) {
      if (!me) return result(401, "请先登录");
      var cart = getCart();
      // 购物车里的菜可能落在未加载的分片里
      var missing = Object.keys(cart).some(function (id) { return !findRecipe(R, Number(id)); });
      if (missing) await ensureAll();

      function cartOut() {
        var items = [];
        var total = 0;
        Object.keys(cart).sort(function (a, b) { return Number(a) - Number(b); }).forEach(function (id) {
          var r = findRecipe(R, Number(id));
          items.push({
            recipe_id: Number(id),
            title: r ? r.title : "(已下架)",
            image_url: r ? r.image_url : null,
            quantity: cart[id],
          });
          total += cart[id];
        });
        return { items: items, total_quantity: total };
      }

      if (path === "/api/cart" && method === "GET") return ok(cartOut());
      if (path === "/api/cart" && method === "POST") {
        var rid = Number(body.recipe_id);
        if (!findRecipe(R, rid)) return result(404, "菜谱不存在");
        cart[rid] = Math.min(99, (cart[rid] || 0) + Math.max(1, Number(body.quantity) || 1));
        setCart(cart);
        return ok(cartOut());
      }
      m = path.match(/^\/api\/cart\/(\d+)$/);
      if (m) {
        var cid = Number(m[1]);
        if (!(cid in cart)) return result(404, "购物车中没有该菜谱");
        if (method === "PATCH") {
          var nq = Number(body.quantity);
          if (nq === 0) delete cart[cid];
          else cart[cid] = Math.max(0, Math.min(99, nq));
        } else if (method === "DELETE") {
          delete cart[cid];
        }
        setCart(cart);
        return ok(cartOut());
      }
    }

    // ---- 订单（写入 GitHub） ----
    if (path.indexOf("/api/orders") === 0) {
      if (!me) return result(401, "请先登录");

      if (path === "/api/orders" && method === "POST") {
        var cart2 = getCart();
        var ids = Object.keys(cart2);
        if (!ids.length) return result(400, "购物车是空的");
        var items = ids.map(function (id) {
          var r0 = findRecipe(R, Number(id));
          return { recipe_id: Number(id), recipe_title: r0 ? r0.title : null, quantity: cart2[id] };
        });
        var oid = Date.now();
        var order = {
          id: oid,
          username: me.username,
          status: "pending",
          created_at: nowISO(),
          notified_at: null,
          items: items,
        };
        await writeFile("data/store/orders/" + oid + ".json", order, "feat(order): #" + oid + " by " + me.username);
        setCart({});
        return ok(order, 201);
      }

      // 读取所有订单（目录列举 + 并行取内容）
      async function allOrders() {
        var files = await listDir("data/store/orders");
        var jsonFiles = files.filter(function (f) { return /\.json$/.test(f.name); });
        var loaded = await Promise.all(jsonFiles.map(function (f) {
          return readFile("data/store/orders/" + f.name).catch(function () { return null; });
        }));
        return loaded.filter(Boolean).map(function (x) { return x.data; });
      }

      if (path === "/api/orders" && method === "GET") {
        var all = await allOrders();
        var mine = all.filter(function (o) { return o.username === me.username; })
          .sort(function (a, b) { return b.id - a.id; });
        return ok(mine);
      }
      m = path.match(/^\/api\/orders\/(\d+)$/);
      if (m && method === "GET") {
        var f = await readFile("data/store/orders/" + m[1] + ".json");
        if (!f || f.data.username !== me.username) return result(404, "订单不存在");
        return ok(f.data);
      }
    }

    // ---- 管理员 ----
    if (path.indexOf("/api/admin") === 0) {
      if (!me) return result(401, "请先登录");
      if (me.role !== "admin") return result(403, "需要管理员权限");

      async function allOrders2() {
        var files = await listDir("data/store/orders");
        var jsonFiles = files.filter(function (f) { return /\.json$/.test(f.name); });
        var loaded = await Promise.all(jsonFiles.map(function (f) {
          return readFile("data/store/orders/" + f.name).catch(function () { return null; });
        }));
        return loaded.filter(Boolean).map(function (x) { return x.data; });
      }

      if (path === "/api/admin/orders" && method === "GET") {
        var st = query.get("status") || "";
        var all2 = await allOrders2();
        var filtered = all2.filter(function (o) { return !st || o.status === st; })
          .sort(function (a, b) { return b.id - a.id; })
          .map(function (o) {
            return {
              id: o.id, user_id: o.username, username: o.username, status: o.status,
              created_at: o.created_at, notified_at: o.notified_at, items: o.items,
            };
          });
        return ok(filtered);
      }
      m = path.match(/^\/api\/admin\/orders\/(\d+)\/status$/);
      if (m && method === "PATCH") {
        var valid = ["pending", "confirmed", "cancelled"];
        if (valid.indexOf(body.status) < 0) return result(400, "无效的订单状态");
        var op = "data/store/orders/" + m[1] + ".json";
        var of = await readFile(op);
        if (!of) return result(404, "订单不存在");
        of.data.status = body.status;
        await writeFile(op, of.data, "chore(order): #" + m[1] + " -> " + body.status);
        return ok(of.data);
      }
    }

    // ---- 按需补全队列（写入 data/queue/<id>.json，由 enrich.yml 处理） ----
    if (path === "/api/queue" && method === "POST") {
      if (!ready()) return needsToken();
      var qid = Number(body.id);
      if (!qid) return result(400, "缺少菜谱ID");
      var qitem = findRecipe(R, qid);
      if (!qitem) return result(404, "菜谱不存在");
      if (qitem.has_detail) return ok({ queued: false, has_detail: true });
      await writeFile(
        "data/queue/" + qid + ".json",
        { id: qid, title: qitem.title, source_url: qitem.source_url, requested_by: (session() || {}).username || "guest", created_at: nowISO() },
        "feat(queue): 请求补全 #" + qid
      );
      return ok({ queued: true, has_detail: false });
    }

    // ---- 自由搭配（套餐） ----
    if (path.indexOf("/api/combos") === 0) {
      if (!me) return result(401, "请先登录");

      async function allCombos() {
        var files = await listDir("data/store/combos");
        var js = files.filter(function (f) { return /\.json$/.test(f.name); });
        var loaded = await Promise.all(js.map(function (f) {
          return readFile("data/store/combos/" + f.name).catch(function () { return null; });
        }));
        return loaded.filter(Boolean).map(function (x) { return x.data; });
      }

      if (path === "/api/combos" && method === "GET") {
        var mine = (await allCombos())
          .filter(function (c) { return c.username === me.username; })
          .sort(function (a, b) { return b.id - a.id; });
        return ok(mine);
      }
      if (path === "/api/combos" && method === "POST") {
        var ids = body.recipe_ids || [];
        if (!ids.length) return result(400, "请至少选择一道菜");
        var items = ids.map(function (id) {
          var r = findRecipe(R, Number(id));
          return { recipe_id: Number(id), title: r ? r.title : null, category: r ? r.category : null };
        });
        var cid = Date.now();
        var combo = {
          id: cid,
          username: me.username,
          title: String(body.title || "我的搭配"),
          items: items,
          created_at: nowISO(),
        };
        await writeFile("data/store/combos/" + cid + ".json", combo, "feat(combo): #" + cid + " by " + me.username);
        return ok(combo, 201);
      }
      m = path.match(/^\/api\/combos\/(\d+)$/);
      if (m && method === "DELETE") {
        var f = await readFile("data/store/combos/" + m[1] + ".json");
        if (!f || f.data.username !== me.username) return result(404, "搭配不存在");
        // 用空内容覆盖删除
        var c2 = cfg();
        await ghFetch("/contents/data/store/combos/" + m[1] + ".json", {
          method: "DELETE",
          body: JSON.stringify({ message: "chore(combo): delete #" + m[1], sha: f.sha, branch: c2.branch }),
        });
        return ok({ detail: "已删除" });
      }
    }

    return result(404, "接口不存在: " + path);
  }

  // ---------------- fetch 拦截 ----------------
  window.fetch = function (input, init) {
    var url = typeof input === "string" ? input : (input && input.url) || "";
    if (url.indexOf("/api/") !== 0) return realFetch(input, init);
    var method = ((init && init.method) || "GET").toUpperCase();
    var body = {};
    if (init && typeof init.body === "string") {
      try { body = JSON.parse(init.body); } catch (e) {}
    }
    var qi = url.indexOf("?");
    var path = qi >= 0 ? url.substring(0, qi) : url;
    var query = new URLSearchParams(qi >= 0 ? url.substring(qi + 1) : "");
    return handle(method, path, query, body)
      .then(function (r) { return jsonResponse(r.__body, r.__status); })
      .catch(function (e) {
        return jsonResponse({ detail: "存储请求失败: " + (e && e.message ? e.message : e) }, 500);
      });
  };
})();