"""Tes Saga Order Service dengan Catalog & Payment palsu (tanpa jaringan)."""
import pytest

from app import create_app
from kalola_common import CircuitBreaker, UpstreamError
from kalola_common.events import InMemoryEventBus

H = {"X-Internal-Token": "t", "X-User-Id": "budi", "X-User-Role": "customer"}


class Resp:
    def __init__(self, status, body):
        self.status_code, self._body = status, body

    def json(self):
        return self._body


class FakeService:
    """Meniru ServiceClient: rute (METHOD, awalan path) -> fungsi(json, params)."""

    def __init__(self, name):
        self.name, self.routes, self.calls, self.down = name, {}, [], False
        self.breaker = CircuitBreaker(name)

    def on(self, method, prefix, fn):
        self.routes[(method, prefix)] = fn

    def request(self, method, path, json=None, params=None, headers=None, retry=True):
        self.calls.append((method, path))
        if self.down:
            raise UpstreamError(self.name, "connection refused")
        for (m, prefix), fn in self.routes.items():
            if m == method and path.startswith(prefix):
                return Resp(*fn(path, json, params))
        return Resp(404, {"error": {"code": "NOT_FOUND"}})

    def get(self, path, **kw):
        return self.request("GET", path, **kw)

    def post(self, path, **kw):
        return self.request("POST", path, **kw)


@pytest.fixture
def ctx(tmp_path):
    catalog, payment, bus = FakeService("catalog"), FakeService("payment"), InMemoryEventBus()
    state = {"paid": {}}
    catalog.on("POST", "/catalog/v1/reservations/", lambda p, j, q: (200, {"status": p.rsplit("/", 1)[1].upper()}))
    catalog.on("POST", "/catalog/v1/reservations", lambda p, j, q: (201, {
        "reservation_id": "RSV-1", "total": 81000, "status": "RESERVED",
        "items": [{"menu_id": "M-001", "name": "Iced Creamy Milk Macchiato", "quantity": 2, "unit_price": 28000},
                  {"menu_id": "M-016", "name": "Rascal Chicken Mayo", "quantity": 1, "unit_price": 25000}]}))

    def do_pay(p, j, q):
        status = "FAILED" if j.get("simulate") == "fail" else "SUCCESS"
        state["paid"][j["order_id"]] = {"payment_id": "PAY-1", "status": status, "order_id": j["order_id"]}
        return 201, {"payment_id": "PAY-1", "status": status, "reason": "SIMULATED_DECLINE"}

    payment.on("POST", "/payments/v1/payments/", lambda p, j, q: (200, {"status": "REFUNDED"}))
    payment.on("POST", "/payments/v1/payments", do_pay)
    payment.on("GET", "/payments/v1/payments", lambda p, j, q: (200, {"items": list(state["paid"].values())}))
    app = create_app({"DB_PATH": str(tmp_path / "o.db"), "INTERNAL_TOKEN": "t", "EVENT_BUS": bus,
                      "CATALOG": catalog, "PAYMENT": payment})
    return app, app.test_client(), catalog, payment, bus


ITEMS = [{"menu_id": "M-001", "quantity": 2}, {"menu_id": "M-016", "quantity": 1}]


def create(c, simulate="success", headers=H):
    return c.post("/orders/v1/orders", json={"items": ITEMS, "payment": {"simulate": simulate}}, headers=headers)


def history(o):
    return [h["status"] for h in o["history"]]


def test_happy_path_confirms_and_commits(ctx):
    app, c, catalog, payment, bus = ctx
    r = create(c)
    o = r.get_json()
    assert r.status_code == 201 and o["status"] == "CONFIRMED" and o["total"] == 81000
    assert history(o) == ["PENDING", "STOCK_RESERVED", "PAYMENT_PENDING", "CONFIRMED"]
    assert ("POST", "/catalog/v1/reservations/RSV-1/commit") in catalog.calls
    assert o["items"][0]["unit_price"] == 28000 and o["payment_id"] == "PAY-1"
    # event masuk outbox dulu, baru dikirim relay
    assert bus.events == []
    app.extensions["run_worker_once"]()
    assert [e["event_type"] for e in bus.events] == ["OrderCreated", "OrderConfirmed"]
    app.extensions["run_worker_once"]()
    assert len(bus.events) == 2  # tidak dikirim ulang


def test_payment_failed_triggers_release_compensation(ctx):
    app, c, catalog, payment, bus = ctx
    o = create(c, simulate="fail").get_json()
    assert o["status"] == "CANCELLED" and o["failure_reason"] == "PAYMENT_FAILED:SIMULATED_DECLINE"
    assert ("POST", "/catalog/v1/reservations/RSV-1/release") in catalog.calls
    assert ("POST", "/catalog/v1/reservations/RSV-1/commit") not in catalog.calls
    app.extensions["run_worker_once"]()
    assert bus.events[-1]["event_type"] == "OrderCancelled"


def test_catalog_rejects_items(ctx):
    _, c, catalog, payment, _ = ctx
    catalog.on("POST", "/catalog/v1/reservations", lambda p, j, q: (409, {"error": {"code": "ITEMS_NOT_AVAILABLE"}}))
    r = create(c)
    assert r.status_code == 409 and r.get_json()["order"]["status"] == "CANCELLED"
    assert payment.calls == []  # pembayaran tidak pernah dicoba


def test_catalog_down_returns_503_and_cancels(ctx):
    _, c, catalog, payment, _ = ctx
    catalog.down = True
    r = create(c)
    assert r.status_code == 503 and r.get_json()["order"]["failure_reason"] == "CATALOG_UNAVAILABLE"
    assert r.headers["X-Dependency-Unavailable"] == "catalog"  # gateway tidak menganggap Order rusak
    assert payment.calls == []


def test_payment_down_compensates_and_queues_until_recovered(ctx):
    app, c, catalog, payment, _ = ctx
    payment.down = True
    o = create(c).get_json()
    assert o["status"] == "CANCELLED" and o["failure_reason"] == "PAYMENT_UNAVAILABLE"
    assert ("POST", "/catalog/v1/reservations/RSV-1/release") in catalog.calls
    assert c.get("/health").get_json()["status"] == "DEGRADED"  # REFUND_IF_PAID antre
    payment.down = False
    app.extensions["run_worker_once"]()
    assert c.get("/health").get_json()["status"] == "UP"


def test_release_failure_is_retried_by_worker(ctx):
    app, c, catalog, payment, _ = ctx
    original = catalog.request

    def flaky(method, path, **kw):
        if path.endswith("/release") and flaky.fail:
            catalog.calls.append((method, path))
            raise UpstreamError("catalog", "down")
        return original(method, path, **kw)
    flaky.fail = True
    catalog.request = flaky
    create(c, simulate="fail")
    flaky.fail = False
    app.extensions["run_worker_once"]()
    assert catalog.calls.count(("POST", "/catalog/v1/reservations/RSV-1/release")) == 2


def test_ownership_and_listing(ctx):
    _, c, *_ = ctx
    oid = create(c).get_json()["order_id"]
    assert c.get(f"/orders/v1/orders/{oid}", headers=H).status_code == 200
    other = {**H, "X-User-Id": "sari"}
    assert c.get(f"/orders/v1/orders/{oid}", headers=other).status_code == 404
    admin = {**H, "X-User-Id": "admin", "X-User-Role": "admin"}
    assert c.get(f"/orders/v1/orders/{oid}", headers=admin).status_code == 200
    assert len(c.get("/orders/v1/orders", headers=H).get_json()["items"]) == 1
    assert c.get("/orders/v1/orders", headers=other).get_json()["items"] == []


def test_cancel_confirmed_refunds_and_releases(ctx):
    _, c, catalog, payment, _ = ctx
    oid = create(c).get_json()["order_id"]
    o = c.post(f"/orders/v1/orders/{oid}/cancel", headers=H).get_json()
    assert o["status"] == "CANCELLED" and o["failure_reason"] == "CANCELLED_BY_CUSTOMER"
    assert ("POST", "/payments/v1/payments/PAY-1/refund") in payment.calls
    assert ("POST", "/catalog/v1/reservations/RSV-1/release") in catalog.calls
    assert c.post(f"/orders/v1/orders/{oid}/cancel", headers=H).status_code == 200  # idempoten


def test_cannot_cancel_non_confirmed(ctx):
    _, c, *_ = ctx
    oid = create(c, simulate="fail").get_json()["order_id"]
    assert c.post(f"/orders/v1/orders/{oid}/cancel", headers=H).status_code == 200
    # pesanan yang tidak ada
    assert c.post("/orders/v1/orders/ORD-X/cancel", headers=H).status_code == 404


@pytest.mark.parametrize("body", [{}, {"items": []}, {"items": [{"menu_id": "M-001", "quantity": 0}]},
                                  {"items": [{"menu_id": 1, "quantity": 1}]},
                                  {"items": [{"menu_id": "M-001", "quantity": 1}] * 21}])
def test_validation(ctx, body):
    _, c, catalog, *_ = ctx
    assert c.post("/orders/v1/orders", json=body, headers=H).status_code == 400
    assert catalog.calls == []
