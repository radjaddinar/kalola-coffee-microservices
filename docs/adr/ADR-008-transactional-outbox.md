# ADR-008: Transactional outbox untuk event Order Service (revisi Tahap 2)

- Status: Diterima (Tahap 2, Hari 11), menambah ADR-003
- Pemilik: Anggota B

## Konteks
Rancangan Tahap 1 menerbitkan event langsung ke broker setelah status disimpan. Bila Redis mati di antara dua langkah itu, status berubah tetapi event hilang (dual-write problem).

## Keputusan
Order menulis event ke tabel `outbox` dalam transaksi yang sama dengan perubahan status. Worker latar mengirim isi outbox ke Redis setiap 2 detik dan menandainya terkirim. Konsumen idempoten per `event_id`.

## Konsekuensi
+ Event Order tidak hilang walaupun Redis mati sementara.
- Notifikasi tertunda hingga ±2 detik.
- Payment masih menerbitkan event langsung (best-effort); dicatat sebagai keterbatasan.
