# ADR-009: Token internal antarlayanan dan rahasia per layanan (revisi Tahap 2)

- Status: Diterima (Tahap 2, Hari 12)
- Pemilik: Anggota A

## Konteks
Zero-trust dan least privilege (MOD 5.5). Pada percobaan pertama, `env_file: .env` di docker-compose membuat SEMUA kontainer menerima `JWT_SECRET` dan password demo.

## Keputusan
- Layanan internal menolak permintaan tanpa `X-Internal-Token` (kecuali /health, /metrics).
- Gateway mengisi `X-User-Id`/`X-User-Role` dari JWT dan mengabaikan nilai kiriman klien.
- docker-compose tidak lagi memakai `env_file` bersama; tiap layanan hanya menerima variabel yang dibutuhkan. `JWT_SECRET` dan `DEMO_USERS` hanya ada di gateway.
- Tidak ada kredensial di kode; semua dari `.env` (tidak di-commit).

## Konsekuensi
- Token internal bersama masih satu nilai untuk semua layanan; produksi sebaiknya memakai mTLS atau token per layanan.
