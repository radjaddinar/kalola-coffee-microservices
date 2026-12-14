import jwt
import pytest

from app import create_app
from kalola_common import CircuitBreaker, CircuitOpenError, UpstreamError

SECRET = "test-secret-0123456789abcdef0123456789"


class Resp:
    def __init__(self, status, body):
        self.status_code, self._body = status, body

    def json(self):
        return self._body


class FakeService:
    def __init__(self, name, routes=None):
        self.name, self.routes, self.calls, self.down = name, routes or {}, [], None
        self.breaker = CircuitBreaker(name)

    def request(self, method, path, headers=None, **kw):
        self.calls.append({"method": method, "path": path, "headers": headers or {}, **kw})
        if self.down == "error":
            raise UpstreamError(self.name, "refused")
        if self.down == "open":
            raise CircuitOpenError(self.name)
        for (m, p), (status, body) in self.routes.items():
            if m == method and path == p:
                return Resp(status, body)
        return Resp(404, {"error": {"code": "NOT_FOUND"}})

    def get(self, path, **kw):
        return self.request("GET", path, **kw)


MENU = {"items": [
    {"menu_id": "M-001", "name": "Iced Creamy Milk Macchiato", "category": "Coffee Series", "price": 28000,
     "stock": 3, "available": True},
    {"menu_id": "M-016", "name": "Rascal Chicken Mayo", "category": "Snack", "price": 25000, "stock": 0,
     "available": False},
    {"menu_id": "M-025", "name": "Peach Tea", "category": "Tea Series", "price": 18000, "stock": 5,
     "available": True}]}
RECS = {"model_version": "v1", "items": [
    {"menu_id": "M-016", "name": "Rascal Chicken Mayo", "score": 0.3, "reason": "Populer"},
    {"menu_id": "M-001", "name": "Iced Creamy Milk Macchiato", "score": 0.2, "reason": "Populer"}]}
ORDER = {"order_id": "ORD-1", "customer_id": "budi", "status": "CONFIRMED", "total": 28000,
         "created_at": "2026-12-01T10:00:00+00:00"}


@pytest.fixture
def ctx():
    svcs = {
        "catalog": FakeService("catalog", {("GET", "/catalog/v1/menu"): (200, MENU),
                                           ("PATCH", "/catalog/v1/menu/M-001"): (200, MENU["items"][0])}),
        "order": FakeService("order", {("POST", "/orders/v1/orders"): (201, ORDER),
                                       ("GET", "/orders/v1/orders"): (200, {"items": [ORDER]}),
                                       ("GET", "/orders/v1/orders/ORD-1"): (200, ORDER)}),
        "payment": FakeService("payment", {("GET", "/payments/v1/payments"): (
            200, {"items": [{"payment_id": "PAY-1", "status": "SUCCESS"}]})}),
        "notification": FakeService("notification", {("GET", "/notifications/v1/notifications"): (
            200, {"items": [{"event_type": "OrderConfirmed", "message": "ok"}]})}),
        "recommendation": FakeService("recommendation", {("GET", "/recommendations/v1/menu"): (200, RECS)}),
    }
    app = create_app({"JWT_SECRET": SECRET, "USERS": {"budi": {"password": "pw1", "role": "customer"},
                                                      "admin": {"password": "pw2", "role": "admin"}},
                      **{k.upper(): v for k, v in svcs.items()}})
    return app.test_client(), svcs


def token(c, user="budi", pw="pw1"):
    r = c.post("/api/v1/auth/token", json={"username": user, "password": pw})
    return {"Authorization": f"Bearer {r.get_json()['access_token']}"}


def test_requires_secret_from_env(monkeypatch):
    monkeypatch.delenv("JWT_SECRET", raising=False)
    with pytest.raises(RuntimeError):
        create_app()


def test_login(ctx):
    c, _ = ctx
    assert c.post("/api/v1/auth/token", json={"username": "budi", "password": "x"}).status_code == 401
    claims = jwt.decode(token(c)["Authorization"][7:], SECRET, algorithms=["HS256"])
    assert claims["sub"] == "budi" and claims["role"] == "customer"


def test_protected_routes(ctx):
    c, _ = ctx
    assert c.post("/api/v1/orders", json={}).status_code == 401
    assert c.get("/api/v1/orders/ORD-1", headers={"Authorization": "Bearer abc"}).status_code == 401
    expired = jwt.encode({"sub": "budi", "role": "customer", "exp": 1}, SECRET, algorithm="HS256")
    assert c.get("/api/v1/orders", headers={"Authorization": f"Bearer {expired}"}).status_code == 401
    assert c.get("/api/v1/menu").status_code == 200  # publik


def test_identity_headers_come_from_token_not_client(ctx):
    c, svcs = ctx
    r = c.post("/api/v1/orders", json={"items": []}, headers={**token(c), "X-User-Role": "admin",
                                                              "X-User-Id": "admin"})
    assert r.status_code == 201
    sent = svcs["order"].calls[-1]
    assert sent["headers"] == {"X-User-Id": "budi", "X-User-Role": "customer"} and sent["retry"] is False


def test_admin_role_enforced(ctx):
    c, svcs = ctx
    assert c.patch("/api/v1/menu/M-001", json={"price": 1}, headers=token(c)).status_code == 403
    assert c.patch("/api/v1/menu/M-001", json={"price": 1}, headers=token(c, "admin", "pw2")).status_code == 200
    assert c.get("/api/v1/system/health", headers=token(c)).status_code == 403


def test_home_summary_composite(ctx):
    c, _ = ctx
    d = c.get("/api/v1/home-summary", headers=token(c)).get_json()
    assert set(d["menu_by_category"]) == {"Coffee Series", "Snack", "Tea Series"}
    assert [r["menu_id"] for r in d["recommendations"]] == ["M-001"]  # M-016 habis disaring
    assert d["recommendations"][0]["price"] == 28000
    assert d["last_order"]["order_id"] == "ORD-1" and d["degraded"] == {}


def test_home_summary_falls_back_when_recommendation_down(ctx):
    c, svcs = ctx
    svcs["recommendation"].down = "open"
    d = c.get("/api/v1/home-summary").get_json()
    assert d["recommendation_source"] == "fallback" and "recommendation" in d["degraded"]
    assert [r["menu_id"] for r in d["recommendations"]] == ["M-025", "M-001"]  # termurah yang tersedia
    assert d["last_order"] is None  # tanpa login


def test_tracking_composite_and_partial_failure(ctx):
    c, svcs = ctx
    d = c.get("/api/v1/orders/ORD-1/tracking", headers=token(c)).get_json()
    assert d["payment"]["status"] == "SUCCESS" and len(d["notifications"]) == 1
    svcs["notification"].down = "error"
    d = c.get("/api/v1/orders/ORD-1/tracking", headers=token(c)).get_json()
    assert d["notifications"] == [] and "notification" in d["degraded"]
    assert c.get("/api/v1/orders/ORD-404/tracking", headers=token(c)).status_code == 404
    svcs["order"].down = "error"
    assert c.get("/api/v1/orders/ORD-1/tracking", headers=token(c)).status_code == 503


def test_forward_maps_upstream_failure_to_503(ctx):
    c, svcs = ctx
    svcs["catalog"].down = "error"
    r = c.get("/api/v1/menu")
    assert r.status_code == 503 and r.get_json()["error"]["code"] == "SERVICE_UNAVAILABLE"
    svcs["catalog"].down = "open"
    assert "circuit open" in c.get("/api/v1/menu").get_json()["error"]["message"]


def test_system_health_for_admin(ctx):
    c, svcs = ctx
    for s in svcs.values():
        s.routes[("GET", "/health")] = (200, {"status": "UP"})
    svcs["payment"].down = "error"
    d = c.get("/api/v1/system/health", headers=token(c, "admin", "pw2")).get_json()
    assert d["services"]["catalog"] == "UP" and d["services"]["payment"].startswith("DOWN")


def test_other_routes_forwarded(ctx):
    c, svcs = ctx
    h = token(c)
    c.get("/api/v1/categories")
    c.get("/api/v1/menu/M-001")
    c.post("/api/v1/menu", json={}, headers=token(c, "admin", "pw2"))
    c.get("/api/v1/orders", headers=h)
    c.post("/api/v1/orders/ORD-1/cancel", headers=h)
    c.get("/api/v1/recommendations?menu_id=M-001", headers=h)
    paths = [x["path"] for s in svcs.values() for x in s.calls]
    for p in ("/catalog/v1/categories", "/catalog/v1/menu/M-001", "/orders/v1/orders/ORD-1/cancel",
              "/recommendations/v1/menu"):
        assert p in paths


def test_soap_passthrough_is_public_and_raw(ctx):
    c, svcs = ctx
    svcs["catalog"].routes[("POST", "/catalog/soap/v1")] = (200, None)
    svcs["catalog"].routes[("GET", "/catalog/soap/v1")] = (200, None)
    orig = svcs["catalog"].request

    def soap_request(method, path, headers=None, **kw):
        r = orig(method, path, headers=headers, **kw)
        r.content = b"<soap:Envelope/>"
        return r
    svcs["catalog"].request = soap_request
    r = c.post("/soap/catalog/v1", data=b"<x/>", headers={"Content-Type": "text/xml", "SOAPAction": "a#b"})
    sent = svcs["catalog"].calls[-1]
    assert r.status_code == 200 and r.mimetype == "text/xml" and r.data == b"<soap:Envelope/>"
    assert sent["data"] == b"<x/>" and sent["headers"]["SOAPAction"] == "a#b"
    assert sent["headers"]["X-Public-Path"] == "/soap/catalog/v1"
    assert c.get("/soap/catalog/v1?wsdl").status_code == 200  # publik, tanpa token
    svcs["catalog"].request = orig
    svcs["catalog"].down = "open"
    r = c.post("/soap/catalog/v1", data=b"<x/>")
    assert r.status_code == 503 and b"soap:Server" in r.data


def test_home_summary_survives_catalog_down(ctx):
    """Temuan chaos Tahap 3: dulu 500 (KeyError harga) saat Catalog mati."""
    c, svcs = ctx
    svcs["catalog"].down = "open"
    r = c.get("/api/v1/home-summary")
    d = r.get_json()
    assert r.status_code == 200 and "catalog" in d["degraded"] and d["menu_by_category"] == {}
    assert d["recommendations"] and all(x["price"] is None for x in d["recommendations"])
