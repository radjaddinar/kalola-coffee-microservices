# ADR-001: Python dan Flask untuk semua layanan

- Status: Diterima (Tahap 1, Hari 4)
- Pemilik: Anggota A

## Konteks
Tugas mewajibkan Python dengan Flask (REF2 edisi 1) atau Quart (edisi 2). Kelas memakai REF2 edisi 1. Ketiga anggota baru mengenal Flask dari praktikum M11.

## Keputusan
Semua layanan memakai Python 3.12 + Flask 3.1, dijalankan dengan gunicorn (1 worker, 8 thread) di dalam kontainer.

## Alternatif yang ditolak
- Quart (async): lebih efisien untuk I/O, tetapi menambah kurva belajar async dan tidak sesuai edisi buku yang dipakai kelas.
- Bahasa berbeda per layanan (mis. Node untuk gateway): kebebasan teknologi adalah salah satu manfaat microservices, tetapi untuk tim 3 orang dalam 21 hari biaya kompetensinya terlalu tinggi (MOD 6.5).

## Konsekuensi
+ Satu tumpukan teknologi, tes dan CI seragam.
- Flask sinkron: setiap thread menunggu I/O; cukup untuk beban prototipe, tetapi perlu diukur pada uji beban Tahap 3.
