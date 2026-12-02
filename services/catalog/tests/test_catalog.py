import pytest

from app import create_app

TOKEN = {"X-Internal-Token": "t"}
ADMIN = {**TOKEN, "X-User-Role": "admin"}


@pytest.fixture
def client(tmp_path):
    app = create_app({"DB_PATH": str(tmp_path / "catalog.db"), "INTERNAL_TOKEN": "t"})
    return app.test_client()


def stock(c, menu_id):
    return c.get(f"/catalog/v1/menu/{menu_id}", headers=TOKEN).get_json()["stock"]


def test_list_menu_seeded_and_filtered(client):
    data = client.get("/catalog/v1/menu", headers=TOKEN).get_json()
    assert data["count"] == 28
    tea = client.get("/catalog/v1/menu?category=Tea Series", headers=TOKEN).get_json()
    assert tea["count"] == 4 and all(i["category"] == "Tea Series" for i in tea["items"])
    cats = client.get("/catalog/v1/categories", headers=TOKEN).get_json()["categories"]
    assert len(cats) == 6


def test_get_menu_not_found(client):
    r = client.get("/catalog/v1/menu/M-999", headers=TOKEN)
    assert r.status_code == 404 and r.get_json()["error"]["code"] == "MENU_NOT_FOUND"


def test_rejects_calls_without_internal_token(client):
    assert client.get("/catalog/v1/menu").status_code == 401
    assert client.get("/health").status_code == 200


def test_admin_only_write(client):
    body = {"name": "Iced Kalola Signature", "category": "Coffee Series", "price": 30000, "stock": 5}
    assert client.post("/catalog/v1/menu", json=body, headers=TOKEN).status_code == 403
    r = client.post("/catalog/v1/menu", json=body, headers=ADMIN)
    assert r.status_code == 201 and r.get_json()["available"] is True


def test_create_menu_validation(client):
    r = client.post("/catalog/v1/menu", json={"name": "x"}, headers=ADMIN)
    assert r.status_code == 400 and set(r.get_json()["error"]["details"]["fields"]) == {"category", "price"}
    r = client.post("/catalog/v1/menu", json={"name": "x", "category": "c", "price": -1}, headers=ADMIN)
    assert r.status_code == 400
    body = {"menu_id": "M-001", "name": "x", "category": "c", "price": 1}
    assert client.post("/catalog/v1/menu", json=body, headers=ADMIN).status_code == 409


def test_patch_menu_ignores_unknown_fields_and_validates(client):
    r = client.patch("/catalog/v1/menu/M-001", json={"price": 29000, "color": "x"}, headers=ADMIN)
    assert r.status_code == 200 and r.get_json()["price"] == 29000
    assert client.patch("/catalog/v1/menu/M-001", json={"stock": -2}, headers=ADMIN).status_code == 400
    assert client.patch("/catalog/v1/menu/M-001", json={"foo": 1}, headers=ADMIN).status_code == 400
    assert client.patch("/catalog/v1/menu/M-999", json={"price": 1}, headers=ADMIN).status_code == 404
    r = client.patch("/catalog/v1/menu/M-001", json={"available": False}, headers=ADMIN)
    assert r.get_json()["available"] is False


def test_reserve_decrements_stock_and_is_idempotent(client):
    before = stock(client, "M-001")
    body = {"order_id": "O-1", "items": [
        {"menu_id": "M-001", "quantity": 2}, {"menu_id": "M-016", "quantity": 1}, {"menu_id": "M-001", "quantity": 1}]}
    r = client.post("/catalog/v1/reservations", json=body, headers=TOKEN)
    res = r.get_json()
    assert r.status_code == 201 and res["status"] == "RESERVED"
    assert res["total"] == 3 * 28000 + 25000
    assert stock(client, "M-001") == before - 3
    again = client.post("/catalog/v1/reservations", json=body, headers=TOKEN)
    assert again.status_code == 200 and again.get_json()["reservation_id"] == res["reservation_id"]
    assert stock(client, "M-001") == before - 3


def test_reserve_rejects_whole_order_when_one_item_fails(client):
    before = stock(client, "M-001")
    client.patch("/catalog/v1/menu/M-002", json={"available": False}, headers=ADMIN)
    body = {"order_id": "O-2", "items": [
        {"menu_id": "M-001", "quantity": 1}, {"menu_id": "M-015", "quantity": 99},
        {"menu_id": "M-404", "quantity": 1}, {"menu_id": "M-002", "quantity": 1}]}
    r = client.post("/catalog/v1/reservations", json=body, headers=TOKEN)
    assert r.status_code == 409
    reasons = {i["menu_id"]: i["reason"] for i in r.get_json()["error"]["details"]["items"]}
    assert reasons == {"M-015": "INSUFFICIENT_STOCK", "M-404": "NOT_FOUND", "M-002": "UNAVAILABLE"}
    assert stock(client, "M-001") == before  # tidak ada stok yang terpotong sebagian


@pytest.mark.parametrize("body", [{}, {"order_id": "x", "items": []},
                                  {"order_id": "x", "items": [{"menu_id": "M-001", "quantity": 0}]}])
def test_reserve_validation(client, body):
    assert client.post("/catalog/v1/reservations", json=body, headers=TOKEN).status_code == 400


def test_release_is_compensation_and_idempotent(client):
    before = stock(client, "M-014")
    res = client.post("/catalog/v1/reservations", json={"order_id": "O-3", "items": [
        {"menu_id": "M-014", "quantity": 2}]}, headers=TOKEN).get_json()
    rid = res["reservation_id"]
    r = client.post(f"/catalog/v1/reservations/{rid}/release", headers=TOKEN)
    assert r.get_json()["status"] == "RELEASED" and stock(client, "M-014") == before
    client.post(f"/catalog/v1/reservations/{rid}/release", headers=TOKEN)
    assert stock(client, "M-014") == before  # tidak mengembalikan dua kali


def test_commit_then_release_restocks_and_invalid_commit(client):
    before = stock(client, "M-019")
    rid = client.post("/catalog/v1/reservations", json={"order_id": "O-4", "items": [
        {"menu_id": "M-019", "quantity": 1}]}, headers=TOKEN).get_json()["reservation_id"]
    assert client.post(f"/catalog/v1/reservations/{rid}/commit", headers=TOKEN).get_json()["status"] == "COMMITTED"
    assert client.get(f"/catalog/v1/reservations/{rid}", headers=TOKEN).get_json()["status"] == "COMMITTED"
    client.post(f"/catalog/v1/reservations/{rid}/release", headers=TOKEN)
    assert stock(client, "M-019") == before
    assert client.post(f"/catalog/v1/reservations/{rid}/commit", headers=TOKEN).status_code == 409
    assert client.post("/catalog/v1/reservations/RSV-X/release", headers=TOKEN).status_code == 404
    assert client.get("/catalog/v1/reservations/RSV-X", headers=TOKEN).status_code == 404
