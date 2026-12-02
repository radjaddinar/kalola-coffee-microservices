# ADR-007: Timeout, retry dengan exponential backoff, dan circuit breaker

- Status: Diterima (Tahap 2, Hari 12)
- Pemilik: Anggota C

## Keputusan
Setiap panggilan HTTP antarlayanan lewat `kalola_common.ServiceClient`:
- timeout 2 detik (Order dari gateway 15 detik karena Saga berurutan),
- retry maks. 2 kali hanya untuk galat jaringan/timeout/5xx, jeda 0,2 s × 2^n + jitter,
- tidak ada retry untuk 4xx dan untuk `POST /orders` dari gateway (bukan idempoten),
- circuit breaker per layanan tujuan: OPEN setelah 3 kegagalan, HALF_OPEN setelah 10–15 detik.

## Konsekuensi
+ Hasil uji: saat Payment mati, pesanan pertama gagal dalam ±1,7 s, setelah breaker OPEN pesanan gagal cepat ±20 ms.
- Retry memperbanyak beban pada layanan yang sedang sakit; dibatasi oleh breaker.
