# ADR-002: Satu penyimpanan data per layanan (SQLite + volume terpisah)

- Status: Diterima (Tahap 1, Hari 4)
- Pemilik: Anggota A, ditinjau Anggota B

## Konteks
Monolit awal memakai satu basis data bersama sehingga modul saling membaca tabel milik modul lain (titik patah "keterikatan data", MOD 5.2). Syarat teknis no. 2 melarang kueri lintas basis data.

## Keputusan
Catalog, Order, Payment, dan Notification masing-masing memiliki berkas SQLite sendiri pada volume Docker sendiri. Recommendation memiliki berkas model berversi. Gateway tidak menyimpan data bisnis. Akses ke data layanan lain hanya lewat API atau event.

## Alternatif yang ditolak
- Satu server PostgreSQL dengan skema per layanan: lebih "nyata", tetapi menambah satu kontainer berat dan godaan JOIN lintas skema.
- Satu basis data bersama: mempertahankan titik patah monolit.

## Konsekuensi
+ Batas kepemilikan data tegas dan mudah diperiksa (tidak ada string koneksi lintas layanan).
- Tidak ada transaksi ACID lintas layanan; konsistensi pesanan-stok-pembayaran dicapai dengan Saga (ADR-005).
- SQLite tidak cocok untuk banyak replika; bila sistem dilanjutkan, ganti ke PostgreSQL per layanan.
