"""GitHub-only 架构的测试：Issue 后端脚本 + Pages 构建产物 + 数据一致性。

不依赖任何外部服务：所有用例都在本地文件系统上跑，测试结束后清理自己产生的数据。
"""
import hashlib
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = sys.executable
GH_BACKEND = os.path.join(ROOT, "scripts", "gh_backend.py")

# 测试产生的文件，结束时统一清理
CREATED: list[str] = []


def _run(args: list[str], env: dict | None = None) -> subprocess.CompletedProcess:
    e = os.environ.copy()
    e.pop("GITHUB_TOKEN", None)
    e.pop("GH_TOKEN", None)
    if env:
        e.update(env)
    return subprocess.run([PY, GH_BACKEND, *args], capture_output=True, text=True, env=e, cwd=ROOT)


def _pbkdf2(password: str, salt_hex: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt_hex), 150000, 32).hex()


def _track(rel: str) -> None:
    CREATED.append(os.path.join(ROOT, rel))


def _remove_user(uname: str) -> None:
    p = os.path.join(ROOT, "data", "store", "users", uname + ".json")
    if os.path.exists(p):
        os.remove(p)


# --------------------------------------------------------------------------- #
# Issue 后端脚本
# --------------------------------------------------------------------------- #
def test_command_unknown():
    r = _run(["--command", "[瞎写] abc"])
    assert "未知指令" in r.stdout


def test_register_login_and_order_flow():
    uname = "pytest_u1"
    _remove_user(uname)

    r = _run(["--command", f"[注册] {uname} / {uname}@example.com / password123"])
    assert "注册成功" in r.stdout, r.stdout + r.stderr
    _track(f"data/store/users/{uname}.json")

    r = _run(["--command", f"[登录] {uname} / password123"])
    assert "验证通过" in r.stdout
    r = _run(["--command", f"[登录] {uname} / wrong-pass"])
    assert "用户名或密码错误" in r.stdout

    r = _run(["--command", f"[下单] {uname}|1:2,3:1"])
    assert "下单成功" in r.stdout, r.stdout + r.stderr
    oid = r.stdout.split("#")[-1].split("，")[0].strip()
    _track(f"data/store/orders/{oid}.json")

    r = _run(["--command", f"[确认订单] {oid}", "--actor", "liziwei626"])
    assert "已确认" in r.stdout
    r = _run(["--command", f"[确认订单] {oid}", "--actor", "someoneelse"])
    assert "需要管理员权限" in r.stdout

    r = _run(["--command", f"[保存搭配] {uname}|周末餐|1,3,5"])
    assert "搭配已保存" in r.stdout, r.stdout + r.stderr
    cid = r.stdout.split("#")[-1].split("，")[0].strip()
    _track(f"data/store/combos/{cid}.json")

    db = json.load(open(os.path.join(ROOT, "data", "store", "db.json"), encoding="utf-8"))
    assert uname in db["users"]
    assert oid in db["orders"] and db["orders"][oid]["status"] == "confirmed"
    assert cid in db["combos"]


def test_register_accepts_precomputed_hash():
    """网页端不传明文密码：只传 salt/hash（JSON body）。"""
    uname = "pytest_u2"
    salt = "00112233445566778899aabbccddeeff"
    pwd_hash = _pbkdf2("password456", salt)
    body = json.dumps({"email": "u2@example.com", "salt": salt, "hash": pwd_hash, "iterations": 150000})
    r = _run(["--command", f"[注册] {uname}", "--body", body, "--actor", "gh-user-2"])
    assert "注册成功" in r.stdout, r.stdout + r.stderr
    _track(f"data/store/users/{uname}.json")
    u = json.load(open(os.path.join(ROOT, "data", "store", "users", uname + ".json"), encoding="utf-8"))
    assert u["hash"] == pwd_hash and u["github_login"] == "gh-user-2"
    # 其他 GitHub 账号不能冒用这个用户名下单
    r = _run(["--command", f"[下单] {uname}", "--body",
              json.dumps({"items": [{"recipe_id": 1, "quantity": 1}]}), "--actor", "attacker"])
    assert "身份不符" in r.stdout
    # 本人账号可以
    r = _run(["--command", f"[下单] {uname}", "--body",
              json.dumps({"items": [{"recipe_id": 1, "quantity": 1}]}), "--actor", "gh-user-2"])
    assert "下单成功" in r.stdout, r.stdout + r.stderr
    oid = r.stdout.split("#")[-1].split("，")[0].strip()
    _track(f"data/store/orders/{oid}.json")


def test_queue_command():
    _track("data/queue/424242.json")
    r = _run(["--command", "[补全] 424242"])
    assert "已加入补全队列" in r.stdout
    assert os.path.exists(os.path.join(ROOT, "data", "queue", "424242.json"))


def test_cleanup():
    for p in CREATED:
        if os.path.exists(p):
            os.remove(p)
    _remove_user("pytest_u1")
    _remove_user("pytest_u2")
    _track("data/store/db.json")
    _run(["--rebuild-db"])


# --------------------------------------------------------------------------- #
# 数据与构建产物
# --------------------------------------------------------------------------- #
def test_index_has_recipes():
    idx = json.load(open(os.path.join(ROOT, "data", "index.json"), encoding="utf-8"))
    assert len(idx) >= 100000
    titled = [x for x in idx if x.get("title") and not x["title"].startswith("菜谱 #")]
    assert len(titled) >= 10000
    details = json.load(open(os.path.join(ROOT, "data", "details.json"), encoding="utf-8"))
    assert len(details) >= 1000


def test_build_site():
    out_name = "site_test"
    out = os.path.join(ROOT, out_name)
    try:
        r = subprocess.run([PY, os.path.join(ROOT, "scripts", "build_static_site.py"), "--out", out_name],
                           capture_output=True, text=True, cwd=ROOT)
        assert r.returncode == 0, r.stdout + r.stderr
        for name in ("index.html", "recipe.html", "login.html", "register.html",
                     "cart.html", "orders.html", "admin.html", "combo.html"):
            assert os.path.exists(os.path.join(out, name)), name
        assert not os.path.exists(os.path.join(out, "setup.html"))
        manifest = json.load(open(os.path.join(out, "data", "index", "manifest.json"), encoding="utf-8"))
        assert manifest["total"] >= 100000 and manifest["group_count"] >= 1000
        db = json.load(open(os.path.join(out, "data", "store", "db.json"), encoding="utf-8"))
        assert "liziwei626" in db["users"]
        html = open(os.path.join(out, "index.html"), encoding="utf-8").read()
        assert "/setup" not in html and "存储设置" not in html
        assert "github-store.js" in html
    finally:
        subprocess.run(["rm", "-rf", out], check=False)
