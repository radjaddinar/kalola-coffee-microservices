# Catatan koordinasi kelompok

Piagam kelompok (`docs/piagam-kelompok.md`, butir 2) merencanakan rapat 15 menit setiap dua hari
dengan notulen per tanggal di folder ini. **Rencana itu tidak kami jalankan.** Koordinasi berlangsung
lewat grup WhatsApp kelompok, bukan rapat terjadwal, sehingga notulen per tanggal tidak dibuat. Kami tidak menyusun
notulen secara mundur agar folder ini tidak berisi catatan rapat yang tidak pernah terjadi.

Sebagai gantinya, keputusan penting kelompok dicatat di bawah ini beserta tanggalnya dan bukti yang
dapat diperiksa di repositori atau laporan.

## Keputusan penting

| Tanggal | Keputusan | Bukti |
|---|---|---|
| 2 Des 2026 | Pembagian peran A (arsitektur & integrasi), B (layanan bisnis), C (layanan AI & operasi) dan kesepakatan kerja kelompok | `docs/piagam-kelompok.md` |
| 2 Des 2026 | Prototipe Tahap 1–2 memakai Python Flask, satu basis data per layanan, Redis Streams untuk event, dan Docker Compose | commit "Prototipe microservices Kalola Coffee: Tahap 1-2", ADR-001–010 |
| 14 Des 2026 | Belum ada umpan balik dosen, sehingga backlog Tahap 3 disusun dari temuan kelompok sendiri (BL-01–BL-08) | `docs/tahap3/backlog.md` |
| 14 Des 2026 | Bonus adaptor SOAP/WSDL dikerjakan dan diletakkan di Catalog, bukan di gateway | ADR-011, PR #1 |
| 14 Des 2026 | Evaluasi Tahap 3 memakai uji ketahanan (chaos) dan uji beban di Docker | `docs/tahap3/hasil-evaluasi.md`, `.github/workflows/evaluasi.yml` |
| 14 Des 2026 | Rekomendasi akhir: monolit modular untuk satu gerai, hanya layanan AI yang dipisah | Bab 6–7 laporan akhir |
| 16 Des 2026 | Storytelling final melanjutkan Sway Tahap 1 dengan lima bagian baru tentang kegagalan dan metrik nyata | Sway kelompok |
| 16 Des 2026 | Penilaian sejawat disepakati seluruh anggota | Lampiran F.2 laporan akhir |
| 16 Des 2026 | Pekerjaan Tahap 3 digabung ke `main` | PR #1 |
| 17 Des 2026 | Video presentasi diunggah dan paket akhir dilengkapi | README bagian "Paket akhir", PR #2 |

## Evaluasi

Tidak adanya rapat terjadwal membuat sebagian keputusan hanya tercatat di commit, pull request, dan
laporan, bukan di notulen. Pada proyek berikutnya kami akan menjalankan rapat singkat sesuai piagam
dan langsung menulis notulennya memakai `_template.md`.
