# ADR-006: Rekomendasi sebagai layanan terpisah dengan model statistik berversi

- Status: Diterima (Tahap 1, Hari 5)
- Pemilik: Anggota C

## Konteks
Pengelola ingin rekomendasi menu tanpa menyentuh sistem inti. Kalola tidak memiliki data penjualan yang bisa dipakai kelompok.

## Keputusan
Layanan Recommendation memuat model JSON berversi (`models/recommender-v1.json`) hasil `train.py`: popularitas + aturan asosiasi (confidence × lift) dari 600 pesanan SINTETIS. Versi model dipilih lewat `MODEL_VERSION`. Gateway menyaring rekomendasi dengan stok dari Catalog dan memakai fallback bila layanan AI mati.

## Alternatif yang ditolak
- scikit-learn (mis. kNN item-item): menambah ±100 MB image tanpa manfaat berarti untuk 28 menu.
- LLM eksternal: biaya, latensi, dan data keluar dari sistem.

## Konsekuensi
+ Ringan, dapat dijelaskan (setiap rekomendasi membawa alasan), mudah diganti versinya.
- Hit rate@3 0,47 (baseline popularitas 0,29) hanya berlaku untuk data sintetis; model sekadar mempelajari kembali asumsi pembuat data.
