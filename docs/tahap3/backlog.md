# Backlog Tahap 3 (Hari 15) dan Catatan Perubahan

Umpan balik dosen Checkpoint 2 belum diterima, sehingga backlog disusun dari temuan kelompok sendiri
(uji beban, uji ujung ke ujung, dan pengalaman menjalankan sistem di laptop anggota).

| ID | Temuan | Bukti | Perbaikan | Status |
|---|---|---|---|---|
| BL-01 | Event Payment dikirim langsung ke Redis; hilang bila Redis mati (dual write) | Kode `payment/app.py` Tahap 2; keterbatasan di ADR-008 | Payment memakai transactional outbox (`kalola_common/outbox.py`) + relay latar | Selesai |
| BL-02 | p95 `POST /orders` jauh di atas p50 (antrean kunci tulis SQLite) | Uji beban: p95 123–142 ms vs p50 25–32 ms | SQLite mode WAL + `busy_timeout` (`kalola_common/storage.py`) | Selesai: p95 33–45 ms |
| BL-03 | Gateway tidak bisa menyala bila port 8080 dipakai program lain | Terjadi di laptop anggota C (bentrok dengan SearXNG) | Port diatur lewat `GATEWAY_PORT`; bagian "Jika ada masalah" di README | Selesai |
| BL-04 | Konsumen Redis Notification tidak tercakup tes | Cakupan Notification 81% | Loop dipecah menjadi `consume_once`, diuji dengan fakeredis (ack, idempotensi) | Selesai |
| BL-05 | Pembayaran kembar untuk order_id yang sama bila datang bersamaan dapat memicu galat 500 | Tinjauan kode (INSERT tanpa penanganan UNIQUE) | Transaksi + tangani `IntegrityError` → kembalikan pembayaran yang ada | Selesai |
| BL-06 | Belum ada antarmuka untuk sistem lama berbasis SOAP | Bonus tugas (MOD 2.3) | Adaptor SOAP 1.1 + WSDL di Catalog | Lihat bawah |

## Pengukuran BL-02 (3 kali ulang, gunicorn 1 worker 8 thread, satu mesin)

| Skenario | p95 sebelum (ms) | p95 sesudah (ms) | p99 sebelum (ms) | p99 sesudah (ms) |
|---|---|---|---|---|
| POST /api/v1/orders (Saga, 60 pesanan, 5 klien) | 142,0 · 132,5 · 123,4 | 32,8 · 42,0 · 44,5 | 212,2 · 175,5 · 182,7 | 41,5 · 45,1 · 50,4 |
| GET /api/v1/menu (300, 10 klien) | 25,7 · 25,5 · 21,9 | 25,8 · 27,0 · 26,2 | 31,3 · 31,8 · 25,6 | 35,4 · 31,8 · 32,2 |

Endpoint baca tidak berubah (sesuai dugaan: WAL hanya membantu saat ada penulisan bersamaan).

## Temuan uji ketahanan (Hari 15–16)

| ID | Temuan | Perbaikan | Status |
|---|---|---|---|
| BL-07 | Catalog mati → `GET /api/v1/home-summary` membalas **500** (gateway mengambil harga dari data Catalog yang kosong, KeyError) | Rekomendasi ditampilkan tanpa harga bila Catalog mati; `degraded` memuat `catalog`; tes regresi | Selesai |
| BL-08 | **Kegagalan merambat**: Catalog mati → Order membalas 503 yang wajar → circuit breaker gateway ke Order terbuka → `/orders/{id}/tracking` (tidak butuh Catalog) ikut gagal 503 | Order memberi header `X-Dependency-Unavailable: catalog`; `ServiceClient` tidak menghitung 503 bertanda itu sebagai kegagalan layanan; tes regresi | Selesai |
