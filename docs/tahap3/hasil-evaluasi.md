# Hasil Evaluasi Tahap 3

Sumber: workflow `Evaluasi Tahap 3 (Docker)`, run #49299595056 (14 Desember 2026), GitHub Actions `ubuntu-latest`,
Docker Compose, gunicorn 1 worker 8 thread per layanan. Uji beban diulang 3 kali dengan data baru setiap kali.
Angka lokal (sebelum/sesudah WAL) ada di `backlog.md`.

## Waktu build dan deploy

| Ukuran | Waktu |
|---|---|
| Build 6 image dari nol (`--no-cache`, base image sudah diunduh) | 19,6 s |
| Menyalakan semua layanan sampai healthy | 17,5 s |
| Ubah kode satu layanan (Recommendation) → build ulang layanan itu | 0,4 s |
| → deploy ulang layanan itu saja sampai healthy | 20,8 s |
| Ubah pustaka bersama `kalola_common` → build ulang semua | 9,8 s |
| → deploy ulang semua sampai healthy | 42,4 s |

Ukuran image: 195–204 MB per layanan (base `python:3.12-slim` dipakai bersama).

## Uji beban dari gateway (500 permintaan, 10 klien; pesanan: 100, 5 klien)

| Skenario | p50 (ms) | p95 (ms) | p99 (ms) | Throughput (req/s) | Galat |
|---|---|---|---|---|---|
| GET /api/v1/menu (1 layanan) | 12,9–13,1 | 18,1–18,5 | 20,7–21,4 | ±753 | 0% |
| GET /api/v1/home-summary (komposit 3 layanan) | 26,2–26,8 | 37,2–38,0 | 41,3–43,2 | ±367 | 0% |
| GET /api/v1/orders/{id}/tracking (komposit 3 layanan) | 26,2–26,8 | 37,9–39,1 | 42,8–49,4 | ±365 | 0% |
| POST /api/v1/orders (Saga 3 langkah) | 21,4–22,8 | 39,7–49,0 | 41,8–67,7 | ±190 | 0% |

Lokal: Catalog langsung p50 10,2 ms vs lewat gateway 13,8–18,0 ms (biaya satu lompatan ±4–8 ms).

## Uji ketahanan (chaos) di Docker — HASIL: SEMUA LULUS

OK = berfungsi penuh · TERKENDALI = gagal dengan aman (503 cepat, fallback, atau pesanan dibatalkan dengan stok utuh).

| Dimatikan | Menu | Beranda | Buat pesanan | Lacak pesanan | Rekomendasi | SOAP | Pulih |
|---|---|---|---|---|---|---|---|
| Catalog | Terkendali (503) | Terkendali (degraded) | Terkendali (503, dibatalkan) | **OK** | OK | Terkendali (503) | 15,2 s |
| Order | OK | Terkendali (degraded) | Terkendali (503) | Terkendali (503) | OK | OK | 9,1 s |
| Payment | OK | OK | Terkendali (dibatalkan, 1,6 s → 9 ms) | Terkendali (degraded) | OK | OK | 13,2 s |
| Notification | OK | OK | OK | Terkendali (degraded) | OK | OK | 10,1 s |
| Recommendation | OK | Terkendali (fallback) | OK | OK | Terkendali (503) | OK | 10,1 s |
| Redis | OK | OK | OK | OK | OK | OK | — |

Redis mati: pesanan tetap CONFIRMED; 3 notifikasinya terkirim 2 s setelah Redis menyala (outbox).
Uji ujung ke ujung: 18/18 lulus.
