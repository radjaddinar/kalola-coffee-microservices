import pytest

from app import create_app, render
from kalola_common.events import make_event

H = {"X-Internal-Token": "t"}


@pytest.fixture
def app(tmp_path):
    return create_app({"DB_PATH": str(tmp_path / "n.db"), "INTERNAL_TOKEN": "t", "REDIS_URL": "memory"})


def test_render_templates():
    ev = make_event("OrderCreated", {"order_id": "O-1", "total": 81000}, "order")
    assert render(ev) == "Pesanan O-1 diterima. Total Rp81,000. Menunggu pembayaran."
    assert render(make_event("SomethingNew", {}, "x")) is None


def test_handle_event_is_idempotent(app):
    handle = app.extensions["handle_event"]
    ev = make_event("OrderConfirmed", {"order_id": "O-1"}, "order")
    assert handle(ev) is True
    assert handle(ev) is False  # event yang sama dikirim ulang
    items = app.test_client().get("/notifications/v1/notifications?order_id=O-1", headers=H).get_json()["items"]
    assert len(items) == 1 and "dikonfirmasi" in items[0]["message"]


def test_unknown_event_ignored(app):
    assert app.extensions["handle_event"](make_event("Unknown", {"order_id": "O-2"}, "x")) is False


def test_missing_fields_still_rendered(app):
    ev = make_event("PaymentFailed", {"order_id": "O-3"}, "payment")
    assert app.extensions["handle_event"](ev) is True


def test_list_requires_order_id(app):
    c = app.test_client()
    assert c.get("/notifications/v1/notifications", headers=H).status_code == 400
    assert c.get("/health").get_json()["checks"]["database"] == "UP"


def test_redis_consumer_group_acks_after_store(app):
    """Event dari Redis Streams diproses sekali, di-ack, dan tidak dibaca ulang."""
    fakeredis = pytest.importorskip("fakeredis")
    from kalola_common.events import RedisEventBus
    bus = RedisEventBus("redis://fake", client=fakeredis.FakeRedis(decode_responses=True))
    bus.ensure_group("notification")
    bus.ensure_group("notification")  # BUSYGROUP diabaikan
    ev = make_event("OrderConfirmed", {"order_id": "O-9"}, "order")
    bus.publish(ev)
    bus.publish(ev)  # dikirim ulang (at-least-once)
    consume = app.extensions["consume_once"]
    assert consume(bus, "c1", block_ms=10) == 2
    assert consume(bus, "c1", block_ms=10) == 0  # sudah di-ack
    assert bus.client.xpending("kalola.events", "notification")["pending"] == 0
    items = app.test_client().get("/notifications/v1/notifications?order_id=O-9", headers=H).get_json()["items"]
    assert len(items) == 1  # idempoten walau event terkirim dua kali
