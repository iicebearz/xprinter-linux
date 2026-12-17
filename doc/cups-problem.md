# CUPS Problem — Kenapa Antrean Macet di "Processing"

Dokumen ini menjelaskan kenapa proyek ini **tidak memakai CUPS** untuk
mencetak, apa yang sudah dicoba, dan kapan CUPS boleh dipertimbangkan lagi.

## 1. Ringkasan

Gejala awal: printer Xprinter D4601B terhubung lewat Bluetooth SPP
(`/dev/rfcomm0` bersih, perintah TSPL manual mengeluarkan kertas), tetapi
setiap kiriman dari CUPS berhenti di status `Processing` dan kertas tidak
keluar.

Kesimpulan: CUPS bukan jalur yang cocok untuk printer ini di setup tersebut.
Aplikasi memakai **direct write TSPL** ke port serial atau TCP.

---

## 2. Kronologi masalah

### 2.1 Bluetooth tidak muncul di daftar printer CUPS

CUPS web UI (`http://localhost:631`) tidak menampilkan opsi Bluetooth pada
halaman *Local Printers*.

Penyebabnya:

- Printer memakai profil **Serial Port Profile (SPP / RFCOMM)**.
- Backend `bluez-cups` belum terpasang atau tidak mendeteksi perangkat SPP
  secara otomatis.
- CUPS tidak memperlakukan `/dev/rfcomm0` seperti printer USB.

Solusi lama yang sempat dipakai:

```bash
bluetoothctl pair 28:D4:1E:64:D5:9F
bluetoothctl trust 28:D4:1E:64:D5:9F
sudo rfcomm bind 0 28:D4:1E:64:D5:9F 1
```

### 2.2 Antrean CUPS tetap "Processing"

Setelah port tersedia dan driver resmi `XP-D4601B` dipasang, antrean tetap
macet. Perintah TSPL langsung dari terminal berhasil.

Penyebab yang tersangka:

- Filter biner driver Linux resmi mengharapkan komunikasi **bidirectional**
  (status check) lewat USB.
- Jalur serial Bluetooth tidak mengembalikan status yang diharapkan filter.
- Konversi raster gagal di jalur serial, sehingga job tidak pernah selesai.

### 2.3 Antrean kotor

Job yang macet harus dibersihkan sebelum eksperimen berikutnya:

```bash
cancel -a
lpstat -o
sudo journalctl -u cups -n 100 --no-pager
tail -100 /var/log/cups/error_log
```

---

## 3. Arsitektur yang dipakai sekarang

```
PDF / gambar
    │
    ├─ pdfinfo        → jumlah halaman
    └─ pdftoppm       → raster 203 DPI per halaman
             │
             ▼
     Pillow: fit ke ukuran label, grayscale,
     threshold / dithering, mirror, invert
             │
             ▼
     TSPL: SIZE / GAP / SPEED / DENSITY / DIRECTION
           CLS
           BITMAP 0,0,<width_bytes>,<height_px>,0,<raw>
           PRINT <copies>
             │
             ├─ serial Bluetooth → /dev/rfcomm0
             └─ jaringan         → TCP host:9100
```

Tidak ada CUPS, tidak ada filter driver, tidak ada spooler.

### Kenapa ini bekerja

- Perintah dikirim persis seperti contoh vendor.
- Tidak bergantung pada status balik dari printer.
- Satu halaman = satu blok bitmap = satu perintah `PRINT`.
- Bisa diuji tanpa install driver apa pun.

---

## 4. Perbandingan

| Aspek | CUPS | Direct TSPL (dipakai) |
|---|---|---|
| Bluetooth SPP | Sulit, butuh backend khusus | Landsung lewat rfcomm |
| Status balik printer | Dibutuhkan driver | Tidak dibutuhkan |
| Antrean multi-user | Ada | Tidak ada |
| Kontrol GAP/DENSITY | Lewat driver PPD | Lewat TSPL eksplisit |
| Raw TCP 9100 | Perlu backend | Landsung |
| Kesederhanaan debugging | Rendah | Tinggi |

---

## 5. Jika CUPS tetap ingin dipakai

Opsi yang mungkin, beserta risikonya:

### Opsi A — Raw queue tanpa driver

Buat printer URI `serial:/dev/rfcomm0` atau `socket://IP:9100` dengan PPD
generic raw. Kirim file TSPL hasil render sebagai raw job.

```bash
lpadmin -p XPRINTER_RAW \
  -v socket://192.168.1.100:9100 \
  -m raw \
  -E
```

Risiko: tetap bisa macet jika spooler menunggu status; tidak ada preview
dari CUPS.

### Opsi B — Backend bluez-cups

Pasang `bluez-cups`, lalu lihat apakah printer muncul sebagai perangkat
Bluetooth.

```bash
sudo pacman -S bluez-cups
sudo systemctl restart bluetooth cups
```

Risiko: belum tentu mendeteksi SPP; konfigurasi PPD tetap perlu.

### Opsi C — CUPS hanya sebagai spooler, render di aplikasi

Aplikasi tetap merender TSPL, CUPS hanya mengantrekan file biner. Ini
menambah lapisan tanpa manfaat besar untuk satu printer lokal.

### Rekomendasi

Tidak belum perlu kembali ke CUPS. Jika nanti ada banyak user / printer
jaringan bersama, pertimbangkan Opsi A dengan pengawasan.

---

## 6. Hubungan dengan mode TCP baru

Aplikasi sekarang mendukung `conn_type = "tcp"` dengan host dan port
(default 9100). Ini **bukan** integrasi CUPS: tetap kirim byte TSPL mentah
lewat soket TCP. Banyak printer thermal jaringan menerima RAW 9100, tetapi
tidak semua. Sebelum dipakai:

```bash
nc -vz <ip-printer> 9100
```

Jika port tertutup, cek IP printer, subnet, dan firewall.

---

## 7. Kesimpulan

CUPS gagal bukan karena salah konfigurasi kecil, tetapi karena model
komunikasinya tidak cocok dengan printer SPP ini. Solusi yang stabil dan
sudah terverifikasi adalah bypass CUPS + TSPL langsung. Simpan catatan ini
agar tidak mengulang eksperimen driver yang sama.
