import pytest

from app import create_app
from kalola_common.events import InMemoryEventBus

H = {"X-Internal-Token": "t"}


@pytest.fixture
def ctx(tmp_path):
    bus = InMemoryEventBus()
    app = create_app({"DB_PATH": str(tmp_path / "p.db"), "INTERNAL_TOKEN": "t", "EVENT_BUS": bus,
                      "MAX_AMOUNT": 500000})
    client = app.test_client()
    relay = app.extensions["run_worker_once"]

    class Bus:
        """Membaca event setelah relay outbox dijalankan, seperti worker latar."""
        fail = property(lambda self: bus.fail, lambda self, v: setattr(bus, "fail", v))

        @property
        def events(self):
            relay()
            return bus.events
    return client, Bus()


def pay(c, **body):
    return c.post("/payments/v1/payments", json={"order_id": "O-1", "amount": 50000} | body, headers=H)


def test_success_publishes_event(ctx):
    c, bus = ctx
    r = pay(c)
    assert r.status_code == 201 and r.get_json()["status"] == "SUCCESS"
    assert bus.events[-1]["event_type"] == "PaymentSucceeded"


def test_simulated_failure_and_limit(ctx):
    c, bus = ctx
    r = pay(c, simulate="fail")
    assert r.get_json()["status"] == "FAILED" and r.get_json()["reason"] == "SIMULATED_DECLINE"
    r = pay(c, order_id="O-2", amount=600000)
    assert r.get_json()["reason"] == "LIMIT_EXCEEDED"
    assert [e["event_type"] for e in bus.events] == ["PaymentFailed", "PaymentFailed"]


def test_idempotent_per_order(ctx):
    c, bus = ctx
    first = pay(c).get_json()
    second = pay(c, simulate="fail")
    assert second.status_code == 200 and second.get_json()["payment_id"] == first["payment_id"]
    assert len(bus.events) == 1


@pytest.mark.parametrize("body", [{"order_id": None}, {"amount": 0}, {"amount": "10"}])
def test_validation(ctx, body):
    assert pay(ctx[0], **body).status_code == 400


def test_refund_flow(ctx):
    c, bus = ctx
    pid = pay(c).get_json()["payment_id"]
    r = c.post(f"/payments/v1/payments/{pid}/refund", json={"reason": "X"}, headers=H)
    assert r.get_json()["status"] == "REFUNDED"
    assert c.post(f"/payments/v1/payments/{pid}/refund", headers=H).status_code == 200  # idempoten
    assert bus.events[-1]["event_type"] == "PaymentRefunded"
    failed = pay(c, order_id="O-9", simulate="fail").get_json()["payment_id"]
    assert c.post(f"/payments/v1/payments/{failed}/refund", headers=H).status_code == 409
    assert c.post("/payments/v1/payments/PAY-X/refund", headers=H).status_code == 404


def test_lookup(ctx):
    c, _ = ctx
    pid = pay(c).get_json()["payment_id"]
    assert c.get(f"/payments/v1/payments/{pid}", headers=H).get_json()["order_id"] == "O-1"
    assert len(c.get("/payments/v1/payments?order_id=O-1", headers=H).get_json()["items"]) == 1
    assert c.get("/payments/v1/payments", headers=H).status_code == 400
    assert c.get("/payments/v1/payments/PAY-X", headers=H).status_code == 404


def test_broker_down_does_not_fail_payment_and_event_is_kept(ctx):
    c, bus = ctx
    bus.fail = True
    assert pay(c).get_json()["status"] == "SUCCESS"
    assert bus.events == []  # relay gagal, event tetap di outbox
    bus.fail = False
    assert [e["event_type"] for e in bus.events] == ["PaymentSucceeded"]  # terkirim setelah broker pulih
