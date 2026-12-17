# Instruksi Agent — Xprinter Linux

Dokumen ini dipakai oleh agent AI yang akan mengubah proyek. Baca ini sebelum
menyentuh kode. Ikuti urutannya.

## 1. Konteks proyek

Aplikasi GTK4/libadwaita satu file untuk mencetak PDF dan gambar ke printer
thermal Xprinter D4601B lewat Bluetooth SPP atau TCP. Tidak memakai CUPS.
Bahasa antarmuka: Bahasa Indonesia.

File utama:

```
xprinter_manager.py                                  # aplikasi (repo)
xprinter-linux.desktop                               # template launcher
install.sh                                           # installer
~/.local/share/xprinter-linux/xprinter_manager.py    # hasil install
~/.local/share/applications/xprinter-linux.desktop   # launcher hasil install
~/.config/xprinter-manager/config.json               (dibuat otomatis)
```

Dokumen pendukung:

```
doc/Problem-arclinux.md
doc/cups-problem.md
doc/ui-ux-design.md
```

---

## 2. Aturan keras

1. **Baca kode dulu** sebelum mengubah. Jangan menebak struktur dari doc ini.
2. **Jangan tambah dependency** tanpa alasan kuat. Poppler + Pillow + GTK sudah
   cukup. `fitz` / PyMuPDF dilarang dipakai lagi (lihat `Problem-arclinux.md`).
3. **Jangan ubah sistem** (`pacman`, udev, rfcomm bind, chmod sistem) tanpa
   izin user. Perubahan di Home (`chmod 755` pada script sendiri) boleh.
4. **Jangan cetak ke hardware** tanpa permintaan eksplisit. Tes cetak fisik
   mengeluarkan kertas dan tidak bisa dibatalkan setelah sampai printer.
5. **Tulis test dulu**, lihat gagal, lalu implementasi, lalu lihat lulus.
6. **Verifikasi dengan menjalankan aplikasi**, bukan hanya asumsi compile.
7. **Jangan hapus komentar existing** di file yang disunting.
8. **Jangan kirim perintah TSPL sembarangan** ke port yang tidak diketahui.

---

## 3. Peta kode

### Helper level modul (mudah ditest)

| Fungsi | Baris approx | Fungsi |
|---|---|---|
| `open_printer(cfg)` | 79 | Context manager: RFCOMM atau TCP → file-like writer |
| `pdf_page_count(path)` | 93 | `pdfinfo` → jumlah halaman |
| `render_pdf_page(path, no, dpi)` | 103 | `pdftoppm` → gambar `L` |
| `parse_bluetooth_devices(text)` | 117 | Parse `bluetoothctl devices` |
| `parse_spp_channel(text)` | 121 | Parse `sdptool browse` → channel |
| `scan_bluetooth_devices()` | 126 | Scan + daftar perangkat |
| `detect_spp_channel(mac)` | 139 | Deteksi channel SPP |
| `parse_page_range(spec, total)` | 152 | "1-3,5" → index halaman |

### Konfigurasi

`PrinterConfig` (baris 36) disimpan JSON di `~/.config/xprinter-manager/config.json`.

Field penting:

| Field | Default | Catatan |
|---|---|---|
| `conn_type` | `"serial"` | `"serial"` atau `"tcp"` |
| `device_path` | `/dev/rfcomm0` | Mode serial |
| `tcp_host` / `tcp_port` | `192.168.1.100` / `9100` | Mode TCP |
| `bt_mac` | `28:D4:1E:64:D5:9F` | Diisi ulang lewat scan |
| `bt_channel` | `1` | Bisa auto-detect |
| `dpi`, `width_mm`, `height_mm` | `203`, `105`, `148` | A6 |
| `raster_mode`, `threshold` | `0`, `160` | Threshold / dithering |
| `scale_mode` | `0` | 0 stretch, 1 fit, 2 center |

`load()` menyaring kunci JSON ke field dataclass. Field baru otomatis
mendapat default saat config lama dibaca. `save()` dipanggil oleh
`_sync_widgets_to_config()`.

### GUI

| Method | Baris approx | Peran |
|---|---|---|
| `_build_ui()` | 204 | Header, view stack, status badge |
| `_build_print_tab()` | 243 | Preview + dokumen + layout + tombol cetak |
| `_build_tspl_tab()` | 415 | Ukuran media, density, speed, arah |
| `_build_device_tab()` | 502 | Koneksi + perawatan |
| `_load_config_to_widgets()` | 651 | JSON → widget |
| `_sync_widgets_to_config()` | 680 | Widget → JSON + save |
| `_sync_connection_widgets()` | 707 | Sensitive serial/TCP |
| `_target_pixels()` | 753 | Ukuran raster byte-aligned |
| `_prepare_monochrome_bitmap()` | 801 | Fit + mirror + invert + 1-bit |
| `_render_preview()` | 833 | Pixbuf → Gtk.Picture |
| `_load_file()` | 890 | Buka PDF/gambar |
| `_print_worker()` | 970 | Loop kirim halaman (thread) |
| `_send_raw_tspl()` | 1050 | Kirim perintah maintenance |
| `_refresh_port_status()` | 1073 | Status serial / TCP |
| `_on_scan_bluetooth()` | 1133 | Thread scan |
| `_show_bluetooth_dialog()` | 1145 | Dialog pilih perangkat |
| `_on_device_selected()` | 1166 | Pilih MAC + deteksi channel |
| `_on_rfcomm_bind()` | 1189 | `pkexec rfcomm bind` |

---

## 4. Setup test

Test ada di repo:

```
tests/test_xprinter.py
```

Jalankan:

```bash
python3 -m unittest discover -s tests -v
```

Cakupan saat ini: impor tanpa PyMuPDF, hitung halaman, render halaman,
parse device/channel, kirim byte lewat file serial tiruan, kirim byte lewat
soket TCP lokal, dialog BT terbangun.

Test Bluetooth nyata (memakai printer `28:D4:1E:64:D5:9F`) dilewati secara
default. Aktifkan dengan:

```bash
XP_LINK_TEST_HARDWARE=1 python3 -m unittest discover -s tests -v
```

Test GUI juga dilewati otomatis jika tidak ada sesi grafis
(`DISPLAY`/`WAYLAND_DISPLAY`).

---

## 5. Alur kerja perubahan

### 5.1 Ubah helper/backend

1. Tambah test di `tests/test_xprinter.py`.
2. Jalankan, pastikan **gagal karena fungsi belum ada**.
3. Tambah fungsi di `xprinter_manager.py`.
4. Jalankan lagi sampai lulus.
5. Hubungkan ke GUI bila perlu.

### 5.2 Ubah GUI

1. Gunakan widget Adwaita yang sudah dipakai (`Adw.PreferencesGroup`,
   `Adw.ActionRow`, `Adw.ComboRow`, `Adw.SpinRow`).
2. Semua label memakai Bahasa Indonesia.
3. Hindari `&` dan `<` mentah di judul/widget (lihat P0 di `ui-ux-design.md`).
4. Simpan state melalui `_sync_widgets_to_config()`.
5. Smoke test: buat `XprinterApp()` + `XprinterWindow(app)`, panggil method
   baru. Ini menangkap error API GTK tanpa harus klik.

### 5.3 Verifikasi akhir (wajib)

```bash
python3 -m py_compile xprinter_manager.py
python3 -m unittest discover -s tests -v
timeout 6 python3 xprinter_manager.py 2>&1 | grep -E 'Traceback|Error'
```

Terakhir harus **kosong**. Warning GTK markup/theme tidak termasuk error.

---

## 6. Perangkap yang sudah diketahui

| Perangkap | Penjelasan |
|---|---|
| `import fitz` | Gagal karena `libcmark-gfm .gfm.13` tidak ada. Jangan dipakai. |
| `pdftoppm ... -` | Tidak menulis ke stdout di Poppler 26.12. Pakai file temp. |
| `dialog.get_content_box()` | Tidak ada di GTK4. Pakai `get_content_area()`. |
| `GLib.idle_add` | Semua update UI dari thread harus lewat ini. |
| `_on_setting_changed` | Dipanggil slider threshold; jangan taruh koneksi jaringan di sini. |
| `_refresh_port_status` TCP | Membuka soket tiap 3 detik. Jangan dipanggil dari handler slider. |
| Config lama | Field baru otomatis default; jangan reset seluruh config. |
| `Adw.ActionRow` di `Gtk.ListBox` | Perlu `add_css_class("boxed-list")` agar tampil benar. |

---

## 7. Definition of done

Sebelum mengatakan selesai:

- [ ] Test baru ditulis sebelum kode, pernah terlihat gagal.
- [ ] Semua test lulus (`unittest` exit 0).
- [ ] `py_compile` lulus.
- [ ] Aplikasi dibuka dengan `timeout` tanpa `Traceback`.
- [ ] Perubahan tetap memakai Bahasa Indonesia di UI.
- [ ] Tidak ada dependency baru tanpa alasan tercatat.
- [ ] Tidak ada cetak fisik tanpa izin.
- [ ] Dokumen ini diupdate jika arsitektur berubah.

---

## 8. Perintah sistem yang sering dipakai (bukan untuk dijalankan agent)

```bash
bluetoothctl devices
sdptool browse 28:D4:1E:64:D5:9F
sudo rfcomm bind 0 28:D4:1E:64:D5:9F 1
sudo chmod 666 /dev/rfcomm0
nc -vz <ip> 9100
```

Semua perintah `sudo` / `pkexec` hanya dijalankan atas permintaan user.
