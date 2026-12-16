# Kalola Coffee — Prototipe Microservices

Sistem pemesanan menu coffee shop **Kalola Space** yang dipecah dari monolit menjadi enam layanan Python/Flask.
Tugas UAS *Inovasi Solusi Teknologi berbasis AI* (IF2578603), Tahap 1–2.

> Harga, stok, dan data pesanan untuk model AI adalah **data contoh/sintetis**. Payment hanya **simulasi**.

## Paket akhir (UAS3)

| Butir | Tautan / berkas |
| --- | --- |
| Repositori | branch `main` (pekerjaan Tahap 3 lewat PR #1) |
| Laporan akhir (PDF) | [`docs/tahap3/Laporan_Akhir_Kalola_Coffee_Microservices.pdf`](docs/tahap3/Laporan_Akhir_Kalola_Coffee_Microservices.pdf) |
| Digital storytelling (Sway) | https://sway.cloud.microsoft/nqVyMNQwMg7ueSPh |
| Slide presentasi | [PowerPoint (OneDrive UAJY)](https://studentsuajyac-my.sharepoint.com/:p:/g/personal/230712321_students_uajy_ac_id/IQDgFVxZWG0wQ58d8mQSFVxXAdxVUBFAzFj_RY672HCjvzY?e=kkkVhj) |
| Video presentasi | https://youtu.be/IysMy7LAtJ8 |
| Log kontribusi & penilaian sejawat | Lampiran F laporan akhir |
| Hasil evaluasi Tahap 3 | [`docs/tahap3/hasil-evaluasi.md`](docs/tahap3/hasil-evaluasi.md) · [`docs/tahap3/backlog.md`](docs/tahap3/backlog.md) |

## Arsitektur

```
Klien ──HTTPS+JWT──► Gateway/BFF :8080 ──HTTP──► Catalog · Order · Payment · Recommendation · Notification
                                                   │        │        │
                                       Order ──HTTP (Saga)──┘        │
                         Order/Payment ──event──► Redis Streams ──► Notification
```

| Layanan | Port internal | Data milik sendiri | Pemilik |
|---|---|---|---|
| gateway (BFF) | 8080 (publik) | – (tanpa data bisnis) | A |
| catalog | 5001 | `catalog.db`: menu, harga, stok, reservasi | B |
| order | 5002 | `order.db`: pesanan, riwayat status, outbox, kompensasi | B |
| payment | 5003 | `payment.db`: pembayaran simulasi, refund | B |
| notification | 5004 | `notification.db`: log notifikasi | B |
| recommendation | 5005 | `models/recommender-v1.json` (berversi) | C |
| redis | – | stream `kalola.events` | C |

## Menjalankan (satu perintah)

```bash
cp .env.example .env        # sekali saja; ganti semua nilai rahasia
docker compose up --build   # menjalankan 6 layanan + Redis
```

Cek: `curl http://localhost:8080/api/v1/home-summary`

### Tanpa Docker (pengembangan)
```bash
pip install -r requirements-dev.txt   # butuh redis-server terpasang
./scripts/run_local.sh start          # ./scripts/run_local.sh stop
```

## Jika ada masalah

| Gejala | Penyebab & solusi |
|---|---|
| `Cannot connect to the Docker daemon` | Docker Desktop belum dibuka. Buka dan tunggu sampai "Engine running". |
| `port is already allocated` / `localhost:8080` menampilkan aplikasi lain | Port 8080 dipakai program lain. Matikan program itu (`docker ps` lalu `docker stop <nama>`), atau isi `GATEWAY_PORT=8081` di `.env` dan jalankan skrip dengan `GATEWAY_URL=http://localhost:8081`. |
| `JWT_SECRET wajib diisi` | Berkas `.env` belum dibuat dari `.env.example`. |
| Layanan tidak kunjung `healthy` | Lihat penyebabnya: `docker compose logs <layanan>`. |
| Stok habis setelah beberapa kali demo | Kosongkan data: `docker compose down -v && docker compose up -d`. |

## Mencoba API

```bash
TOKEN=$(curl -s -X POST localhost:8080/api/v1/auth/token -H 'Content-Type: application/json' \
  -d '{"username":"pelanggan","password":"<dari .env>"}' | python -c 'import sys,json;print(json.load(sys.stdin)["access_token"])')

# pesanan sukses
curl -X POST localhost:8080/api/v1/orders -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"items":[{"menu_id":"M-001","quantity":2},{"menu_id":"M-016","quantity":1}],"customer_note":"less sugar"}'

# pembayaran gagal -> kompensasi (stok dikembalikan)
curl -X POST localhost:8080/api/v1/orders -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"items":[{"menu_id":"M-014","quantity":1}],"payment":{"simulate":"fail"}}'

# endpoint komposit
curl localhost:8080/api/v1/orders/<order_id>/tracking -H "Authorization: Bearer $TOKEN"
```

Kontrak lengkap: `*/openapi.yaml` (OpenAPI 3.0.3, divalidasi oleh `scripts/validate_openapi.py`).
Skema event: `docs/events.md`. Keputusan arsitektur: `docs/adr/`.

## Demo & uji

| Perintah | Isi |
|---|---|
| `./scripts/test_all.sh` | pytest per layanan + cakupan (laporan di `reports/`) |
| `python scripts/validate_openapi.py` | validasi OpenAPI + deteksi drift kontrak vs kode |
| `python scripts/demo_e2e.py` | 18 pemeriksaan ujung ke ujung lewat gateway (termasuk SOAP) |
| `docker compose stop payment && python scripts/demo_e2e.py --payment-down` | Saga + circuit breaker saat Payment mati |
| `docker compose stop recommendation && python scripts/demo_e2e.py --reco-down` | fallback rekomendasi |
| `docker compose logs \| grep <trace_id>` | menelusuri satu permintaan lintas layanan |
| `python scripts/load_test.py -o reports/load.json` | uji beban ringan dari gateway (p50/p95/p99, throughput, galat) |
| `python scripts/chaos_test.py` | uji ketahanan: matikan tiap layanan & Redis bergiliran, nilai OK/TERKENDALI/GAGAL |

Skrip demo 10 menit: `docs/demo-checkpoint2.md`. Hasil evaluasi Tahap 3 (Docker, GitHub Actions):
`docs/tahap3/hasil-evaluasi.md`; backlog dan perbaikan: `docs/tahap3/backlog.md`.

## Adaptor SOAP/WSDL (bonus)

```bash
curl http://localhost:8080/soap/catalog/v1?wsdl           # WSDL; alamat layanan menunjuk ke gateway
curl -X POST http://localhost:8080/soap/catalog/v1 -H 'Content-Type: text/xml' \
  -d '<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/" xmlns:k="urn:kalola:catalog:v1"><soap:Body><k:GetMenuItem><k:menuId>M-014</k:menuId></k:GetMenuItem></soap:Body></soap:Envelope>'
```
Operasi: `GetMenu`, `GetMenuItem`, `CheckAvailability` (baca saja). Lihat ADR-011.

## Observabilitas & ketahanan
- Log JSON di stdout (`ts, level, service, trace_id, msg, …`); `X-Trace-Id` diteruskan antarlayanan dan lewat event.
- `GET /health` dan `GET /metrics` (format Prometheus) di setiap layanan; `GET /api/v1/system/health` (admin) merangkum semua layanan dan status circuit breaker.
- Timeout 2 s, retry ×2 dengan exponential backoff + jitter, circuit breaker per layanan tujuan (`common/kalola_common/resilience.py`).

## Model AI
```bash
cd services/recommendation
python data/generate_sample_orders.py   # 600 pesanan SINTETIS (seed 42)
python train.py --version v2            # -> models/recommender-v2.json
# lalu MODEL_VERSION=v2 di .env
```
Keterbatasan: data sintetis, tidak personal, tidak tahu stok, cold start → popularitas. Lihat `GET /recommendations/v1/model`.

## Struktur repositori
```
common/kalola_common/   pustaka teknis bersama (log, trace, retry, breaker, event) — tanpa logika domain
gateway/                API Gateway / BFF
services/<layanan>/     app.py · openapi.yaml · Dockerfile · requirements.txt · tests/
docs/                   adr/ · events.md · piagam-kelompok.md · rapat/ · demo-checkpoint2.md · penggunaan-ai.md
scripts/                test_all.sh · validate_openapi.py · demo_e2e.py · run_local.sh
.github/workflows/ci.yml        lint → validasi OpenAPI → tes → docker compose up → uji e2e
.github/workflows/evaluasi.yml  build/deploy, uji beban, uji chaos di Docker (Tahap 3)
```
