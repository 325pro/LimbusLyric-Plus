#!/usr/bin/env bash
# ==============================================================================
# WuxianLyric (无限歌词) — Native Fedora / openSUSE .rpm Package Builder
# Reuses a built AppDir (e.g., Fedora 41 native Wayland AppDir with LayerShellQt6).
# Never strips PyInstaller ELF binaries!
#
# Output:
#   ${DIST_DIR}/WuxianLyric-${VERSION}-1.x86_64.rpm (+ .sha256)
#
# Environment overrides:
#   APPDIR_SRC    Source AppDir (default: desktop/build/linux_appimage/AppDir)
#   DIST_DIR      Output dist directory (default: desktop/dist)
#   APP_VERSION   Override version (default: parsed from version.py)
# ==============================================================================

set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
DESKTOP_DIR="$(cd -- "${SCRIPT_DIR}/../.." && pwd)"
PYTHON_BIN="${PYTHON_BIN:-python3}"

VERSION="${APP_VERSION:-$("${PYTHON_BIN}" -c "
import pathlib, re
text = pathlib.Path('${DESKTOP_DIR}/wuxian_lyric/version.py').read_text(encoding='utf-8')
m = re.search(r'^APP_VERSION\s*=\s*[\"\x27]([^\"\x27]+)[\"\x27]', text, re.M)
print(m.group(1) if m else '3.0.1')
")}"
RPM_VERSION="${VERSION//-/\~}"

APPDIR_SRC="${APPDIR_SRC:-${DESKTOP_DIR}/build/linux_appimage/AppDir}"
BUILD_ROOT="${BUILD_ROOT:-${DESKTOP_DIR}/build/linux_rpm}"
DIST_DIR="${DIST_DIR:-${DESKTOP_DIR}/dist}"
REQUIRE_LAYERSHELL="${REQUIRE_LAYERSHELL:-1}"
RPM_TOPDIR="${BUILD_ROOT}/rpmbuild"
STAGE_PAYLOAD="${BUILD_ROOT}/payload"
RPM_NAME="WuxianLyric-${VERSION}-1.x86_64.rpm"
RPM_OUT="${DIST_DIR}/${RPM_NAME}"

if ! command -v rpmbuild >/dev/null 2>&1; then
    echo "[ERROR] rpmbuild not found. Install rpm-build (Fedora: dnf install rpm-build) before running build_rpm.sh." >&2
    exit 1
fi

if [[ ! -x "${APPDIR_SRC}/usr/lib/wuxian-lyric/wuxian-lyric" ]]; then
    echo "[ERROR] Frozen payload not found in APPDIR_SRC=${APPDIR_SRC}." >&2
    echo "        Run build_appimage.sh first or set APPDIR_SRC=<path/to/AppDir>." >&2
    exit 1
fi

echo "==> Building ${RPM_NAME} from ${APPDIR_SRC} (REQUIRE_LAYERSHELL=${REQUIRE_LAYERSHELL})"

if [[ "${REQUIRE_LAYERSHELL}" == "1" ]]; then
    for req_src in \
        "${APPDIR_SRC}/usr/lib/libwuxian_layershell.so" \
        "${APPDIR_SRC}/usr/lib/libLayerShellQtInterface.so.6" \
        "${APPDIR_SRC}/usr/lib/qt6/plugins/wayland-shell-integration/liblayer-shell.so"; do
        if [[ ! -s "${req_src}" ]]; then
            echo "[ERROR] REQUIRE_LAYERSHELL=1: missing required native Wayland component in APPDIR_SRC: ${req_src}" >&2
            echo "        Build the Fedora 41 Wayland AppDir first (REQUIRE_LAYERSHELL=1) or pass REQUIRE_LAYERSHELL=0 explicitly." >&2
            exit 1
        fi
    done
fi

rm -rf "${RPM_TOPDIR}" "${STAGE_PAYLOAD}"
mkdir -p \
    "${DIST_DIR}" \
    "${RPM_TOPDIR}"/{BUILD,BUILDROOT,RPMS,SOURCES,SPECS,SRPMS} \
    "${STAGE_PAYLOAD}/opt/wuxian-lyric" \
    "${STAGE_PAYLOAD}/usr/bin" \
    "${STAGE_PAYLOAD}/usr/share/applications" \
    "${STAGE_PAYLOAD}/usr/share/icons/hicolor/256x256/apps"

# Copy frozen PyInstaller payload into /opt/wuxian-lyric/
cp -a "${APPDIR_SRC}/usr/lib/wuxian-lyric/." "${STAGE_PAYLOAD}/opt/wuxian-lyric/"

# Bundle native Wayland LayerShellQt6 bridge, interface library, and Qt6 plugin when present
if [[ -f "${APPDIR_SRC}/usr/lib/libwuxian_layershell.so" ]]; then
    mkdir -p "${STAGE_PAYLOAD}/opt/wuxian-lyric/lib"
    cp -fL "${APPDIR_SRC}/usr/lib/libwuxian_layershell.so" \
        "${STAGE_PAYLOAD}/opt/wuxian-lyric/lib/libwuxian_layershell.so"
    ln -sf "libwuxian_layershell.so" \
        "${STAGE_PAYLOAD}/opt/wuxian-lyric/lib/libwuxian_layershell.so.1"
    echo "    [OK] Included native libwuxian_layershell.so"
fi
if [[ -f "${APPDIR_SRC}/usr/lib/libLayerShellQtInterface.so.6" ]]; then
    mkdir -p "${STAGE_PAYLOAD}/opt/wuxian-lyric/lib"
    cp -fL "${APPDIR_SRC}/usr/lib/libLayerShellQtInterface.so.6" \
        "${STAGE_PAYLOAD}/opt/wuxian-lyric/lib/libLayerShellQtInterface.so.6"
    echo "    [OK] Included libLayerShellQtInterface.so.6"
fi
if [[ -f "${APPDIR_SRC}/usr/lib/qt6/plugins/wayland-shell-integration/liblayer-shell.so" ]]; then
    mkdir -p "${STAGE_PAYLOAD}/opt/wuxian-lyric/qt6/plugins/wayland-shell-integration"
    cp -fL "${APPDIR_SRC}/usr/lib/qt6/plugins/wayland-shell-integration/liblayer-shell.so" \
        "${STAGE_PAYLOAD}/opt/wuxian-lyric/qt6/plugins/wayland-shell-integration/liblayer-shell.so"
    echo "    [OK] Included Qt6 plugin wayland-shell-integration/liblayer-shell.so"
elif [[ -d "${APPDIR_SRC}/usr/lib/qt6/plugins" ]]; then
    mkdir -p "${STAGE_PAYLOAD}/opt/wuxian-lyric/qt6"
    cp -a "${APPDIR_SRC}/usr/lib/qt6/plugins" "${STAGE_PAYLOAD}/opt/wuxian-lyric/qt6/"
fi

# Verify all 3 native Wayland components landed inside staged RPM payload when REQUIRE_LAYERSHELL=1
if [[ "${REQUIRE_LAYERSHELL}" == "1" ]]; then
    for req_dst in \
        "${STAGE_PAYLOAD}/opt/wuxian-lyric/lib/libwuxian_layershell.so" \
        "${STAGE_PAYLOAD}/opt/wuxian-lyric/lib/libLayerShellQtInterface.so.6" \
        "${STAGE_PAYLOAD}/opt/wuxian-lyric/qt6/plugins/wayland-shell-integration/liblayer-shell.so"; do
        if [[ ! -s "${req_dst}" ]]; then
            echo "[ERROR] REQUIRE_LAYERSHELL=1: staged RPM payload missing native Wayland component: ${req_dst}" >&2
            exit 1
        fi
    done
    echo "    [OK] Verified all 3 native Wayland layer-shell components in RPM payload"
fi

# Zero-FUSE2 launcher configuring native Wayland bridge & Qt6 plugin paths
cat > "${STAGE_PAYLOAD}/usr/bin/wuxian-lyric" <<'SH'
#!/usr/bin/env bash
set -euo pipefail
unset APPIMAGE APPDIR OWD ARGV0
APP_ROOT="/opt/wuxian-lyric"
PYSIDE_QT_LIB="${APP_ROOT}/_internal/PySide6/Qt/lib"
EXTRA_LD=""
if [[ -d "${APP_ROOT}/lib" ]]; then
    EXTRA_LD="${APP_ROOT}/lib"
fi
if [[ -d "${PYSIDE_QT_LIB}" ]]; then
    EXTRA_LD="${EXTRA_LD:+${EXTRA_LD}:}${PYSIDE_QT_LIB}"
fi
if [[ -n "${EXTRA_LD}" ]]; then
    export LD_LIBRARY_PATH="${EXTRA_LD}${LD_LIBRARY_PATH:+:${LD_LIBRARY_PATH}}"
fi
if [[ -f "${APP_ROOT}/lib/libwuxian_layershell.so" ]]; then
    export WUXIAN_LAYERSHELL_LIB="${APP_ROOT}/lib/libwuxian_layershell.so"
    export WUXIAN_LAYERSHELL_SO="${APP_ROOT}/lib/libwuxian_layershell.so"
fi
if [[ -d "${APP_ROOT}/qt6/plugins" ]]; then
    export QT_PLUGIN_PATH="${APP_ROOT}/qt6/plugins${QT_PLUGIN_PATH:+:${QT_PLUGIN_PATH}}"
fi
exec "${APP_ROOT}/wuxian-lyric" "$@"
SH
chmod 0755 "${STAGE_PAYLOAD}/usr/bin/wuxian-lyric"

# .desktop menu entry
sed -E \
    -e "s|^Exec=.*|Exec=/usr/bin/wuxian-lyric %U|" \
    -e "s|^Icon=.*|Icon=wuxianlyric|" \
    -e "s|^X-AppImage-Version=.*|X-AppImage-Version=${VERSION}|" \
    "${SCRIPT_DIR}/wuxianlyric.desktop" > "${STAGE_PAYLOAD}/usr/share/applications/wuxianlyric.desktop"
chmod 0644 "${STAGE_PAYLOAD}/usr/share/applications/wuxianlyric.desktop"

# 256x256 icon
ICON_SRC=""
for candidate in \
    "${APPDIR_SRC}/usr/share/icons/hicolor/256x256/apps/wuxianlyric.png" \
    "${APPDIR_SRC}/wuxianlyric.png" \
    "${DESKTOP_DIR}/wuxian_lyric/assets/app_logo_256.png"; do
    if [[ -s "${candidate}" ]]; then
        ICON_SRC="${candidate}"
        break
    fi
done
if [[ -z "${ICON_SRC}" ]]; then
    echo "[ERROR] Missing 256x256 wuxianlyric.png icon for .rpm package." >&2
    exit 1
fi
cp -fL "${ICON_SRC}" "${STAGE_PAYLOAD}/usr/share/icons/hicolor/256x256/apps/wuxianlyric.png"
chmod 0644 "${STAGE_PAYLOAD}/usr/share/icons/hicolor/256x256/apps/wuxianlyric.png"

SPEC_FILE="${RPM_TOPDIR}/SPECS/wuxian-lyric.spec"
cat > "${SPEC_FILE}" <<EOF
%global debug_package %{nil}
%global __os_install_post %{nil}
%global _build_id_links none

Name:           wuxian-lyric
Version:        ${RPM_VERSION}
Release:        1
Summary:        WuxianLyric - Cross-platform 3-mode floating desktop lyrics
License:        GPL-3.0-or-later
URL:            https://aiwuxian.cc/app/
AutoReqProv:    no

# Cross-distro SONAME requirements compatible with both Fedora and openSUSE
Requires:       libGL.so.1()(64bit)
Requires:       libEGL.so.1()(64bit)
Requires:       libfontconfig.so.1()(64bit)
Requires:       libxkbcommon.so.0()(64bit)
Requires:       libdbus-1.so.3()(64bit)

%description
WuxianLyric provides 3 independent floating lyric modes (3D artistic
teleprompter, classic desktop bar, and dynamic island) with native Wayland
wlr-layer-shell support, X11 / i3wm anti-tiling, MPRIS2 auto-detection,
and SPlayer-Next super mode.

%install
rm -rf %{buildroot}
mkdir -p %{buildroot}
cp -a "${STAGE_PAYLOAD}/." %{buildroot}/

%post
if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database /usr/share/applications >/dev/null 2>&1 || :
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -q -t -f /usr/share/icons/hicolor >/dev/null 2>&1 || :
fi

%postun
if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database /usr/share/applications >/dev/null 2>&1 || :
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -q -t -f /usr/share/icons/hicolor >/dev/null 2>&1 || :
fi

%files
%defattr(-,root,root,-)
/opt/wuxian-lyric
/usr/bin/wuxian-lyric
/usr/share/applications/wuxianlyric.desktop
/usr/share/icons/hicolor/256x256/apps/wuxianlyric.png
EOF

rpmbuild -bb \
    --define "_topdir ${RPM_TOPDIR}" \
    --target x86_64 \
    "${SPEC_FILE}"

BUILT_RPM="$(find "${RPM_TOPDIR}/RPMS" -name '*.rpm' -type f | head -n 1 || true)"
if [[ -z "${BUILT_RPM}" || ! -f "${BUILT_RPM}" ]]; then
    echo "[ERROR] rpmbuild completed but no .rpm was produced in ${RPM_TOPDIR}/RPMS" >&2
    exit 1
fi

rm -f "${RPM_OUT}" "${RPM_OUT}.sha256"
cp -f "${BUILT_RPM}" "${RPM_OUT}"
(cd "${DIST_DIR}" && sha256sum "${RPM_NAME}" > "${RPM_NAME}.sha256")

echo ""
echo "==> Built RPM package successfully!"
echo "    RPM     : ${RPM_OUT}"
echo "    SHA-256 : $(cat "${RPM_OUT}.sha256")"
