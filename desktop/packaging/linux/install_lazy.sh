#!/usr/bin/env bash
# ==============================================================================
# WuxianLyric (无限歌词) v3.0.0 — Zero-Friction 1-Command Linux Installer
# Usage:
#   curl -fsSL https://aiwuxian.cc/app/install_lazy.sh | bash
#
# Security & reliability invariants:
#   1. Enforces HTTPS + strict origin allowlist on EVERY redirect hop (no blind -L)
#   2. ProxyError-only direct fallback when local proxy env vars point to a dead proxy
#   3. Exclusive random temp files via mktemp (never predictable .part paths)
#   4. Mandatory 64-hex SHA-256 verification before chmod + atomic mv swap
#   5. Installs icon + ~/.local/share/applications/wuxianlyric.desktop & launches
# ==============================================================================

set -euo pipefail

MANIFEST_URL="${WUXIAN_MANIFEST_URL:-https://aiwuxian.cc/app/linux_version.json}"
BIN_DIR="${HOME}/.local/bin"
APP_DIR="${HOME}/.local/share/applications"
ICON_PNG_DIR="${HOME}/.local/share/icons/hicolor/256x256/apps"
ICON_SVG_DIR="${HOME}/.local/share/icons/hicolor/scalable/apps"
APPIMAGE_PATH="${BIN_DIR}/WuxianLyric.AppImage"
SYMLINK_PATH="${BIN_DIR}/wuxian-lyric"
DESKTOP_FILE="${APP_DIR}/wuxianlyric.desktop"
MAX_REDIRECT_HOPS=5

log_info() { printf '\033[1;35m[WuxianLyric]\033[0m %s\n' "$*"; }
log_ok()   { printf '\033[1;32m[OK]\033[0m %s\n' "$*"; }
log_warn() { printf '\033[1;33m[WARN]\033[0m %s\n' "$*" >&2; }
log_err()  { printf '\033[1;31m[ERR]\033[0m %s\n' "$*" >&2; }

need_cmd() {
    command -v "$1" >/dev/null 2>&1 || {
        log_err "缺少必需命令：$1，请先安装后重试。"
        exit 1
    }
}

need_cmd curl
need_cmd sha256sum
need_cmd python3
need_cmd mktemp

WORK_DIR="$(mktemp -d "${TMPDIR:-/tmp}/wuxian_install.XXXXXX")"
STAGED_FILE=""
cleanup() {
    rm -rf "${WORK_DIR}"
    if [[ -n "${STAGED_FILE}" && -e "${STAGED_FILE}" ]]; then
        rm -f "${STAGED_FILE}"
    fi
}
trap cleanup EXIT

# Strict HTTPS + origin allowlist validator (no creds, default/443 port only)
validate_trusted_url() {
    python3 - "$1" <<'PY'
import sys
from urllib.parse import urlparse

raw = str(sys.argv[1] or "").strip()
allowed_hosts = {
    "aiwuxian.cc",
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
}
parsed = urlparse(raw)
if parsed.scheme.lower() != "https":
    raise SystemExit(f"仅允许 HTTPS 链接，拒绝：{raw}")
host = (parsed.hostname or "").lower()
if not host or parsed.username or parsed.password:
    raise SystemExit(f"URL 格式不合法或包含认证信息：{raw}")
if parsed.port not in (None, 443):
    raise SystemExit(f"拒绝非 443 端口：{parsed.port}")
if host not in allowed_hosts:
    raise SystemExit(f"拒绝不受信任的域名：{host}")
print(raw)
PY
}

resolve_redirect_url() {
    python3 - "$1" "$2" <<'PY'
import sys
from urllib.parse import urljoin, urlparse

base_url = str(sys.argv[1] or "").strip()
location = str(sys.argv[2] or "").strip()
if not location:
    raise SystemExit("重定向缺少 Location 头")
next_url = urljoin(base_url, location)
allowed_hosts = {
    "aiwuxian.cc",
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
}
parsed = urlparse(next_url)
if parsed.scheme.lower() != "https":
    raise SystemExit(f"重定向跳出 HTTPS，已拒绝：{next_url}")
host = (parsed.hostname or "").lower()
if not host or parsed.username or parsed.password:
    raise SystemExit(f"重定向地址格式不合法：{next_url}")
if parsed.port not in (None, 443):
    raise SystemExit(f"重定向端口不受信任：{parsed.port}")
if host not in allowed_hosts:
    raise SystemExit(f"重定向目标域名不在白名单内：{host}")
print(next_url)
PY
}

# Hop-by-hop redirect-validated HTTPS downloader with ProxyError-only direct fallback.
# NEVER uses curl -L so every redirect hop is strictly validated against the origin allowlist.
fetch_verified_https() {
    local url="$1"
    local out_file="$2"
    local show_progress="${3:-0}"
    local current_url
    current_url="$(validate_trusted_url "${url}")"

    local hop=0
    local hdr_file="${WORK_DIR}/resp_headers.txt"
    while [[ "${hop}" -le "${MAX_REDIRECT_HOPS}" ]]; do
        : > "${hdr_file}"
        local curl_opts=(--proto '=https' --connect-timeout 8 --max-time 600 -D "${hdr_file}" -o "${out_file}" -w '%{http_code}')
        if [[ "${show_progress}" == "1" ]]; then
            curl_opts+=(--progress-bar)
        else
            curl_opts+=(-sS)
        fi

        local http_code=""
        local rc=0
        # Always pass -q as the VERY FIRST option to disable ~/.curlrc (e.g. `location`)
        http_code="$(curl -q "${curl_opts[@]}" "${current_url}")" || rc=$?

        # ProxyError-only direct fallback (exit codes 5/7/56 when proxy env vars exist)
        if [[ "${rc}" -eq 5 || "${rc}" -eq 7 || "${rc}" -eq 56 ]] && [[ -n "${http_proxy:-}${https_proxy:-}${HTTP_PROXY:-}${HTTPS_PROXY:-}${all_proxy:-}${ALL_PROXY:-}" ]]; then
            log_warn "检测到代理连接失败，自动尝试直连官方源…"
            : > "${hdr_file}"
            rc=0
            http_code="$(curl -q "${curl_opts[@]}" --noproxy '*' "${current_url}")" || rc=$?
        fi

        if [[ "${rc}" -ne 0 ]]; then
            log_err "下载失败 (curl exit ${rc}): ${current_url}"
            return "${rc}"
        fi

        case "${http_code}" in
            200)
                return 0
                ;;
            301|302|303|307|308)
                local loc
                # Strictly POSIX awk case-insensitive header parsing
                loc="$(awk 'tolower($0) ~ /^location:[[:space:]]*/ { sub(/^[^:]*:[[:space:]]*/, ""); sub(/\r$/, ""); sub(/[[:space:]]+$/, ""); print; exit }' "${hdr_file}")"
                current_url="$(resolve_redirect_url "${current_url}" "${loc}")"
                hop=$((hop + 1))
                ;;
            *)
                log_err "服务器返回异常状态码 HTTP ${http_code}：${current_url}"
                return 1
                ;;
        esac
    done

    log_err "重定向次数超过安全上限 (${MAX_REDIRECT_HOPS})，已中止。"
    return 1
}

log_info "正在获取最新 Linux 版本清单：${MANIFEST_URL}"
MANIFEST_FILE="${WORK_DIR}/linux_version.json"
fetch_verified_https "${MANIFEST_URL}" "${MANIFEST_FILE}" 0

# Parse & validate manifest fields strictly via python3, auto-selecting native
# Wayland (wlr-layer-shell) variant when running on a supported compositor with
# compatible host glibc (respecting WUXIAN_VARIANT=wayland|universal override).
PARSED_ENV="${WORK_DIR}/manifest.env"
python3 - "${MANIFEST_FILE}" "${PARSED_ENV}" <<'PY'
import json, os, pathlib, platform, re, shlex, sys
from urllib.parse import urlparse

manifest_path, out_path = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
data = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
if not isinstance(data, dict):
    raise SystemExit("清单 JSON 根节点必须是对象")

allowed_hosts = {
    "aiwuxian.cc",
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
}

def is_trusted_https(candidate_url: str) -> bool:
    if not candidate_url:
        return False
    parsed = urlparse(candidate_url)
    return (
        parsed.scheme.lower() == "https"
        and (parsed.hostname or "").lower() in allowed_hosts
        and not parsed.username
        and not parsed.password
        and parsed.port in (None, 443)
    )

def parse_ver_tuple(raw: str) -> tuple[int, ...]:
    nums = [int(x) for x in re.findall(r"\d+", str(raw or ""))[:3]]
    return tuple(nums)

def detect_layer_shell_compositor() -> str:
    qpa = (os.environ.get("QT_QPA_PLATFORM") or "").strip().lower()
    if qpa.startswith(("xcb", "x11")):
        return ""
    is_wayland = (
        (os.environ.get("XDG_SESSION_TYPE") or "").strip().lower() == "wayland"
        or bool((os.environ.get("WAYLAND_DISPLAY") or "").strip())
        or qpa.startswith("wayland")
    )
    if not is_wayland:
        return ""
    if os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        return "Hyprland"
    if os.environ.get("SWAYSOCK"):
        return "Sway"
    if os.environ.get("NIRI_SOCKET"):
        return "Niri"
    if os.environ.get("WAYFIRE_CONFIG_FILE"):
        return "Wayfire"
    raw = " ".join(
        os.environ.get(k, "")
        for k in ("XDG_CURRENT_DESKTOP", "XDG_SESSION_DESKTOP", "DESKTOP_SESSION")
    ).lower()
    for token, label in (
        ("hyprland", "Hyprland"),
        ("sway", "Sway"),
        ("kde", "KDE"),
        ("plasma", "KDE"),
        ("niri", "Niri"),
        ("river", "River"),
        ("labwc", "Labwc"),
        ("wayfire", "Wayfire"),
    ):
        if token in raw:
            return label
    return ""

version = str(data.get("version") or data.get("tag_name") or "").strip().lstrip("vV")
univ_url = str(data.get("download_url") or data.get("appimage_url") or data.get("installer_url") or "").strip()
univ_sha = str(data.get("sha256") or data.get("appimage_sha256") or data.get("installer_sha256") or "").strip().lower()
raw_univ_size = data.get("size") if data.get("size") is not None else data.get("appimage_size", 0)
try:
    univ_size = max(0, int(raw_univ_size or 0))
except (TypeError, ValueError):
    univ_size = 0

if not version or not univ_url:
    raise SystemExit("版本清单缺少 version 或 download_url")
if not is_trusted_https(univ_url):
    raise SystemExit(f"拒绝不受信任的下载地址：{univ_url}")
if not re.fullmatch(r"[0-9a-f]{64}", univ_sha):
    raise SystemExit("版本清单缺少有效的 64 位 SHA-256 校验值")

# Evaluate optional native Wayland (wlr-layer-shell) variant
wl_url = str(data.get("wayland_download_url") or "").strip()
wl_sha = str(data.get("wayland_sha256") or "").strip().lower()
try:
    wl_size = max(0, int(data.get("wayland_size") or 0))
except (TypeError, ValueError):
    wl_size = 0
wl_min_glibc_str = str(data.get("wayland_min_glibc") or "2.38").strip()
wl_min_glibc = parse_ver_tuple(wl_min_glibc_str) or (2, 38)

libc_name, libc_ver_str = platform.libc_ver()
host_glibc = parse_ver_tuple(libc_ver_str) if "glibc" in (libc_name or "").lower() else ()
wl_compositor = detect_layer_shell_compositor()
req_variant = (os.environ.get("WUXIAN_VARIANT") or "").strip().lower()

wl_manifest_valid = bool(wl_url and re.fullmatch(r"[0-9a-f]{64}", wl_sha) and is_trusted_https(wl_url))
if wl_url and not is_trusted_https(wl_url):
    if req_variant == "wayland":
        raise SystemExit(f"拒绝不受信任的 Wayland 下载地址：{wl_url}")
    wl_manifest_valid = False

selected_variant = "universal"
variant_reason = "默认通用版本（兼容 X11 / GNOME / 广泛 glibc）"
url, sha256, size = univ_url, univ_sha, univ_size

if req_variant in ("universal", "x11", "fallback"):
    variant_reason = f"按 WUXIAN_VARIANT={req_variant} 选用通用版"
elif req_variant == "wayland":
    if wl_manifest_valid:
        if host_glibc and host_glibc < wl_min_glibc:
            variant_reason = f"主机 glibc {libc_ver_str} < {wl_min_glibc_str}，已安全回退通用版"
        else:
            selected_variant = "wayland"
            url, sha256, size = wl_url, wl_sha, wl_size
            variant_reason = f"按 WUXIAN_VARIANT=wayland 选用原生 Wayland (layer-shell) 版"
    else:
        variant_reason = "清单未提供有效的原生 Wayland 变体，已自动回退通用版"
elif wl_manifest_valid and wl_compositor and host_glibc and host_glibc >= wl_min_glibc:
    selected_variant = "wayland"
    url, sha256, size = wl_url, wl_sha, wl_size
    variant_reason = f"检测到 {wl_compositor} 原生 Wayland 合成器且 glibc {libc_ver_str} >= {wl_min_glibc_str}"
elif wl_compositor and host_glibc and host_glibc < wl_min_glibc:
    variant_reason = f"检测到 {wl_compositor} Wayland，但 glibc {libc_ver_str} < {wl_min_glibc_str}，回退通用版"

lines = [
    f"VERSION={shlex.quote(version)}",
    f"DOWNLOAD_URL={shlex.quote(url)}",
    f"EXPECTED_SHA256={shlex.quote(sha256)}",
    f"EXPECTED_SIZE={shlex.quote(str(size))}",
    f"SELECTED_VARIANT={shlex.quote(selected_variant)}",
    f"VARIANT_REASON={shlex.quote(variant_reason)}",
]
out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
PY

# shellcheck disable=SC1090
source "${PARSED_ENV}"

log_info "发现最新版本：WuxianLyric v${VERSION}"
if [[ "${SELECTED_VARIANT}" == "wayland" ]]; then
    log_ok "已自动选择原生 Wayland (layer-shell) 版本：${VARIANT_REASON}"
else
    log_info "选择通用版 AppImage：${VARIANT_REASON}"
fi
mkdir -p "${BIN_DIR}" "${APP_DIR}" "${ICON_PNG_DIR}" "${ICON_SVG_DIR}"

# Exclusive random temp file inside BIN_DIR (never predictable .part filename!)
STAGED_FILE="$(mktemp "${BIN_DIR}/.WuxianLyric.AppImage.XXXXXX")"

log_info "正在下载 AppImage：${DOWNLOAD_URL}"
fetch_verified_https "${DOWNLOAD_URL}" "${STAGED_FILE}" 1

if [[ "${EXPECTED_SIZE}" -gt 0 ]]; then
    ACTUAL_SIZE="$(wc -c < "${STAGED_FILE}" | tr -d '[:space:]')"
    if [[ "${ACTUAL_SIZE}" != "${EXPECTED_SIZE}" ]]; then
        log_err "文件大小校验失败！预期：${EXPECTED_SIZE} 字节，实际：${ACTUAL_SIZE} 字节"
        exit 1
    fi
fi

log_info "正在校验 SHA-256 完整性…"
ACTUAL_SHA256="$(sha256sum "${STAGED_FILE}" | awk '{print tolower($1)}')"
if [[ "${ACTUAL_SHA256}" != "${EXPECTED_SHA256}" ]]; then
    log_err "SHA-256 校验失败！预期：${EXPECTED_SHA256}，实际：${ACTUAL_SHA256}"
    exit 1
fi
log_ok "SHA-256 校验通过 (${ACTUAL_SHA256:0:16}…)"

if ! chmod 0755 "${STAGED_FILE}"; then
    log_err "无法设置可执行权限：${STAGED_FILE}"
    exit 1
fi

BACKUP_FILE=""
if [[ -e "${APPIMAGE_PATH}" && ! -d "${APPIMAGE_PATH}" ]]; then
    BACKUP_TS="$(date +%s)"
    BACKUP_FILE="${APPIMAGE_PATH}.prev.${BACKUP_TS}"
    if [[ -e "${BACKUP_FILE}" ]]; then
        BACKUP_FILE="${APPIMAGE_PATH}.prev.${BACKUP_TS}.$$"
    fi
    if ! mv "${APPIMAGE_PATH}" "${BACKUP_FILE}"; then
        log_err "无法备份已有 AppImage 至 ${BACKUP_FILE}，原文件保持不变。"
        exit 1
    fi
    log_info "已将旧版本备份至：${BACKUP_FILE}"
fi

if ! mv -f "${STAGED_FILE}" "${APPIMAGE_PATH}"; then
    log_err "替换 ${APPIMAGE_PATH} 失败，正在自动回滚旧版本…"
    if [[ -n "${BACKUP_FILE}" && -e "${BACKUP_FILE}" && ! -e "${APPIMAGE_PATH}" ]]; then
        mv -f "${BACKUP_FILE}" "${APPIMAGE_PATH}" || true
    fi
    exit 1
fi
STAGED_FILE=""
if ! chmod 0755 "${APPIMAGE_PATH}"; then
    log_err "确认新 AppImage 权限失败，正在自动回滚旧版本…"
    if [[ -n "${BACKUP_FILE}" && -e "${BACKUP_FILE}" ]]; then
        mv -f "${BACKUP_FILE}" "${APPIMAGE_PATH}" || true
    fi
    exit 1
fi
ln -sf "${APPIMAGE_PATH}" "${SYMLINK_PATH}"
log_ok "已安装至：${APPIMAGE_PATH}"

# Extract icon from AppImage (fallback to bundled Octagram SVG if extraction unavailable)
ICON_REF="wuxianlyric"
EXTRACT_DIR="${WORK_DIR}/extract"
mkdir -p "${EXTRACT_DIR}"
if (cd "${EXTRACT_DIR}" && APPIMAGE_EXTRACT_AND_RUN=1 "${APPIMAGE_PATH}" --appimage-extract wuxianlyric.png >/dev/null 2>&1) \
    && [[ -f "${EXTRACT_DIR}/squashfs-root/wuxianlyric.png" ]]; then
    cp -f "${EXTRACT_DIR}/squashfs-root/wuxianlyric.png" "${ICON_PNG_DIR}/wuxianlyric.png"
    ICON_REF="${ICON_PNG_DIR}/wuxianlyric.png"
    log_ok "已提取应用图标：${ICON_REF}"
elif (cd "${EXTRACT_DIR}" && APPIMAGE_EXTRACT_AND_RUN=1 "${APPIMAGE_PATH}" --appimage-extract wuxianlyric.svg >/dev/null 2>&1) \
    && [[ -f "${EXTRACT_DIR}/squashfs-root/wuxianlyric.svg" ]]; then
    cp -f "${EXTRACT_DIR}/squashfs-root/wuxianlyric.svg" "${ICON_SVG_DIR}/wuxianlyric.svg"
    ICON_REF="${ICON_SVG_DIR}/wuxianlyric.svg"
    log_ok "已提取矢量图标：${ICON_REF}"
else
    cat > "${ICON_SVG_DIR}/wuxianlyric.svg" <<'SVG'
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
    ICON_REF="${ICON_SVG_DIR}/wuxianlyric.svg"
    log_ok "已生成默认八芒星矢量图标：${ICON_REF}"
fi

# Create Freedesktop application menu entry
cat > "${DESKTOP_FILE}" <<EOF
[Desktop Entry]
Type=Application
Version=1.0
Name=WuxianLyric
Name[zh_CN]=无限歌词
GenericName=Desktop Floating Lyrics
GenericName[zh_CN]=桌面三形态悬浮歌词提词器
Comment=Cross-platform 3-mode floating lyrics teleprompter, desktop bar & dynamic island
Comment[zh_CN]=跨平台三形态全屏艺术字 / 经典桌面歌词 / 顶部灵动岛提词器
Exec=${APPIMAGE_PATH} %U
Icon=${ICON_REF}
Terminal=false
Categories=AudioVideo;Audio;Music;Qt;
Keywords=lyrics;music;teleprompter;wuxian;limbus;歌词;提词器;桌面歌词;灵动岛;
StartupNotify=true
StartupWMClass=cc.aiwuxian.WuxianLyric
X-AppImage-Version=${VERSION}
EOF
chmod 0755 "${DESKTOP_FILE}"

if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "${APP_DIR}" >/dev/null 2>&1 || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -q -t -f "${HOME}/.local/share/icons/hicolor" >/dev/null 2>&1 || true
fi
log_ok "已创建应用菜单入口：${DESKTOP_FILE}"

if [[ ":${PATH}:" != *":${BIN_DIR}:"* ]]; then
    log_warn "${BIN_DIR} 尚未加入 PATH；之后也可直接从应用菜单打开「无限歌词」。"
fi

if [[ "${WUXIAN_NO_LAUNCH:-0}" == "1" ]]; then
    log_info "已按 WUXIAN_NO_LAUNCH=1 跳过自动启动。"
elif [[ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]]; then
    log_info "正在启动 无限歌词 WuxianLyric v${VERSION}…"
    nohup "${APPIMAGE_PATH}" >/dev/null 2>&1 &
    disown || true
    log_ok "安装并启动完成！享受音乐吧 🎵"
else
    log_info "未检测到图形会话 (DISPLAY/WAYLAND_DISPLAY)，安装已完成；请在桌面环境运行 ${APPIMAGE_PATH}。"
fi
