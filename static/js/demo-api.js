/* 演示模式 API Shim
 *
 * 仅在“无后端”环境（GitHub Pages 等）激活：用 localStorage 模拟
 * 用户/购物车/订单，使前端页面可完整演示。
 * 在真实后端（FastAPI / Codespaces / Render）上此文件加载后立即退出，不影响任何行为。
 */
(function () {
  "use strict";

  var isDemo =
    window.FORCE_DEMO_API === true ||
    /\.github\.io$/.test(location.hostname) ||
    /github\.io/.test(location.hostname);
  if (!isDemo) return;

  var PREFIX = "demo_";

  function lsGet(key, fallback) {
    try {
      var v = localStorage.getItem(PREFIX + key);
      return v ? JSON.parse(v) : fallback;
    } catch (e) {
      return fallback;
    }
  }
  function lsSet(key, val) {
    try {
      localStorage.setItem(PREFIX + key, JSON.stringify(val));
    } catch (e) {}
  }
  function nowISO() {
    return new Date().toISOString();
  }

  function jsonResponse(body, status) {
    return new Response(JSON.stringify(body === undefined ? null : body), {
      status: status || 200,
      headers: { "Content-Type": "application/json" },
    });
  }
  function err(status, detail) {
    return { status: status, body: { detail: detail } };
  }

  async function sha256(text) {
    var buf = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
    return Array.prototype.map
      .call(new Uint8Array(buf), function (b) {
        return b.toString(16).padStart(2, "0");
      })
      .join("");
  }

  var RECIPES = null;
  var realFetch = window.fetch ? window.fetch.bind(window) : null;

  async function loadRecipes() {
    if (RECIPES) return RECIPES;
    var r = await realFetch("data/recipes.json");
    RECIPES = await r.json();
    return RECIPES;
  }

  function findRecipe(list, id) {
    for (var i = 0; i < list.length; i++) if (list[i].id === id) return list[i];
    return null;
  }

  async function ensureUsers() {
    var users = lsGet("users", null);
    if (users && users.length) return users;
    users = [
      {
        id: 1,
        username: "admin",
        email: "admin@example.com",
        pass: await sha256("admin12345"),
        role: "admin",
        created_at: nowISO(),
      },
    ];
    lsSet("users", users);
    return users;
  }

  function userOut(u) {
    return {
      id: u.id,
      username: u.username,
      email: u.email,
      role: u.role,
      created_at: u.created_at,
    };
  }

  function cartOut(cart, recipes) {
    var items = [];
    var total = 0;
    Object.keys(cart)
      .sort(function (a, b) {
        return Number(a) - Number(b);
      })
      .forEach(function (id) {
        var r = findRecipe(recipes, Number(id));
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

  function orderOut(o) {
    return {
      id: o.id,
      status: o.status,
      created_at: o.created_at,
      items: o.items.map(function (i) {
        return { recipe_id: i.recipe_id, recipe_title: i.recipe_title, quantity: i.quantity };
      }),
    };
  }

  function adminOrderOut(o, users) {
    var username = null;
    for (var i = 0; i < users.length; i++)
      if (users[i].id === o.user_id) username = users[i].username;
    return {
      id: o.id,
      user_id: o.user_id,
      username: username,
      status: o.status,
      created_at: o.created_at,
      notified_at: o.notified_at,
      items: o.items.map(function (i) {
        return { recipe_id: i.recipe_id, recipe_title: i.recipe_title, quantity: i.quantity };
      }),
    };
  }

  window.fetch = function (input, init) {
    var url = typeof input === "string" ? input : (input && input.url) || "";
    if (url.indexOf("/api/") !== 0) return realFetch(input, init);
    var method = ((init && init.method) || "GET").toUpperCase();
    var body = {};
    if (init && typeof init.body === "string") {
      try {
        body = JSON.parse(init.body);
      } catch (e) {}
    }
    return handle(method, url, body).then(function (r) {
      return jsonResponse(r.body, r.status);
    });
  };

  async function handle(method, url, body) {
    var qIdx = url.indexOf("?");
    var path = qIdx >= 0 ? url.substring(0, qIdx) : url;
    var query = new URLSearchParams(qIdx >= 0 ? url.substring(qIdx + 1) : "");

    var users = await ensureUsers();
    var session = lsGet("session", null);
    var me = null;
    for (var i = 0; i < users.length; i++) if (users[i].id === session) me = users[i];

    var m;

    // ---------- 健康 ----------
    if (path === "/api/health") {
      return { status: 200, body: { status: "ok", app: "菜谱小站（演示模式）" } };
    }

    // ---------- 认证 ----------
    if (path === "/api/auth/me" && method === "GET") {
      return { status: 200, body: me ? userOut(me) : null };
    }
    if (path === "/api/auth/register" && method === "POST") {
      if (!body.username || !body.email || !body.password) return err(400, "请填写完整");
      if (String(body.username).length < 3) return err(400, "用户名至少 3 个字符");
      if (String(body.password).length < 8) return err(400, "密码至少 8 个字符");
      for (var ru = 0; ru < users.length; ru++) {
        if (users[ru].username === body.username || users[ru].email === body.email) {
          return err(400, "用户名或邮箱已被占用");
        }
      }
      var nu = {
        id: lsGet("user_seq", 2),
        username: body.username,
        email: body.email,
        pass: await sha256(body.password),
        role: "user",
        created_at: nowISO(),
      };
      lsSet("user_seq", nu.id + 1);
      users.push(nu);
      lsSet("users", users);
      lsSet("session", nu.id);
      return { status: 201, body: userOut(nu) };
    }
    if (path === "/api/auth/login" && method === "POST") {
      var lu = null;
      for (var ll = 0; ll < users.length; ll++) {
        if (users[ll].username === body.username || users[ll].email === body.username) lu = users[ll];
      }
      if (!lu || lu.pass !== (await sha256(body.password || ""))) {
        return err(401, "用户名或密码错误");
      }
      lsSet("session", lu.id);
      return { status: 200, body: userOut(lu) };
    }
    if (path === "/api/auth/logout" && method === "POST") {
      lsSet("session", null);
      return { status: 200, body: { detail: "已登出" } };
    }

    // ---------- 菜谱 ----------
    var R = await loadRecipes();
    if (path.indexOf("/api/recipes") === 0) {
      if (method !== "GET") return err(405, "演示模式仅支持查询");

      if (path === "/api/recipes") {
        var q = (query.get("q") || "").toLowerCase();
        var src = query.get("source") || "";
        var page = Math.max(1, Number(query.get("page") || 1));
        var size = Math.max(1, Number(query.get("page_size") || 20));
        var filtered = R.filter(function (r) {
          if (src && r.source !== src) return false;
          if (q) {
            var hay = ((r.title || "") + " " + (r.description || "")).toLowerCase();
            if (hay.indexOf(q) < 0) return false;
          }
          return true;
        });
        var start = (page - 1) * size;
        return {
          status: 200,
          body: {
            total: filtered.length,
            page: page,
            page_size: size,
            items: filtered.slice(start, start + size),
          },
        };
      }

      if (path === "/api/recipes/search") {
        var ing = (query.get("ingredient") || "").toLowerCase();
        var page2 = Math.max(1, Number(query.get("page") || 1));
        var size2 = Math.max(1, Number(query.get("page_size") || 20));
        var hit = R.filter(function (r) {
          return (r.ingredients || []).some(function (x) {
            return String(x).toLowerCase().indexOf(ing) >= 0;
          });
        });
        var start2 = (page2 - 1) * size2;
        return {
          status: 200,
          body: {
            total: hit.length,
            page: page2,
            page_size: size2,
            items: hit.slice(start2, start2 + size2),
          },
        };
      }

      m = path.match(/^\/api\/recipes\/(\d+)$/);
      if (m) {
        var one = findRecipe(R, Number(m[1]));
        return one ? { status: 200, body: one } : err(404, "菜谱不存在");
      }
    }

    // ---------- 购物车 ----------
    if (path.indexOf("/api/cart") === 0) {
      if (!me) return err(401, "请先登录");
      var carts = lsGet("carts", {});
      var ck = String(me.id);
      var cart = carts[ck] || {};

      if (path === "/api/cart" && method === "GET") {
        return { status: 200, body: cartOut(cart, R) };
      }
      if (path === "/api/cart" && method === "POST") {
        var rid = Number(body.recipe_id);
        if (!findRecipe(R, rid)) return err(404, "菜谱不存在");
        var add = Math.max(1, Math.min(99, Number(body.quantity) || 1));
        cart[rid] = Math.min(99, (cart[rid] || 0) + add);
        carts[ck] = cart;
        lsSet("carts", carts);
        return { status: 200, body: cartOut(cart, R) };
      }
      m = path.match(/^\/api\/cart\/(\d+)$/);
      if (m) {
        var cid = Number(m[1]);
        if (!(cid in cart)) return err(404, "购物车中没有该菜谱");
        if (method === "PATCH") {
          var nq = Number(body.quantity);
          if (nq === 0) delete cart[cid];
          else cart[cid] = Math.max(0, Math.min(99, nq));
        } else if (method === "DELETE") {
          delete cart[cid];
        } else {
          return err(405, "演示模式不支持该方法");
        }
        carts[ck] = cart;
        lsSet("carts", carts);
        return { status: 200, body: cartOut(cart, R) };
      }
    }

    // ---------- 订单 ----------
    if (path.indexOf("/api/orders") === 0) {
      if (!me) return err(401, "请先登录");
      var orders = lsGet("orders", []);
      var carts2 = lsGet("carts", {});
      var ck2 = String(me.id);

      if (path === "/api/orders" && method === "POST") {
        var myCart = carts2[ck2] || {};
        var ids = Object.keys(myCart);
        if (!ids.length) return err(400, "购物车是空的");
        var items = ids.map(function (id) {
          var r0 = findRecipe(R, Number(id));
          return {
            recipe_id: Number(id),
            recipe_title: r0 ? r0.title : null,
            quantity: myCart[id],
          };
        });
        var order = {
          id: lsGet("order_seq", 100),
          user_id: me.id,
          status: "pending",
          created_at: nowISO(),
          notified_at: null,
          items: items,
        };
        lsSet("order_seq", order.id + 1);
        orders.unshift(order);
        lsSet("orders", orders);
        delete carts2[ck2];
        lsSet("carts", carts2);
        return { status: 201, body: orderOut(order) };
      }
      if (path === "/api/orders" && method === "GET") {
        var mine = orders
          .filter(function (o) {
            return o.user_id === me.id;
          })
          .sort(function (a, b) {
            return b.id - a.id;
          });
        return { status: 200, body: mine.map(orderOut) };
      }
      m = path.match(/^\/api\/orders\/(\d+)$/);
      if (m && method === "GET") {
        var oid = Number(m[1]);
        var found = null;
        for (var fo = 0; fo < orders.length; fo++) {
          if (orders[fo].id === oid && orders[fo].user_id === me.id) found = orders[fo];
        }
        return found ? { status: 200, body: orderOut(found) } : err(404, "订单不存在");
      }
    }

    // ---------- 管理员 ----------
    if (path.indexOf("/api/admin") === 0) {
      if (!me) return err(401, "请先登录");
      if (me.role !== "admin") return err(403, "需要管理员权限");
      var orders2 = lsGet("orders", []);

      if (path === "/api/admin/orders" && method === "GET") {
        var st = query.get("status") || "";
        var list = orders2
          .filter(function (o) {
            return !st || o.status === st;
          })
          .sort(function (a, b) {
            return b.id - a.id;
          });
        return {
          status: 200,
          body: list.map(function (o) {
            return adminOrderOut(o, users);
          }),
        };
      }
      m = path.match(/^\/api\/admin\/orders\/(\d+)\/status$/);
      if (m && method === "PATCH") {
        var valid = ["pending", "confirmed", "cancelled"];
        if (valid.indexOf(body.status) < 0) return err(400, "无效的订单状态");
        var target = null;
        for (var to = 0; to < orders2.length; to++)
          if (orders2[to].id === Number(m[1])) target = orders2[to];
        if (!target) return err(404, "订单不存在");
        target.status = body.status;
        lsSet("orders", orders2);
        return { status: 200, body: orderOut(target) };
      }
    }

    return err(404, "演示接口不存在: " + path);
  }

  // ---------- 演示模式提示条 ----------
  function banner() {
    if (document.getElementById("demo-banner")) return;
    var d = document.createElement("div");
    d.id = "demo-banner";
    d.textContent = "🧪 GitHub Pages 演示模式：数据保存在当前浏览器，仅演示 UI 流程";
    d.style.cssText =
      "position:fixed;left:12px;bottom:12px;z-index:9999;background:#2d2a26;color:#fff;" +
      "font-size:12px;padding:8px 12px;border-radius:8px;opacity:.88;box-shadow:0 4px 14px rgba(0,0,0,.25);";
    document.body.appendChild(d);
  }
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", banner);
  } else {
    banner();
  }
})();