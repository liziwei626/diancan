"""端到端 API 测试（菜谱数据来自文件索引，账号/订单走数据库）。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_store_status_backend(client):
    r = client.get("/api/store/status")
    assert r.status_code == 200
    assert r.json()["configured"] is True


def test_index_loaded(client):
    r = client.get("/api/recipes?page=1&page_size=5")
    assert r.status_code == 200
    data = r.json()
    assert data["total"] >= 1000
    assert data["items"], "首页应有菜谱"
    assert all(i["title"] and not i["title"].startswith("菜谱 #") for i in data["items"])


def test_categories(client):
    r = client.get("/api/categories")
    assert r.status_code == 200
    data = r.json()
    assert data["total"] >= 1000
    assert data["group_count"] >= 1
    assert data["items"]


def test_ingredient_search(client):
    r = client.get("/api/recipes/search", params={"ingredient": "鸡蛋"})
    assert r.status_code == 200
    assert r.json()["total"] >= 1


def test_recipe_detail_with_variants(client):
    r = client.get("/api/recipes/1")
    assert r.status_code == 200
    data = r.json()
    assert data["title"]
    if data.get("variants"):
        assert data["variants"][0]["index"] == 1


def test_register_login_me(client):
    r = client.post(
        "/api/auth/register",
        json={"username": "user1", "email": "user1@example.com", "password": "password123"},
    )
    assert r.status_code == 201, r.text
    r = client.get("/api/auth/me")
    assert r.status_code == 200
    assert r.json()["username"] == "user1"
    client.post("/api/auth/logout")
    assert client.get("/api/auth/me").json() is None


def test_cart_and_order_flow(client):
    client.post("/api/auth/login", json={"username": "user1", "password": "password123"})
    recipes = client.get("/api/recipes?page=1&page_size=5").json()["items"]
    rid = recipes[0]["id"]

    r = client.post("/api/cart", json={"recipe_id": rid, "quantity": 2})
    assert r.status_code == 200
    assert r.json()["total_quantity"] == 2

    r = client.post("/api/orders")
    assert r.status_code == 201, r.text
    order = r.json()
    assert order["status"] == "pending"
    assert order["items"][0]["recipe_title"]

    assert client.get("/api/cart").json()["total_quantity"] == 0
    orders = client.get("/api/orders").json()
    assert any(o["id"] == order["id"] for o in orders)


def test_combo_flow(client):
    client.post("/api/auth/login", json={"username": "user1", "password": "password123"})
    recipes = client.get("/api/recipes?page=1&page_size=5").json()["items"]
    ids = [x["id"] for x in recipes[:2]]
    r = client.post("/api/combos", json={"title": "周末家宴", "recipe_ids": ids})
    assert r.status_code == 201, r.text
    combo = r.json()
    assert len(combo["items"]) == 2
    lst = client.get("/api/combos").json()
    assert any(c["id"] == combo["id"] for c in lst)
    assert client.delete(f"/api/combos/{combo['id']}").status_code == 200


def test_admin_requires_permission(client):
    client.post("/api/auth/login", json={"username": "user1", "password": "password123"})
    assert client.get("/api/admin/orders").status_code == 403


def test_admin_flow(client):
    r = client.post("/api/auth/login", json={"username": "admin", "password": "admin12345"})
    assert r.status_code == 200, r.text

    r = client.get("/api/admin/orders?status=pending")
    assert r.status_code == 200
    orders = [o for o in r.json() if not o.get("notified_at")]
    assert orders
    oid = orders[0]["id"]

    r = client.patch(f"/api/admin/orders/{oid}/status", json={"status": "confirmed"})
    assert r.status_code == 200
    assert r.json()["status"] == "confirmed"

    r = client.post(f"/api/admin/orders/{oid}/notified")
    assert r.status_code == 200
    assert r.json()["notified"] is True