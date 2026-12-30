#!/usr/bin/env bash
# ==============================================================================
# WuxianLyric (无限歌词) v3.0.0 — Reproducible Linux AppImage Builder
# Target baseline: Ubuntu 22.04 LTS (glibc 2.35) for broad cross-distro support.
#
# Steps:
#   1. Compile libwuxian_layershell.so (strictly required if REQUIRE_LAYERSHELL=1)
#   2. Verify SPlayer JS plugins & freeze Python app via PyInstaller (--onedir)
#   3. Assemble AppDir (AppRun, .desktop, icon, bundled libwuxian_layershell.so)
#   4. Package WuxianLyric-v<VERSION>-<ARCH>.AppImage + .sha256 via verified appimagetool
#
# Environment variables:
#   APPIMAGE_VARIANT=<name>   Optional variant tag (e.g. "wayland" -> WuxianLyric-v<VER>-wayland-<ARCH>.AppImage)
#   REQUIRE_LAYERSHELL=1      Fail build immediately if native layer-shell bridge or Qt6 plugins are missing
#   BUNDLE_SYSTEM_QT6=auto    Use 1 to bundle system Qt explicitly, or 0 to verify the frozen Qt as-is
#   APPIMAGETOOL_BIN=<path>   Use an explicit pre-installed appimagetool binary
#   DOWNLOAD_APPIMAGETOOL=1   Download pinned appimagetool release & verify SHA-256
#   APPIMAGETOOL_VERSION      Pinned appimagetool release tag (default: 1.9.1)
#   APPIMAGETOOL_SHA256       Expected 64-hex SHA-256 for downloaded appimagetool
# ==============================================================================

set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
DESKTOP_DIR="$(cd -- "${SCRIPT_DIR}/../.." && pwd)"
REPO_ROOT="$(cd -- "${DESKTOP_DIR}/.." && pwd)"
NATIVE_DIR="${DESKTOP_DIR}/native/wayland_layershell"
PLATFORM_DIR="${DESKTOP_DIR}/wuxian_lyric/platform"
PYTHON_BIN="${PYTHON_BIN:-python3}"
ARCH="${ARCH:-$(uname -m)}"
REQUIRE_LAYERSHELL="${REQUIRE_LAYERSHELL:-0}"
BUNDLE_SYSTEM_QT6="${BUNDLE_SYSTEM_QT6:-auto}"
APPIMAGE_VARIANT="${APPIMAGE_VARIANT:-}"

# Pinned official AppImage/appimagetool release (never unpinned 'continuous'!)
APPIMAGETOOL_VERSION="${APPIMAGETOOL_VERSION:-1.9.1}"
APPIMAGETOOL_URL="${APPIMAGETOOL_URL:-https://github.com/AppImage/appimagetool/releases/download/${APPIMAGETOOL_VERSION}/appimagetool-${ARCH}.AppImage}"
USER_PROVIDED_TOOL_SHA256="${APPIMAGETOOL_SHA256:-}"
if [[ -z "${APPIMAGETOOL_SHA256:-}" ]]; then
    if [[ "${APPIMAGETOOL_VERSION}" == "1.9.1" && "${ARCH}" == "x86_64" ]]; then
        APPIMAGETOOL_SHA256="ed4ce84f0d9caff66f50bcca6ff6f35aae54ce8135408b3fa33abfc3cb384eb0"
    else
        APPIMAGETOOL_SHA256=""
    fi
fi

VERSION="${APP_VERSION:-$("${PYTHON_BIN}" -c "
import pathlib, re
text = pathlib.Path('${DESKTOP_DIR}/wuxian_lyric/version.py').read_text(encoding='utf-8')
m = re.search(r'^APP_VERSION\s*=\s*[\"\x27]([^\"\x27]+)[\"\x27]', text, re.M)
print(m.group(1) if m else '3.0.0')
")}"

BUILD_ROOT="${BUILD_ROOT:-${DESKTOP_DIR}/build/linux_appimage}"
DIST_DIR="${DIST_DIR:-${DESKTOP_DIR}/dist}"
APPDIR="${BUILD_ROOT}/AppDir"
if [[ -n "${APPIMAGE_VARIANT}" ]]; then
    APPIMAGE_NAME="WuxianLyric-v${VERSION}-${APPIMAGE_VARIANT}-${ARCH}.AppImage"
else
    APPIMAGE_NAME="WuxianLyric-v${VERSION}-${ARCH}.AppImage"
fi
APPIMAGE_OUT="${DIST_DIR}/${APPIMAGE_NAME}"
LAYERSHELL_SO_TARGET="${PLATFORM_DIR}/libwuxian_layershell.so"

echo "==> Building WuxianLyric v${VERSION} (${ARCH}${APPIMAGE_VARIANT:+, variant=${APPIMAGE_VARIANT}}) AppImage"
echo "    DESKTOP_DIR        = ${DESKTOP_DIR}"
echo "    BUILD_ROOT         = ${BUILD_ROOT}"
echo "    APPIMAGE           = ${APPIMAGE_OUT}"
echo "    APPIMAGE_VARIANT   = ${APPIMAGE_VARIANT:-universal}"
echo "    REQUIRE_LAYERSHELL = ${REQUIRE_LAYERSHELL}"

mkdir -p "${BUILD_ROOT}" "${DIST_DIR}"

# ------------------------------------------------------------------------------
# 0. Pre-flight: Verify Qt6 / PySide6 versions & required SPlayer JS plugins
# ------------------------------------------------------------------------------
PYSIDE_QT_RUNTIME_VER="$("${PYTHON_BIN}" -c "from PySide6.QtCore import qVersion; print(qVersion())" 2>/dev/null || true)"
PYSIDE_PKG_VER="$("${PYTHON_BIN}" -c "import PySide6; print(PySide6.__version__)" 2>/dev/null || echo "unknown")"
SYS_QT_VER="$(pkg-config --modversion Qt6Gui 2>/dev/null || qmake6 -query QT_VERSION 2>/dev/null || echo "not-detected")"
if [[ -z "${WUXIAN_STRICT_QT_ABI:-}" ]]; then
    if [[ "${REQUIRE_LAYERSHELL}" == "1" ]]; then
        WUXIAN_STRICT_QT_ABI="ON"
    else
        WUXIAN_STRICT_QT_ABI="OFF"
    fi
fi
echo "    PySide6 runtime    = ${PYSIDE_PKG_VER} (Qt ${PYSIDE_QT_RUNTIME_VER:-unknown})"
echo "    System Qt6 dev     = ${SYS_QT_VER}"
echo "    Strict Qt6 ABI     = ${WUXIAN_STRICT_QT_ABI}"

# Probe system CMake package configs for genuine Qt6 LayerShellQt (>= 6.0).
# Explicitly rejects Qt5 LayerShellQt (e.g., Ubuntu 22.04/24.04 liblayershellqtinterface5).
detect_layershell_qt6_status() {
    "${PYTHON_BIN}" - <<'PY'
import os, pathlib, re

search_roots = [
    pathlib.Path("/usr/lib64/cmake"),
    pathlib.Path("/usr/lib/cmake"),
    pathlib.Path("/usr/lib/x86_64-linux-gnu/cmake"),
    pathlib.Path("/usr/lib/aarch64-linux-gnu/cmake"),
    pathlib.Path("/usr/local/lib64/cmake"),
    pathlib.Path("/usr/local/lib/cmake"),
    pathlib.Path("/usr/share/cmake"),
]
for prefix in os.environ.get("CMAKE_PREFIX_PATH", "").split(":"):
    if prefix.strip():
        p = pathlib.Path(prefix.strip())
        search_roots.extend([p / "lib64" / "cmake", p / "lib" / "cmake", p / "share" / "cmake"])

found_qt5 = None
for root in search_roots:
    if not root.is_dir():
        continue
    for folder in ("LayerShellQt", "LayerShellQt6"):
        cfg_dir = root / folder
        if not cfg_dir.is_dir():
            continue
        ver_file = cfg_dir / f"{folder}ConfigVersion.cmake"
        cfg_file = cfg_dir / f"{folder}Config.cmake"
        tgt_file = cfg_dir / f"{folder}Targets.cmake"
        combined_text = ""
        for f in (cfg_file, tgt_file):
            if f.is_file():
                combined_text += "\n" + f.read_text(encoding="utf-8", errors="ignore")
        version = ""
        if ver_file.is_file():
            m = re.search(r'set\s*\(\s*PACKAGE_VERSION\s+"?([0-9]+(?:\.[0-9]+)*)"?\s*\)', ver_file.read_text(encoding="utf-8", errors="ignore"))
            if m:
                version = m.group(1)
        major = int(version.split(".")[0]) if version and version[0].isdigit() else 0
        has_qt5_ref = bool(re.search(r'Qt5::|libLayerShellQtInterface\.so\.5|\bQt5Gui\b', combined_text))
        if major >= 6 and not has_qt5_ref:
            print(f"QT6|{version}|{cfg_dir}")
            raise SystemExit(0)
        if version or has_qt5_ref:
            found_qt5 = f"{version or 'unknown'} ({cfg_dir})"

if found_qt5:
    print(f"QT5_ONLY|{found_qt5}")
else:
    print("MISSING|")
PY
}

LAYERSHELL_PROBE="$(detect_layershell_qt6_status || echo "MISSING|")"
LAYERSHELL_KIND="${LAYERSHELL_PROBE%%|*}"
LAYERSHELL_DETAIL="${LAYERSHELL_PROBE#*|}"
echo "    LayerShellQt probe = ${LAYERSHELL_KIND} ${LAYERSHELL_DETAIL}"

SPLAYER_PLUGIN_DIR=""
for candidate in \
    "${DESKTOP_DIR}/splayer_plugin" \
    "${REPO_ROOT}/splayer_plugin" \
    "${REPO_ROOT}/pc-extension/plugins"; do
    if [[ -s "${candidate}/limbus-lyric-bridge.js" && -s "${candidate}/limbus-ai-assistant.js" ]]; then
        SPLAYER_PLUGIN_DIR="${candidate}"
        break
    fi
done

if [[ -z "${SPLAYER_PLUGIN_DIR}" ]]; then
    echo "[ERROR] Missing required SPlayer JS plugins (limbus-lyric-bridge.js, limbus-ai-assistant.js)." >&2
    echo "        Searched: ${DESKTOP_DIR}/splayer_plugin, ${REPO_ROOT}/splayer_plugin, ${REPO_ROOT}/pc-extension/plugins" >&2
    exit 1
fi
echo "    SPlayer JS source  = ${SPLAYER_PLUGIN_DIR}"

ASSETS_DIR="${DESKTOP_DIR}/wuxian_lyric/assets"
for art_name in default_cover.jpg app_logo_256.png xiaofen.ico; do
    if [[ ! -s "${ASSETS_DIR}/${art_name}" ]]; then
        echo "[ERROR] Missing required original artwork asset: ${ASSETS_DIR}/${art_name}" >&2
        exit 1
    fi
done
echo "    Artwork assets     = ${ASSETS_DIR} (default_cover.jpg, app_logo_256.png, xiaofen.ico)"

# ------------------------------------------------------------------------------
# 1. Build native Wayland layer-shell shared library (fatal if REQUIRE_LAYERSHELL=1)
# ------------------------------------------------------------------------------
BUILT_LAYERSHELL=""
fail_or_warn_layershell() {
    local msg="$1"
    if [[ "${REQUIRE_LAYERSHELL}" == "1" ]]; then
        echo "[ERROR] REQUIRE_LAYERSHELL=1: ${msg}" >&2
        exit 1
    else
        echo "    [WARN] ${msg}"
    fi
}

if [[ "${LAYERSHELL_KIND}" == "QT5_ONLY" ]]; then
    fail_or_warn_layershell "Detected Qt5 LayerShellQt (${LAYERSHELL_DETAIL}), NOT Qt6 LayerShellQt (>= 6.0)! Refusing to link Qt5 LayerShellQt into a Qt6/PySide6 bridge."
elif [[ "${LAYERSHELL_KIND}" == "MISSING" ]]; then
    if [[ -f "${LAYERSHELL_SO_TARGET}" && "${REQUIRE_LAYERSHELL}" != "1" ]]; then
        BUILT_LAYERSHELL="${LAYERSHELL_SO_TARGET}"
        echo "==> [1/4] Reusing prebuilt ${BUILT_LAYERSHELL}"
    else
        fail_or_warn_layershell "Qt6 LayerShellQt (>= 6.0) development package not found; building X11/standard-Wayland fallback bundle."
    fi
elif [[ -f "${NATIVE_DIR}/CMakeLists.txt" ]] && command -v cmake >/dev/null 2>&1 && command -v g++ >/dev/null 2>&1; then
    echo "==> [1/4] Configuring & building libwuxian_layershell.so (Qt6 LayerShellQt ${LAYERSHELL_DETAIL})..."
    CMAKE_BUILD="${BUILD_ROOT}/layershell_build"
    rm -rf "${CMAKE_BUILD}"
    mkdir -p "${CMAKE_BUILD}"
    CMAKE_ARGS=(
        -S "${NATIVE_DIR}"
        -B "${CMAKE_BUILD}"
        -DCMAKE_BUILD_TYPE=Release
        "-DWUXIAN_STRICT_QT_ABI=${WUXIAN_STRICT_QT_ABI}"
    )
    if [[ -n "${PYSIDE_QT_RUNTIME_VER}" ]]; then
        CMAKE_ARGS+=("-DWUXIAN_EXPECTED_QT_VERSION=${PYSIDE_QT_RUNTIME_VER}")
    fi
    if cmake "${CMAKE_ARGS[@]}"; then
        JOBS="$(nproc 2>/dev/null || echo 2)"
        if cmake --build "${CMAKE_BUILD}" --parallel "${JOBS}"; then
            CANDIDATE="$(find "${CMAKE_BUILD}" -maxdepth 3 \( -name 'libwuxian_layershell.so' -o -name 'libwuxian_layershell.so.*' \) \( -type f -o -type l \) | sort | head -n 1 || true)"
            if [[ -n "${CANDIDATE}" && -e "${CANDIDATE}" ]]; then
                mkdir -p "${PLATFORM_DIR}"
                cp -fL "${CANDIDATE}" "${LAYERSHELL_SO_TARGET}"
                BUILT_LAYERSHELL="${LAYERSHELL_SO_TARGET}"
                echo "    [OK] Compiled ${BUILT_LAYERSHELL}"
            else
                fail_or_warn_layershell "CMake build succeeded but libwuxian_layershell.so was not found in ${CMAKE_BUILD}."
            fi
        else
            fail_or_warn_layershell "Native layer-shell C++ compilation failed."
        fi
    else
        fail_or_warn_layershell "CMake configuration failed (Qt6 / LayerShellQt6 dev headers missing or Qt6 ABI mismatch)."
    fi
elif [[ -f "${LAYERSHELL_SO_TARGET}" ]]; then
    BUILT_LAYERSHELL="${LAYERSHELL_SO_TARGET}"
    echo "==> [1/4] Reusing prebuilt ${BUILT_LAYERSHELL}"
else
    fail_or_warn_layershell "Native layer-shell build skipped (cmake/g++ or CMakeLists.txt not present)."
fi

# ------------------------------------------------------------------------------
# 2. Freeze WuxianLyric via PyInstaller (--onedir)
# ------------------------------------------------------------------------------
echo "==> [2/4] Freezing WuxianLyric with PyInstaller (--onedir)..."
PYI_ENTRY="${BUILD_ROOT}/_pyinstaller_entry.py"
cat > "${PYI_ENTRY}" <<'PY'
import sys
from wuxian_lyric.app import main

if __name__ == "__main__":
    sys.exit(main() or 0)
PY

PYI_DIST="${BUILD_ROOT}/pyi_dist"
PYI_WORK="${BUILD_ROOT}/pyi_work"
rm -rf "${PYI_DIST}" "${PYI_WORK}"

PYI_ARGS=(
    --noconfirm
    --clean
    --onedir
    --windowed
    --name wuxian-lyric
    --paths "${DESKTOP_DIR}"
    --distpath "${PYI_DIST}"
    --workpath "${PYI_WORK}"
    --specpath "${BUILD_ROOT}"
    --collect-submodules wuxian_lyric
    --hidden-import jeepney
    --hidden-import jeepney.io.blocking
    --hidden-import PySide6.QtSvg
    --hidden-import PySide6.QtNetwork
    --hidden-import PySide6.QtOpenGL
    --hidden-import PySide6.QtOpenGLWidgets
    --hidden-import requests
    --hidden-import difflib
    --hidden-import concurrent.futures
    --hidden-import wuxian_lyric.plugins.qt_compat
    --add-data "${SPLAYER_PLUGIN_DIR}/limbus-lyric-bridge.js:splayer_plugin"
    --add-data "${SPLAYER_PLUGIN_DIR}/limbus-ai-assistant.js:splayer_plugin"
    --add-data "${DESKTOP_DIR}/web_companion:web_companion"
    --add-data "${ASSETS_DIR}/default_cover.jpg:wuxian_lyric/assets"
    --add-data "${ASSETS_DIR}/app_logo_256.png:wuxian_lyric/assets"
    --add-data "${ASSETS_DIR}/xiaofen.ico:wuxian_lyric/assets"
    --exclude-module PyQt5
    --exclude-module PyQt6
    --exclude-module tkinter
    --exclude-module winsdk
)

if [[ -n "${BUILT_LAYERSHELL}" && -f "${BUILT_LAYERSHELL}" ]]; then
    PYI_ARGS+=(--add-binary "${BUILT_LAYERSHELL}:wuxian_lyric/platform")
fi

"${PYTHON_BIN}" -m PyInstaller "${PYI_ARGS[@]}" "${PYI_ENTRY}"

# ------------------------------------------------------------------------------
# 3. Assemble AppDir
# ------------------------------------------------------------------------------
echo "==> [3/4] Assembling AppDir..."
rm -rf "${APPDIR}"
mkdir -p \
    "${APPDIR}/usr/bin" \
    "${APPDIR}/usr/lib/wuxian-lyric" \
    "${APPDIR}/usr/share/applications" \
    "${APPDIR}/usr/share/icons/hicolor/256x256/apps" \
    "${APPDIR}/usr/share/icons/hicolor/scalable/apps" \
    "${APPDIR}/usr/share/metainfo"

cp -a "${PYI_DIST}/wuxian-lyric/." "${APPDIR}/usr/lib/wuxian-lyric/"

# Post-freeze assertion: SPlayer JS plugins MUST exist inside frozen AppDir!
FROZEN_SP_DIR=""
for sp_dir in \
    "${APPDIR}/usr/lib/wuxian-lyric/_internal/splayer_plugin" \
    "${APPDIR}/usr/lib/wuxian-lyric/splayer_plugin"; do
    if [[ -s "${sp_dir}/limbus-lyric-bridge.js" && -s "${sp_dir}/limbus-ai-assistant.js" ]]; then
        FROZEN_SP_DIR="${sp_dir}"
        break
    fi
done
if [[ -z "${FROZEN_SP_DIR}" ]]; then
    echo "[ERROR] Frozen AppDir is missing splayer_plugin/limbus-lyric-bridge.js or limbus-ai-assistant.js!" >&2
    exit 1
fi
echo "    [OK] Verified bundled SPlayer plugins in ${FROZEN_SP_DIR}"

# Post-freeze assertion: Original Octagram artwork assets MUST exist inside frozen AppDir!
FROZEN_ART_DIR=""
for art_dir in \
    "${APPDIR}/usr/lib/wuxian-lyric/_internal/wuxian_lyric/assets" \
    "${APPDIR}/usr/lib/wuxian-lyric/wuxian_lyric/assets"; do
    if [[ -s "${art_dir}/default_cover.jpg" && -s "${art_dir}/app_logo_256.png" && -s "${art_dir}/xiaofen.ico" ]]; then
        FROZEN_ART_DIR="${art_dir}"
        break
    fi
done
if [[ -z "${FROZEN_ART_DIR}" ]]; then
    echo "[ERROR] Frozen AppDir is missing bundled wuxian_lyric/assets/ artwork files!" >&2
    exit 1
fi
echo "    [OK] Verified bundled artwork assets in ${FROZEN_ART_DIR}"

if [[ -n "${BUILT_LAYERSHELL}" && -f "${BUILT_LAYERSHELL}" ]]; then
    cp -fL "${BUILT_LAYERSHELL}" "${APPDIR}/usr/lib/libwuxian_layershell.so"
    ln -sf "libwuxian_layershell.so" "${APPDIR}/usr/lib/libwuxian_layershell.so.1"

    # Bundle libLayerShellQtInterface.so.6 so the native Wayland AppImage is self-contained
    LAYERSHELL_IFACE_SO=""
    if command -v ldd >/dev/null 2>&1; then
        LAYERSHELL_IFACE_SO="$(ldd "${BUILT_LAYERSHELL}" 2>/dev/null | awk '/libLayerShellQtInterface\.so\.6/ && /=>/ && $3 != "not" {print $3; exit}' || true)"
    fi
    if [[ -z "${LAYERSHELL_IFACE_SO}" || ! -e "${LAYERSHELL_IFACE_SO}" ]]; then
        for candidate in \
            /usr/lib64/libLayerShellQtInterface.so.6 \
            /usr/lib/x86_64-linux-gnu/libLayerShellQtInterface.so.6 \
            /usr/lib/aarch64-linux-gnu/libLayerShellQtInterface.so.6 \
            /usr/lib/libLayerShellQtInterface.so.6 \
            /usr/local/lib64/libLayerShellQtInterface.so.6 \
            /usr/local/lib/libLayerShellQtInterface.so.6; do
            if [[ -e "${candidate}" ]]; then
                LAYERSHELL_IFACE_SO="${candidate}"
                break
            fi
        done
    fi
    if [[ -n "${LAYERSHELL_IFACE_SO}" && -e "${LAYERSHELL_IFACE_SO}" ]]; then
        cp -fL "${LAYERSHELL_IFACE_SO}" "${APPDIR}/usr/lib/libLayerShellQtInterface.so.6"
        echo "    [OK] Bundled libLayerShellQtInterface.so.6 from ${LAYERSHELL_IFACE_SO}"
    else
        echo "    [WARN] libLayerShellQtInterface.so.6 not found on host."
    fi

    # Bundle Qt6's wayland-shell-integration/liblayer-shell.so plugin
    QT6_PLUGINS_QUERY="$(qmake6 -query QT_INSTALL_PLUGINS 2>/dev/null || qmake-qt6 -query QT_INSTALL_PLUGINS 2>/dev/null || true)"
    LS_QT_PLUGIN=""
    for plugin_root in \
        "${QT6_PLUGINS_QUERY}" \
        /usr/lib64/qt6/plugins \
        /usr/lib/x86_64-linux-gnu/qt6/plugins \
        /usr/lib/aarch64-linux-gnu/qt6/plugins \
        /usr/lib/qt6/plugins \
        /usr/local/lib64/qt6/plugins \
        /usr/local/lib/qt6/plugins; do
        if [[ -n "${plugin_root}" && -s "${plugin_root}/wayland-shell-integration/liblayer-shell.so" ]]; then
            LS_QT_PLUGIN="${plugin_root}/wayland-shell-integration/liblayer-shell.so"
            break
        fi
    done
    if [[ -n "${LS_QT_PLUGIN}" && -s "${LS_QT_PLUGIN}" ]]; then
        mkdir -p "${APPDIR}/usr/lib/qt6/plugins/wayland-shell-integration"
        cp -fL "${LS_QT_PLUGIN}" "${APPDIR}/usr/lib/qt6/plugins/wayland-shell-integration/liblayer-shell.so"
        echo "    [OK] Bundled Qt6 plugin wayland-shell-integration/liblayer-shell.so from ${LS_QT_PLUGIN}"
        PYSIDE_PLUGINS_DIR="${APPDIR}/usr/lib/wuxian-lyric/_internal/PySide6/Qt/plugins"
        if [[ -d "${PYSIDE_PLUGINS_DIR}" ]]; then
            mkdir -p "${PYSIDE_PLUGINS_DIR}/wayland-shell-integration"
            cp -fL "${LS_QT_PLUGIN}" "${PYSIDE_PLUGINS_DIR}/wayland-shell-integration/liblayer-shell.so"
            echo "    [OK] Mirrored liblayer-shell.so into PySide6 Qt plugins dir"
        fi
    else
        echo "    [WARN] Qt6 plugin wayland-shell-integration/liblayer-shell.so not found on host."
    fi
fi

# Strict verification when REQUIRE_LAYERSHELL=1: all 3 native Wayland components MUST be bundled!
if [[ "${REQUIRE_LAYERSHELL}" == "1" ]]; then
    for req_file in \
        "${APPDIR}/usr/lib/libwuxian_layershell.so" \
        "${APPDIR}/usr/lib/libLayerShellQtInterface.so.6" \
        "${APPDIR}/usr/lib/qt6/plugins/wayland-shell-integration/liblayer-shell.so"; do
        if [[ ! -s "${req_file}" ]]; then
            echo "[ERROR] REQUIRE_LAYERSHELL=1: required native Wayland component missing from AppDir: ${req_file}" >&2
            exit 1
        fi
    done
    echo "    [OK] Verified all 3 native Wayland layer-shell components in AppDir"
fi

# PyInstaller prepends _internal to LD_LIBRARY_PATH and sets its own Qt plugin path.
# Stage exactly one Qt runtime, then validate the ELF providers from the payload alone.
LC_ALL=C "${PYTHON_BIN}" - "${APPDIR}/usr/lib" "${BUNDLE_SYSTEM_QT6}" "${REQUIRE_LAYERSHELL}" \
    "${LAYERSHELL_IFACE_SO:-}" "${LS_QT_PLUGIN:-}" <<'PY'
import os
import re
import shutil
import subprocess
import sys
from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QLibraryInfo

root = Path(sys.argv[1]).resolve()
mode, strict, iface, plugin = sys.argv[2:]
strict = strict == "1"
internal = root / "wuxian-lyric/_internal"
plugins = root / "qt6/plugins"
targets = [root / "libwuxian_layershell.so", root / "libLayerShellQtInterface.so.6",
           plugins / "wayland-shell-integration/liblayer-shell.so"]
if mode not in {"auto", "0", "1"}:
    sys.exit("BUNDLE_SYSTEM_QT6 must be auto, 0 or 1")


def readelf(path, flag):
    return subprocess.check_output(["readelf", "-W", flag, path], text=True, errors="replace")


def needed(path):
    return re.findall(r"\(NEEDED\).*?\[([^\]]+)\]", readelf(path, "-d"))


qt_lib = Path(QLibraryInfo.path(QLibraryInfo.LibraryPath.LibrariesPath)).resolve()
system_qt = qt_lib.is_relative_to("/usr") and "PySide6" not in qt_lib.parts
bundle = mode == "1" or (mode == "auto" and strict and (
    system_qt or any(re.search(r"Qt_6\.\d+_PRIVATE_API", readelf(obj, "-V")) for obj in targets)
))
# Host Mesa/LLVM and the display server must resolve a consistent system ABI.
# Match XCB transport libraries by exact stem, retaining cursor/ICCCM and other helpers.
host = re.compile(
    r"^(?:ld-linux|lib(?:GL|EGL|OpenGL|GLES|glapi|gbm|drm|vulkan|wayland-)"
    r"|lib(?:c|m|dl|rt|pthread|resolv|util|anl|nss_\w+|stdc\+\+|gcc_s"
    r"|X11(?:-xcb)?|xcb(?:-glx|-dri2|-dri3|-present|-sync)?|xshmfence"
    r"|expat|zstd|dbus-1|fontconfig|freetype|(?:glib|gobject|gio|gmodule|gthread)-2\.0)\.so)"
)
if bundle:
    source_lib = Path(iface).resolve().parent if iface else qt_lib
    source_plugins = (Path(plugin).parent.parent if plugin else
                      Path(QLibraryInfo.path(QLibraryInfo.LibraryPath.PluginsPath)))
    if not (source_lib / "libQt6Core.so.6").is_file() or "PySide6" in source_lib.parts:
        sys.exit(f"System Qt6 not found alongside LayerShellQt: {source_lib}")
    print(f"==> Bundling system Qt6 from {source_lib} and {source_plugins}")
    libraries = sorted(source_lib.glob("libQt6*.so.6"))
    for lib in libraries:
        shutil.copy2(lib, root / lib.name)
    for group in ("platforms", "wayland-shell-integration", "wayland-graphics-integration-client",
                  "wayland-decoration-client", "imageformats", "iconengines", "xcbglintegrations"):
        if (source_plugins / group).is_dir():
            shutil.copytree(source_plugins / group, plugins / group, dirs_exist_ok=True)
    if strict and (not (plugins / "platforms/libqxcb.so").is_file()
                   or not list(plugins.glob("platforms/libqwayland*.so"))):
        sys.exit("Both Wayland and xcb QPA plugins are required")

    # Ship direct dependencies, leaving libc, graphics/display and desktop services to the host.
    copied = set()
    for obj in libraries + list(plugins.rglob("*.so")) + targets[:2]:
        if not obj.is_file():
            continue
        direct = {name for name in needed(obj) if name.startswith("lib") and "/" not in name
                  and not host.match(name) and not name.startswith("libQt6") and name not in copied}
        if not direct:
            continue
        output = subprocess.check_output(["ldd", obj], text=True, errors="replace")
        resolved = dict(re.findall(r"^\s*(\S+) => (/\S+)", output, re.M))
        for name in direct:
            if name not in resolved:
                sys.exit(f"Cannot resolve {name} needed by {obj}")
            if not (root / name).exists():
                shutil.copy2(resolved[name], root / name)
            copied.add(name)

    # Never let a collected wheel Qt or an older plugin tree shadow the selected runtime.
    for path in internal.rglob("*.so*"):
        if path.name.startswith(("libQt6", "libLayerShellQtInterface.so")) or path.name in copied:
            if path.is_file() or path.is_symlink():
                path.unlink()
    for prefix in ("Qt", "Qt6"):
        dest = internal / "PySide6" / prefix / "plugins"
        if dest.is_symlink():
            dest.unlink()
        elif dest.is_dir():
            shutil.rmtree(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.symlink_to(os.path.relpath(plugins, dest.parent), target_is_directory=True)

# Both variants: usr/lib includes PyInstaller's wuxian-lyric/_internal tree.
for path in root.rglob("*.so*"):
    if host.match(path.name) and (path.is_file() or path.is_symlink()):
        path.unlink()

if not strict:
    sys.exit(0)

# Never use ldd or the build host as a provider for this check. A version *need*
# in another DSO is not a version definition, even if readelf prints the same tag.
search = (internal, root, internal / "PySide6/Qt/lib")


@lru_cache(None)
def provider(name):
    for directory in search:
        path = directory / name
        if path.is_file() or path.is_symlink():
            if not path.resolve().is_relative_to(root):
                sys.exit(f"Qt provider outside AppDir: {path}")
            definitions = readelf(path, "-V").partition("Version definition section")[2]
            definitions = definitions.partition("Version needs section")[0]
            return path, set(re.findall(r"\bName: (\S+)", definitions))
    sys.exit(f"Missing bundled Qt dependency: {name}")


def check_object(obj):
    if not obj.resolve().is_relative_to(root):
        sys.exit(f"ELF outside AppDir: {obj}")
    for name in needed(obj):
        soname = Path(name).name
        if soname.startswith("libQt5"):
            sys.exit(f"Qt5 dependency in {obj}: {name}")
        if soname.startswith("libQt6"):
            if "/" in name:
                sys.exit(f"Non-relocatable Qt dependency in {obj}: {name}")
            provider(name)
    needs = readelf(obj, "-V").partition("Version needs section")[2]
    current = ""
    for line in needs.splitlines():
        file = re.search(r"\bFile: (\S+)", line)
        if file:
            current = file.group(1)
        tag = re.search(r"\bName: (Qt_6\S*)", line)
        if tag and current.startswith("libQt6"):
            lib, versions = provider(current)
            if tag.group(1) not in versions:
                sys.exit(f"{obj}: {lib} does not define required {tag.group(1)}")


objects = targets + list(plugins.rglob("*.so")) + list(root.glob("libQt6*.so.6"))
objects.extend((internal / "PySide6").glob("Qt*.so"))
for obj in dict.fromkeys(objects):
    check_object(obj)
print("    [OK] AppDir supplies Qt6 dependencies and Qt private API versions")
PY

# Launcher script inside usr/bin
cat > "${APPDIR}/usr/bin/wuxian-lyric" <<'SH'
#!/usr/bin/env bash
set -euo pipefail
SELF_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
APP_ROOT="$(cd -- "${SELF_DIR}/../.." && pwd)"
exec "${APP_ROOT}/AppRun" "$@"
SH
chmod 0755 "${APPDIR}/usr/bin/wuxian-lyric"

# Install .desktop file at AppDir root & usr/share/applications
sed "s/^X-AppImage-Version=.*/X-AppImage-Version=${VERSION}/" \
    "${SCRIPT_DIR}/wuxianlyric.desktop" > "${APPDIR}/wuxianlyric.desktop"
cp -f "${APPDIR}/wuxianlyric.desktop" "${APPDIR}/usr/share/applications/wuxianlyric.desktop"

# Install icon (prefer bundled original Octagram app_logo_256.png, with crisp SVG fallback)
PNG_ICON_SRC=""
for candidate in \
    "${ASSETS_DIR}/app_logo_256.png" \
    "${DESKTOP_DIR}/assets/wuxianlyric.png" \
    "${DESKTOP_DIR}/assets/icon.png" \
    "${REPO_ROOT}/web-portal/app_logo_256.png"; do
    if [[ -f "${candidate}" ]]; then
        PNG_ICON_SRC="${candidate}"
        break
    fi
done

if [[ -n "${PNG_ICON_SRC}" ]]; then
    cp -f "${PNG_ICON_SRC}" "${APPDIR}/wuxianlyric.png"
    cp -f "${PNG_ICON_SRC}" "${APPDIR}/usr/share/icons/hicolor/256x256/apps/wuxianlyric.png"
    ln -sf "wuxianlyric.png" "${APPDIR}/.DirIcon"
else
    cat > "${APPDIR}/wuxianlyric.svg" <<'SVG'
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128">
  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="#1F152A"/>
      <stop offset="100%" stop-color="#140D1B"/>
    </linearGradient>
    <linearGradient id="star" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="#F7EEF5"/>
      <stop offset="55%" stop-color="#E6A9CC"/>
      <stop offset="100%" stop-color="#B975C8"/>
    </linearGradient>
  </defs>
  <rect x="6" y="6" width="116" height="116" rx="28" fill="url(#bg)" stroke="#E6A9CC" stroke-opacity="0.35" stroke-width="3"/>
  <path d="M64 18 L74 44 L100 34 L84 58 L110 64 L84 70 L100 94 L74 84 L64 110 L54 84 L28 94 L44 70 L18 64 L44 58 L28 34 L54 44 Z" fill="url(#star)"/>
  <circle cx="64" cy="64" r="10" fill="#140D1B"/>
  <circle cx="64" cy="64" r="4.5" fill="#F7EEF5"/>
</svg>
SVG
    cp -f "${APPDIR}/wuxianlyric.svg" "${APPDIR}/usr/share/icons/hicolor/scalable/apps/wuxianlyric.svg"
    ln -sf "wuxianlyric.svg" "${APPDIR}/.DirIcon"
fi

# AppRun entrypoint
cat > "${APPDIR}/AppRun" <<'SH'
#!/usr/bin/env bash
set -euo pipefail
HERE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"

# Preserve caller LD_LIBRARY_PATH for clean atomic self-update relaunches
if [[ -z "${LD_LIBRARY_PATH_ORIG+x}" ]]; then
    export LD_LIBRARY_PATH_ORIG="${LD_LIBRARY_PATH:-}"
fi

export PATH="${HERE}/usr/bin:${PATH}"
PYSIDE_QT_LIB="${HERE}/usr/lib/wuxian-lyric/_internal/PySide6/Qt/lib"
if [[ -d "${PYSIDE_QT_LIB}" ]]; then
    export LD_LIBRARY_PATH="${HERE}/usr/lib:${PYSIDE_QT_LIB}${LD_LIBRARY_PATH:+:${LD_LIBRARY_PATH}}"
else
    export LD_LIBRARY_PATH="${HERE}/usr/lib${LD_LIBRARY_PATH:+:${LD_LIBRARY_PATH}}"
fi
export XDG_DATA_DIRS="${HERE}/usr/share:${XDG_DATA_DIRS:-/usr/local/share:/usr/share}"

if [[ -z "${WUXIAN_LAYERSHELL_LIB:-}${WUXIAN_LAYERSHELL_SO:-}" && -f "${HERE}/usr/lib/libwuxian_layershell.so" ]]; then
    export WUXIAN_LAYERSHELL_LIB="${HERE}/usr/lib/libwuxian_layershell.so"
    export WUXIAN_LAYERSHELL_SO="${HERE}/usr/lib/libwuxian_layershell.so"
fi

if [[ -d "${HERE}/usr/lib/qt6/plugins" ]]; then
    export QT_PLUGIN_PATH="${HERE}/usr/lib/qt6/plugins${QT_PLUGIN_PATH:+:${QT_PLUGIN_PATH}}"
fi

exec "${HERE}/usr/lib/wuxian-lyric/wuxian-lyric" "$@"
SH
chmod 0755 "${APPDIR}/AppRun"

# ------------------------------------------------------------------------------
# 4. Package AppImage via pinned & SHA-256 verified appimagetool
# ------------------------------------------------------------------------------
echo "==> [4/4] Packaging ${APPIMAGE_NAME} via verified appimagetool..."

verify_tool_sha256() {
    local file_path="$1"
    local expected="$2"
    if [[ ! "${expected}" =~ ^[0-9a-fA-F]{64}$ ]]; then
        echo "[ERROR] Refusing to execute unverified appimagetool: APPIMAGETOOL_SHA256 must be a 64-hex SHA-256 digest." >&2
        return 1
    fi
    local actual
    actual="$(sha256sum "${file_path}" | awk '{print tolower($1)}')"
    if [[ "${actual}" != "${expected,,}" ]]; then
        echo "[ERROR] appimagetool SHA-256 mismatch! expected=${expected,,}, actual=${actual}" >&2
        return 1
    fi
    return 0
}

APPIMAGETOOL="${APPIMAGETOOL_BIN:-${APPIMAGETOOL:-$(command -v appimagetool || true)}}"

if [[ -n "${APPIMAGETOOL}" ]]; then
    if [[ ! -x "${APPIMAGETOOL}" ]]; then
        echo "[ERROR] Specified APPIMAGETOOL_BIN is not executable: ${APPIMAGETOOL}" >&2
        exit 1
    fi
    if [[ -n "${APPIMAGETOOL_BIN:-}" && -n "${USER_PROVIDED_TOOL_SHA256}" ]]; then
        verify_tool_sha256 "${APPIMAGETOOL}" "${USER_PROVIDED_TOOL_SHA256}"
    fi
else
    TOOL_CACHE="${BUILD_ROOT}/appimagetool-${APPIMAGETOOL_VERSION}-${ARCH}.AppImage"
    if [[ -x "${TOOL_CACHE}" ]]; then
        if verify_tool_sha256 "${TOOL_CACHE}" "${APPIMAGETOOL_SHA256}"; then
            APPIMAGETOOL="${TOOL_CACHE}"
            echo "    [OK] Reusing verified cached appimagetool v${APPIMAGETOOL_VERSION}"
        else
            rm -f "${TOOL_CACHE}"
        fi
    fi

    if [[ -z "${APPIMAGETOOL}" ]]; then
        if [[ "${DOWNLOAD_APPIMAGETOOL:-0}" != "1" ]]; then
            echo "[ERROR] appimagetool not found. Provide APPIMAGETOOL_BIN, install appimagetool, or set DOWNLOAD_APPIMAGETOOL=1." >&2
            exit 1
        fi
        if [[ ! "${APPIMAGETOOL_SHA256}" =~ ^[0-9a-fA-F]{64}$ ]]; then
            echo "[ERROR] No pinned SHA-256 for appimagetool v${APPIMAGETOOL_VERSION} (${ARCH}). Set APPIMAGETOOL_SHA256 explicitly." >&2
            exit 1
        fi
        echo "    Downloading pinned appimagetool v${APPIMAGETOOL_VERSION} from ${APPIMAGETOOL_URL}..."
        TOOL_TMP="$(mktemp "${BUILD_ROOT}/.appimagetool.XXXXXX")"
        if ! curl -q -fsSL --proto '=https' --proto-redir '=https' -o "${TOOL_TMP}" "${APPIMAGETOOL_URL}"; then
            rm -f "${TOOL_TMP}"
            echo "[ERROR] Failed to download appimagetool from ${APPIMAGETOOL_URL}" >&2
            exit 1
        fi
        if ! verify_tool_sha256 "${TOOL_TMP}" "${APPIMAGETOOL_SHA256}"; then
            rm -f "${TOOL_TMP}"
            exit 1
        fi
        chmod 0755 "${TOOL_TMP}"
        mv -f "${TOOL_TMP}" "${TOOL_CACHE}"
        APPIMAGETOOL="${TOOL_CACHE}"
        echo "    [OK] Verified appimagetool v${APPIMAGETOOL_VERSION} SHA-256 (${APPIMAGETOOL_SHA256:0:16}...)"
    fi
fi

export ARCH
export APPIMAGE_EXTRACT_AND_RUN=1
rm -f "${APPIMAGE_OUT}" "${APPIMAGE_OUT}.sha256"
"${APPIMAGETOOL}" --no-appstream "${APPDIR}" "${APPIMAGE_OUT}"
chmod 0755 "${APPIMAGE_OUT}"

(cd "${DIST_DIR}" && sha256sum "${APPIMAGE_NAME}" > "${APPIMAGE_NAME}.sha256")

echo ""
echo "==> Done!"
echo "    AppImage : ${APPIMAGE_OUT}"
echo "    SHA-256  : $(cat "${APPIMAGE_OUT}.sha256")"
