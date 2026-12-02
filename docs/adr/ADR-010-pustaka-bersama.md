# ADR-010: Pustaka teknis bersama `kalola_common` tanpa logika domain

- Status: Diterima (Tahap 2, Hari 8)
- Pemilik: Anggota C

## Konteks
Log JSON, trace ID, /health, /metrics, retry, dan circuit breaker dibutuhkan semua layanan. Menyalin kode ke enam layanan rawan tidak seragam.

## Keputusan
Kode lintas-fungsi (cross-cutting) dikemas sebagai paket `common/kalola_common` dan dipasang ke setiap image. Paket ini DILARANG memuat model domain (menu, pesanan, dsb.).

## Konsekuensi
+ Observabilitas seragam; satu trace ID terlihat di semua log.
- Perubahan pustaka memaksa build ulang semua layanan; ini gejala ringan distributed monolith yang perlu diawasi (MOD 6.4). Pustaka diberi versi dan perubahan tidak kompatibel dihindari.
