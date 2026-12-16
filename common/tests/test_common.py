import json

import pytest
import requests
from flask import Flask

from kalola_common import ApiError, CircuitBreaker, CircuitOpenError, ServiceClient, UpstreamError, init_service
from kalola_common.events import InMemoryEventBus, bus_from_env, make_event


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


class FakeResp:
    def __init__(self, status, headers=None):
        self.status_code = status
        self.headers = headers or {}


class FakeSession:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = []

    def request(self, method, url, **kw):
        self.calls.append((method, url, kw))
        o = self.outcomes.pop(0)
        if isinstance(o, Exception):
            raise o
        if isinstance(o, tuple):
            return FakeResp(*o)
        return FakeResp(o)


# --------------------------------------------------------- circuit breaker
def test_breaker_opens_after_threshold_and_half_opens_after_timeout():
    clock = Clock()
    br = CircuitBreaker("x", failure_threshold=2, reset_timeout=10, clock=clock)
    br.record_failure()
    assert br.state == "CLOSED"
    br.record_failure()
    assert br.state == "OPEN" and not br.allow()
    clock.t = 10
    assert br.state == "HALF_OPEN" and br.allow()
    br.record_failure()  # gagal saat HALF_OPEN -> kembali OPEN
    assert br.state == "OPEN"
    clock.t = 25
    br.record_success()
    assert br.state == "CLOSED"


# ------------------------------------------------------------ service client
def make_client(outcomes, **kw):
    sleeps = []
    s = FakeSession(outcomes)
    c = ServiceClient("svc", "http://svc", session=s, sleep=sleeps.append, internal_token="tok", **kw)
    return c, s, sleeps


def test_retry_with_exponential_backoff_then_success():
    c, s, sleeps = make_client([requests.ConnectionError(), requests.Timeout(), 200], retries=2, backoff=0.1)
    assert c.get("/x").status_code == 200
    assert len(s.calls) == 3
    assert 0.1 <= sleeps[0] <= 0.15 and 0.2 <= sleeps[1] <= 0.3  # 2^n dengan jitter <= 50%
    assert c.breaker.state == "CLOSED"


def test_no_retry_on_4xx():
    c, s, _ = make_client([404])
    assert c.get("/x").status_code == 404
    assert len(s.calls) == 1


def test_5xx_exhausts_retries_and_counts_breaker_failure():
    c, s, _ = make_client([503, 503, 503], retries=2)
    with pytest.raises(UpstreamError):
        c.get("/x")
    assert len(s.calls) == 3


def test_open_circuit_fails_fast_without_network_call():
    c, s, _ = make_client([requests.ConnectionError()] * 3, retries=0,
                          breaker=CircuitBreaker("svc", failure_threshold=2, reset_timeout=60))
    for _ in range(2):
        with pytest.raises(UpstreamError):
            c.get("/x")
    with pytest.raises(CircuitOpenError):
        c.get("/x")
    assert len(s.calls) == 2


def test_retry_disabled_for_non_idempotent_calls():
    c, s, _ = make_client([requests.ConnectionError()], retries=3)
    with pytest.raises(UpstreamError):
        c.post("/x", retry=False)
    assert len(s.calls) == 1


def test_trace_and_internal_token_headers_forwarded():
    app = Flask(__name__)
    init_service(app, "t")
    c, s, _ = make_client([200])

    @app.get("/call")
    def call():
        c.get("/down")
        return {"ok": True}

    app.test_client().get("/call", headers={"X-Trace-Id": "abc123"})
    headers = s.calls[0][2]["headers"]
    assert headers["X-Trace-Id"] == "abc123" and headers["X-Internal-Token"] == "tok"


# ------------------------------------------------------------- observability
@pytest.fixture
def obs_app(capsys):
    app = Flask(__name__)
    app.config["INTERNAL_TOKEN"] = "secret"
    init_service(app, "demo", health_check=lambda: {"db": "UP"})

    @app.get("/boom")
    def boom():
        raise ApiError(409, "CONFLICT_X", "bentrok", field="a")

    @app.get("/crash")
    def crash():
        raise RuntimeError("x")

    return app


def test_health_and_metrics_are_open(obs_app):
    c = obs_app.test_client()
    h = c.get("/health").get_json()
    assert h["status"] == "UP" and h["checks"] == {"db": "UP"}
    assert "http_requests_total" in c.get("/metrics").get_data(as_text=True)


def test_internal_token_required(obs_app):
    c = obs_app.test_client()
    r = c.get("/boom")
    assert r.status_code == 401 and r.get_json()["error"]["code"] == "UNAUTHORIZED_INTERNAL"


def test_uniform_error_format_and_trace_header(obs_app):
    c = obs_app.test_client()
    r = c.get("/boom", headers={"X-Internal-Token": "secret", "X-Trace-Id": "t-1"})
    body = r.get_json()["error"]
    assert r.status_code == 409 and body["code"] == "CONFLICT_X" and body["trace_id"] == "t-1"
    assert body["details"] == {"field": "a"} and r.headers["X-Trace-Id"] == "t-1"
    r = c.get("/crash", headers={"X-Internal-Token": "secret"})
    assert r.status_code == 500 and r.get_json()["error"]["code"] == "INTERNAL_ERROR"
    r = c.get("/nope", headers={"X-Internal-Token": "secret"})
    assert r.status_code == 404 and r.get_json()["error"]["code"] == "NOT_FOUND"


def test_logs_are_json_with_trace_id(obs_app, capsys):
    obs_app.test_client().get("/boom", headers={"X-Internal-Token": "secret", "X-Trace-Id": "zz"})
    line = [ln for ln in capsys.readouterr().out.splitlines() if '"request"' in ln][-1]
    rec = json.loads(line)
    assert rec["service"] == "demo" and rec["trace_id"] == "zz" and rec["status"] == 409


# -------------------------------------------------------------------- events
def test_event_envelope_and_memory_bus():
    ev = make_event("OrderConfirmed", {"order_id": "O1"}, "order")
    assert {"event_id", "event_type", "version", "timestamp", "source", "data"} <= set(ev)
    bus = bus_from_env("memory")
    assert isinstance(bus, InMemoryEventBus)
    bus.publish(ev)
    assert bus.events == [ev] and bus.ping()


# ------------------------------------------------------- storage & outbox (Tahap 3)
def test_sqlite_uses_wal(tmp_path):
    from kalola_common.storage import init_sqlite, open_sqlite
    db = str(tmp_path / "x.db")
    init_sqlite(db, "CREATE TABLE t (a INTEGER);")
    conn = open_sqlite(db)
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    conn.close()


def test_outbox_keeps_events_until_broker_recovers(tmp_path):
    from kalola_common.outbox import OUTBOX_SCHEMA, add_event, relay_once
    from kalola_common.storage import init_sqlite, open_sqlite
    db = str(tmp_path / "o.db")
    init_sqlite(db, OUTBOX_SCHEMA)
    conn = open_sqlite(db)
    bus = InMemoryEventBus()
    add_event(conn, make_event("A", {}, "t"))
    add_event(conn, make_event("B", {}, "t"))
    bus.fail = True
    assert relay_once(conn, bus) == 0
    bus.fail = False
    assert relay_once(conn, bus) == 2
    assert [e["event_type"] for e in bus.events] == ["A", "B"]  # urutan terjaga
    assert relay_once(conn, bus) == 0  # tidak dikirim ulang
    conn.close()


def test_redis_event_bus_roundtrip():
    fakeredis = pytest.importorskip("fakeredis")
    from kalola_common.events import RedisEventBus
    bus = RedisEventBus("redis://fake", client=fakeredis.FakeRedis(decode_responses=True))
    bus.ensure_group("g")
    ev = make_event("OrderCreated", {"order_id": "O1"}, "order")
    bus.publish(ev)
    msgs = bus.read_group("g", "c", block_ms=10)
    assert [m[1]["event_id"] for m in msgs] == [ev["event_id"]]
    bus.ack("g", msgs[0][0])
    assert bus.ping()


def test_dependency_503_does_not_trip_breaker():
    """503 karena layanan HULU mati diteruskan, tanpa retry & tanpa membuka breaker (temuan chaos)."""
    dep = (503, {"X-Dependency-Unavailable": "catalog"})
    c, s, _ = make_client([dep] * 5, retries=2,
                          breaker=CircuitBreaker("svc", failure_threshold=2, reset_timeout=60))
    for _ in range(5):
        assert c.post("/orders").status_code == 503
    assert len(s.calls) == 5 and c.breaker.state == "CLOSED"
