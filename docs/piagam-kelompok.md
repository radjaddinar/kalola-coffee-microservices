# Piagam Kelompok — Kalola Coffee Microservices

Mata kuliah: Inovasi Solusi Teknologi berbasis AI (IF2578603) · Durasi: H0 – H21

## Anggota dan peran
| Anggota | Nama / NPM | Bidang utama | Memiliki (kode & keputusan) | Memimpin |
|---|---|---|---|---|
| A | Alexius Gerald Jonathan / 200710926 | Arsitektur & integrasi | gateway/, openapi gateway, docs/events.md, alur Saga, ADR | Tahap 1 |
| B | Aloysius Evan Ananta Nugraha / 230712328 | Layanan bisnis | services/catalog, order, payment, notification + tesnya | Tahap 2 |
| C | Dinarradja Raditya Dharma / 230712321 | Layanan AI & operasi | services/recommendation, common/, docker-compose, CI, uji ketahanan | Tahap 3 |

Pemilik layanan ditetapkan sejak Hari 1 agar batas layanan mengikuti batas tanggung jawab tim (Hukum Conway, MOD 5.6).

## Kesepakatan kerja
1. Semua perubahan lewat cabang `fitur/<nama>` dan pull request; minimal 1 peninjau dari anggota lain; CI harus hijau sebelum merge ke `main`.
2. Rapat 15 menit setiap dua hari (Hari 1, 3, 5, …); notulen di `docs/rapat/AAAA-MM-DD.md` memakai `docs/rapat/_template.md`.
3. Papan tugas: GitHub Projects (kolom Backlog → Dikerjakan → Ditinjau → Selesai); setiap kartu punya pemilik dan tenggat.
4. Kontrak API dan skema event diubah lewat PR yang ditinjau pemilik layanan konsumen; perubahan tidak kompatibel butuh ADR baru.
5. Rahasia hanya di `.env` lokal; dilarang commit kredensial.
6. Penggunaan alat AI dicatat di `docs/penggunaan-ai.md` (alat, bagian, cara verifikasi).
7. Setiap anggota menulis minimal satu bab laporan dan satu bagian storytelling; register risiko disusun bersama.
8. Konflik: dibahas di rapat berikutnya; bila buntu, keputusan pemimpin tahap berjalan, dicatat di notulen.
9. Menjelang setiap checkpoint, setiap anggota mengisi penilaian sejawat.

## Definisi selesai (Definition of Done)
Kode lulus lint dan tes · OpenAPI diperbarui (validate_openapi.py hijau) · endpoint /health menjawab · ada log JSON dengan trace_id · didokumentasikan di README/ADR bila mengubah keputusan.

Tanda tangan: Gerald (A) ………… Evan (B) ………… Dinar (C) …………
