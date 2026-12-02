# ADR-003: HTTP sinkron untuk langkah Saga, event asinkron (Redis Streams) untuk notifikasi

- Status: Diterima (Tahap 1, Hari 5); broker ditetapkan Redis pada Hari 10
- Pemilik: Anggota A

## Konteks
Pelanggan perlu tahu saat itu juga apakah pesanannya terkonfirmasi, sementara notifikasi tidak boleh memperlambat atau menggagalkan pesanan (MOD 5.7, REF1 Bab 4).

## Keputusan
- Gateway → layanan, Order → Catalog, Order → Payment: REST/JSON sinkron dengan timeout, retry, dan circuit breaker (ADR-007).
- Perubahan status pesanan/pembayaran: event pada Redis Streams `kalola.events`, dikonsumsi Notification lewat consumer group.

## Alternatif yang ditolak
- Koreografi penuh berbasis event untuk Saga: lebih longgar keterikatannya, tetapi alur 3 langkah lebih sulit ditelusuri dan didemokan.
- Redis Pub/Sub: pesan hilang jika konsumen sedang mati. Streams menyimpan pesan sampai di-ack.
- RabbitMQ: lebih lengkap, tetapi lebih berat untuk prototipe.

## Konsekuensi
+ Notifikasi tertunda bila Notification mati, tetapi tidak hilang dan pesanan tetap jalan.
- Latensi pesanan = jumlah latensi Catalog + Payment (latensi aditif, MOD 6.2).
- Urutan event antarprodusen tidak dijamin (terlihat pada uji: PaymentSucceeded bisa tiba sebelum OrderCreated).
