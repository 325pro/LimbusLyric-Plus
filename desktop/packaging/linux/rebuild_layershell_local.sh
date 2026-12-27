#!/usr/bin/env bash
# Run with bash from a source checkout. No root privileges or pip Qt wheels needed.
set -euo pipefail
desktop="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
target="$HOME/.local/lib/wuxian-lyric"
python=/usr/bin/python3
qt="$("$python" -I -c 'from PySide6.QtCore import qVersion; print(qVersion())')"
build="$(mktemp -d)"
stage=""
cleanup() {
    if [[ -n "$stage" ]]; then rm -f -- "$stage"; fi
    rm -rf -- "$build"
}
trap cleanup EXIT
cmake -S "$desktop/native/wayland_layershell" -B "$build" \
    -DCMAKE_BUILD_TYPE=Release -DWUXIAN_EXPECTED_QT_VERSION="$qt" -DWUXIAN_STRICT_QT_ABI=ON
cmake --build "$build" --parallel
install -d "$target"
stage="$(mktemp "$target/.layershell.XXXXXXXX")"
install -m755 "$build/libwuxian_layershell.so" "$stage"
"$python" -I -B - "$desktop" "$stage" <<'PY'
from pathlib import Path
import sys

sys.path.insert(0, sys.argv[1])
from wuxian_lyric.platform.linux_overlay import probe_layer_shell_library

ok, error = probe_layer_shell_library(Path(sys.argv[2]))
if not ok:
    sys.exit(f"Layer-Shell probe failed, current bridge unchanged: {error}")
PY
mv -fT -- "$stage" "$target/libwuxian_layershell.so"
echo "Installed $target/libwuxian_layershell.so for system Qt $qt. Restart WuxianLyric."
