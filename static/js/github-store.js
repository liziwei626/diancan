/* GitHub-only 存储层（零令牌、零服务器）
 *
 * 读：静态文件（GitHub Pages 同源直读）
 *     data/index/manifest.json + data/index/shard-XXX.json   菜谱索引分片（20 万条）
 *     data/details.json                                      食材/步骤详情
 *     data/variants.json                                     同名多做法分组
 *     data/store/db.json                                     用户 / 订单 / 搭配汇总
 *
 * 写：提交一个预填好的 GitHub Issue（网页只负责打开新建 Issue 页面）
 *     Issues → Actions（scripts/gh_backend.py）→ 写回 data/store/* → 回评论并关闭
 *     用户只需有 GitHub 账号，不需要任何 PAT / token
 *
 * 密码：浏览器本地 PBKDF2-SHA256(150000) 计算 salt/hash，明文密码不离开页面，
 *       登录时读 db.json 里的 hash 本地校验。
 */
(function () {
  "use strict";

  var CFG = { owner: "liziwei626", repo: "diancan", branch: "main" };
  var realFetch = window.fetch ? window.fetch.bind(window) : null;

  window.GHStore = {
    config: CFG,
    repoUrl: function () {
      return "https://github.com/" + CFG.owner + "/" + CFG.repo;
    },
  };

  // ---------------- 基础工具 ----------------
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

  // ---------------- 写入入口：预填 GitHub Issue ----------------
  function newIssueUrl(title, bodyObj) {
    var url = "https://github.com/" + CFG.owner + "/" + CFG.repo + "/issues/new?title=" +
      encodeURIComponent(title);
    if (bodyObj) {
      // Issue body 就是纯 JSON（Actions 里的 gh_backend.py 直接解析它）
      url += "&body=" + encodeURIComponent(JSON.stringify(bodyObj, null, 2));
    }
    return url;
  }

  // ---------------- 读 data/store/db.json（直读 GitHub raw，绕开 Pages 构建延迟） ----------------
  var RAW_BASE = "https://raw.githubusercontent.com/" + CFG.owner + "/" + CFG.repo + "/" + CFG.branch + "/";
  var DB = null;
  var DB_PROMISE = null;
  async function loadDb(force) {
    if (DB && !force) return DB;
    if (!DB_PROMISE || force) {
      DB_PROMISE = (async function () {
        try {
          var r = await realFetch(RAW_BASE + "data/store/db.json?t=" + Date.now(), { cache: "no-store" });
          if (!r.ok) {
            r = await realFetch("data/store/db.json?t=" + Date.now(), { cache: "no-store" });
          }
          if (r.ok) {
            DB = await r.json();
          } else {
            DB = { users: {}, orders: {}, combos: {} };
          }
        } catch (e) {
          DB = { users: {}, orders: {}, combos: {} };
        }
        if (!DB.users) DB.users = {};
        if (!DB.orders) DB.orders = {};
        if (!DB.combos) DB.combos = {};
        return DB;
      })();
    }
    return DB_PROMISE;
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

  // ---------------- 路由处理 ----------------
  async function handle(method, path, query, body) {
    var m;

    if (path === "/api/health") {
      return ok({ status: "ok", app: "菜谱小站", storage: "github-pages+issues" });
    }

    if (path === "/api/store/status") {
      return ok({ configured: true, mode: "issues", owner: CFG.owner, repo: CFG.repo, branch: CFG.branch });
    }

    // ---- 分类统计 ----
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
      var gseen = {};
      var gc = 0;
      R.forEach(function (r) {
        var c = r.category || "其他";
        counter[c] = (counter[c] || 0) + 1;
        if (!r.title || r.title.indexOf("菜谱 #") === 0) return;
        var gk = r.g || ("id" + r.id);
        if (!gseen[gk]) { gseen[gk] = 1; gc++; }
      });
      var arr = Object.keys(counter).map(function (k) {
        return { name: k, count: counter[k] };
      }).sort(function (a, b) { return b.count - a.count; });
      return ok({ total: R.length, group_count: gc, titled_count: gc, detail_count: Object.keys(Dm).length, items: arr });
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

    // ---- 认证（读 db.json 本地校验；注册 = 提交 GitHub Issue） ----
    if (path === "/api/auth/me" && method === "GET") {
      return ok(session());
    }
    if (path === "/api/auth/register" && method === "POST") {
      var uname = String(body.username || "").trim();
      var email = String(body.email || "").trim();
      if (uname.length < 3) return result(400, "用户名至少 3 个字符");
      if (String(body.password || "").length < 8) return result(400, "密码至少 8 个字符");
      if (!/^[\w\u4e00-\u9fa5.-]{3,64}$/.test(uname)) return result(400, "用户名含非法字符");
      var db = await loadDb();
      var low = uname.toLowerCase();
      if (db.users[low]) return result(400, "用户名已被占用");
      for (var uk in db.users) {
        if (String(db.users[uk].email || "").toLowerCase() === email.toLowerCase()) {
          return result(400, "邮箱已被占用");
        }
      }
      var salt = randHex(16);
      var hash = await pbkdf2(body.password, salt);
      var issueUrl = newIssueUrl("[注册] " + uname, {
        email: email || (uname + "@users.noreply.github.com"),
        salt: salt,
        hash: hash,
        iterations: 150000,
      });
      return ok({
        username: uname,
        email: email,
        role: "user",
        pending: true,
        issue_url: issueUrl,
      }, 201);
    }
    if (path === "/api/auth/login" && method === "POST") {
      var idf = String(body.username || "").trim();
      if (!idf) return result(400, "请输入用户名");
      var db2 = await loadDb(true);
      var rec = db2.users[idf.toLowerCase()] || null;
      if (!rec) {
        for (var uk2 in db2.users) {
          if (String(db2.users[uk2].email || "").toLowerCase() === idf.toLowerCase()) {
            rec = db2.users[uk2];
            break;
          }
        }
      }
      if (!rec) return result(401, "用户名或密码错误（若刚注册，请等 Actions 处理完 Issue 后再试）");
      var calc = await pbkdf2(body.password || "", rec.salt, rec.iterations || 150000);
      if (calc !== rec.hash) return result(401, "用户名或密码错误");
      var pub2 = {
        username: rec.username, email: rec.email, role: rec.role || "user",
        created_at: rec.created_at,
      };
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

      var cartOut = function () {
        var citems = [];
        var total = 0;
        Object.keys(cart).sort(function (a, b) { return Number(a) - Number(b); }).forEach(function (id) {
          var r = findRecipe(R, Number(id));
          citems.push({
            recipe_id: Number(id),
            title: r ? r.title : "(已下架)",
            image_url: r ? r.image_url : null,
            quantity: cart[id],
          });
          total += cart[id];
        });
        return { items: citems, total_quantity: total };
      };

      if (path === "/api/cart" && method === "GET") return ok(cartOut());
      if (path === "/api/cart" && method === "POST") {
        var crid = Number(body.recipe_id);
        if (!findRecipe(R, crid)) return result(404, "菜谱不存在");
        cart[crid] = Math.min(99, (cart[crid] || 0) + Math.max(1, Number(body.quantity) || 1));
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

    // ---- 订单（读 db.json；下单 = 提交 GitHub Issue） ----
    if (path.indexOf("/api/orders") === 0) {
      if (!me) return result(401, "请先登录");

      if (path === "/api/orders" && method === "POST") {
        var cart2 = getCart();
        var ids = Object.keys(cart2);
        if (!ids.length) return result(400, "购物车是空的");
        var oitems = ids.map(function (id) {
          var r0 = findRecipe(R, Number(id));
          return { recipe_id: Number(id), recipe_title: r0 ? r0.title : null, quantity: cart2[id] };
        });
        var issueUrl2 = newIssueUrl("[下单] " + me.username, { items: oitems });
        setCart({});
        return ok({
          id: null,
          username: me.username,
          status: "pending",
          items: oitems,
          pending: true,
          issue_url: issueUrl2,
        }, 201);
      }

      var db3 = await loadDb(true);
      var all = Object.keys(db3.orders).map(function (k) { return db3.orders[k]; });

      if (path === "/api/orders" && method === "GET") {
        var mine = all.filter(function (o) { return o.username === me.username; })
          .sort(function (a, b) { return b.id - a.id; });
        return ok(mine);
      }
      m = path.match(/^\/api\/orders\/(\d+)$/);
      if (m && method === "GET") {
        var o1 = db3.orders[m[1]];
        if (!o1 || o1.username !== me.username) return result(404, "订单不存在");
        return ok(o1);
      }
    }

    // ---- 管理员（读 db.json；确认/取消 = 提交 GitHub Issue，仅仓库管理员账号有效） ----
    if (path.indexOf("/api/admin") === 0) {
      if (!me) return result(401, "请先登录");
      if (me.role !== "admin") return result(403, "需要管理员权限");

      if (path === "/api/admin/orders" && method === "GET") {
        var st = query.get("status") || "";
        var db4 = await loadDb(true);
        var filtered = Object.keys(db4.orders).map(function (k) { return db4.orders[k]; })
          .filter(function (o) { return !st || o.status === st; })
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
        var verb = body.status === "confirmed" ? "确认订单" : (body.status === "cancelled" ? "取消订单" : "重置订单");
        return ok({
          id: Number(m[1]),
          status: body.status,
          pending: true,
          issue_url: newIssueUrl("[" + verb + "] " + m[1], null),
        });
      }
    }

    // ---- 按需补全队列（提交 Issue [补全] id，Actions 写入 data/queue） ----
    if (path === "/api/queue" && method === "POST") {
      var qid = Number(body.id);
      if (!qid) return result(400, "缺少菜谱ID");
      var qitem = findRecipe(R, qid);
      if (!qitem) return result(404, "菜谱不存在");
      if (qitem.has_detail) return ok({ queued: false, has_detail: true });
      return ok({
        queued: true,
        has_detail: false,
        issue_url: newIssueUrl("[补全] " + qid, null),
      });
    }

    // ---- 自由搭配（读 db.json；保存 = 提交 GitHub Issue） ----
    if (path.indexOf("/api/combos") === 0) {
      if (!me) return result(401, "请先登录");

      if (path === "/api/combos" && method === "GET") {
        var db5 = await loadDb(true);
        var cmine = Object.keys(db5.combos).map(function (k) { return db5.combos[k]; })
          .filter(function (c) { return c.username === me.username; })
          .sort(function (a, b) { return b.id - a.id; });
        return ok(cmine);
      }
      if (path === "/api/combos" && method === "POST") {
        var cids = body.recipe_ids || [];
        if (!cids.length) return result(400, "请至少选择一道菜");
        var citems2 = cids.map(function (id) {
          var r = findRecipe(R, Number(id));
          return { recipe_id: Number(id), title: r ? r.title : null };
        });
        return ok({
          id: null,
          username: me.username,
          title: String(body.title || "我的搭配"),
          items: citems2,
          pending: true,
          issue_url: newIssueUrl("[保存搭配] " + me.username, {
            title: String(body.title || "我的搭配"), items: citems2,
          }),
        }, 201);
      }
      m = path.match(/^\/api\/combos\/(\d+)$/);
      if (m && method === "DELETE") {
        return ok({ pending: true, detail: "删除搭配请在 GitHub 仓库 data/store/combos 删除对应文件" });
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
