# Skrip Demo Checkpoint 2 (10 menit)

Persiapan (sebelum rekam): `cp .env.example .env`, isi rahasia, `docker compose up --build -d`, tunggu `docker compose ps` semua healthy.

| Menit | Pembicara | Aksi | Yang ditunjukkan |
|---|---|---|---|
| 0–1 | A | Tampilkan diagram arsitektur | 6 layanan + Redis, satu pintu masuk 8080 |
| 1–2 | C | `docker compose ps` lalu `curl localhost:8080/api/v1/home-summary` | Satu perintah menjalankan sistem; endpoint komposit (menu + rekomendasi AI) |
| 2–4 | B | `python scripts/demo_e2e.py` | Skenario 1–6: pesanan sukses, pembayaran gagal + kompensasi stok, stok kurang, refund, 401/403 |
| 4–5 | C | `docker compose logs \| grep <trace_id>` | Satu permintaan tertelusur di gateway, order, catalog, payment, notification |
| 5–7 | B | `docker compose stop payment` lalu `python scripts/demo_e2e.py --payment-down` | Kompensasi, circuit breaker OPEN (latensi turun dari ±1,7 s ke ±20 ms), fungsi lain tetap jalan |
| 7–8 | C | `docker compose start payment`; tunggu 15 s; `curl …/system/health` (token admin) | Kompensasi yang antre tuntas, breaker CLOSED |
| 8–9 | C | `docker compose stop recommendation` lalu `--reco-down` | Fallback rekomendasi, beranda tetap tampil |
| 9–10 | A | Tampilkan CI hijau + laporan tes | 69 tes, cakupan 81–98% |
