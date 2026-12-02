# ADR-005: Saga orkestrasi oleh Order Service dengan reservasi stok

- Status: Diterima (Tahap 1, Hari 6); direvisi Hari 10 (reservasi stok eksplisit)
- Pemilik: Anggota A (desain), Anggota B (implementasi)

## Konteks
Pesanan menyentuh tiga data milik tiga layanan: stok (Catalog), pembayaran (Payment), pesanan (Order). Tidak ada transaksi basis data tunggal (ADR-002).

## Keputusan
Order Service menjadi orkestrator:
1. Catalog `POST /reservations` — stok dikurangi (kompensasi: `release`).
2. Payment `POST /payments` — simulasi (kompensasi: `refund`).
3. Catalog `POST /reservations/{id}/commit`.
Status pesanan: PENDING → STOCK_RESERVED → PAYMENT_PENDING → CONFIRMED, atau CANCELLED dengan kompensasi. Semua langkah idempoten per `order_id` sehingga aman di-retry. Kompensasi yang gagal dicatat di tabel `compensations` dan di-retry oleh worker latar.

## Revisi Hari 10
Draf Tahap 1 hanya memeriksa ketersediaan tanpa reservasi. Saat implementasi disadari dua pesanan bersamaan dapat sama-sama lolos validasi untuk stok terakhir. Karena itu validasi diganti reservasi atomik (BEGIN IMMEDIATE di SQLite).

## Konsekuensi
+ Alur mudah ditelusuri lewat riwayat status dan trace ID.
- Ada keadaan sementara (stok sudah terpotong, pembayaran belum) yang terlihat oleh pembaca katalog: eventual consistency.
- Timeout pembayaran bersifat ambigu; ditangani dengan kompensasi `REFUND_IF_PAID` yang memeriksa ulang Payment.
