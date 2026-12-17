import importlib.util
import os
import socket
import subprocess
import sys
import tempfile
import threading
import types
import unittest
from pathlib import Path

from PIL import Image

SCRIPT = Path(__file__).resolve().parents[1] / "xprinter_manager.py"
HW_TESTS = os.environ.get("XP_LINK_TEST_HARDWARE") == "1"

# Stub the missing PyMuPDF dependency so helpers can be tested without it.
sys.modules.setdefault("fitz", types.ModuleType("fitz"))
spec = importlib.util.spec_from_file_location("xprinter_manager", SCRIPT)
xm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(xm)


def sample_pdf(path: Path) -> None:
    pages = [Image.new("RGB", (200, 100), "white") for _ in range(2)]
    pages[0].save(path, save_all=True, append_images=[pages[1]])


class ImportTest(unittest.TestCase):
    def test_imports_without_pymupdf(self):
        code = (
            "import importlib.util;"
            f"s=importlib.util.spec_from_file_location('x','{SCRIPT}');"
            "m=importlib.util.module_from_spec(s);s.loader.exec_module(m)"
        )
        res = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)


class PdfHelpers(unittest.TestCase):
    def test_pdf_page_count(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "two.pdf"
            sample_pdf(p)
            self.assertEqual(xm.pdf_page_count(p), 2)

    def test_render_pdf_page_returns_gray_image(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "two.pdf"
            sample_pdf(p)
            img = xm.render_pdf_page(p, 2, 203)
            self.assertEqual(img.mode, "L")
            self.assertGreater(img.width, 0)


class BluetoothHelpers(unittest.TestCase):
    def test_parse_device_list(self):
        text = "Device 28:D4:1E:64:D5:9F XP-D4601B\nDevice 11:22:33:44:55:66 Other\n"
        self.assertEqual(
            xm.parse_bluetooth_devices(text),
            [("28:D4:1E:64:D5:9F", "XP-D4601B"), ("11:22:33:44:55:66", "Other")],
        )

    def test_detect_spp_channel(self):
        text = (
            'Service Name: SerialPort\n  "Serial Port" (0x1101)\n'
            '  "RFCOMM" (0x0003)\n    Channel: 3\n'
        )
        self.assertEqual(xm.parse_spp_channel(text), 3)

    def test_detect_spp_channel_missing(self):
        self.assertIsNone(xm.parse_spp_channel("Service Name: Audio\n"))


@unittest.skipUnless(HW_TESTS, "set XP_LINK_TEST_HARDWARE=1 to test real printer")
class HardwareBluetooth(unittest.TestCase):
    def test_scan_bluetooth_devices_reads_paired_printer(self):
        devices = xm.scan_bluetooth_devices()
        self.assertIn(("28:D4:1E:64:D5:9F", "XP-D4601B"), devices)

    def test_detect_spp_channel_reads_printer(self):
        self.assertEqual(xm.detect_spp_channel("28:D4:1E:64:D5:9F"), 1)


class ConnectionHelpers(unittest.TestCase):
    def test_serial_link_writes_bytes(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "fake-serial"
            cfg = xm.PrinterConfig(device_path=str(path))
            with xm.open_printer(cfg) as f:
                f.write(b"CLS\r\n")
            self.assertEqual(path.read_bytes(), b"CLS\r\n")

    def test_tcp_link_writes_bytes(self):
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        port = srv.getsockname()[1]
        got = []

        def serve():
            conn, _ = srv.accept()
            got.append(conn.recv(64))
            conn.close()
            srv.close()

        t = threading.Thread(target=serve, daemon=True)
        t.start()
        cfg = xm.PrinterConfig(conn_type="tcp", tcp_host="127.0.0.1", tcp_port=port)
        with xm.open_printer(cfg) as f:
            f.write(b"PRINT 1\r\n")
        t.join(3)
        self.assertEqual(got, [b"PRINT 1\r\n"])


@unittest.skipUnless(
    os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"),
    "butuh sesi grafis",
)
class GuiSmoke(unittest.TestCase):
    def test_bluetooth_dialog_builds(self):
        app = xm.XprinterApp()
        win = xm.XprinterWindow(app)
        win._show_bluetooth_dialog([("28:D4:1E:64:D5:9F", "XP-D4601B")])


if __name__ == "__main__":
    unittest.main(verbosity=2)
