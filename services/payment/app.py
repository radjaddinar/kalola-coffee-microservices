"""Payment Service: SIMULASI pembayaran dan pengembalian dana.

Tidak memproses uang sungguhan. Aturan simulasi:
- payment.simulate == "fail"  -> FAILED (SIMULATED_DECLINE)
- amount > PAYMENT_MAX_AMOUNT  -> FAILED (LIMIT_EXCEEDED)
- selain itu                   -> SUCCESS
PAYMENT_DELAY_MS menambah jeda buatan untuk mendemonstrasikan timeout.

Event pembayaran ditulis lewat transactional outbox (sejak Tahap 3, BL-01)
sehingga tidak hilang bila Redis sedang mati.
"""
import os
import sqlite3
import time
import uuid
from datetime import datetime, timezone

from flask import Flask, g, jsonify, request

from kalola_common import ApiError, init_service
from kalola_common.events import bus_from_env, make_event
from kalola_common.outbox import OUTBOX_SCHEMA, add_event, relay_once, start_loop
from kalola_common.storage import init_sqlite, open_sqlite

HERE = os.path.dirname(os.path.abspath(__file__))
SCHEMA = """
CREATE TABLE IF NOT EXISTS payments (
    id TEXT PRIMARY KEY, order_id TEXT UNIQUE NOT NULL, amount INTEGER NOT NULL,
    method TEXT NOT NULL, status TEXT NOT NULL, reason TEXT,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
"""


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def create_app(config=None):
    app = Flask(__name__)
    app.config.update(
        DB_PATH=os.getenv("PAYMENT_DB", os.path.join(HERE, "data", "payment.db")),
        INTERNAL_TOKEN=os.getenv("INTERNAL_TOKEN"),
        MAX_AMOUNT=int(os.getenv("PAYMENT_MAX_AMOUNT", "1000000")),
        DELAY_MS=int(os.getenv("PAYMENT_DELAY_MS", "0")),
        EVENT_BUS=bus_from_env(os.getenv("REDIS_URL", "memory")),
        START_WORKERS=os.getenv("START_WORKERS", "0") == "1",
        RELAY_INTERVAL=float(os.getenv("RELAY_INTERVAL", "2")),
    )
    app.config.update(config or {})
    init_sqlite(app.config["DB_PATH"], SCHEMA + OUTBOX_SCHEMA)

    def db():
        if "db" not in g:
            g.db = open_sqlite(app.config["DB_PATH"])
        return g.db

    @app.teardown_appcontext
    def _close(_exc):
        conn = g.pop("db", None)
        if conn is not None:
            conn.close()

    logger, metrics = init_service(app, "payment",
                                   health_check=lambda: {"database": "UP" if db().execute("SELECT 1") else "DOWN"})

    def publish(conn, event_type, data):
        """Tulis event ke outbox; dipanggil di dalam transaksi yang sama dengan perubahan data."""
        add_event(conn, make_event(event_type, data, "payment"))

    def run_worker_once():
        conn = open_sqlite(app.config["DB_PATH"])
        try:
            return relay_once(conn, app.config["EVENT_BUS"], logger, metrics)
        finally:
            conn.close()

    app.extensions["run_worker_once"] = run_worker_once
    if app.config["START_WORKERS"]:
        start_loop(run_worker_once, app.config["RELAY_INTERVAL"], logger)

    def as_dict(r):
        return {k: r[k] for k in ("order_id", "amount", "method", "status", "reason",
                                  "created_at", "updated_at")} | {"payment_id": r["id"]}

    @app.post("/payments/v1/payments")
    def create_payment():
        body = request.get_json(silent=True) or {}
        order_id, amount = body.get("order_id"), body.get("amount")
        if not order_id or not isinstance(amount, int) or amount <= 0:
            raise ApiError(400, "VALIDATION_ERROR", "order_id dan amount (bilangan bulat > 0) wajib diisi")
        existing = db().execute("SELECT * FROM payments WHERE order_id=?", (order_id,)).fetchone()
        if existing:  # idempoten: retry tidak membuat pembayaran ganda
            return jsonify(as_dict(existing)), 200
        if app.config["DELAY_MS"]:
            time.sleep(app.config["DELAY_MS"] / 1000)
        if body.get("simulate") == "fail":
            status, reason = "FAILED", "SIMULATED_DECLINE"
        elif amount > app.config["MAX_AMOUNT"]:
            status, reason = "FAILED", "LIMIT_EXCEEDED"
        else:
            status, reason = "SUCCESS", None
        pid = f"PAY-{uuid.uuid4().hex[:10].upper()}"
        conn = db()
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.execute("INSERT INTO payments VALUES (?,?,?,?,?,?,?,?)",
                         (pid, order_id, amount, body.get("method", "SIMULATED"), status, reason, now(), now()))
            publish(conn, "PaymentSucceeded" if status == "SUCCESS" else "PaymentFailed",
                    {"order_id": order_id, "payment_id": pid, "amount": amount, "reason": reason})
            conn.execute("COMMIT")
        except sqlite3.IntegrityError:
            # permintaan kembar untuk order_id yang sama datang bersamaan: kembalikan yang sudah ada
            conn.execute("ROLLBACK")
            existing = conn.execute("SELECT * FROM payments WHERE order_id=?", (order_id,)).fetchone()
            return jsonify(as_dict(existing)), 200
        metrics.inc("payments_total", status=status)
        row = db().execute("SELECT * FROM payments WHERE id=?", (pid,)).fetchone()
        return jsonify(as_dict(row)), 201

    @app.get("/payments/v1/payments")
    def find_payments():
        order_id = request.args.get("order_id")
        if not order_id:
            raise ApiError(400, "VALIDATION_ERROR", "Parameter order_id wajib diisi")
        rows = db().execute("SELECT * FROM payments WHERE order_id=?", (order_id,)).fetchall()
        return jsonify({"items": [as_dict(r) for r in rows]})

    @app.get("/payments/v1/payments/<pid>")
    def get_payment(pid):
        r = db().execute("SELECT * FROM payments WHERE id=?", (pid,)).fetchone()
        if not r:
            raise ApiError(404, "PAYMENT_NOT_FOUND", "Pembayaran tidak ditemukan")
        return jsonify(as_dict(r))

    @app.post("/payments/v1/payments/<pid>/refund")
    def refund(pid):
        """Compensating transaction: pengembalian dana simulasi."""
        r = db().execute("SELECT * FROM payments WHERE id=?", (pid,)).fetchone()
        if not r:
            raise ApiError(404, "PAYMENT_NOT_FOUND", "Pembayaran tidak ditemukan")
        if r["status"] == "REFUNDED":
            return jsonify(as_dict(r))
        if r["status"] != "SUCCESS":
            raise ApiError(409, "INVALID_STATE", f"Pembayaran berstatus {r['status']} tidak dapat direfund")
        reason = (request.get_json(silent=True) or {}).get("reason", "ORDER_CANCELLED")
        conn = db()
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("UPDATE payments SET status='REFUNDED', reason=?, updated_at=? WHERE id=?",
                     (reason, now(), pid))
        publish(conn, "PaymentRefunded", {"order_id": r["order_id"], "payment_id": pid, "amount": r["amount"]})
        conn.execute("COMMIT")
        return jsonify(as_dict(db().execute("SELECT * FROM payments WHERE id=?", (pid,)).fetchone()))

    return app


if __name__ == "__main__":
    create_app().run(host="0.0.0.0", port=int(os.getenv("PORT", "5003")))
