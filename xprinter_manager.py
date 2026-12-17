#!/usr/bin/env python3
import glob
import json
import os
import re
import socket
import subprocess
import tempfile
import threading
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path

import gi
from PIL import Image, ImageDraw, ImageOps

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, GdkPixbuf, Gio, GLib, Gtk

CONFIG_DIR = Path.home() / ".config" / "xprinter-manager"
CONFIG_FILE = CONFIG_DIR / "config.json"

PAPER_PRESETS = [
    ("A6 Resi (105 × 148 mm)", 105.0, 148.0),
    ("Shipping 4×6 in (100 × 150 mm)", 100.0, 150.0),
    ("Label Gudang (75 × 50 mm)", 75.0, 50.0),
    ("Barcode Sedang (50 × 30 mm)", 50.0, 30.0),
    ("Barcode Kecil (40 × 20 mm)", 40.0, 20.0),
    ("Ukuran Kustom", 105.0, 148.0),
]


@dataclass
class PrinterConfig:
    conn_type: str = "serial"
    device_path: str = "/dev/rfcomm0"
    tcp_host: str = "192.168.1.100"
    tcp_port: int = 9100
    bt_mac: str = "28:D4:1E:64:D5:9F"
    bt_channel: int = 1
    rfcomm_id: int = 0
    dpi: int = 203
    preset_index: int = 0
    width_mm: float = 105.0
    height_mm: float = 148.0
    media_type: int = 0
    gap_mm: float = 2.0
    gap_offset_mm: float = 0.0
    speed: int = 4
    density: int = 8
    direction: int = 1
    mirror: bool = False
    scale_mode: int = 0
    raster_mode: int = 0
    threshold: int = 160
    invert: bool = False
    copies: int = 1

    @classmethod
    def load(cls) -> "PrinterConfig":
        if CONFIG_FILE.exists():
            try:
                data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
                valid_keys = cls.__dataclass_fields__.keys()
                filtered = {k: v for k, v in data.items() if k in valid_keys}
                return cls(**filtered)
            except Exception:
                pass
        return cls()

    def save(self) -> None:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        CONFIG_FILE.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")


@contextmanager
def open_printer(cfg: "PrinterConfig"):
    if cfg.conn_type == "tcp":
        sock = socket.create_connection((cfg.tcp_host, cfg.tcp_port), timeout=5)
        stream = sock.makefile("wb")
        try:
            yield stream
        finally:
            stream.close()
            sock.close()
    else:
        with open(cfg.device_path, "wb") as stream:
            yield stream


def pdf_page_count(path: Path) -> int:
    res = subprocess.run(
        ["pdfinfo", str(path)], capture_output=True, text=True, check=True
    )
    match = re.search(r"^Pages:\s*(\d+)", res.stdout, re.M)
    if not match:
        raise ValueError("Gagal membaca jumlah halaman PDF.")
    return int(match.group(1))


def render_pdf_page(path: Path, page_no: int, dpi: int) -> Image.Image:
    with tempfile.TemporaryDirectory() as tmp:
        prefix = Path(tmp) / "page"
        subprocess.run(
            [
                "pdftoppm", "-png", "-singlefile",
                "-f", str(page_no), "-l", str(page_no),
                "-r", str(dpi), str(path), str(prefix),
            ],
            check=True,
        )
        return Image.open(prefix.with_suffix(".png")).convert("L")


def parse_bluetooth_devices(text: str) -> list[tuple[str, str]]:
    return re.findall(r"^Device ([0-9A-Fa-f:]{17})\s+(.+)$", text, re.M)


def parse_spp_channel(text: str) -> int | None:
    match = re.search(r'"Serial Port".*?Channel:\s*(\d+)', text, re.S)
    return int(match.group(1)) if match else None


def scan_bluetooth_devices() -> list[tuple[str, str]]:
    subprocess.run(
        ["bluetoothctl", "--timeout", "8", "scan", "on"],
        capture_output=True,
        text=True,
        timeout=15,
    )
    res = subprocess.run(
        ["bluetoothctl", "devices"], capture_output=True, text=True, check=True
    )
    return parse_bluetooth_devices(res.stdout)


def detect_spp_channel(mac: str) -> int | None:
    try:
        res = subprocess.run(
            ["sdptool", "browse", mac],
            capture_output=True,
            text=True,
            timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return parse_spp_channel(res.stdout)


def parse_page_range(spec: str, total_pages: int) -> list[int]:
    spec = spec.strip()
    if not spec:
        return list(range(total_pages))

    pages: set[int] = set()
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            bounds = part.split("-", 1)
            start = int(bounds[0].strip())
            end = int(bounds[1].strip())
            if start < 1 or end > total_pages or start > end:
                raise ValueError(f"Rentang halaman tidak valid: {part}")
            for p in range(start, end + 1):
                pages.add(p - 1)
        else:
            p = int(part)
            if p < 1 or p > total_pages:
                raise ValueError(f"Nomor halaman di luar batas: {p}")
            pages.add(p - 1)

    if not pages:
        raise ValueError("Tidak ada halaman yang dipilih.")
    return sorted(pages)


class XprinterWindow(Adw.ApplicationWindow):
    def __init__(self, app: Adw.Application):
        super().__init__(application=app)
        self.set_title("Xprinter Linux — Printer Manager")
        self.set_default_size(1040, 720)

        self.cfg = PrinterConfig.load()
        self.current_file: Path | None = None
        self.pil_source: Image.Image | None = None
        self.total_pages: int = 0
        self.preview_page_idx: int = 0
        self._preview_texture: Gdk.Texture | None = None
        self._cancel_job = threading.Event()
        self._is_printing = False
        self._loading_ui = False

        self._build_ui()
        self._load_config_to_widgets()
        self._refresh_port_status()
        self._render_preview()

        GLib.timeout_add_seconds(3, self._periodic_status_check)

    def _build_ui(self) -> None:
        self.toast_overlay = Adw.ToastOverlay()
        self.set_content(self.toast_overlay)

        toolbar_view = Adw.ToolbarView()
        self.toast_overlay.set_child(toolbar_view)

        header = Adw.HeaderBar()
        toolbar_view.add_top_bar(header)

        self.stack = Adw.ViewStack()
        switcher = Adw.ViewSwitcher()
        switcher.set_stack(self.stack)
        switcher.set_policy(Adw.ViewSwitcherPolicy.WIDE)
        header.set_title_widget(switcher)

        btn_open = Gtk.Button(icon_name="document-open-symbolic", label="Buka File")
        btn_open.add_css_class("flat")
        btn_open.set_tooltip_text("Buka dokumen PDF atau gambar (PNG/JPG)")
        btn_open.connect("clicked", self._on_open_clicked)
        header.pack_start(btn_open)

        self.status_badge = Gtk.Label(label="Memeriksa...")
        self.status_badge.add_css_class("caption-heading")
        self.status_badge.set_margin_end(8)
        header.pack_end(self.status_badge)

        self.stack.add_titled_with_icon(
            self._build_print_tab(), "print", "Cetak & Pratinjau", "printer-symbolic"
        )
        self.stack.add_titled_with_icon(
            self._build_tspl_tab(), "tspl", "Media & TSPL", "preferences-system-symbolic"
        )
        self.stack.add_titled_with_icon(
            self._build_device_tab(), "device", "Koneksi & Perawatan", "bluetooth-active-symbolic"
        )

        toolbar_view.set_content(self.stack)

    def _build_print_tab(self) -> Gtk.Widget:
        paned = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
        paned.set_position(500)
        paned.set_shrink_start_child(False)
        paned.set_shrink_end_child(False)

        preview_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        preview_box.set_margin_top(16)
        preview_box.set_margin_bottom(16)
        preview_box.set_margin_start(16)
        preview_box.set_margin_end(12)

        preview_header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        lbl_prev = Gtk.Label(label="Pratinjau Raster 1-Bit (203 DPI)", xalign=0)
        lbl_prev.add_css_class("heading")
        lbl_prev.set_hexpand(True)
        preview_header.append(lbl_prev)

        self.lbl_dimensions = Gtk.Label(label="840 × 1184 px")
        self.lbl_dimensions.add_css_class("dim-label")
        self.lbl_dimensions.add_css_class("caption")
        preview_header.append(self.lbl_dimensions)
        preview_box.append(preview_header)

        frame = Gtk.Frame()
        frame.set_vexpand(True)
        frame.set_hexpand(True)
        frame.add_css_class("view")

        self.picture = Gtk.Picture()
        self.picture.set_can_shrink(True)
        self.picture.set_content_fit(Gtk.ContentFit.CONTAIN)
        self.picture.set_margin_top(12)
        self.picture.set_margin_bottom(12)
        self.picture.set_margin_start(12)
        self.picture.set_margin_end(12)
        frame.set_child(self.picture)
        preview_box.append(frame)

        nav_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        nav_box.set_halign(Gtk.Align.CENTER)

        self.btn_prev_page = Gtk.Button(icon_name="go-previous-symbolic")
        self.btn_prev_page.connect("clicked", self._on_prev_page)
        nav_box.append(self.btn_prev_page)

        self.lbl_page_info = Gtk.Label(label="Halaman 0 / 0 (Contoh Label)")
        self.lbl_page_info.set_width_chars(26)
        nav_box.append(self.lbl_page_info)

        self.btn_next_page = Gtk.Button(icon_name="go-next-symbolic")
        self.btn_next_page.connect("clicked", self._on_next_page)
        nav_box.append(self.btn_next_page)

        preview_box.append(nav_box)
        paned.set_start_child(preview_box)

        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)

        right_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        right_box.set_margin_top(16)
        right_box.set_margin_bottom(16)
        right_box.set_margin_start(12)
        right_box.set_margin_end(16)

        grp_doc = Adw.PreferencesGroup(title="Dokumen dan Antrean")
        self.row_file = Adw.ActionRow(
            title="File Terpilih",
            subtitle="Belum ada file (menggunakan label uji pratinjau)",
        )
        btn_pick = Gtk.Button(label="Pilih...")
        btn_pick.set_valign(Gtk.Align.CENTER)
        btn_pick.connect("clicked", self._on_open_clicked)
        self.row_file.add_suffix(btn_pick)
        grp_doc.add(self.row_file)

        self.row_pages_mode = Adw.ComboRow(title="Jangkauan Halaman")
        self.row_pages_mode.set_model(
            Gtk.StringList.new(["Semua Halaman", "Halaman Pratinjau Ini", "Rentang Kustom"])
        )
        self.row_pages_mode.connect("notify::selected", self._on_pages_mode_changed)
        grp_doc.add(self.row_pages_mode)

        self.row_page_range = Adw.EntryRow(title="Rentang (contoh: 1-3, 5)")
        self.row_page_range.set_sensitive(False)
        grp_doc.add(self.row_page_range)

        self.row_copies = Adw.SpinRow.new_with_range(1, 500, 1)
        self.row_copies.set_title("Jumlah Salinan (PRINT)")
        self.row_copies.connect("notify::value", self._on_setting_changed)
        grp_doc.add(self.row_copies)

        right_box.append(grp_doc)

        grp_layout = Adw.PreferencesGroup(title="Tata Letak dan Rasterisasi")

        self.row_preset = Adw.ComboRow(title="Preset Ukuran Kertas")
        self.row_preset.set_model(Gtk.StringList.new([p[0] for p in PAPER_PRESETS]))
        self.row_preset.connect("notify::selected", self._on_preset_changed)
        grp_layout.add(self.row_preset)

        self.row_scale = Adw.ComboRow(title="Mode Penskalaan")
        self.row_scale.set_model(
            Gtk.StringList.new([
                "Sesuaikan Penuh (Stretch ke Kanvas)",
                "Proporsional (Fit + Margin Putih)",
                "Tengah (1:1 Tanpa Ubah Ukuran)",
            ])
        )
        self.row_scale.connect("notify::selected", self._on_setting_changed)
        grp_layout.add(self.row_scale)

        self.row_raster = Adw.ComboRow(title="Metode Hitam-Putih")
        self.row_raster.set_model(
            Gtk.StringList.new([
                "Threshold Tajam (Resi & Barcode)",
                "Floyd-Steinberg Dithering (Logo/Foto)",
            ])
        )
        self.row_raster.connect("notify::selected", self._on_setting_changed)
        grp_layout.add(self.row_raster)

        row_thresh = Adw.ActionRow(
            title="Ambang Threshold",
            subtitle="Nilai kurang dari ambang dicetak hitam (default: 160)",
        )
        self.scale_threshold = Gtk.Scale.new_with_range(
            Gtk.Orientation.HORIZONTAL, 30, 230, 5
        )
        self.scale_threshold.set_size_request(170, -1)
        self.scale_threshold.set_draw_value(True)
        self.scale_threshold.set_value_pos(Gtk.PositionType.LEFT)
        self.scale_threshold.connect("value-changed", self._on_setting_changed)
        row_thresh.add_suffix(self.scale_threshold)
        grp_layout.add(row_thresh)

        self.row_invert = Adw.SwitchRow(title="Balikkan Warna (Invert)")
        self.row_invert.connect("notify::active", self._on_setting_changed)
        grp_layout.add(self.row_invert)

        right_box.append(grp_layout)

        action_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.progress_bar = Gtk.ProgressBar()
        self.progress_bar.set_show_text(True)
        self.progress_bar.set_text("Siap mencetak")
        action_box.append(self.progress_bar)

        btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.btn_print = Gtk.Button(label="Cetak Sekarang")
        self.btn_print.add_css_class("suggested-action")
        self.btn_print.add_css_class("pill")
        self.btn_print.set_hexpand(True)
        self.btn_print.set_size_request(-1, 44)
        self.btn_print.connect("clicked", self._on_print_clicked)
        btn_row.append(self.btn_print)

        self.btn_cancel = Gtk.Button(label="Batal")
        self.btn_cancel.add_css_class("destructive-action")
        self.btn_cancel.add_css_class("pill")
        self.btn_cancel.set_sensitive(False)
        self.btn_cancel.connect("clicked", self._on_cancel_clicked)
        btn_row.append(self.btn_cancel)

        action_box.append(btn_row)
        right_box.append(action_box)

        scroll.set_child(right_box)
        paned.set_end_child(scroll)
        return paned

    def _build_tspl_tab(self) -> Gtk.Widget:
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)

        clamp = Adw.Clamp(maximum_size=720)
        clamp.set_margin_top(20)
        clamp.set_margin_bottom(20)
        clamp.set_margin_start(16)
        clamp.set_margin_end(16)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=20)

        grp_dim = Adw.PreferencesGroup(
            title="Dimensi Label dan Sensor Media",
            description="Parameter fisik kertas untuk perintah TSPL SIZE dan GAP/BLINE (203 DPI = 8 dots/mm).",
        )

        self.row_width_mm = Adw.SpinRow.new_with_range(15.0, 118.0, 1.0)
        self.row_width_mm.set_digits(1)
        self.row_width_mm.set_title("Lebar Kertas (mm)")
        self.row_width_mm.connect("notify::value", self._on_dimension_changed)
        grp_dim.add(self.row_width_mm)

        self.row_height_mm = Adw.SpinRow.new_with_range(10.0, 300.0, 1.0)
        self.row_height_mm.set_digits(1)
        self.row_height_mm.set_title("Tinggi Kertas (mm)")
        self.row_height_mm.connect("notify::value", self._on_dimension_changed)
        grp_dim.add(self.row_height_mm)

        self.row_media_type = Adw.ComboRow(title="Jenis Media dan Sensor")
        self.row_media_type.set_model(
            Gtk.StringList.new([
                "Label dengan Celah (GAP)",
                "Kertas Struk Kontinu (GAP 0)",
                "Label Tanda Hitam (BLINE)",
            ])
        )
        self.row_media_type.connect("notify::selected", self._on_setting_changed)
        grp_dim.add(self.row_media_type)

        self.row_gap_mm = Adw.SpinRow.new_with_range(0.0, 20.0, 0.5)
        self.row_gap_mm.set_digits(1)
        self.row_gap_mm.set_title("Tinggi Gap / Black Mark (mm)")
        self.row_gap_mm.connect("notify::value", self._on_setting_changed)
        grp_dim.add(self.row_gap_mm)

        self.row_gap_offset = Adw.SpinRow.new_with_range(-10.0, 10.0, 0.5)
        self.row_gap_offset.set_digits(1)
        self.row_gap_offset.set_title("Offset Gap (mm)")
        self.row_gap_offset.connect("notify::value", self._on_setting_changed)
        grp_dim.add(self.row_gap_offset)

        box.append(grp_dim)

        grp_hw = Adw.PreferencesGroup(
            title="Kualitas Termal dan Orientasi",
            description="Mengatur suhu head cetak (DENSITY), kecepatan motor (SPEED), dan arah kertas.",
        )

        self.row_density = Adw.SpinRow.new_with_range(0, 15, 1)
        self.row_density.set_title("Kepekatan / Suhu Head (DENSITY 0–15)")
        self.row_density.set_subtitle("Naikkan jika hasil cetak pudar; turunkan jika terlalu tebal")
        self.row_density.connect("notify::value", self._on_setting_changed)
        grp_hw.add(self.row_density)

        self.row_speed = Adw.SpinRow.new_with_range(1, 6, 1)
        self.row_speed.set_title("Kecepatan Cetak (SPEED 1–6 ips)")
        self.row_speed.set_subtitle("Kecepatan lebih rendah menghasilkan barcode lebih tajam")
        self.row_speed.connect("notify::value", self._on_setting_changed)
        grp_hw.add(self.row_speed)

        self.row_direction = Adw.ComboRow(title="Arah Cetak (DIRECTION)")
        self.row_direction.set_model(
            Gtk.StringList.new(["Normal (DIRECTION 1)", "Terbalik 180° (DIRECTION 0)"])
        )
        self.row_direction.connect("notify::selected", self._on_setting_changed)
        grp_hw.add(self.row_direction)

        self.row_mirror = Adw.SwitchRow(title="Cermin Horizontal (Mirror)")
        self.row_mirror.connect("notify::active", self._on_setting_changed)
        grp_hw.add(self.row_mirror)

        box.append(grp_hw)
        clamp.set_child(box)
        scroll.set_child(clamp)
        return scroll

    def _build_device_tab(self) -> Gtk.Widget:
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)

        clamp = Adw.Clamp(maximum_size=720)
        clamp.set_margin_top(20)
        clamp.set_margin_bottom(20)
        clamp.set_margin_start(16)
        clamp.set_margin_end(16)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=20)

        grp_conn = Adw.PreferencesGroup(
            title="Koneksi Printer (Bluetooth SPP / Jaringan)",
            description="Cetak langsung lewat /dev/rfcomm0 atau TCP port 9100, tanpa CUPS.",
        )

        self.row_conn_type = Adw.ComboRow(title="Jenis Koneksi")
        self.row_conn_type.set_model(
            Gtk.StringList.new(["Bluetooth / Serial (RFCOMM)", "Jaringan (TCP / IP)"])
        )
        self.row_conn_type.connect("notify::selected", self._on_connection_changed)
        grp_conn.add(self.row_conn_type)

        self.row_port_status = Adw.ActionRow(
            title="Status Antarmuka",
            subtitle="Memeriksa perangkat...",
        )
        btn_scan = Gtk.Button(label="Pindai Port")
        btn_scan.set_valign(Gtk.Align.CENTER)
        btn_scan.connect("clicked", self._on_scan_ports)
        self.row_port_status.add_suffix(btn_scan)
        btn_scan_bt = Gtk.Button(label="Pindai Bluetooth")
        btn_scan_bt.set_valign(Gtk.Align.CENTER)
        btn_scan_bt.connect("clicked", self._on_scan_bluetooth)
        self.row_port_status.add_suffix(btn_scan_bt)
        grp_conn.add(self.row_port_status)

        self.row_dev_path = Adw.EntryRow(title="Path Perangkat Serial (mis. /dev/rfcomm0)")
        self.row_dev_path.connect("changed", self._on_setting_changed)
        grp_conn.add(self.row_dev_path)

        self.row_tcp_host = Adw.EntryRow(title="Alamat IP Printer")
        self.row_tcp_host.connect("changed", self._on_connection_changed)
        grp_conn.add(self.row_tcp_host)

        self.row_tcp_port = Adw.SpinRow.new_with_range(1, 65535, 1)
        self.row_tcp_port.set_title("Port TCP (default 9100)")
        self.row_tcp_port.connect("notify::value", self._on_connection_changed)
        grp_conn.add(self.row_tcp_port)

        self.row_bt_mac = Adw.EntryRow(title="Bluetooth MAC Address")
        self.row_bt_mac.connect("changed", self._on_setting_changed)
        grp_conn.add(self.row_bt_mac)

        self.row_bt_channel = Adw.SpinRow.new_with_range(1, 30, 1)
        self.row_bt_channel.set_title("RFCOMM Channel")
        self.row_bt_channel.connect("notify::value", self._on_setting_changed)
        grp_conn.add(self.row_bt_channel)

        self.row_rfcomm_id = Adw.SpinRow.new_with_range(0, 15, 1)
        self.row_rfcomm_id.set_title("Nomor Device rfcomm (0 = /dev/rfcomm0)")
        self.row_rfcomm_id.connect("notify::value", self._on_setting_changed)
        grp_conn.add(self.row_rfcomm_id)

        row_rfcomm_ctrl = Adw.ActionRow(
            title="Kontrol Binding Bluetooth (rfcomm)",
            subtitle="Memerlukan otorisasi admin (pkexec) jika perangkat belum terikat setelah reboot",
        )
        ctrl_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        ctrl_box.set_valign(Gtk.Align.CENTER)

        btn_bind = Gtk.Button(label="Bind dan Hubungkan")
        btn_bind.add_css_class("suggested-action")
        btn_bind.connect("clicked", self._on_rfcomm_bind)
        ctrl_box.append(btn_bind)

        btn_release = Gtk.Button(label="Putuskan (Release)")
        btn_release.connect("clicked", self._on_rfcomm_release)
        ctrl_box.append(btn_release)

        row_rfcomm_ctrl.add_suffix(ctrl_box)
        grp_conn.add(row_rfcomm_ctrl)

        box.append(grp_conn)

        grp_maint = Adw.PreferencesGroup(
            title="Perawatan dan Diagnostik Printer",
            description="Kirim perintah kontrol TSPL langsung ke perangkat keras printer.",
        )

        maint_actions = [
            (
                "Cetak Halaman Uji (Test Label)",
                "Mencetak label diagnostik A6/aktif beserta pola garis dan informasi konfigurasi",
                "Cetak Uji",
                self._on_test_print,
            ),
            (
                "Umpan 1 Label (Form Feed)",
                "Memajukan kertas tepat satu ukuran label untuk memeriksa posisi celah",
                "Feed",
                lambda *_: self._send_raw_tspl(
                    self._build_tspl_header() + b"CLS\r\nPRINT 1\r\n",
                    "Perintah Form Feed terkirim.",
                ),
            ),
            (
                "Kalibrasi Sensor Celah (GAPDETECT)",
                "Mendeteksi ulang jarak celah label atau tanda hitam secara otomatis",
                "Kalibrasi",
                lambda *_: self._send_raw_tspl(
                    self._build_tspl_header() + b"GAPDETECT\r\n",
                    "Kalibrasi sensor dikirim ke printer.",
                ),
            ),
            (
                "Hardware Self-Test Printer",
                "Memerintahkan firmware printer mencetak informasi versi ROM dan parameter internal",
                "Self-Test",
                lambda *_: self._send_raw_tspl(
                    b"SELFTEST\r\n",
                    "Perintah SELFTEST dikirim.",
                ),
            ),
            (
                "Bersihkan Buffer dan Reset (CLS + INITIALPRINTER)",
                "Menghapus memori gambar yang tersisa di buffer printer",
                "Reset Buffer",
                lambda *_: self._send_raw_tspl(
                    b"CLS\r\nINITIALPRINTER\r\n",
                    "Buffer printer dibersihkan.",
                ),
            ),
        ]

        for title, subtitle, btn_label, callback in maint_actions:
            row = Adw.ActionRow(title=title, subtitle=subtitle)
            btn = Gtk.Button(label=btn_label)
            btn.set_valign(Gtk.Align.CENTER)
            btn.connect("clicked", callback)
            row.add_suffix(btn)
            grp_maint.add(row)

        box.append(grp_maint)
        clamp.set_child(box)
        scroll.set_child(clamp)
        return scroll

    def _load_config_to_widgets(self) -> None:
        self._loading_ui = True
        try:
            self.row_copies.set_value(self.cfg.copies)
            self.row_preset.set_selected(self.cfg.preset_index)
            self.row_width_mm.set_value(self.cfg.width_mm)
            self.row_height_mm.set_value(self.cfg.height_mm)
            self.row_media_type.set_selected(self.cfg.media_type)
            self.row_gap_mm.set_value(self.cfg.gap_mm)
            self.row_gap_offset.set_value(self.cfg.gap_offset_mm)
            self.row_speed.set_value(self.cfg.speed)
            self.row_density.set_value(self.cfg.density)
            self.row_direction.set_selected(0 if self.cfg.direction == 1 else 1)
            self.row_mirror.set_active(self.cfg.mirror)
            self.row_scale.set_selected(self.cfg.scale_mode)
            self.row_raster.set_selected(self.cfg.raster_mode)
            self.scale_threshold.set_value(self.cfg.threshold)
            self.row_invert.set_active(self.cfg.invert)
            self.row_conn_type.set_selected(0 if self.cfg.conn_type == "serial" else 1)
            self.row_dev_path.set_text(self.cfg.device_path)
            self.row_tcp_host.set_text(self.cfg.tcp_host)
            self.row_tcp_port.set_value(self.cfg.tcp_port)
            self.row_bt_mac.set_text(self.cfg.bt_mac)
            self.row_bt_channel.set_value(self.cfg.bt_channel)
            self.row_rfcomm_id.set_value(self.cfg.rfcomm_id)
        finally:
            self._loading_ui = False
        self._sync_connection_widgets()

    def _sync_widgets_to_config(self) -> None:
        if self._loading_ui:
            return
        self.cfg.copies = int(self.row_copies.get_value())
        self.cfg.preset_index = self.row_preset.get_selected()
        self.cfg.width_mm = round(self.row_width_mm.get_value(), 1)
        self.cfg.height_mm = round(self.row_height_mm.get_value(), 1)
        self.cfg.media_type = self.row_media_type.get_selected()
        self.cfg.gap_mm = round(self.row_gap_mm.get_value(), 1)
        self.cfg.gap_offset_mm = round(self.row_gap_offset.get_value(), 1)
        self.cfg.speed = int(self.row_speed.get_value())
        self.cfg.density = int(self.row_density.get_value())
        self.cfg.direction = 1 if self.row_direction.get_selected() == 0 else 0
        self.cfg.mirror = self.row_mirror.get_active()
        self.cfg.scale_mode = self.row_scale.get_selected()
        self.cfg.raster_mode = self.row_raster.get_selected()
        self.cfg.threshold = int(self.scale_threshold.get_value())
        self.cfg.invert = self.row_invert.get_active()
        self.cfg.conn_type = "serial" if self.row_conn_type.get_selected() == 0 else "tcp"
        self.cfg.device_path = self.row_dev_path.get_text().strip() or "/dev/rfcomm0"
        self.cfg.tcp_host = self.row_tcp_host.get_text().strip()
        self.cfg.tcp_port = int(self.row_tcp_port.get_value())
        self.cfg.bt_mac = self.row_bt_mac.get_text().strip()
        self.cfg.bt_channel = int(self.row_bt_channel.get_value())
        self.cfg.rfcomm_id = int(self.row_rfcomm_id.get_value())
        self.cfg.save()

    def _sync_connection_widgets(self) -> None:
        tcp = self.cfg.conn_type == "tcp"
        for row in (self.row_dev_path,):
            row.set_sensitive(not tcp)
        for row in (self.row_tcp_host, self.row_tcp_port):
            row.set_sensitive(tcp)

    def _on_setting_changed(self, *_args) -> None:
        if self._loading_ui:
            return
        self._sync_widgets_to_config()
        self.scale_threshold.set_sensitive(self.cfg.raster_mode == 0)
        self._render_preview()

    def _on_connection_changed(self, *_args) -> None:
        if self._loading_ui:
            return
        self._sync_widgets_to_config()
        self._sync_connection_widgets()
        self._refresh_port_status()

    def _on_preset_changed(self, *_args) -> None:
        if self._loading_ui:
            return
        idx = self.row_preset.get_selected()
        if idx < len(PAPER_PRESETS) - 1:
            _, w, h = PAPER_PRESETS[idx]
            self._loading_ui = True
            self.row_width_mm.set_value(w)
            self.row_height_mm.set_value(h)
            self._loading_ui = False
        self._sync_widgets_to_config()
        self._render_preview()

    def _on_dimension_changed(self, *_args) -> None:
        if self._loading_ui:
            return
        self._loading_ui = True
        self.row_preset.set_selected(len(PAPER_PRESETS) - 1)
        self._loading_ui = False
        self._sync_widgets_to_config()
        self._render_preview()

    def _on_pages_mode_changed(self, *_args) -> None:
        self.row_page_range.set_sensitive(self.row_pages_mode.get_selected() == 2)

    def _target_pixels(self) -> tuple[int, int, int]:
        dots_per_mm = 8.0 if self.cfg.dpi == 203 else (self.cfg.dpi / 25.4)
        raw_w = int(round(self.cfg.width_mm * dots_per_mm))
        width_bytes = max(1, (raw_w + 7) // 8)
        width_px = width_bytes * 8
        height_px = max(8, int(round(self.cfg.height_mm * dots_per_mm)))
        return width_px, height_px, width_bytes

    def _generate_sample_image(self, width_px: int, height_px: int) -> Image.Image:
        img = Image.new("L", (width_px, height_px), 255)
        draw = ImageDraw.Draw(img)
        margin = 24
        draw.rectangle(
            [margin, margin, width_px - margin, height_px - margin],
            outline=0,
            width=4,
        )
        draw.line([(margin, 140), (width_px - margin, 140)], fill=0, width=3)
        draw.text((margin + 20, 50), "XPRINTER LINUX — UJI PRATINJAU", fill=0)
        draw.text(
            (margin + 20, 85),
            f"Ukuran: {self.cfg.width_mm}x{self.cfg.height_mm} mm ({width_px}x{height_px} px)",
            fill=0,
        )
        draw.text(
            (margin + 20, 170),
            f"Port: {self.cfg.device_path} | Density: {self.cfg.density} | Speed: {self.cfg.speed}",
            fill=0,
        )
        bx = margin + 40
        by = 240
        for i in range(42):
            bw = 6 if i % 3 == 0 else 2
            if i % 2 == 0:
                draw.rectangle([bx, by, bx + bw, by + 110], fill=0)
            bx += bw + 4
            if bx > width_px - margin - 40:
                break
        return img

    def _get_source_page_image(self, page_idx: int) -> Image.Image:
        width_px, height_px, _ = self._target_pixels()
        if self.current_file is not None and self.current_file.suffix.lower() == ".pdf":
            return render_pdf_page(self.current_file, page_idx + 1, self.cfg.dpi)
        if self.pil_source is not None:
            return self.pil_source.convert("L")
        return self._generate_sample_image(width_px, height_px)

    def _prepare_monochrome_bitmap(self, src_gray: Image.Image) -> Image.Image:
        width_px, height_px, _ = self._target_pixels()

        if self.cfg.scale_mode == 0:
            canvas = src_gray.resize((width_px, height_px), Image.Resampling.LANCZOS)
        elif self.cfg.scale_mode == 1:
            canvas = Image.new("L", (width_px, height_px), 255)
            fitted = ImageOps.contain(
                src_gray, (width_px, height_px), method=Image.Resampling.LANCZOS
            )
            ox = (width_px - fitted.width) // 2
            oy = (height_px - fitted.height) // 2
            canvas.paste(fitted, (ox, oy))
        else:
            canvas = Image.new("L", (width_px, height_px), 255)
            ox = (width_px - src_gray.width) // 2
            oy = (height_px - src_gray.height) // 2
            canvas.paste(src_gray, (ox, oy))

        if self.cfg.mirror:
            canvas = ImageOps.mirror(canvas)
        if self.cfg.invert:
            canvas = ImageOps.invert(canvas)

        if self.cfg.raster_mode == 0:
            thresh = self.cfg.threshold
            bw = canvas.point(lambda x: 0 if x < thresh else 255, "1")
        else:
            bw = canvas.convert("1")

        return bw

    def _render_preview(self) -> None:
        width_px, height_px, _ = self._target_pixels()
        self.lbl_dimensions.set_text(
            f"{self.cfg.width_mm} × {self.cfg.height_mm} mm ({width_px} × {height_px} px)"
        )

        try:
            src = self._get_source_page_image(self.preview_page_idx)
            bw = self._prepare_monochrome_bitmap(src)
            rgb = bw.convert("RGB")
            data = rgb.tobytes()
            pixbuf = GdkPixbuf.Pixbuf.new_from_data(
                data,
                GdkPixbuf.Colorspace.RGB,
                False,
                8,
                rgb.width,
                rgb.height,
                rgb.width * 3,
            )
            self._preview_texture = Gdk.Texture.new_for_pixbuf(pixbuf)
            self.picture.set_paintable(self._preview_texture)
        except Exception as exc:
            self._show_toast(f"Gagal merender pratinjau: {exc}")

        if self.total_pages > 0:
            self.lbl_page_info.set_text(
                f"Halaman {self.preview_page_idx + 1} / {self.total_pages}"
            )
            self.btn_prev_page.set_sensitive(self.preview_page_idx > 0)
            self.btn_next_page.set_sensitive(self.preview_page_idx < self.total_pages - 1)
        else:
            self.lbl_page_info.set_text("Halaman 0 / 0 (Contoh Label)")
            self.btn_prev_page.set_sensitive(False)
            self.btn_next_page.set_sensitive(False)

    def _on_open_clicked(self, *_args) -> None:
        dialog = Gtk.FileDialog(title="Pilih File PDF atau Gambar")
        filt_all = Gtk.FileFilter()
        filt_all.set_name("Dokumen PDF & Gambar (*.pdf, *.png, *.jpg, *.webp)")
        for pattern in ("*.pdf", "*.PDF", "*.png", "*.PNG", "*.jpg", "*.jpeg", "*.webp"):
            filt_all.add_pattern(pattern)

        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(filt_all)
        dialog.set_filters(filters)
        dialog.open(self, None, self._on_file_chosen)

    def _on_file_chosen(self, dialog: Gtk.FileDialog, result: Gio.AsyncResult) -> None:
        try:
            gfile = dialog.open_finish(result)
        except Exception:
            return
        if not gfile:
            return
        self._load_file(Path(gfile.get_path()))

    def _load_file(self, path: Path) -> None:
        try:
            self.pil_source = None

            if path.suffix.lower() == ".pdf":
                self.total_pages = pdf_page_count(path)
            else:
                self.pil_source = Image.open(str(path))
                self.total_pages = 1

            self.current_file = path
            self.preview_page_idx = 0
            self.row_file.set_subtitle(f"{path.name} ({self.total_pages} halaman)")
            self._render_preview()
            self._show_toast(f"File dimuat: {path.name}")
        except Exception as exc:
            self._show_toast(f"Gagal membuka file: {exc}")

    def _on_prev_page(self, *_args) -> None:
        if self.preview_page_idx > 0:
            self.preview_page_idx -= 1
            self._render_preview()

    def _on_next_page(self, *_args) -> None:
        if self.preview_page_idx < self.total_pages - 1:
            self.preview_page_idx += 1
            self._render_preview()

    def _build_tspl_header(self) -> bytes:
        lines = [f"SIZE {self.cfg.width_mm} mm,{self.cfg.height_mm} mm"]
        if self.cfg.media_type == 0:
            lines.append(f"GAP {self.cfg.gap_mm} mm,{self.cfg.gap_offset_mm} mm")
        elif self.cfg.media_type == 1:
            lines.append("GAP 0 mm,0 mm")
        else:
            lines.append(f"BLINE {self.cfg.gap_mm} mm,{self.cfg.gap_offset_mm} mm")

        lines.extend([
            f"SPEED {self.cfg.speed}",
            f"DENSITY {self.cfg.density}",
            f"DIRECTION {self.cfg.direction}",
        ])
        return ("\r\n".join(lines) + "\r\n").encode("ascii")

    def _on_print_clicked(self, *_args) -> None:
        if self._is_printing:
            return

        total = max(1, self.total_pages)
        mode = self.row_pages_mode.get_selected()
        try:
            if mode == 0:
                page_indices = list(range(total))
            elif mode == 1:
                page_indices = [self.preview_page_idx]
            else:
                page_indices = parse_page_range(self.row_page_range.get_text(), total)
        except ValueError as exc:
            self._show_toast(str(exc))
            return

        self._sync_widgets_to_config()
        self._cancel_job.clear()
        self._is_printing = True
        self.btn_print.set_sensitive(False)
        self.btn_cancel.set_sensitive(True)
        self.progress_bar.set_fraction(0.0)
        self.progress_bar.set_text("Menyiapkan data TSPL...")

        worker = threading.Thread(
            target=self._print_worker,
            args=(page_indices, self.cfg.copies),
            daemon=True,
        )
        worker.start()

    def _on_cancel_clicked(self, *_args) -> None:
        self._cancel_job.set()
        self.progress_bar.set_text("Membatalkan antrean...")

    def _print_worker(self, page_indices: list[int], copies: int) -> None:
        port = (
            f"{self.cfg.tcp_host}:{self.cfg.tcp_port}"
            if self.cfg.conn_type == "tcp"
            else self.cfg.device_path
        )
        width_px, height_px, width_bytes = self._target_pixels()
        header = self._build_tspl_header()
        total_steps = len(page_indices)

        try:
            with open_printer(self.cfg) as printer:
                for step, idx in enumerate(page_indices, start=1):
                    if self._cancel_job.is_set():
                        GLib.idle_add(self._finish_print, False, "Pencetakan dibatalkan.")
                        return

                    GLib.idle_add(
                        self._update_progress,
                        (step - 1) / total_steps,
                        f"Mengirim halaman {idx + 1} ({step}/{total_steps})...",
                    )

                    src = self._get_source_page_image(idx)
                    bw = self._prepare_monochrome_bitmap(src)
                    raw = bw.tobytes()

                    cmd = (
                        header
                        + b"CLS\r\n"
                        + f"BITMAP 0,0,{width_bytes},{height_px},0,".encode("ascii")
                        + raw
                        + f"\r\nPRINT {copies}\r\n".encode("ascii")
                    )
                    printer.write(cmd)
                    printer.flush()
                    time.sleep(0.15)

            GLib.idle_add(
                self._finish_print,
                True,
                f"Selesai mencetak {total_steps} halaman ({copies} salinan).",
            )
        except PermissionError:
            GLib.idle_add(
                self._finish_print,
                False,
                f"Izin ditolak pada {port}. Jalankan chmod 666 atau cek aturan udev.",
            )
        except FileNotFoundError:
            GLib.idle_add(
                self._finish_print,
                False,
                f"Perangkat {port} tidak ditemukan. Klik 'Bind dan Hubungkan' terlebih dahulu.",
            )
        except Exception as exc:
            GLib.idle_add(self._finish_print, False, f"Gagal mencetak: {exc}")

    def _update_progress(self, fraction: float, text: str) -> None:
        self.progress_bar.set_fraction(fraction)
        self.progress_bar.set_text(text)

    def _finish_print(self, success: bool, message: str) -> None:
        self._is_printing = False
        self.btn_print.set_sensitive(True)
        self.btn_cancel.set_sensitive(False)
        self.progress_bar.set_fraction(1.0 if success else 0.0)
        self.progress_bar.set_text(message)
        self._show_toast(message)
        self._refresh_port_status()

    def _on_test_print(self, *_args) -> None:
        self._sync_widgets_to_config()
        self._cancel_job.clear()
        threading.Thread(
            target=self._print_worker,
            args=([self.preview_page_idx], 1),
            daemon=True,
        ).start()

    def _send_raw_tspl(self, payload: bytes, ok_msg: str) -> None:
        self._sync_widgets_to_config()
        port = (
            f"{self.cfg.tcp_host}:{self.cfg.tcp_port}"
            if self.cfg.conn_type == "tcp"
            else self.cfg.device_path
        )

        def task():
            try:
                with open_printer(self.cfg) as printer:
                    printer.write(payload)
                    printer.flush()
                GLib.idle_add(self._show_toast, ok_msg)
            except Exception as exc:
                GLib.idle_add(self._show_toast, f"Gagal mengirim perintah ke {port}: {exc}")

        threading.Thread(target=task, daemon=True).start()

    def _periodic_status_check(self) -> bool:
        self._refresh_port_status()
        return True

    def _refresh_port_status(self) -> None:
        if self.cfg.conn_type == "tcp":
            host, port = self.cfg.tcp_host, self.cfg.tcp_port
            try:
                with socket.create_connection((host, port), timeout=1):
                    ok = True
            except OSError:
                ok = False
            endpoint = f"{host}:{port}"
            self.status_badge.set_text(
                f"● Terhubung ({endpoint})" if ok else f"○ Terputus ({endpoint})"
            )
            self.status_badge.remove_css_class("error")
            self.status_badge.remove_css_class("warning")
            self.status_badge.add_css_class("success" if ok else "error")
            self.row_port_status.set_subtitle(
                f"TCP {'siap' if ok else 'tidak dapat dihubungi'} di {endpoint}"
            )
            return

        port = self.cfg.device_path
        if os.path.exists(port):
            if os.access(port, os.W_OK):
                self.status_badge.set_text(f"● Terhubung ({port})")
                self.status_badge.remove_css_class("error")
                self.status_badge.remove_css_class("warning")
                self.status_badge.add_css_class("success")
                self.row_port_status.set_subtitle(f"Siap menerima data TSPL pada {port}")
            else:
                self.status_badge.set_text(f"▲ Tanpa Izin ({port})")
                self.status_badge.remove_css_class("success")
                self.status_badge.add_css_class("warning")
                self.row_port_status.set_subtitle(
                    f"{port} ada, tetapi tidak memiliki izin tulis (periksa grup uucp/udev)"
                )
        else:
            self.status_badge.set_text("○ Terputus")
            self.status_badge.remove_css_class("success")
            self.status_badge.remove_css_class("warning")
            self.status_badge.add_css_class("error")
            self.row_port_status.set_subtitle(
                f"Perangkat {port} belum terikat (klik 'Bind dan Hubungkan')"
            )

    def _on_scan_ports(self, *_args) -> None:
        candidates = (
            glob.glob("/dev/rfcomm*")
            + glob.glob("/dev/usb/lp*")
            + glob.glob("/dev/ttyUSB*")
            + glob.glob("/dev/ttyACM*")
        )
        if candidates:
            chosen = sorted(candidates)[0]
            self.row_dev_path.set_text(chosen)
            self._sync_widgets_to_config()
            self._refresh_port_status()
            self._show_toast(f"Port ditemukan: {', '.join(candidates)}")
        else:
            self._show_toast("Tidak ada port serial/rfcomm aktif yang ditemukan.")

    def _on_scan_bluetooth(self, *_args) -> None:
        def task():
            try:
                devices = scan_bluetooth_devices()
            except Exception as exc:
                GLib.idle_add(self._show_toast, f"Scan Bluetooth gagal: {exc}")
                return
            GLib.idle_add(self._show_bluetooth_dialog, devices)

        self._show_toast("Memindai perangkat Bluetooth...")
        threading.Thread(target=task, daemon=True).start()

    def _show_bluetooth_dialog(self, devices: list[tuple[str, str]]) -> None:
        if not devices:
            self._show_toast("Tidak ada perangkat Bluetooth ditemukan.")
            return
        dialog = Gtk.Dialog(title="Pilih Printer Bluetooth", transient_for=self, modal=True)
        dialog.set_default_size(420, 320)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        lst = Gtk.ListBox()
        lst.add_css_class("boxed-list")
        for mac, name in devices:
            row = Adw.ActionRow(title=name or mac, subtitle=mac)
            btn = Gtk.Button(label="Pilih")
            btn.set_valign(Gtk.Align.CENTER)
            btn.connect("clicked", self._on_device_selected, dialog, mac)
            row.add_suffix(btn)
            lst.append(row)
        scroll.set_child(lst)
        dialog.get_content_area().append(scroll)
        dialog.present()

    def _on_device_selected(self, _btn, dialog, mac: str) -> None:
        dialog.destroy()
        self.row_bt_mac.set_text(mac)
        self._sync_widgets_to_config()
        self._show_toast(f"MAC {mac} dipilih. Mendeteksi channel...")

        def task():
            channel = detect_spp_channel(mac)
            GLib.idle_add(self._finish_device_select, channel)

        threading.Thread(target=task, daemon=True).start()

    def _finish_device_select(self, channel: int | None) -> None:
        if channel:
            self.row_bt_channel.set_value(channel)
        self._sync_widgets_to_config()
        msg = (
            f"Channel SPP {channel} terdeteksi. Klik Bind dan Hubungkan."
            if channel
            else "Channel tidak terdeteksi. Isi manual lalu klik Bind dan Hubungkan."
        )
        self._show_toast(msg)

    def _on_rfcomm_bind(self, *_args) -> None:
        self._sync_widgets_to_config()
        dev_id = str(self.cfg.rfcomm_id)
        mac = self.cfg.bt_mac
        ch = str(self.cfg.bt_channel)

        def run_bind():
            try:
                res = subprocess.run(
                    ["pkexec", "rfcomm", "bind", dev_id, mac, ch],
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                if res.returncode == 0:
                    GLib.idle_add(
                        self._show_toast,
                        f"Berhasil mengikat {mac} ke /dev/rfcomm{dev_id} (Channel {ch})",
                    )
                else:
                    err = res.stderr.strip() or "Perintah dibatalkan atau gagal."
                    GLib.idle_add(self._show_toast, f"RFCOMM Bind gagal: {err}")
            except Exception as exc:
                GLib.idle_add(self._show_toast, f"Error eksekusi rfcomm: {exc}")
            finally:
                GLib.idle_add(self._refresh_port_status)

        threading.Thread(target=run_bind, daemon=True).start()

    def _on_rfcomm_release(self, *_args) -> None:
        self._sync_widgets_to_config()
        dev_id = str(self.cfg.rfcomm_id)

        def run_release():
            try:
                res = subprocess.run(
                    ["pkexec", "rfcomm", "release", dev_id],
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                if res.returncode == 0:
                    GLib.idle_add(self._show_toast, f"/dev/rfcomm{dev_id} dilepaskan.")
                else:
                    err = res.stderr.strip() or "Gagal melepaskan rfcomm."
                    GLib.idle_add(self._show_toast, f"RFCOMM Release gagal: {err}")
            except Exception as exc:
                GLib.idle_add(self._show_toast, f"Error eksekusi rfcomm: {exc}")
            finally:
                GLib.idle_add(self._refresh_port_status)

        threading.Thread(target=run_release, daemon=True).start()

    def _show_toast(self, message: str) -> None:
        toast = Adw.Toast.new(message)
        toast.set_timeout(4)
        self.toast_overlay.add_toast(toast)


class XprinterApp(Adw.Application):
    def __init__(self):
        super().__init__(
            application_id="id.local.XprinterLinux",
            flags=Gio.ApplicationFlags.HANDLES_OPEN,
        )

    def do_activate(self) -> None:
        win = self.props.active_window
        if not win:
            win = XprinterWindow(self)
        win.present()

    def do_open(self, files, n_files, hint) -> None:
        self.do_activate()
        if n_files > 0:
            path = Path(files[0].get_path())
            win = self.props.active_window
            if isinstance(win, XprinterWindow):
                win._load_file(path)


if __name__ == "__main__":
    app = XprinterApp()
    app.run(None)
