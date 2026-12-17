# Xprinter Linux

Aplikasi GTK4/libadwaita untuk mencetak PDF dan gambar ke printer thermal
Xprinter lewat **Bluetooth SPP** atau **jaringan TCP (port 9100)**, tanpa CUPS.

![Tampilan Xprinter Linux](preview.png)

## Fitur

- Render PDF per halaman memakai Poppler (`pdfinfo` + `pdftoppm`), tanpa PyMuPDF.
- Konversi ke bitmap 1-bit: threshold tajam atau Floyd-Steinberg.
- Preset kertas: A6 resi, shipping 4×6, label gudang, barcode, ukuran kustom.
- Mode skala: stretch, proporsional, atau 1:1.
- Kontrol TSPL: `SIZE`, `GAP`/`BLINE`, `SPEED`, `DENSITY`, `DIRECTION`, mirror.
- Koneksi Bluetooth: scan perangkat, deteksi channel SPP via `sdptool`,
  bind `rfcomm` lewat `pkexec`.
- Koneksi jaringan: TCP raw ke `IP:9100`.
- Perawatan: test print, form feed, kalibrasi gap, self-test, reset buffer.
- Antrean halaman: semua, halaman aktif, atau rentang (`1-3, 5`).
- Config otomatis di `~/.config/xprinter-manager/config.json`.

## Kebutuhan sistem

| Kebutuhan | Paket Arch/CachyOS |
|---|---|
| Python 3 | `python` |
| GTK4 + libadwaita | `gtk4`, `libadwaita`, `python-gobject` |
| Pillow | `python-pillow` |
| PDF | `poppler` |
| Bluetooth | `bluez`, `bluez-utils`, `bluez-deprecated-tools` |
| Sudo prompt | `polkit` (biasanya sudah ada) |

Distribusi lain: sesuaikan nama paket (Debian/Ubuntu: `python3-gi`,
`gir1.2-gtk-4.0`, `gir1.2-adw-1`, `python3-pil`, `poppler-utils`, `bluez`).

## Instalasi

```bash
git clone https://github.com/iicebearz/xprinter-linux.git
cd xprinter-linux
chmod +x install.sh
./install.sh
```

Installer akan:

1. Memeriksa dependensi (peringatan saja, tidak menghentikan instalasi).
2. Menyalin aplikasi ke `~/.local/share/xprinter-linux/xprinter_manager.py`.
3. Membuat launcher `~/.local/share/applications/xprinter-linux.desktop`.
4. Menjalankan `update-desktop-database` jika tersedia.

Setelah itu jalankan **Xprinter Linux** dari menu aplikasi, atau:

```bash
~/.local/share/xprinter-linux/xprinter_manager.py
```

### Instalasi manual

```bash
mkdir -p ~/.local/share/xprinter-linux
install -m 755 xprinter_manager.py ~/.local/share/xprinter-linux/xprinter_manager.py
sed "s|__EXEC__|$HOME/.local/share/xprinter-linux/xprinter_manager.py|" \
  xprinter-linux.desktop > ~/.local/share/applications/xprinter-linux.desktop
```

### Uninstall

```bash
./install.sh --uninstall
```

Config printer di `~/.config/xprinter-manager/` sengaja tidak dihapus.

## Pemakaian

1. Buka tab **Koneksi & Perawatan**.
2. Pilih **Bluetooth / Serial** atau **Jaringan (TCP / IP)**.
3. Bluetooth: klik **Pindai Bluetooth**, pilih printer, lalu
   **Bind dan Hubungkan**. Channel SPP terdeteksi otomatis.
4. Jaringan: isi IP printer (port default `9100`).
5. Buka tab **Cetak & Pratinjau**, pilih PDF/gambar.
6. Atur ukuran kertas, skala, dan metode hitam-putih.
7. Klik **Cetak Sekarang**.

### Bluetooth setelah reboot

Binding `rfcomm` tidak bertahan setelah reboot:

```bash
sudo rfcomm bind 0 <MAC> <channel>
```

Cek channel:

```bash
sdptool browse <MAC>
```

Jika `/dev/rfcomm0` tidak bisa ditulis:

```bash
echo 'KERNEL=="rfcomm*", GROUP="uucp", MODE="0666"' | \
  sudo tee /etc/udev/rules.d/99-rfcomm.rules
sudo udevadm control --reload-rules
```

## Test

```bash
python3 -m unittest discover -s tests -v
```

Test hardware Bluetooth dilewati secara default:

```bash
XP_LINK_TEST_HARDWARE=1 python3 -m unittest discover -s tests -v
```

## Troubleshooting

- [Masalah Arch Linux](doc/Problem-arclinux.md) — PyMuPDF, grup `uucp`,
  rfcomm, izin perangkat.
- [Masalah CUPS](doc/cups-problem.md) — kenapa CUPS dilewati dan alternatifnya.
- [UI/UX](doc/ui-ux-design.md) — kondisi UI dan rencana perbaikan.
- [Instruksi agent](doc/agent-instruksi.md) — peta kode dan aturan kontribusi.

## Struktur repo

```
xprinter-linux/
├── xprinter_manager.py       # aplikasi
├── xprinter-linux.desktop    # template launcher (__EXEC__)
├── install.sh                # installer / uninstaller
├── preview.png               # screenshot
├── tests/test_xprinter.py    # unit + smoke test
└── doc/                      # dokumentasi
```

## Batasan

- Output berupa TSPL mentah. Printer non-TSPL (mis. Epson ESC/POS) tidak
  didukung.
- Mode TCP mengharapkan printer menerima raw print pada port 9100.
- Satu profil printer aktif; belum ada profil multi-printer.
