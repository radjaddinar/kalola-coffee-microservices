"""Order Service: membuat pesanan, mengelola status, dan mengorkestrasi Saga.

Saga (orkestrasi) pembuatan pesanan:
  1. Catalog  : reservasi stok         (kompensasi: release reservasi)
  2. Payment  : simulasi pembayaran    (kompensasi: refund)
  3. Catalog  : commit reservasi
Status: PENDING -> STOCK_RESERVED -> PAYMENT_PENDING -> CONFIRMED
        setiap langkah gagal        -> CANCELLED (+ kompensasi)

Event ditulis ke tabel outbox dalam transaksi yang sama dengan perubahan
status (transactional outbox), lalu dikirim ke Redis oleh relay di latar.
Kompensasi yang gagal (mis. Catalog sedang mati) dicatat dan di-retry.
"""
import json
import logging
import os
import sqlite3
from contextlib import closing
import threading
import time
import uuid
from datetime import datetime, timezone

from flask import Flask, g, jsonify, request

from kalola_common import (ApiError, CircuitBreaker, CircuitOpenError, ServiceClient,
                           UpstreamError, init_service, log)
from kalola_common.events import bus_from_env, make_event
from kalola_common.observability import current_trace_id, set_thread_trace_id

HERE = os.path.dirname(os.path.abspath(__file__))
SCHEMA = """
CREATE TABLE IF NOT EXISTS orders (
    id TEXT PRIMARY KEY, customer_id TEXT NOT NULL, status TEXT NOT NULL, total INTEGER,
    customer_note TEXT, reservation_id TEXT, payment_id TEXT, failure_reason TEXT,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS order_items (
    order_id TEXT NOT NULL REFERENCES orders(id), menu_id TEXT NOT NULL, quantity INTEGER NOT NULL,
    name TEXT, unit_price INTEGER);
CREATE TABLE IF NOT EXISTS order_status_history (
    order_id TEXT NOT NULL, status TEXT NOT NULL, note TEXT, at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS outbox (
    id INTEGER PRIMARY KEY AUTOINCREMENT, event TEXT NOT NULL, published INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS compensations (
    id INTEGER PRIMARY KEY AUTOINCREMENT, order_id TEXT NOT NULL, action TEXT NOT NULL,
    target TEXT NOT NULL, trace_id TEXT, attempts INTEGER NOT NULL DEFAULT 0,
    done INTEGER NOT NULL DEFAULT 0, last_error TEXT, created_at TEXT NOT NULL);
"""
MAX_LINES, MAX_QTY = 20, 20


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def create_app(config=None):
    app = Flask(__name__)
    token = os.getenv("INTERNAL_TOKEN")
    app.config.update(
        DB_PATH=os.getenv("ORDER_DB", os.path.join(HERE, "data", "order.db")),
        INTERNAL_TOKEN=token,
        EVENT_BUS=bus_from_env(os.getenv("REDIS_URL", "memory")),
        START_WORKERS=os.getenv("START_WORKERS", "0") == "1",
        RELAY_INTERVAL=float(os.getenv("RELAY_INTERVAL", "2")),
    )
    app.config.update(config or {})

    def health():
        conn = _conn()
        try:
            conn.execute("SELECT 1")
            pending = conn.execute("SELECT COUNT(*) FROM compensations WHERE done=0").fetchone()[0]
        finally:
            conn.close()
        return {"database": "UP", "pending_compensations": "UP" if pending == 0 else f"{pending} pending"}

    logger, metrics = init_service(app, "order", health_check=health)

    timeout = float(os.getenv("HTTP_TIMEOUT", "2.0"))
    app.config.setdefault("CATALOG", ServiceClient(
        "catalog", os.getenv("CATALOG_URL", "http://localhost:5001"), timeout=timeout,
        breaker=CircuitBreaker("catalog", 3, 15), internal_token=token, metrics=metrics))
    app.config.setdefault("PAYMENT", ServiceClient(
        "payment", os.getenv("PAYMENT_URL", "http://localhost:5003"), timeout=timeout,
        breaker=CircuitBreaker("payment", 3, 15), internal_token=token, metrics=metrics))
    catalog, payment = app.config["CATALOG"], app.config["PAYMENT"]

    os.makedirs(os.path.dirname(app.config["DB_PATH"]) or ".", exist_ok=True)
    with closing(sqlite3.connect(app.config["DB_PATH"])) as c:
        c.executescript(SCHEMA)

    def _conn():
        conn = sqlite3.connect(app.config["DB_PATH"], timeout=10, isolation_level=None)
        conn.row_factory = sqlite3.Row
        return conn

    def db():
        if "db" not in g:
            g.db = _conn()
        return g.db

    @app.teardown_appcontext
    def _close(_exc):
        conn = g.pop("db", None)
        if conn is not None:
            conn.close()

    # ------------------------------------------------------------ helper
    def set_status(conn, order_id, status, note=None, event=None, **cols):
        """Ubah status + riwayat + outbox dalam SATU transaksi lokal."""
        conn.execute("BEGIN IMMEDIATE")
        sets = ", ".join([f"{k}=?" for k in cols] + ["status=?", "updated_at=?"])
        conn.execute(f"UPDATE orders SET {sets} WHERE id=?", [*cols.values(), status, now(), order_id])
        conn.execute("INSERT INTO order_status_history VALUES (?,?,?,?)", (order_id, status, note, now()))
        if event:
            conn.execute("INSERT INTO outbox (event, created_at) VALUES (?,?)",
                         (json.dumps(make_event(event[0], event[1], "order")), now()))
        conn.execute("COMMIT")
        metrics.inc("order_status_transitions_total", status=status)
        log(logger, logging.INFO, "order status changed", order_id=order_id, status=status, note=note)

    def order_dict(conn, order_id):
        o = conn.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
        if not o:
            return None
        items = conn.execute("SELECT * FROM order_items WHERE order_id=?", (order_id,)).fetchall()
        hist = conn.execute("SELECT * FROM order_status_history WHERE order_id=? ORDER BY rowid",
                            (order_id,)).fetchall()
        return {
            "order_id": o["id"], "customer_id": o["customer_id"], "status": o["status"],
            "total": o["total"], "customer_note": o["customer_note"],
            "reservation_id": o["reservation_id"], "payment_id": o["payment_id"],
            "failure_reason": o["failure_reason"], "created_at": o["created_at"],
            "updated_at": o["updated_at"],
            "items": [{"menu_id": i["menu_id"], "name": i["name"], "quantity": i["quantity"],
                       "unit_price": i["unit_price"]} for i in items],
            "history": [{"status": h["status"], "note": h["note"], "at": h["at"]} for h in hist],
        }

    def run_compensation(action, target):
        if action == "RELEASE_RESERVATION":
            r = catalog.post(f"/catalog/v1/reservations/{target}/release")
            if r.status_code not in (200, 201):
                raise UpstreamError("catalog", f"release HTTP {r.status_code}", r.status_code)
        elif action == "COMMIT_RESERVATION":
            r = catalog.post(f"/catalog/v1/reservations/{target}/commit")
            if r.status_code not in (200, 201, 409):
                raise UpstreamError("catalog", f"commit HTTP {r.status_code}", r.status_code)
        elif action == "REFUND_IF_PAID":
            # Timeout pembayaran ambigu: bisa jadi pembayaran sempat tercatat.
            r = payment.get("/payments/v1/payments", params={"order_id": target})
            for p in r.json().get("items", []):
                if p["status"] == "SUCCESS":
                    payment.post(f"/payments/v1/payments/{p['payment_id']}/refund",
                                 json={"reason": "SAGA_TIMEOUT_COMPENSATION"})
        elif action == "REFUND_PAYMENT":
            r = payment.post(f"/payments/v1/payments/{target}/refund", json={"reason": "ORDER_CANCELLED"})
            if r.status_code not in (200, 201):
                raise UpstreamError("payment", f"refund HTTP {r.status_code}", r.status_code)

    def compensate(conn, order_id, action, target):
        """Coba kompensasi sekarang; jika gagal, antrekan untuk di-retry worker."""
        try:
            run_compensation(action, target)
            metrics.inc("saga_compensations_total", action=action, result="ok")
            log(logger, logging.INFO, "saga action executed", order_id=order_id, action=action)
            return True
        except (UpstreamError, CircuitOpenError) as exc:
            conn.execute("INSERT INTO compensations (order_id, action, target, trace_id, last_error, created_at)"
                         " VALUES (?,?,?,?,?,?)", (order_id, action, target, current_trace_id(), str(exc), now()))
            metrics.inc("saga_compensations_total", action=action, result="queued")
            log(logger, logging.WARNING, "saga action queued for retry", order_id=order_id,
                action=action, error=str(exc))
            return False

    def cancel(conn, order_id, reason):
        set_status(conn, order_id, "CANCELLED", reason, failure_reason=reason,
                   event=("OrderCancelled", {"order_id": order_id, "reason": reason}))

    def actor():
        return request.headers.get("X-User-Id", "anonymous"), request.headers.get("X-User-Role", "customer")

    # ------------------------------------------------------------- API
    @app.post("/orders/v1/orders")
    def create_order():
        body = request.get_json(silent=True) or {}
        items = body.get("items")
        if not isinstance(items, list) or not items or len(items) > MAX_LINES:
            raise ApiError(400, "VALIDATION_ERROR", f"items wajib berisi 1-{MAX_LINES} baris")
        for it in items:
            if (not isinstance(it, dict) or not isinstance(it.get("menu_id"), str)
                    or not isinstance(it.get("quantity"), int) or not 1 <= it["quantity"] <= MAX_QTY):
                raise ApiError(400, "VALIDATION_ERROR",
                               f"Setiap item butuh menu_id (string) dan quantity 1-{MAX_QTY}")
        pay = body.get("payment") or {}
        user, _role = actor()
        conn = db()
        order_id = f"ORD-{uuid.uuid4().hex[:8].upper()}"
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("INSERT INTO orders (id, customer_id, status, customer_note, created_at, updated_at)"
                     " VALUES (?,?,?,?,?,?)",
                     (order_id, user, "PENDING", (body.get("customer_note") or "")[:200], now(), now()))
        for it in items:
            conn.execute("INSERT INTO order_items (order_id, menu_id, quantity) VALUES (?,?,?)",
                         (order_id, it["menu_id"], it["quantity"]))
        conn.execute("INSERT INTO order_status_history VALUES (?,?,?,?)", (order_id, "PENDING", None, now()))
        conn.execute("COMMIT")
        log(logger, logging.INFO, "saga started", order_id=order_id)

        # Langkah 1: reservasi stok di Catalog
        try:
            r = catalog.post("/catalog/v1/reservations", json={
                "order_id": order_id,
                "items": [{"menu_id": i["menu_id"], "quantity": i["quantity"]} for i in items]})
        except (UpstreamError, CircuitOpenError) as exc:
            cancel(conn, order_id, "CATALOG_UNAVAILABLE")
            return jsonify({"error": {"code": "CATALOG_UNAVAILABLE", "message": str(exc),
                                      "trace_id": current_trace_id()},
                            "order": order_dict(conn, order_id)}), 503
        if r.status_code >= 400:
            err = (r.json() or {}).get("error", {})
            cancel(conn, order_id, err.get("code", "RESERVATION_REJECTED"))
            return jsonify({"error": err, "order": order_dict(conn, order_id)}), r.status_code
        res = r.json()  # tolerant reader: hanya membaca field yang dibutuhkan
        conn.execute("BEGIN IMMEDIATE")
        for line in res.get("items", []):
            conn.execute("UPDATE order_items SET name=?, unit_price=? WHERE order_id=? AND menu_id=?",
                         (line.get("name"), line.get("unit_price"), order_id, line.get("menu_id")))
        conn.execute("COMMIT")
        total = res["total"]
        set_status(conn, order_id, "STOCK_RESERVED", res["reservation_id"],
                   reservation_id=res["reservation_id"], total=total,
                   event=("OrderCreated", {"order_id": order_id, "customer_id": user, "total": total,
                                           "items": res.get("items", [])}))

        # Langkah 2: simulasi pembayaran
        set_status(conn, order_id, "PAYMENT_PENDING")
        try:
            pr = payment.post("/payments/v1/payments", json={
                "order_id": order_id, "amount": total,
                "method": pay.get("method", "SIMULATED"), "simulate": pay.get("simulate", "success")})
            result = pr.json() if pr.status_code < 400 else {"status": "FAILED", "reason": "PAYMENT_REJECTED"}
        except (UpstreamError, CircuitOpenError):
            compensate(conn, order_id, "RELEASE_RESERVATION", res["reservation_id"])
            compensate(conn, order_id, "REFUND_IF_PAID", order_id)
            cancel(conn, order_id, "PAYMENT_UNAVAILABLE")
            return jsonify(order_dict(conn, order_id)), 201

        if result.get("status") != "SUCCESS":
            # Kompensasi langkah 1
            compensate(conn, order_id, "RELEASE_RESERVATION", res["reservation_id"])
            cancel(conn, order_id, f"PAYMENT_FAILED:{result.get('reason')}")
            return jsonify(order_dict(conn, order_id)), 201

        # Langkah 3: commit reservasi, pesanan terkonfirmasi
        compensate(conn, order_id, "COMMIT_RESERVATION", res["reservation_id"])
        set_status(conn, order_id, "CONFIRMED", result.get("payment_id"), payment_id=result.get("payment_id"),
                   event=("OrderConfirmed", {"order_id": order_id, "customer_id": user, "total": total,
                                             "payment_id": result.get("payment_id")}))
        return jsonify(order_dict(conn, order_id)), 201

    def load_owned(order_id):
        o = order_dict(db(), order_id)
        user, role = actor()
        if not o or (role != "admin" and o["customer_id"] != user):
            raise ApiError(404, "ORDER_NOT_FOUND", f"Pesanan {order_id} tidak ditemukan")
        return o

    @app.get("/orders/v1/orders/<order_id>")
    def get_order(order_id):
        return jsonify(load_owned(order_id))

    @app.get("/orders/v1/orders")
    def list_orders():
        user, role = actor()
        cid = request.args.get("customer_id") if role == "admin" else user
        q, args = "SELECT id FROM orders", []
        if cid:
            q += " WHERE customer_id=?"
            args.append(cid)
        limit = min(int(request.args.get("limit", 20)), 100)
        rows = db().execute(q + " ORDER BY created_at DESC, rowid DESC LIMIT ?", [*args, limit]).fetchall()
        return jsonify({"items": [order_dict(db(), r["id"]) for r in rows]})

    @app.post("/orders/v1/orders/<order_id>/cancel")
    def cancel_order(order_id):
        o = load_owned(order_id)
        if o["status"] == "CANCELLED":
            return jsonify(o)
        if o["status"] != "CONFIRMED":
            raise ApiError(409, "INVALID_STATE", f"Pesanan berstatus {o['status']} tidak dapat dibatalkan")
        conn = db()
        compensate(conn, order_id, "REFUND_PAYMENT", o["payment_id"])
        compensate(conn, order_id, "RELEASE_RESERVATION", o["reservation_id"])
        cancel(conn, order_id, "CANCELLED_BY_CUSTOMER")
        return jsonify(order_dict(conn, order_id))

    # ------------------------------------------------- worker latar
    def run_worker_once():
        conn = _conn()
        try:
            bus = app.config["EVENT_BUS"]
            for row in conn.execute("SELECT * FROM outbox WHERE published=0 ORDER BY id LIMIT 50").fetchall():
                try:
                    bus.publish(json.loads(row["event"]))
                    conn.execute("UPDATE outbox SET published=1 WHERE id=?", (row["id"],))
                    metrics.inc("outbox_published_total")
                except Exception as exc:
                    log(logger, logging.WARNING, "outbox relay failed, will retry", error=str(exc))
                    break
            for c in conn.execute("SELECT * FROM compensations WHERE done=0 AND attempts < 20").fetchall():
                set_thread_trace_id(c["trace_id"])
                try:
                    run_compensation(c["action"], c["target"])
                    conn.execute("UPDATE compensations SET done=1, attempts=attempts+1 WHERE id=?", (c["id"],))
                    log(logger, logging.INFO, "queued compensation done", order_id=c["order_id"],
                        action=c["action"])
                except (UpstreamError, CircuitOpenError) as exc:
                    conn.execute("UPDATE compensations SET attempts=attempts+1, last_error=? WHERE id=?",
                                 (str(exc), c["id"]))
                finally:
                    set_thread_trace_id(None)
            pending = conn.execute("SELECT COUNT(*) FROM compensations WHERE done=0").fetchone()[0]
            metrics.set_gauge("saga_compensations_pending", pending)
        finally:
            conn.close()

    app.extensions["run_worker_once"] = run_worker_once

    if app.config["START_WORKERS"]:
        def loop():
            while True:
                try:
                    run_worker_once()
                except Exception:  # pragma: no cover
                    logger.exception("worker iteration failed")
                time.sleep(app.config["RELAY_INTERVAL"])
        threading.Thread(target=loop, name="outbox-relay", daemon=True).start()

    return app


if __name__ == "__main__":
    create_app().run(host="0.0.0.0", port=int(os.getenv("PORT", "5002")))
