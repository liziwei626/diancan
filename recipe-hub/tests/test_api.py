"""端到端 API 测试。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_seed_recipes_loaded(client):
    r = client.get("/api/recipes")
    assert r.status_code == 200
    data = r.json()
    assert data["total"] >= 1


def test_ingredient_search(client):
    r = client.get("/api/recipes/search", params={"ingredient": "土豆"})
    assert r.status_code == 200
    assert r.json()["total"] >= 1
    for item in r.json()["items"]:
        assert any("土豆" in x for x in item["ingredients"])


def test_register_login_me(client):
    r = client.post(
        "/api/auth/register",
        json={"username": "user1", "email": "user1@example.com", "password": "password123"},
    )
    assert r.status_code == 201, r.text
    r = client.get("/api/auth/me")
    assert r.status_code == 200
    assert r.json()["username"] == "user1"
    # 登出
    client.post("/api/auth/logout")
    r = client.get("/api/auth/me")
    assert r.json() is None


def test_cart_and_order_flow(client):
    # 登录
    client.post("/api/auth/login", json={"username": "user1", "password": "password123"})
    recipes = client.get("/api/recipes").json()["items"]
    assert recipes
    rid = recipes[0]["id"]

    # 加入购物车
    r = client.post("/api/cart", json={"recipe_id": rid, "quantity": 2})
    assert r.status_code == 200
    assert r.json()["total_quantity"] == 2

    # 下单
    r = client.post("/api/orders")
    assert r.status_code == 201, r.text
    order = r.json()
    assert order["status"] == "pending"
    assert len(order["items"]) == 1

    # 购物车已清空
    assert client.get("/api/cart").json()["total_quantity"] == 0

    # 我的订单
    orders = client.get("/api/orders").json()
    assert any(o["id"] == order["id"] for o in orders)


def test_admin_requires_permission(client):
    # 普通用户访问管理员接口 -> 403
    client.post("/api/auth/login", json={"username": "user1", "password": "password123"})
    r = client.get("/api/admin/orders")
    assert r.status_code == 403


def test_admin_flow(client):
    # 管理员登录（由 lifespan 种子创建）
    r = client.post("/api/auth/login", json={"username": "admin", "password": "admin12345"})
    assert r.status_code == 200, r.text

    r = client.get("/api/admin/orders")
    assert r.status_code == 200
    orders = r.json()
    assert len(orders) >= 1
    oid = orders[0]["id"]

    r = client.patch(f"/api/admin/orders/{oid}/status", json={"status": "confirmed"})
    assert r.status_code == 200
    assert r.json()["status"] == "confirmed"
