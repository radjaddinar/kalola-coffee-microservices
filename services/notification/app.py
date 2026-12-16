"""Notification Service: mengonsumsi event dari Redis Streams dan menulis
notifikasi simulasi (log + tabel). Konsumen bersifat idempoten: event_id yang
sudah diproses tidak diproses ulang walaupun dikirim lagi."""
import logging
import os
import socket
import threading
import time
from datetime import datetime, timezone

from flask import Flask, jsonify, request

from kalola_common import ApiError, init_service, log
from kalola_common.storage import init_sqlite, open_sqlite
from kalola_common.events import bus_from_env
from kalola_common.observability import set_thread_trace_id

HERE = os.path.dirname(os.path.abspath(__file__))
GROUP = "notification"
SCHEMA = """
CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT, event_id TEXT UNIQUE NOT NULL, event_type TEXT NOT NULL,
    order_id TEXT, recipient TEXT, message TEXT NOT NULL, trace_id TEXT, created_at TEXT NOT NULL);
"""
TEMPLATES = {
    "OrderCreated": "Pesanan {order_id} diterima. Total Rp{total:,}. Menunggu pembayaran.",
    "PaymentSucceeded": "Pembayaran untuk pesanan {order_id} berhasil.",
    "PaymentFailed": "Pembayaran untuk pesanan {order_id} gagal ({reason}).",
    "PaymentRefunded": "Dana pesanan {order_id} sebesar Rp{amount:,} dikembalikan (simulasi).",
    "OrderConfirmed": "Pesanan {order_id} dikonfirmasi dan sedang disiapkan barista.",
    "OrderCancelled": "Pesanan {order_id} dibatalkan ({reason}).",
}


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def render(event):
    tpl = TEMPLATES.get(event.get("event_type"))
    if not tpl:
        return None  # tolerant reader: event yang tidak dikenal diabaikan
    data = {"total": 0, "amount": 0, "reason": "-", "order_id": "-"} | (event.get("data") or {})
    try:
        return tpl.format(**data)
    except (KeyError, ValueError):
        return f"{event['event_type']} untuk pesanan {data.get('order_id')}"


def create_app(config=None):
    app = Flask(__name__)
    app.config.update(
        DB_PATH=os.getenv("NOTIFICATION_DB", os.path.join(HERE, "data", "notification.db")),
        INTERNAL_TOKEN=os.getenv("INTERNAL_TOKEN"),
        REDIS_URL=os.getenv("REDIS_URL", "memory"),
        START_WORKERS=os.getenv("START_WORKERS", "0") == "1",
    )
    app.config.update(config or {})
    init_sqlite(app.config["DB_PATH"], SCHEMA)
    state = {"consumer": "idle", "last_error": None}

    def _conn():
        return open_sqlite(app.config["DB_PATH"])

    def health():
        return {"database": "UP", "consumer": "UP" if state["consumer"] in ("running", "idle") else "DOWN"}

    logger, metrics = init_service(app, "notification", health_check=health)

    def handle_event(event, conn=None):
        """Proses satu event. Mengembalikan True bila notifikasi baru dibuat."""
        own = conn is None
        conn = conn or _conn()
        try:
            msg = render(event)
            if msg is None:
                metrics.inc("events_ignored_total", event_type=event.get("event_type", "?"))
                return False
            data = event.get("data") or {}
            cur = conn.execute(
                "INSERT OR IGNORE INTO notifications (event_id, event_type, order_id, recipient, message,"
                " trace_id, created_at) VALUES (?,?,?,?,?,?,?)",
                (event["event_id"], event["event_type"], data.get("order_id"),
                 data.get("customer_id", "pelanggan"), msg, event.get("trace_id"), now()))
            if cur.rowcount == 0:
                metrics.inc("events_duplicate_total")
                return False
            set_thread_trace_id(event.get("trace_id"))
            log(logger, logging.INFO, "notification sent (simulated)", event_type=event["event_type"],
                order_id=data.get("order_id"), channel="log", message=msg)
            set_thread_trace_id(None)
            metrics.inc("notifications_sent_total", event_type=event["event_type"])
            return True
        finally:
            if own:
                conn.close()

    app.extensions["handle_event"] = handle_event

    def consume_once(bus, consumer, block_ms=2000):
        """Baca satu batch dari stream; ack hanya setelah notifikasi tersimpan."""
        n = 0
        for msg_id, event in bus.read_group(GROUP, consumer, block_ms=block_ms):
            handle_event(event)
            bus.ack(GROUP, msg_id)
            n += 1
        return n

    app.extensions["consume_once"] = consume_once

    def consume_forever():
        consumer = socket.gethostname()
        while True:
            try:
                bus = bus_from_env(app.config["REDIS_URL"])
                bus.ensure_group(GROUP)
                state["consumer"] = "running"
                while True:
                    consume_once(bus, consumer)
            except Exception as exc:
                state.update(consumer="reconnecting", last_error=str(exc))
                log(logger, logging.WARNING, "consumer error, retrying in 3s", error=str(exc))
                time.sleep(3)

    if app.config["START_WORKERS"] and app.config["REDIS_URL"] != "memory":
        threading.Thread(target=consume_forever, name="event-consumer", daemon=True).start()

    @app.get("/notifications/v1/notifications")
    def list_notifications():
        order_id = request.args.get("order_id")
        if not order_id:
            raise ApiError(400, "VALIDATION_ERROR", "Parameter order_id wajib diisi")
        conn = _conn()
        try:
            rows = conn.execute("SELECT * FROM notifications WHERE order_id=? ORDER BY id", (order_id,)).fetchall()
        finally:
            conn.close()
        return jsonify({"items": [{"event_type": r["event_type"], "message": r["message"],
                                   "created_at": r["created_at"]} for r in rows]})

    return app


if __name__ == "__main__":
    create_app().run(host="0.0.0.0", port=int(os.getenv("PORT", "5004")))
