# ADR-011: Adaptor SOAP 1.1 + WSDL untuk Catalog (bonus)

- Status: Diterima (Tahap 3, Hari 15)
- Pemilik: Anggota A (kontrak), Anggota B (Catalog)

## Konteks
Banyak sistem lama, misalnya mesin kasir atau ERP, hanya bisa berbicara SOAP dengan kontrak WSDL (RPS M9-10, MOD 2.3). Tugas memberi bonus untuk adaptor SOAP pada satu layanan.

## Keputusan
Catalog menyediakan `GET /catalog/soap/v1?wsdl` dan `POST /catalog/soap/v1` (SOAP 1.1, document/literal wrapped, namespace `urn:kalola:catalog:v1`) dengan tiga operasi baca: GetMenu, GetMenuItem, CheckAvailability. Gateway meneruskannya apa adanya di `/soap/catalog/v1` tanpa mengurai XML, dan alamat di WSDL otomatis menunjuk ke gateway. XML diurai dengan defusedxml (DTD dan entitas eksternal ditolak) dan dibatasi 64 KB.

## Alternatif yang ditolak
- Pustaka spyne: kompatibilitas dengan Python 3.12 tidak pasti dan menambah dependensi besar untuk tiga operasi.
- Adaptor SOAP di gateway: gateway akan memuat transformasi format, gejala "ESB yang terlalu pintar" (ADR-004).
- Operasi tulis (pesan/bayar) lewat SOAP: menambah permukaan serangan tanpa kebutuhan nyata.

## Konsekuensi
+ Klien SOAP standar (diuji dengan zeep) dapat membaca WSDL dan memanggil operasi.
- Ada dua kontrak untuk data yang sama (REST dan SOAP); perubahan skema menu harus memperbarui keduanya.
