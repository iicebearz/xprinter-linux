# UI/UX Design — Xprinter Linux

Dokumen ini memuat kondisi UI saat ini dan daftar perbaikan yang diusulkan,
dibedakan per Prioritas. Tidak semua harus dikerjakan. Lihat
`agent-instruksi.md` sebelum mengubah kode.

## 1. Struktur saat ini

```
Adw.ApplicationWindow
└── Adw.ToastOverlay
    └── Adw.ToolbarView
        ├── Adw.HeaderBar
        │   ├── [start]  Buka File
        │   ├── [title]  Adw.ViewSwitcher (wide)
        │   └── [end]    status_badge
        └── Adw.ViewStack
            ├── print  : "Cetak & Pratinjau"
            ├── tspl   : "Media & TSPL"
            └── device : "Koneksi & Perawatan"
```

### Tab 1 — Cetak & Pratinjau

- Kiri: `Gtk.Paned` (500px), `Gtk.Picture` 1-bit, label dimensi, navigasi
  halaman (prev / page info / next).
- Kanan: scroll berisi 3 grup:
  - Dokumen & Antrean: file, mode halaman, rentang, jumlah salinan.
  - Tata Letak & Rasterisasi: preset kertas, mode skala, metode B/W,
    threshold, invert.
  - Aksi: progress bar, tombol Cetak Sekarang, Batal.
- Preview dirender ulang pada hampir setiap perubahan widget.

### Tab 2 — Media & TSPL

- Dimensi & sensor: lebar, tinggi, jenis media, gap, offset.
- Kualitas & orientasi: density, speed, direction, mirror.

### Tab 3 — Koneksi & Perawatan

- Jenis Koneksi (Serial/Bluetooth atau TCP/IP).
- Status antarmuka + tombol Pindai Port + Pindai Bluetooth.
- Path serial / IP + port TCP.
- MAC Bluetooth + RFCOMM channel + ID rfcomm.
- Bind & Hubungkan / Putuskan.
- 5 aksi perawatan: test print, feed, kalibrasi GAP, self-test, reset buffer.

### Status badge

| Kondisi | Tampilan |
|---|---|
| RFCOMM ada & writable | `● Terhubung (/dev/rfcomm0)` hijau |
| RFCOMM ada, tidak writable | `▲ Tanpa Izin` kuning |
| RFCOMM tidak ada | `○ Terputus` merah |
| TCP connect sukses | `● Terhubung (host:port)` hijau |
| TCP connect gagal | `○ Terputus (host:port)` merah |

Dicek tiap 3 detik via `GLib.timeout_add_seconds`.

---

## 2. Masalah UI yang sudah teramati

### P0 — Warning markup Pango

Saat aplikasi jalan muncul berkali-kali:

```
Failed to set text 'Dokumen & Antrean' from markup ... ampersand ...
Failed to set text 'Nilai < ambang ...' ...
```

Penyebab: judul mengandung `&` dan `<` yang dianggap markup Pango oleh
GTK/libadwaita. Teks bisa tampil salah atau hilang.

Status: **sudah diperbaiki** dengan mengganti karakter tersebut menjadi kata
biasa ("dan", "kurang dari"). Daftar yang diubah:

- `Dokumen dan Antrean`
- `Tata Letak dan Rasterisasi`
- `Nilai kurang dari ambang dicetak hitam (default: 160)`
- `Dimensi Label dan Sensor Media`
- `Jenis Media dan Sensor`
- `Kualitas Termal dan Orientasi`
- `Perawatan dan Diagnostik Printer`
- `Bersihkan Buffer dan Reset (CLS + INITIALPRINTER)`
- `Bind dan Hubungkan`

Aturan ke depan: jangan menaruh `&` atau `<` mentah di title/subtitle/label
yang diproses sebagai markup. Gunakan kata biasa.

### P1 — Status TCP memblokir thread UI tiap 3 detik

`_refresh_port_status()` memanggil `socket.create_connection(..., timeout=1)`
langsung dari main loop. Jika printer IP mati atau tidak merespons, UI bisa
terasa macet sampai 1 detik tiap interval.

Perbaikan: jalankan pengecekan TCP di thread, lalu update badge lewat
`GLib.idle_add`. Atau naikkan interval untuk mode TCP.

### P1 — Preview render ulang terlalu sering

`_on_setting_changed()` memanggil `_render_preview()` untuk semua widget,
termasuk input teks IP, MAC, density, speed. Untuk PDF 20 halaman, render
halaman 203 DPI tiap ketikan bisa berat.

Perbaikan: debounce 150–250 ms, dan render hanya saat widget yang
mempengaruhi bitmap berubah (preset, skala, raster, threshold, invert,
mirror, halaman). Pindahkan connect widget koneksi ke
`_on_connection_changed()` seperti yang sudah dimulai.

### P1 — Tidak ada indikator file aktif di header

Nama file hanya ada di baris `File Terpilih`, di bawah scroll kanan. Saat
scroll ke bawah, user kehilangan konteks dokumen mana yang akan dicetak.

Perbaikan: subtitle header menampilkan nama file + jumlah halaman, atau
temporary `Adw.Toast` saat file dibuka (sudah ada, tapi hilang setelah 4 detik).

### P2 — Tombol Cetak tidak punya ringkasan

Sebelum klik Cetak, user tidak melihat ringkasan final: ukuran label, mode
halaman, salinan, koneksi yang dipakai. Salah pilih preset mudah terjadi.

Perbaikan: baris ringkasan di bawah progress:
`A6 105×148 mm · halaman 1-3 · 2 salinan · /dev/rfcomm0`.

### P2 — Tangani file drag-and-drop

Saat ini buka file lewat tombol / dialog only. Drag PDF ke jendela tidak
didukung.

Perbaikan: `win.add_drop_target(Gdk.DropTarget(...))`, terima `text/uri-list`,
panggil `_load_file()`.

### P2 — Keyboard shortcut

Tambahkan `Gtk.ShortcutController`:

| Shortcut | Aksi |
|---|---|
| `Ctrl+O` | Buka file |
| `Ctrl+P` | Cetak |
| `←` / `→` | Halaman sebelumnya / berikutnya |
| `Esc` | Batal cetak / tutup dialog |

### P2 — Dialog Bluetooth masih polos

`Gtk.Dialog` + `Gtk.ListBox` berfungsi, tetapi tombol "Pilih" di tiap row
terlihat berulang. Alternatif lebih rapi:

- `Adw.AlertDialog` dengan `Adw.ComboRow` pilihan perangkat, atau
- klik langsung pada row, tanpa tombol per row.

Tambahkan status: "Memindai..." dengan spinner, dan state saat scan gagal.

### P2 — Error message terlalu teknis

Contoh: `Izin ditolak pada /dev/rfcomm0. Jalankan chmod 666 atau cek aturan udev.`
Untuk user awam, lebih baik:

> Printer belum terhubung. Klik **Bind & Hubungkan**, lalu coba lagi.

Detail teknis bisa dipindah ke tooltip atau log.

### P3 — Tidak ada riwayat / queue

Setiap cetak langsung hilang setelah selesai. Tidak ada daftar job.

Perbaikan ringan: simpan 5 job terakhir di config: nama file, waktu,
jumlah halaman, status. Tampilkan di tab Device atau popover.

### P3 — Preset tambahan

PAPER_PRESETS saat ini: A6 resi, Shipping 4×6, Label gudang, barcode sedang,
barcode kecil, kustom. Bisa ditambah:

- 58 mm × 200 mm (struk kasir)
- 80 mm × 200 mm (struk besar)
- A5 148 × 210 mm

Tapi hanya tambahkan jika benar dipakai.

### P3 — Tema / warna

Warning `gtk-dark.css: Expected a valid color` bukan dari aplikasi. Tidak
perlu diperbaiki di kode. Jika mengganggu, ganti theme sistem.

---

## 3. Perbaikan tools / backend (terkait UI)

### T1 — Auto-detect ukuran kertas dari PDF

Sekarang ukuran label dipilih manual. `pdfinfo` sudah bisa memberi page size.
Bisa ditawarkan (bukan otomatis menimpa) tombol "Pakai Ukuran PDF".

Risiko: PDF resi sering punya margin/ukuran yang tidak sama dengan label
fisik. Jangan otomatis tanpa konfirmasi.

### T2 — Profil printer

Satu config untuk satu printer terakhir. Jika user punya beberapa printer
(Bluetooth + IP), simpan `profiles: {nama: {...}}` dan pilih di header.
Ini menambah kompleksitas; baru lakukan jika benar ada banyak printer.

### T3 — Validasi TCP lebih awal

Sebelum cetak ke TCP, cek `nc -vz` setara lewat `socket.create_connection`
dan beri toast gagal. Sekarang pengecekan hanya untuk status badge;
`_print_worker()` tetap mencoba connect saat cetak.

### T4 — Batalkan cetak lebih tegas

`_cancel_job` dicek sebelum tiap halaman, tapi bukan saat soket
mengirim byte besar. Untuk label besar, pembatalan bisa terlambat.
Tidak mudah diperbaiki tanpa protokol printer; catat sebagai batasan.

---

## 4. Urutan pengerjaan yang disarankan

1. **P0** markup — cepat, hilangkan warning, tampilan benar.
2. **P1** status TCP async + debounce preview — responsivitas.
3. **P1** nama file di header — konteks user.
4. **P2** ringkasan sebelum cetak — cegah salah cetak (buang kertas).
5. **P2** drag-drop + shortcut — kenyamanan.
6. **P2** dialog Bluetooth rapi + teks error ramah.
7. **T3** validasi TCP sebelum cetak.
8. **P3** sisanya sesuai kebutuhan.

Setiap item harus punya test / smoke test sesuai `agent-instruksi.md`.
Jangan mengerjakan semuanya sekaligus tanpa verifikasi antar langkah.

---

## 5. Prinsip desain

- Satu jendela, tiga tab, tidak ada wizard.
- Cetak adalah aksi utama: satu tombol jelas di tab pertama.
- Status koneksi selalu terlihat, tidak tersembunyi di tab Device.
- Gunakan Bahasa Indonesia konsisten.
- Gunakan widget Adwaita bawaan; jangan custom CSS kecuali perlu.
- Lebih baik memberi tahu "tidak terhubung" daripada error stack trace.
- Perubahan UI boleh menambah klik, tidak boleh mengurangi kejelasan.
