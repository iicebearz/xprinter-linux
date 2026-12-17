#!/usr/bin/env bash
# Installer untuk Xprinter Linux. Aman dijalankan ulang (idempoten).
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="$HOME/.local/share/xprinter-linux"
APP_FILE="$DATA_DIR/xprinter_manager.py"
DESKTOP_FILE="$HOME/.local/share/applications/xprinter-linux.desktop"
LEGACY_FILE="$HOME/.local/share/applications/xprinter-manager.desktop"
TEMPLATE="$SCRIPT_DIR/xprinter-linux.desktop"

info() { printf '%s\n' "$*"; }
warn() { printf 'WARNING: %s\n' "$*" >&2; }

if [[ "${1:-}" == "--uninstall" ]]; then
    rm -f "$DESKTOP_FILE" "$APP_FILE"
    rmdir "$DATA_DIR" 2>/dev/null || true
    if command -v update-desktop-database >/dev/null 2>&1; then
        update-desktop-database "$HOME/.local/share/applications" >/dev/null 2>&1 || true
    fi
    info "Xprinter Linux dihapus."
    info "Config di ~/.config/xprinter-manager sengaja dibiarkan."
    exit 0
fi

if [[ "${1:-}" != "" ]]; then
    warn "Argumen tidak dikenal: $1"
    info "Pakai: ./install.sh  atau  ./install.sh --uninstall"
    exit 2
fi

missing=()
for cmd in python3 pdfinfo pdftoppm bluetoothctl sdptool rfcomm; do
    command -v "$cmd" >/dev/null 2>&1 || missing+=("$cmd")
done

if ! python3 -c "import gi; gi.require_version('Gtk','4.0'); gi.require_version('Adw','1'); from gi.repository import Adw, Gtk; import PIL" >/dev/null 2>&1; then
    missing+=("python-gtk4-adwaita" "python-pillow")
fi

if (( ${#missing[@]} > 0 )); then
    warn "Dependensi berikut belum terpasang: ${missing[*]}"
    info "Arch / CachyOS: sudo pacman -S python-gobject gtk4 libadwaita python-pillow poppler bluez bluez-utils bluez-deprecated-tools"
    info "Installer tetap melanjutkan; aplikasi mungkin gagal dibuka."
fi

mkdir -p "$DATA_DIR" "$HOME/.local/share/applications"
install -m 755 "$SCRIPT_DIR/xprinter_manager.py" "$APP_FILE"

python3 - "$TEMPLATE" "$DESKTOP_FILE" "$APP_FILE" <<'PY'
import sys
from pathlib import Path
template, target, executable = sys.argv[1:4]
text = Path(template).read_text(encoding="utf-8")
Path(target).write_text(text.replace("__EXEC__", executable), encoding="utf-8")
PY
chmod 644 "$DESKTOP_FILE"

# Hapus launcher lama hanya jika memang menunjuk ke script ini.
if [[ -f "$LEGACY_FILE" ]] && grep -q 'xprinter_manager.py' "$LEGACY_FILE"; then
    rm -f "$LEGACY_FILE"
fi

if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$HOME/.local/share/applications" >/dev/null 2>&1 || true
fi

info "Terpasang: $APP_FILE"
info "Launcher:  $DESKTOP_FILE"
info ""
info "Sebelum mencetak lewat Bluetooth setelah reboot:"
info "  sudo rfcomm bind 0 <MAC> <channel>"
info "Deteksi channel: sdptool browse <MAC>"
info "Jika /dev/rfcomm0 tidak writable:"
info "  echo 'KERNEL==\"rfcomm*\", GROUP=\"uucp\", MODE=\"0666\"' | sudo tee /etc/udev/rules.d/99-rfcomm.rules"
