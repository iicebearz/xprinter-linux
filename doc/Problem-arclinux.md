# Problem Arch Linux — Xprinter Linux

Dokumen ini mencatat masalah spesifik sistem yang ditemukan saat menjalankan
`xprinter_manager.py` di Arch/CachyOS, cara mendiagnosisnya, dan solusi yang
sudah diterapkan. Anggap sebagai catatan operasional, bukan teori umum.

## 1. Lingkungan sistem

| Item | Nilai |
|---|---|
| Distribusi | Arch-based (CachyOS, repositori `cachyos-extra-v3`) |
| Python | 3.14.10 (`/usr/bin/python3`) |
| GTK | 4 / libadwaita 1 |
| BlueZ | 5.88-1.1 (`bluez`, `bluez-utils`, `bluez-deprecated-tools`) |
| PDF | `poppler 26.12.0` (`pdfinfo`, `pdftoppm`), `ghostscript 10.08.1` |
| Python imaging | Pillow 13.0.0 |
| Printer | Xprinter D4601B / XP-D4601B, 203 DPI, TSPL |
| Bluetooth | `28:D4:1E:64:D5:9F`, SPP/RFCOMM channel 1 |
| Session | Wayland (`XDG_SESSION_TYPE=wayland`) |

Lokasi penting:

```
xprinter_manager.py                                  # repo
xprinter-linux.desktop                               # template repo
~/.local/share/xprinter-linux/xprinter_manager.py    # hasil install
~/.local/share/applications/xprinter-linux.desktop   # launcher hasil install
~/.config/xprinter-manager/config.json               # dibuat otomatis
```

---

## 2. Masalah utama: aplikasi tidak bisa dibuka

### Gejala

Klik ikon di launcher tidak muncul jendela. Menjalankan script manual:

```bash
python3 ~/.local/share/xprinter-linux/xprinter_manager.py
```

menghasilkan:

```
ImportError: libcmark-gfm.so.0.29.0.gfm.13: cannot open shared object file: No such file or directory
```

### Diagnosis

```bash
ldd /usr/lib/python3.14/site-packages/pymupdf/_extra*.so | grep 'not found'
pacman -Q python-pymupdf cmark-gfm
ls -l /usr/lib/libcmark-gfm*
```

Hasil yang ditemukan:

- `python-pymupdf 2.2-2.1` dibangun gegen `libcmark-gfm.so.0.29.0.gfm.13`.
- Sistem terpasang `cmark-gfm 0.29.0.gfm.14-1.1`, menyediakan `.gfm.14`.
- `pacman -Qkk python-pymupdf` bersih: file tidak korup, ini mismatch ABI antar paket.

Artinya ini **bukan bug script**, melainkan dependensi sistem yang tidak sinkron.
GTK4, Adw, dan Pillow tidak bermasalah.

### Solusi yang dipilih

Hilangkan ketergantungan pada PyMuPDF. Render PDF memakai `poppler` yang sudah
ada:

```python
def pdf_page_count(path):
    subprocess.run(["pdfinfo", str(path)], ...)  # baris "Pages:"

def render_pdf_page(path, page_no, dpi):
    subprocess.run([
        "pdftoppm", "-png", "-singlefile",
        "-f", str(page_no), "-l", str(page_no),
        "-r", str(dpi), str(path), str(prefix),
    ])
```

`pdftoppm` **tidak menulis ke stdout** pada versi ini, meskipun argumen output
`-` diberikan. Hasilnya tetap memakai file sementara di `tempfile.TemporaryDirectory()`.

### Alternatif yang dipertimbangkan

| Opsi | Kelebihan | Kekurangan |
|---|---|---|
| Symlink `.gfm.13` → `.gfm.14` | Instan, tanpa ubah kode | ABI belum tentu cocok; bisa crash saat fitur markdown dipakai |
| Downgrade `cmark-gfm` | Versi sesuai | Perlu `pacman -U`, bisa ditimpa saat `-Syu` |
| Rebuild `python-pymupdf` | Cocok dengan sistem | Butuh toolchain dan waktu |
| Poppler (dipilih) | Stabil, sudah terpasang, portabel | Ada proses subprocess per halaman |

### Pencegahan

- Jangan menambahkan `import fitz` kembali.
- Jika ingin memakai PyMuPDF lagi, pastikan versinya cocok dengan `cmark-gfm`
  yang terpasang, atau pakai wheel upstream yang mandiri.
- Simpan catatan ini sebelum `pacman -Syu` besar.

---

## 3. Grup serial: `uucp`, bukan `dialout`

### Gejala

```bash
sudo usermod -a -G dialout,uucp lp
```

```
group 'dialout' does not exist
user 'lp' does not exist
```

### Penyebab

Arch modern memakai grup `uucp` untuk perangkat serial. Tidak ada user `lp`;
CUPS berjalan sebagai `cups` atau `root`.

### Solusi

Pakai aturan udev agar `/dev/rfcomm*` selalu writable:

```bash
echo 'KERNEL=="rfcomm*", GROUP="uucp", MODE="0666"' | \
  sudo tee /etc/udev/rules.d/99-rfcomm.rules
sudo udevadm control --reload-rules
sudo chmod 666 /dev/rfcomm0
```

Verifikasi:

```bash
ls -l /dev/rfcomm0
groups $USER
```

Aplikasi juga mengecek `os.access(port, os.W_OK)` dan menampilkan
`▲ Tanpa Izin` jika aturan belum aktif.

---

## 4. RFCOMM hilang setelah reboot

`/dev/rfcomm0` tidak dibuat otomatis setelah komputer dinyalakan ulang.

### Langkah standar

```bash
bluetoothctl power on
bluetoothctl pair 28:D4:1E:64:D5:9F
bluetoothctl trust 28:D4:1E:64:D5:9F
sudo rfcomm bind 0 28:D4:1E:64:D5:9F 1
```

Di aplikasi, tombol **Bind & Hubungkan** menjalankan
`pkexec rfcomm bind <id> <mac> <channel>` lewat thread. Perlu auth desktop.

### Channel bukan selalu 1

Deteksi otomatis:

```bash
sdptool browse 28:D4:1E:64:D5:9F
```

Cari entri `"Serial Port"` lalu baris `Channel: N`. Aplikasi memakai
`parse_spp_channel()` dan fallback ke nilai manual di kolom RFCOMM Channel
(default 1) jika deteksi gagal atau printer sedang tidak dapat dihubungi.

### Pemeriksaan cepat

```bash
bluetoothctl devices          # perangkat terpasang
bluetoothctl show             # controller aktif?
rfcomm show                   # binding aktif
ls -l /dev/rfcomm*            # simpul perangkat
```

---

## 5. Bluetooth tidak muncul di CUPS

Lihat `cups-problem.md`. Ringkasnya: printer memakai profil SPP, bukan
backend USB/Bluetooth yang dikenali CUPS. Solusi final: lewati CUPS, kirim
TSPL langsung ke `/dev/rfcomm0` atau TCP 9100.

---

## 6. Masalah kecil yang masih ada

### Warning markup GTK

Saat aplikasi berjalan muncul:

```
Failed to set text 'Dokumen & Antrean' from markup ... ampersand ...
```

Disebabkan `&` dan `<` pada judul `Adw.PreferencesGroup` / `ActionRow`.
GTK mengira string adalah markup Pango. Ini **kosmetik**: teks tetap tampil,
tetapi `&` bisa hilang. Perbaikan: `&amp;` dan `&lt;`, atau gunakan
`set_title()` dengan string plain yang tidak mengandung karakter markup.
Lihat `ui-ux-design.md` bagian P0.

### Theme parser error

```
Theme parser error: gtk-dark.css ... Expected a valid color
```

Berasal dari tema GTK pihak ketiga, bukan aplikasi. Abaikan atau ganti theme.

### Izin file script

Script pernah berizin `711` (owner bisa baca, lain hanya eksekutif). Sudah
diubah menjadi `755`:

```bash
chmod 755 ~/.local/share/xprinter-linux/xprinter_manager.py
```

---

## 7. Checklist diagnosis cepat

Jalankan berurutan:

```bash
python3 -c "import gi; gi.require_version('Gtk','4.0'); gi.require_version('Adw','1'); from gi.repository import Adw; print('GTK OK')"
python3 -c "import PIL; print('Pillow', PIL.__version__)"
command -v pdfinfo pdftoppm sdptool bluetoothctl rfcomm pkexec
python3 ~/.local/share/xprinter-linux/xprinter_manager.py
```

Jika empat baris pertama sukses dan baris terakhir tidak menampilkan
`Traceback`, aplikasi sehat. Kegagalan cetak berikutnya kemungkinan besar
masalah koneksi printer, bukan kode.
