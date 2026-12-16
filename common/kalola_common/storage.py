"""Koneksi SQLite yang seragam untuk setiap layanan (kode teknis, tanpa domain).

Mode WAL membuat pembaca tidak terblokir penulis dan memperpendek antrean
kunci tulis. Mode ini ditambahkan di Tahap 3 setelah uji beban menunjukkan
p95 POST /orders jauh di atas p50 (backlog BL-02).
"""
import os
import sqlite3


def open_sqlite(path, *, autocommit=True):
    conn = sqlite3.connect(path, timeout=10, isolation_level=None if autocommit else "")
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=10000")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


def init_sqlite(path, schema):
    """Buat berkas basis data + skema dan aktifkan WAL (bersifat persisten per berkas)."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    conn = sqlite3.connect(path)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(schema)
        conn.commit()
    finally:
        conn.close()
