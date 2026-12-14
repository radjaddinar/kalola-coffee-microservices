"""Event asinkron lewat Redis Streams.

Amplop event: event_id, event_type, version, timestamp, source, trace_id, data.
Redis Streams dipilih (bukan Pub/Sub) karena pesan tetap tersimpan saat
konsumen mati dan dapat dibaca ulang lewat consumer group.
"""
import json
import uuid
from datetime import datetime, timezone

from .observability import current_trace_id

STREAM = "kalola.events"
SCHEMA_VERSION = 1


def make_event(event_type, data, source):
    return {
        "event_id": str(uuid.uuid4()),
        "event_type": event_type,
        "version": SCHEMA_VERSION,
        "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source": source,
        "trace_id": current_trace_id(),
        "data": data,
    }


class RedisEventBus:
    def __init__(self, url, stream=STREAM, client=None):
        import redis  # impor di sini agar tes tanpa Redis tetap jalan
        self.client = client or redis.Redis.from_url(url, decode_responses=True,
                                                     socket_timeout=5, socket_connect_timeout=2)
        self.stream = stream

    def publish(self, event):
        self.client.xadd(self.stream, {"event": json.dumps(event)}, maxlen=10000, approximate=True)

    def ensure_group(self, group):
        import redis
        try:
            self.client.xgroup_create(self.stream, group, id="0", mkstream=True)
        except redis.ResponseError as exc:
            if "BUSYGROUP" not in str(exc):
                raise

    def read_group(self, group, consumer, count=10, block_ms=2000):
        resp = self.client.xreadgroup(group, consumer, {self.stream: ">"}, count=count, block=block_ms)
        out = []
        for _stream, messages in resp or []:
            for msg_id, fields in messages:
                out.append((msg_id, json.loads(fields["event"])))
        return out

    def ack(self, group, msg_id):
        self.client.xack(self.stream, group, msg_id)

    def ping(self):
        return self.client.ping()


class InMemoryEventBus:
    """Dipakai pada tes unit."""

    def __init__(self):
        self.events = []
        self.fail = False

    def publish(self, event):
        if self.fail:
            raise ConnectionError("broker tidak tersedia")
        self.events.append(event)

    def ping(self):
        return not self.fail


def bus_from_env(url):
    if not url or url == "memory":
        return InMemoryEventBus()
    return RedisEventBus(url)
