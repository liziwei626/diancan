/* 公共前端工具 */

async function api(path, options = {}) {
  const opts = {
    credentials: "include",
    headers: { "Content-Type": "application/json" },
    ...options,
  };
  if (opts.body && typeof opts.body !== "string") {
    opts.body = JSON.stringify(opts.body);
  }
  const resp = await fetch(path, opts);
  let data = null;
  const ct = resp.headers.get("content-type") || "";
  if (ct.includes("application/json")) {
    data = await resp.json();
  } else {
    data = await resp.text();
  }
  if (!resp.ok) {
    const detail = (data && data.detail) || (typeof data === "string" ? data : "请求失败");
    const err = new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
    err.status = resp.status;
    err.data = data;
    throw err;
  }
  return data;
}

function toast(msg, type = "") {
  let el = document.querySelector(".toast");
  if (!el) {
    el = document.createElement("div");
    el.className = "toast";
    document.body.appendChild(el);
  }
  el.textContent = msg;
  el.className = "toast show " + type;
  clearTimeout(el._t);
  el._t = setTimeout(() => { el.className = "toast " + type; }, 2400);
}

function escapeHtml(s) {
  if (s === null || s === undefined) return "";
  return String(s)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

const SOURCE_LABEL = {
  xiachufang: "下厨房",
  douguo: "豆果美食",
  xiangha: "香哈",
  manual: "本地",
};

function sourceLabel(s) { return SOURCE_LABEL[s] || s || "未知"; }

function imageOrPlaceholder(url, alt, cls) {
  if (url) {
    return `<img class="${cls}" src="${escapeHtml(url)}" alt="${escapeHtml(alt)}" loading="lazy" onerror="this.classList.add('placeholder');this.removeAttribute('src');this.textContent='🍽'">`;
  }
  return `<div class="${cls} placeholder">🍽</div>`;
}

/* 渲染顶部导航，并高亮当前用户 */
async function renderNav(active) {
  const nav = document.querySelector("header.nav");
  if (!nav) return;
  let user = null;
  try { user = await api("/api/auth/me"); } catch (e) { user = null; }

  const links = [
    { href: "/", label: "首页" },
    { href: "/combo", label: "自由搭配" },
    { href: "/cart", label: "购物车", needLogin: true },
    { href: "/orders", label: "我的订单", needLogin: true },
  ];
  let html = '<a class="brand" href="/">🍳 菜谱小站</a>';
  for (const l of links) {
    if (l.needLogin && !user) continue;
    const cls = "link" + (active === l.href ? " active" : "");
    html += `<a class="${cls}" href="${l.href}">${l.label}</a>`;
  }
  if (user && user.role === "admin") {
    html += `<a class="link admin-tag" href="/admin/orders">🔔 订单后台</a>`;
  }
  if (user) {
    html += `<span class="link" style="cursor:default">👤 ${escapeHtml(user.username)}</span>`;
    html += `<a class="link" href="#" onclick="logout(event)">退出</a>`;
  } else {
    html += `<a class="link" href="/login">登录</a>`;
    html += `<a class="link" href="/register">注册</a>`;
  }
  // “存储设置”仅在纯静态镜像（注入了 github-store）时出现；正式后端无需令牌
  if (typeof window.GHStore !== "undefined") {
    html += `<a class="link" href="/setup" title="配置 GitHub 存储令牌">🔑 存储设置</a>`;
  }
  nav.innerHTML = html;
  return user;
}

/* 存储未配置时给出显式引导（登录/注册/下单前必读） */
async function ensureStoreConfigured() {
  try {
    const s = await api("/api/store/status");
    if (s && s.configured) return true;
  } catch (e) { /* 真实后端环境下该接口不存在，忽略 */ }
  if (typeof window.GHStore !== "undefined") {
    toast("请先到「存储设置」配置 GitHub 令牌", "err");
    setTimeout(() => { location.href = "/setup"; }, 900);
    return false;
  }
  return true;
}

async function logout(e) {
  if (e) e.preventDefault();
  try { await api("/api/auth/logout", { method: "POST" }); } catch (err) {}
  location.href = "/";
}

function getQuery(name) {
  return new URLSearchParams(location.search).get(name);
}