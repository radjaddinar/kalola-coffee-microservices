"""Catalog Service: menu, harga, stok, dan reservasi stok untuk Saga pesanan.

Data milik sendiri: catalog.db (SQLite). Layanan lain hanya boleh membaca
atau mengubah data ini lewat API di bawah.
"""
import json
import os
import sqlite3
import uuid
from datetime import datetime, timezone

from flask import Flask, g, jsonify, request

from kalola_common import ApiError, init_service
from kalola_common.storage import init_sqlite, open_sqlite
from soap_adapter import register_soap

HERE = os.path.dirname(os.path.abspath(__file__))
SCHEMA = """
CREATE TABLE IF NOT EXISTS menu_items (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, category TEXT NOT NULL,
    price INTEGER NOT NULL CHECK (price >= 0), stock INTEGER NOT NULL CHECK (stock >= 0),
    available INTEGER NOT NULL DEFAULT 1, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS reservations (
    id TEXT PRIMARY KEY, order_id TEXT UNIQUE NOT NULL, status TEXT NOT NULL,
    total INTEGER NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS reservation_items (
    reservation_id TEXT NOT NULL REFERENCES reservations(id), menu_id TEXT NOT NULL,
    quantity INTEGER NOT NULL, unit_price INTEGER NOT NULL, name TEXT NOT NULL);
"""


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def create_app(config=None):
    app = Flask(__name__)
    app.config.update(
        DB_PATH=os.getenv("CATALOG_DB", os.path.join(HERE, "data", "catalog.db")),
        INTERNAL_TOKEN=os.getenv("INTERNAL_TOKEN"),
        SEED_FILE=os.path.join(HERE, "seed_menu.json"),
    )
    app.config.update(config or {})

    def db():
        if "db" not in g:
            g.db = open_sqlite(app.config["DB_PATH"])
        return g.db

    @app.teardown_appcontext
    def _close(_exc):
        conn = g.pop("db", None)
        if conn is not None:
            conn.close()

    def init_db():
        init_sqlite(app.config["DB_PATH"], SCHEMA)
        conn = sqlite3.connect(app.config["DB_PATH"])
        if conn.execute("SELECT COUNT(*) FROM menu_items").fetchone()[0] == 0:
            with open(app.config["SEED_FILE"], encoding="utf-8") as f:
                for it in json.load(f)["items"]:
                    conn.execute("INSERT INTO menu_items VALUES (?,?,?,?,?,1,?)",
                                 (it["id"], it["name"], it["category"], it["price"], it["stock"], now()))
        conn.commit()
        conn.close()

    def health():
        db().execute("SELECT 1").fetchone()
        return {"database": "UP"}

    init_db()
    _logger, metrics = init_service(app, "catalog", health_check=health)

    def item_dict(r):
        return {"menu_id": r["id"], "name": r["name"], "category": r["category"], "price": r["price"],
                "stock": r["stock"], "available": bool(r["available"]) and r["stock"] > 0}

    def require_admin():
        if request.headers.get("X-User-Role") != "admin":
            raise ApiError(403, "FORBIDDEN", "Hanya admin yang boleh mengubah katalog")

    def reservation_dict(res_id):
        r = db().execute("SELECT * FROM reservations WHERE id=?", (res_id,)).fetchone()
        items = db().execute("SELECT * FROM reservation_items WHERE reservation_id=?", (res_id,)).fetchall()
        return {"reservation_id": r["id"], "order_id": r["order_id"], "status": r["status"],
                "total": r["total"],
                "items": [{"menu_id": i["menu_id"], "name": i["name"], "quantity": i["quantity"],
                           "unit_price": i["unit_price"], "subtotal": i["quantity"] * i["unit_price"]}
                          for i in items]}

    register_soap(app, db, item_dict, metrics)  # adaptor SOAP/WSDL (bonus)

    # ------------------------------------------------------------- menu
    @app.get("/catalog/v1/menu")
    def list_menu():
        q, args = "SELECT * FROM menu_items", []
        if request.args.get("category"):
            q += " WHERE category=?"
            args.append(request.args["category"])
        rows = db().execute(q + " ORDER BY id", args).fetchall()
        items = [item_dict(r) for r in rows]
        if request.args.get("available") == "true":
            items = [i for i in items if i["available"]]
        return jsonify({"items": items, "count": len(items)})

    @app.get("/catalog/v1/categories")
    def categories():
        rows = db().execute("SELECT category, COUNT(*) n FROM menu_items GROUP BY category ORDER BY category")
        return jsonify({"categories": [{"name": r["category"], "item_count": r["n"]} for r in rows]})

    @app.get("/catalog/v1/menu/<menu_id>")
    def get_menu(menu_id):
        r = db().execute("SELECT * FROM menu_items WHERE id=?", (menu_id,)).fetchone()
        if not r:
            raise ApiError(404, "MENU_NOT_FOUND", f"Menu {menu_id} tidak ditemukan")
        return jsonify(item_dict(r))

    @app.post("/catalog/v1/menu")
    def create_menu():
        require_admin()
        body = request.get_json(silent=True) or {}
        missing = [k for k in ("name", "category", "price") if k not in body]
        if missing:
            raise ApiError(400, "VALIDATION_ERROR", "Field wajib belum diisi", fields=missing)
        price, stock = body["price"], body.get("stock", 0)
        if not isinstance(price, int) or price < 0 or not isinstance(stock, int) or stock < 0:
            raise ApiError(400, "VALIDATION_ERROR", "price dan stock harus bilangan bulat >= 0")
        menu_id = body.get("menu_id") or f"M-{uuid.uuid4().hex[:6].upper()}"
        try:
            db().execute("INSERT INTO menu_items VALUES (?,?,?,?,?,1,?)",
                         (menu_id, body["name"], body["category"], price, stock, now()))
        except sqlite3.IntegrityError:
            raise ApiError(409, "MENU_EXISTS", f"Menu {menu_id} sudah ada")
        row = db().execute("SELECT * FROM menu_items WHERE id=?", (menu_id,)).fetchone()
        return jsonify(item_dict(row)), 201

    @app.patch("/catalog/v1/menu/<menu_id>")
    def update_menu(menu_id):
        require_admin()
        body = request.get_json(silent=True) or {}
        allowed = {"price", "stock", "available", "name"}
        fields = {k: v for k, v in body.items() if k in allowed}  # tolerant reader
        if not fields:
            raise ApiError(400, "VALIDATION_ERROR", "Tidak ada field yang dapat diubah",
                           allowed=sorted(allowed))
        for k in ("price", "stock"):
            if k in fields and (not isinstance(fields[k], int) or fields[k] < 0):
                raise ApiError(400, "VALIDATION_ERROR", f"{k} harus bilangan bulat >= 0")
        if "available" in fields:
            fields["available"] = 1 if fields["available"] else 0
        if not db().execute("SELECT 1 FROM menu_items WHERE id=?", (menu_id,)).fetchone():
            raise ApiError(404, "MENU_NOT_FOUND", f"Menu {menu_id} tidak ditemukan")
        sets = ", ".join(f"{k}=?" for k in fields)
        db().execute(f"UPDATE menu_items SET {sets}, updated_at=? WHERE id=?",
                     [*fields.values(), now(), menu_id])
        return get_menu(menu_id)

    # ------------------------------------------------ reservasi (Saga)
    @app.post("/catalog/v1/reservations")
    def reserve():
        """Langkah Saga #1: validasi item lalu kurangi stok secara atomik.
        Idempoten per order_id, sehingga aman di-retry oleh Order Service."""
        body = request.get_json(silent=True) or {}
        order_id, items = body.get("order_id"), body.get("items")
        if not order_id or not isinstance(items, list) or not items:
            raise ApiError(400, "VALIDATION_ERROR", "order_id dan items wajib diisi")
        conn = db()
        existing = conn.execute("SELECT id FROM reservations WHERE order_id=?", (order_id,)).fetchone()
        if existing:
            return jsonify(reservation_dict(existing["id"])), 200
        merged = {}
        for it in items:
            qty = it.get("quantity")
            if not it.get("menu_id") or not isinstance(qty, int) or qty <= 0:
                raise ApiError(400, "VALIDATION_ERROR", "Setiap item butuh menu_id dan quantity > 0")
            merged[it["menu_id"]] = merged.get(it["menu_id"], 0) + qty
        res_id = f"RSV-{uuid.uuid4().hex[:10].upper()}"
        conn.execute("BEGIN IMMEDIATE")
        try:
            problems, lines = [], []
            for menu_id, qty in merged.items():
                r = conn.execute("SELECT * FROM menu_items WHERE id=?", (menu_id,)).fetchone()
                if not r:
                    problems.append({"menu_id": menu_id, "reason": "NOT_FOUND"})
                elif not r["available"]:
                    problems.append({"menu_id": menu_id, "reason": "UNAVAILABLE"})
                elif r["stock"] < qty:
                    problems.append({"menu_id": menu_id, "reason": "INSUFFICIENT_STOCK",
                                     "requested": qty, "stock": r["stock"]})
                else:
                    lines.append((menu_id, qty, r["price"], r["name"]))
            if problems:
                conn.execute("ROLLBACK")
                raise ApiError(409, "ITEMS_NOT_AVAILABLE", "Sebagian item tidak dapat dipesan",
                               items=problems)
            total = sum(q * p for _, q, p, _ in lines)
            conn.execute("INSERT INTO reservations VALUES (?,?,?,?,?,?)",
                         (res_id, order_id, "RESERVED", total, now(), now()))
            for menu_id, qty, price, name in lines:
                conn.execute("UPDATE menu_items SET stock = stock - ? WHERE id=?", (qty, menu_id))
                conn.execute("INSERT INTO reservation_items VALUES (?,?,?,?,?)",
                             (res_id, menu_id, qty, price, name))
            conn.execute("COMMIT")
        except ApiError:
            raise
        except Exception:
            conn.execute("ROLLBACK")
            raise
        return jsonify(reservation_dict(res_id)), 201

    @app.get("/catalog/v1/reservations/<res_id>")
    def get_reservation(res_id):
        if not db().execute("SELECT 1 FROM reservations WHERE id=?", (res_id,)).fetchone():
            raise ApiError(404, "RESERVATION_NOT_FOUND", "Reservasi tidak ditemukan")
        return jsonify(reservation_dict(res_id))

    def _transition(res_id, target):
        conn = db()
        conn.execute("BEGIN IMMEDIATE")
        r = conn.execute("SELECT * FROM reservations WHERE id=?", (res_id,)).fetchone()
        if not r:
            conn.execute("ROLLBACK")
            raise ApiError(404, "RESERVATION_NOT_FOUND", "Reservasi tidak ditemukan")
        if r["status"] == target:  # idempoten
            conn.execute("COMMIT")
            return jsonify(reservation_dict(res_id))
        if target == "COMMITTED" and r["status"] != "RESERVED":
            conn.execute("ROLLBACK")
            raise ApiError(409, "INVALID_STATE", f"Reservasi berstatus {r['status']}")
        if target == "RELEASED":
            # kompensasi: kembalikan stok (berlaku untuk RESERVED maupun COMMITTED)
            for i in conn.execute("SELECT * FROM reservation_items WHERE reservation_id=?", (res_id,)):
                conn.execute("UPDATE menu_items SET stock = stock + ? WHERE id=?", (i["quantity"], i["menu_id"]))
        conn.execute("UPDATE reservations SET status=?, updated_at=? WHERE id=?", (target, now(), res_id))
        conn.execute("COMMIT")
        return jsonify(reservation_dict(res_id))

    @app.post("/catalog/v1/reservations/<res_id>/commit")
    def commit_reservation(res_id):
        return _transition(res_id, "COMMITTED")

    @app.post("/catalog/v1/reservations/<res_id>/release")
    def release_reservation(res_id):
        """Compensating transaction: melepas reservasi dan mengembalikan stok."""
        return _transition(res_id, "RELEASED")

    return app


if __name__ == "__main__":
    create_app().run(host="0.0.0.0", port=int(os.getenv("PORT", "5001")))
