# ADR-004: API Gateway sebagai Backend for Frontend yang tipis

- Status: Diterima (Tahap 1, Hari 5)
- Pemilik: Anggota A

## Konteks
Klien (aplikasi pemesanan) butuh satu pintu masuk, autentikasi, dan data gabungan untuk halaman beranda. Studi pembanding SOA menunjukkan ESB yang terlalu pintar menjadi bottleneck (MOD 2.3).

## Keputusan
Gateway hanya melakukan: (1) perutean, (2) penerbitan & validasi JWT, (3) endpoint komposit `/home-summary` dan `/orders/{id}/tracking` dengan degradasi bertahap. Gateway tidak menyimpan data dan tidak memuat aturan bisnis (harga, stok, status pesanan diputuskan layanan pemiliknya).

## Konsekuensi
+ Layanan internal tidak terpapar ke luar (hanya port 8080 yang dibuka).
- Gateway adalah titik kegagalan tunggal; untuk produksi perlu lebih dari satu replika.
- Aturan "tanpa logika bisnis" harus dijaga lewat tinjauan PR.
