"""Transactional outbox generik (ADR-008).

Event ditulis ke tabel `outbox` dalam transaksi yang sama dengan perubahan
data bisnis, lalu dikirim ke broker oleh relay latar. Bila broker mati, event
tetap tersimpan dan dikirim saat broker pulih.
"""
import json
import logging
import threading
import time
from datetime import datetime, timezone

from .observability import log

OUTBOX_SCHEMA = """
CREATE TABLE IF NOT EXISTS outbox (
    id INTEGER PRIMARY KEY AUTOINCREMENT, event TEXT NOT NULL, published INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL);
"""


def add_event(conn, event):
    conn.execute("INSERT INTO outbox (event, created_at) VALUES (?,?)",
                 (json.dumps(event), datetime.now(timezone.utc).isoformat(timespec="seconds")))


def relay_once(conn, bus, logger=None, metrics=None, batch=50):
    """Kirim event yang belum terkirim, berurutan. Berhenti pada kegagalan pertama."""
    sent = 0
    for row in conn.execute("SELECT id, event FROM outbox WHERE published=0 ORDER BY id LIMIT ?",
                            (batch,)).fetchall():
        try:
            bus.publish(json.loads(row[1]))
        except Exception as exc:
            if logger:
                log(logger, logging.WARNING, "outbox relay failed, will retry", error=str(exc))
            break
        conn.execute("UPDATE outbox SET published=1 WHERE id=?", (row[0],))
        sent += 1
        if metrics:
            metrics.inc("outbox_published_total")
    if metrics:
        pending = conn.execute("SELECT COUNT(*) FROM outbox WHERE published=0").fetchone()[0]
        metrics.set_gauge("outbox_pending", pending)
    return sent


def start_loop(fn, interval, logger, name="outbox-relay"):
    def loop():
        while True:
            try:
                fn()
            except Exception:  # pragma: no cover - defensif
                logger.exception("background worker iteration failed")
            time.sleep(interval)
    t = threading.Thread(target=loop, name=name, daemon=True)
    t.start()
    return t
