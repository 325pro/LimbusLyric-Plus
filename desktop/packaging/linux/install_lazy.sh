#!/usr/bin/env bash
# ==============================================================================
# WuxianLyric (无限歌词) v3.0.3 — Zero-Friction 1-Command Linux Installer
# Usage (downloads full script over HTTPS without redirects & verifies HTTP 200 before executing):
#   Single AppImage (auto-selects Wayland/Universal + FUSE2 fallback):
#     f=$(mktemp) && code=$(curl -q -fsS --proto '=https' -w '%{http_code}' -o "$f" https://aiwuxian.cc/app/install_lazy.sh) && [ "$code" = 200 ] && bash "$f"; rm -f "$f"
#   Full SPlayer-Next AI Bundle:
#     f=$(mktemp) && code=$(curl -q -fsS --proto '=https' -w '%{http_code}' -o "$f" https://aiwuxian.cc/app/install_lazy.sh) && [ "$code" = 200 ] && bash "$f" --bundle; rm -f "$f"
#   Uninstall (preserves ~/.config/WuxianLyric unless --purge is added):
#     f=$(mktemp) && code=$(curl -q -fsS --proto '=https' -w '%{http_code}' -o "$f" https://aiwuxian.cc/app/install_lazy.sh) && [ "$code" = 200 ] && bash "$f" --uninstall; rm -f "$f"
#
# Security & reliability invariants:
#   1. Enforces HTTPS + strict origin allowlist on EVERY redirect hop (no blind -L; curl -q first)
#   2. ProxyError-only direct fallback when local proxy env vars point to a dead proxy
#   3. Exclusive random temp files via mktemp (never predictable .part paths)
#   4. Mandatory 64-hex SHA-256 verification before chmod + atomic mv swap (.prev.<ts> backup)
#   5. FUSE2-safe wrapper ~/.local/bin/wuxian-lyric auto-enables APPIMAGE_EXTRACT_AND_RUN=1
# ==============================================================================

set -euo pipefail

MANIFEST_URL="${WUXIAN_MANIFEST_URL:-https://aiwuxian.cc/app/linux_version.json}"
XDG_DATA_HOME="${XDG_DATA_HOME:-${HOME}/.local/share}"
XDG_CONFIG_HOME="${XDG_CONFIG_HOME:-${HOME}/.config}"
export XDG_DATA_HOME XDG_CONFIG_HOME

BIN_DIR="${HOME}/.local/bin"
APP_DIR="${XDG_DATA_HOME}/applications"
ICON_PNG_DIR="${XDG_DATA_HOME}/icons/hicolor/256x256/apps"
ICON_SVG_DIR="${XDG_DATA_HOME}/icons/hicolor/scalable/apps"
APPIMAGE_PATH="${BIN_DIR}/WuxianLyric.AppImage"
SYMLINK_PATH="${BIN_DIR}/wuxian-lyric"
SPLAYER_WRAPPER_PATH="${BIN_DIR}/splayer-next-wuxian"
BUNDLE_BASE_DIR="${XDG_DATA_HOME}/WuxianLyric"
BUNDLE_DIR="${BUNDLE_BASE_DIR}/bundle"
CONFIG_DIR="${XDG_CONFIG_HOME}/WuxianLyric"
DESKTOP_FILE="${APP_DIR}/wuxianlyric.desktop"
SPLAYER_DESKTOP_FILE="${APP_DIR}/splayer-next-wuxian.desktop"
AUTOSTART_FILE="${XDG_CONFIG_HOME}/autostart/wuxianlyric.desktop"
MAX_REDIRECT_HOPS=5

ACTION="install"
INSTALL_MODE="${WUXIAN_INSTALL_MODE:-single}"
PURGE_CONFIG=0

log_info() { printf '\033[1;35m[WuxianLyric]\033[0m %s\n' "$*"; }
log_ok()   { printf '\033[1;32m[OK]\033[0m %s\n' "$*"; }
log_warn() { printf '\033[1;33m[WARN]\033[0m %s\n' "$*" >&2; }
log_err()  { printf '\033[1;31m[ERR]\033[0m %s\n' "$*" >&2; }

print_help() {
    cat <<'EOF'
无限歌词 WuxianLyric Linux 一键安装 / 卸载脚本

用法（推荐显式校验 HTTP 200 且禁用重定向与 ~/.curlrc，完整下载后再执行）：
  单提词器：
    f=$(mktemp) && code=$(curl -q -fsS --proto '=https' -w '%{http_code}' -o "$f" https://aiwuxian.cc/app/install_lazy.sh) && [ "$code" = 200 ] && bash "$f"; rm -f "$f"
  完整 SPlayer AI 全家桶：
    f=$(mktemp) && code=$(curl -q -fsS --proto '=https' -w '%{http_code}' -o "$f" https://aiwuxian.cc/app/install_lazy.sh) && [ "$code" = 200 ] && bash "$f" --bundle; rm -f "$f"
  一键卸载：
    f=$(mktemp) && code=$(curl -q -fsS --proto '=https' -w '%{http_code}' -o "$f" https://aiwuxian.cc/app/install_lazy.sh) && [ "$code" = 200 ] && bash "$f" --uninstall; rm -f "$f"

若系统未安装 curl，也可改用 wget：
    f=$(mktemp) && wget --no-config --max-redirect=0 --https-only -qO "$f" https://aiwuxian.cc/app/install_lazy.sh && bash "$f" --bundle; rm -f "$f"

选项：
  --bundle        安装完整 Linux SPlayer-Next AI 整合包（含插件配置与双应用菜单图标）
  --uninstall     一键卸载程序、包装脚本与菜单图标（默认保留个人配置与本地歌词）
  --purge         配合 --uninstall 使用，一并删除个人配置与本地歌词目录
  -h, --help      显示此帮助信息

环境变量：
  WUXIAN_INSTALL_MODE=bundle     等同于 --bundle
  WUXIAN_VARIANT=wayland         强制选用原生 Wayland (layer-shell) 版本
  WUXIAN_VARIANT=universal       强制选用通用版 AppImage (X11 / GNOME)
  WUXIAN_NO_LAUNCH=1             安装完成后不自动启动应用
EOF
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --bundle)
            INSTALL_MODE="bundle"
            ;;
        --uninstall)
            ACTION="uninstall"
            ;;
        --purge)
            PURGE_CONFIG=1
            ;;
        -h|--help)
            print_help
            exit 0
            ;;
        *)
            log_err "未知选项：$1"
            print_help >&2
            exit 2
            ;;
    esac
    shift
done

if [[ "${PURGE_CONFIG}" == "1" && "${ACTION}" != "uninstall" ]]; then
    log_err "--purge 必须与 --uninstall 一起使用，例如：bash -s -- --uninstall --purge"
    exit 2
fi

refresh_desktop_caches() {
    if command -v update-desktop-database >/dev/null 2>&1; then
        update-desktop-database "${APP_DIR}" >/dev/null 2>&1 || true
    fi
    if command -v gtk-update-icon-cache >/dev/null 2>&1; then
        gtk-update-icon-cache -q -t -f "${XDG_DATA_HOME}/icons/hicolor" >/dev/null 2>&1 || true
    fi
}

run_uninstall() {
    log_info "开始卸载用户级 无限歌词 WuxianLyric 安装文件…"

    local removed_any=0
    local item
    for item in \
        "${APPIMAGE_PATH}" \
        "${SYMLINK_PATH}" \
        "${SPLAYER_WRAPPER_PATH}" \
        "${DESKTOP_FILE}" \
        "${SPLAYER_DESKTOP_FILE}" \
        "${AUTOSTART_FILE}" \
        "${ICON_PNG_DIR}/wuxianlyric.png" \
        "${ICON_SVG_DIR}/wuxianlyric.svg" \
        "${ICON_PNG_DIR}/splayer-next-wuxian.png" \
        "${ICON_SVG_DIR}/splayer-next-wuxian.svg"; do
        if [[ -e "${item}" || -L "${item}" ]]; then
            rm -f "${item}"
            log_ok "已移除：${item}"
            removed_any=1
        fi
    done

    # Remove .prev.* AppImage backups safely without failing when none exist
    local prev_file
    for prev_file in "${APPIMAGE_PATH}".prev.*; do
        if [[ -e "${prev_file}" || -L "${prev_file}" ]]; then
            rm -f "${prev_file}"
            log_ok "已移除旧版备份：${prev_file}"
            removed_any=1
        fi
    done

    # Remove bundle directory (and any backup siblings)
    if [[ -d "${BUNDLE_DIR}" || -L "${BUNDLE_DIR}" ]]; then
        rm -rf "${BUNDLE_DIR}"
        log_ok "已移除整合包目录：${BUNDLE_DIR}"
        removed_any=1
    fi
    local bprev
    for bprev in "${BUNDLE_BASE_DIR}"/.bundle_prev.*; do
        if [[ -e "${bprev}" || -L "${bprev}" ]]; then
            rm -rf "${bprev}"
            removed_any=1
        fi
    done

    # Remove matching Desktop shortcuts across localized Desktop dirs
    local user_desktop=""
    if command -v xdg-user-dir >/dev/null 2>&1; then
        user_desktop="$(xdg-user-dir DESKTOP 2>/dev/null || true)"
    fi
    local ddir dfile
    for ddir in "${user_desktop}" "${HOME}/Desktop" "${HOME}/桌面"; do
        [[ -n "${ddir}" && "${ddir}" != "${HOME}" && -d "${ddir}" ]] || continue
        for dfile in wuxianlyric.desktop WuxianLyric.desktop splayer-next-wuxian.desktop; do
            if [[ -e "${ddir}/${dfile}" || -L "${ddir}/${dfile}" ]]; then
                rm -f "${ddir}/${dfile}"
                log_ok "已移除桌面快捷方式：${ddir}/${dfile}"
                removed_any=1
            fi
        done
    done

    if [[ "${PURGE_CONFIG}" == "1" ]]; then
        if [[ -d "${CONFIG_DIR}" ]]; then
            rm -rf "${CONFIG_DIR}"
            log_ok "已清除个人配置目录：${CONFIG_DIR}"
            removed_any=1
        fi
        if [[ -d "${BUNDLE_BASE_DIR}" ]]; then
            rm -rf "${BUNDLE_BASE_DIR}"
            log_ok "已清除数据与本地歌词目录：${BUNDLE_BASE_DIR}"
            removed_any=1
        fi
    else
        if [[ -d "${CONFIG_DIR}" || -d "${BUNDLE_BASE_DIR}" ]]; then
            log_info "已保留个人配置与本地歌词目录（如需彻底清除请加 --purge 参数）。"
        fi
    fi

    refresh_desktop_caches

    if [[ -d "/opt/wuxian-lyric" ]]; then
        log_warn "检测到系统级安装包（/opt/wuxian-lyric）；如需卸载 .deb / .rpm 系统包，请运行："
        log_warn "  Ubuntu / Debian / Mint : sudo apt remove wuxian-lyric"
        log_warn "  Fedora / openSUSE      : sudo dnf remove wuxian-lyric"
    fi

    if [[ "${removed_any}" == "1" ]]; then
        log_ok "卸载完成！感谢使用 无限歌词 WuxianLyric。"
    else
        log_info "未在当前用户目录下发现可卸载的 无限歌词 安装文件。"
    fi
}

if [[ "${ACTION}" == "uninstall" ]]; then
    run_uninstall
    exit 0
fi

need_cmd() {
    command -v "$1" >/dev/null 2>&1 || {
        log_err "缺少必需命令：$1，请先安装后重试。"
        exit 1
    }
}

need_cmd sha256sum
need_cmd python3
need_cmd mktemp
if [[ "${INSTALL_MODE}" == "bundle" ]]; then
    need_cmd tar
fi

HAS_CURL=0
if command -v "curl" >/dev/null 2>&1; then
    HAS_CURL=1
else
    if command -v wget >/dev/null 2>&1; then
        log_warn "未检测到 curl（已检测到 wget；也可使用：f=\$(mktemp) && wget --no-config --max-redirect=0 --https-only -qO \"\$f\" https://aiwuxian.cc/app/install_lazy.sh && bash \"\$f\" --bundle; rm -f \"\$f\" 或先安装 curl）。"
    else
        log_warn "未检测到 curl，正在自动切换至内置 Python3 HTTPS 安全下载器…"
    fi
fi

WORK_DIR="$(mktemp -d "${TMPDIR:-/tmp}/wuxian_install.XXXXXX")"
STAGED_FILE=""
STAGE_EXTRACT=""
EXT_BACKUP_DIR=""
KEEP_BACKUPS_ON_EXIT=0
cleanup() {
    rm -rf "${WORK_DIR}"
    if [[ -n "${STAGED_FILE}" && -e "${STAGED_FILE}" ]]; then
        rm -f "${STAGED_FILE}"
    fi
    if [[ -n "${STAGE_EXTRACT}" && -d "${STAGE_EXTRACT}" ]]; then
        rm -rf "${STAGE_EXTRACT}"
    fi
    if [[ "${KEEP_BACKUPS_ON_EXIT}" != "1" && -n "${EXT_BACKUP_DIR}" && -d "${EXT_BACKUP_DIR}" ]]; then
        rm -rf "${EXT_BACKUP_DIR}"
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

# Python3 fallback downloader enforcing the EXACT same hop-by-hop HTTPS allowlist & ProxyError direct retry
fetch_verified_https_python() {
    local url="$1"
    local out_file="$2"
    local show_progress="${3:-0}"
    python3 - "${url}" "${out_file}" "${show_progress}" "${MAX_REDIRECT_HOPS}" <<'PY'
import os, pathlib, sys, urllib.error, urllib.request
from urllib.parse import urljoin, urlparse

start_url, out_path_str, show_prog, max_hops = sys.argv[1], sys.argv[2], sys.argv[3] == "1", int(sys.argv[4])
allowed_hosts = {
    "aiwuxian.cc",
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
}

def check_url(raw: str) -> str:
    parsed = urlparse(raw)
    host = (parsed.hostname or "").lower()
    if parsed.scheme.lower() != "https" or not host or parsed.username or parsed.password or parsed.port not in (None, 443) or host not in allowed_hosts:
        raise SystemExit(f"拒绝不受信任的下载地址：{raw}")
    return raw

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

def open_once(target_url: str, *, direct: bool):
    handlers = [_NoRedirect()]
    if direct:
        handlers.append(urllib.request.ProxyHandler({}))
    opener = urllib.request.build_opener(*handlers)
    req = urllib.request.Request(target_url, headers={"User-Agent": "WuxianLyric-Installer/3.0.3"})
    return opener.open(req, timeout=30)

has_proxy = bool(any(os.environ.get(k) for k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY", "all_proxy", "ALL_PROXY")))
current_url = check_url(start_url)

for _ in range(max_hops + 1):
    try:
        try:
            resp = open_once(current_url, direct=False)
        except urllib.error.URLError as exc:
            if has_proxy and not isinstance(exc, urllib.error.HTTPError):
                print("[WARN] 检测到代理连接失败，自动尝试直连官方源…", file=sys.stderr)
                resp = open_once(current_url, direct=True)
            else:
                raise
    except urllib.error.HTTPError as he:
        if he.code in (301, 302, 303, 307, 308):
            loc = he.headers.get("Location") or ""
            he.close()
            if not loc:
                raise SystemExit("重定向缺少 Location 头")
            current_url = check_url(urljoin(current_url, loc))
            continue
        raise SystemExit(f"服务器返回异常状态码 HTTP {he.code}：{current_url}")
    with resp:
        total = int(resp.headers.get("Content-Length") or 0) if str(resp.headers.get("Content-Length") or "").isdigit() else 0
        received = 0
        out_path = pathlib.Path(out_path_str)
        with out_path.open("wb") as fh:
            while True:
                chunk = resp.read(262144)
                if not chunk:
                    break
                fh.write(chunk)
                received += len(chunk)
                if show_prog and total > 0:
                    pct = min(100, int(received * 100 / total))
                    print(f"\r  下载进度：{pct:3d}% ({received / 1048576:.1f} / {total / 1048576:.1f} MB)", end="", flush=True)
        if show_prog and total > 0:
            print("")
        sys.exit(0)

raise SystemExit(f"重定向次数超过安全上限 ({max_hops})，已中止。")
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

    if [[ "${HAS_CURL}" != "1" ]]; then
        fetch_verified_https_python "${current_url}" "${out_file}" "${show_progress}"
        return $?
    fi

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

write_fuse2_safe_wrapper() {
    local wrapper_path="$1"
    local target_appimage="$2"
    local tmp_wrap
    tmp_wrap="$(mktemp "${BIN_DIR}/.wuxian-lyric.wrap.XXXXXX")"
    cat > "${tmp_wrap}" <<EOF
#!/usr/bin/env bash
set -euo pipefail
APPIMAGE=$(printf '%q' "${target_appimage}")
if [[ ! -x "\${APPIMAGE}" ]]; then
    echo "[WuxianLyric] 未找到可执行文件：\${APPIMAGE}" >&2
    exit 1
fi
has_fuse2() {
    [[ -c /dev/fuse && -r /dev/fuse && -w /dev/fuse ]] || return 1
    if command -v ldconfig >/dev/null 2>&1 && ldconfig -p 2>/dev/null | grep -q 'libfuse\\.so\\.2'; then
        return 0
    fi
    local candidate
    for candidate in \\
        /usr/lib/x86_64-linux-gnu/libfuse.so.2 \\
        /usr/lib/aarch64-linux-gnu/libfuse.so.2 \\
        /usr/lib64/libfuse.so.2 \\
        /usr/lib/libfuse.so.2 \\
        /lib/x86_64-linux-gnu/libfuse.so.2 \\
        /lib64/libfuse.so.2; do
        [[ -e "\${candidate}" ]] && return 0
    done
    return 1
}
if has_fuse2; then
    exec "\${APPIMAGE}" "\$@"
else
    exec env APPIMAGE_EXTRACT_AND_RUN=1 "\${APPIMAGE}" "\$@"
fi
EOF
    chmod 0755 "${tmp_wrap}"
    mv -f "${tmp_wrap}" "${wrapper_path}"
}

log_info "正在获取最新 Linux 版本清单：${MANIFEST_URL}"
MANIFEST_FILE="${WORK_DIR}/linux_version.json"
fetch_verified_https "${MANIFEST_URL}" "${MANIFEST_FILE}" 0

# ------------------------------------------------------------------------------
# Mode A: --bundle (Full Linux SPlayer-Next AI Bundle)
# ------------------------------------------------------------------------------
if [[ "${INSTALL_MODE}" == "bundle" ]]; then
    BUNDLE_ENV="${WORK_DIR}/bundle.env"
    python3 - "${MANIFEST_FILE}" "${BUNDLE_ENV}" <<'PY'
import json, pathlib, re, shlex, sys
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

version = str(data.get("version") or data.get("tag_name") or "").strip().lstrip("vV")
bundle_url = str(data.get("bundle_url") or "").strip()
bundle_sha = str(data.get("bundle_sha256") or "").strip().lower()
try:
    bundle_size = max(0, int(data.get("bundle_size") or 0))
except (TypeError, ValueError):
    bundle_size = 0

if not version or not bundle_url:
    raise SystemExit("版本清单尚未包含 Linux SPlayer-Next 整合包 (bundle_url)，请先使用单提词器安装或前往官网下载。")
if not is_trusted_https(bundle_url):
    raise SystemExit(f"拒绝不受信任的整合包下载地址：{bundle_url}")
if not re.fullmatch(r"[0-9a-f]{64}", bundle_sha):
    raise SystemExit("版本清单缺少有效的整合包 64 位 SHA-256 校验值")

out_path.write_text(
    "\n".join([
        f"VERSION={shlex.quote(version)}",
        f"BUNDLE_URL={shlex.quote(bundle_url)}",
        f"BUNDLE_SHA256={shlex.quote(bundle_sha)}",
        f"BUNDLE_SIZE={shlex.quote(str(bundle_size))}",
    ]) + "\n",
    encoding="utf-8",
)
PY

    # shellcheck disable=SC1090
    source "${BUNDLE_ENV}"

    log_info "发现最新版本：WuxianLyric Linux SPlayer-Next AI 整合包 v${VERSION}"
    mkdir -p "${BIN_DIR}" "${APP_DIR}" "${ICON_PNG_DIR}" "${ICON_SVG_DIR}" "${BUNDLE_BASE_DIR}"

    STAGED_FILE="$(mktemp "${WORK_DIR}/WuxianBundle.XXXXXX.tar.gz")"
    log_info "正在下载完整整合包：${BUNDLE_URL}"
    fetch_verified_https "${BUNDLE_URL}" "${STAGED_FILE}" 1

    if [[ "${BUNDLE_SIZE}" -gt 0 ]]; then
        ACTUAL_SIZE="$(wc -c < "${STAGED_FILE}" | tr -d '[:space:]')"
        if [[ "${ACTUAL_SIZE}" != "${BUNDLE_SIZE}" ]]; then
            log_err "整合包大小校验失败！预期：${BUNDLE_SIZE} 字节，实际：${ACTUAL_SIZE} 字节"
            exit 1
        fi
    fi

    log_info "正在校验整合包 SHA-256 完整性…"
    ACTUAL_SHA256="$(sha256sum "${STAGED_FILE}" | awk '{print tolower($1)}')"
    if [[ "${ACTUAL_SHA256}" != "${BUNDLE_SHA256}" ]]; then
        log_err "整合包 SHA-256 校验失败！预期：${BUNDLE_SHA256}，实际：${ACTUAL_SHA256}"
        exit 1
    fi
    log_ok "整合包 SHA-256 校验通过 (${ACTUAL_SHA256:0:16}…)"

    # P2-2: Strictly inspect RAW tar member names & allow ONLY regular files and directories!
    python3 - "${STAGED_FILE}" <<'PY'
import sys, tarfile
with tarfile.open(sys.argv[1], "r:gz") as tf:
    for m in tf.getmembers():
        raw_name = m.name
        if not raw_name or "\x00" in raw_name or "\\" in raw_name:
            raise SystemExit(f"整合包包含非法路径：{raw_name!r}")
        if raw_name.startswith("/"):
            raise SystemExit(f"整合包不允许绝对路径：{raw_name}")
        if any(part == ".." for part in raw_name.split("/")):
            raise SystemExit(f"整合包包含路径穿越分量：{raw_name}")
        if not (m.isreg() or m.isdir()):
            raise SystemExit(f"整合包仅允许普通文件和目录，拒绝特殊条目：{raw_name}")
PY

    STAGE_EXTRACT="$(mktemp -d "${BUNDLE_BASE_DIR}/.bundle_stage.XXXXXX")"
    log_info "正在解压整合包至暂存目录…"
    tar -xzf "${STAGED_FILE}" -C "${STAGE_EXTRACT}"
    rm -f "${STAGED_FILE}"
    STAGED_FILE=""

    EXTRACTED_ROOT=""
    if [[ -f "${STAGE_EXTRACT}/tools/_bootstrap_linux.sh" ]]; then
        EXTRACTED_ROOT="${STAGE_EXTRACT}"
    else
        for candidate in "${STAGE_EXTRACT}"/*; do
            if [[ -d "${candidate}" && -f "${candidate}/tools/_bootstrap_linux.sh" ]]; then
                EXTRACTED_ROOT="${candidate}"
                break
            fi
        done
    fi
    if [[ -z "${EXTRACTED_ROOT}" ]]; then
        log_err "整合包目录结构异常：未找到 tools/_bootstrap_linux.sh"
        exit 1
    fi

    # P1-04 / P1-2: Refuse symlinked SPlayer/Wuxian config paths so backup/rollback can never
    # copy only a link while leaving mutations in the symlink target unrecoverable.
    SYMLINK_GUARD_PATHS=(
        "${XDG_CONFIG_HOME}/splayer-next"
        "${XDG_CONFIG_HOME}/splayer-next/app-data"
        "${XDG_CONFIG_HOME}/splayer-next/app-data/config"
        "${XDG_CONFIG_HOME}/splayer-next/app-data/config/settings.json"
        "${XDG_CONFIG_HOME}/splayer-next/app-data/plugins"
        "${XDG_CONFIG_HOME}/splayer-next/app-data/plugins/manifest.json"
        "${XDG_CONFIG_HOME}/splayer-next/app-data/plugins/scripts"
        "${XDG_CONFIG_HOME}/SPlayer-Next"
        "${XDG_CONFIG_HOME}/SPlayer-Next/app-data"
        "${XDG_CONFIG_HOME}/SPlayer-Next/app-data/config"
        "${XDG_CONFIG_HOME}/SPlayer-Next/app-data/config/settings.json"
        "${XDG_CONFIG_HOME}/SPlayer-Next/app-data/plugins"
        "${XDG_CONFIG_HOME}/SPlayer-Next/app-data/plugins/manifest.json"
        "${XDG_CONFIG_HOME}/SPlayer-Next/app-data/plugins/scripts"
        "${CONFIG_DIR}"
        "${CONFIG_DIR}/wuxian_v3_settings.json"
    )
    for guard_path in "${SYMLINK_GUARD_PATHS[@]}"; do
        if [[ -L "${guard_path}" ]]; then
            log_err "检测到符号链接配置路径（${guard_path}），为避免备份与回滚不完整，已安全中止 --bundle 安装。"
            exit 1
        fi
    done

    # Back up existing bundle directory, wrappers, desktop entries, AND SPlayer/Wuxian configs
    # touched by --install-shortcuts for verified atomic rollback (never deleting backups if rollback fails!).
    EXT_BACKUP_DIR="$(mktemp -d "${BUNDLE_BASE_DIR}/.ext_backup.XXXXXX")"
    EXT_TARGETS=(
        "${SYMLINK_PATH}"
        "${SPLAYER_WRAPPER_PATH}"
        "${DESKTOP_FILE}"
        "${SPLAYER_DESKTOP_FILE}"
        "${XDG_CONFIG_HOME}/splayer-next/app-data"
        "${XDG_CONFIG_HOME}/SPlayer-Next/app-data"
        "${CONFIG_DIR}/wuxian_v3_settings.json"
    )
    ext_idx=0
    for ext_target in "${EXT_TARGETS[@]}"; do
        if [[ -e "${ext_target}" || -L "${ext_target}" ]]; then
            if ! cp -a "${ext_target}" "${EXT_BACKUP_DIR}/item_${ext_idx}"; then
                log_err "备份现有文件/配置失败（${ext_target}），已中止安装并保持原状。"
                exit 1
            fi
        fi
        ext_idx=$((ext_idx + 1))
    done

    BUNDLE_BACKUP=""
    rollback_bundle_install() {
        local rollback_ok=1

        # 1. Restore bundle directory without destroying existing state before verified swap
        if [[ -n "${BUNDLE_BACKUP}" && -e "${BUNDLE_BACKUP}" ]]; then
            local broken_bundle=""
            if [[ -e "${BUNDLE_DIR}" || -L "${BUNDLE_DIR}" ]]; then
                broken_bundle="$(mktemp -d "${BUNDLE_BASE_DIR}/.bundle_failed.XXXXXX")" || rollback_ok=0
                if [[ -n "${broken_bundle}" ]]; then
                    if ! mv "${BUNDLE_DIR}" "${broken_bundle}/failed"; then
                        rmdir "${broken_bundle}" 2>/dev/null || true
                        broken_bundle=""
                        rollback_ok=0
                    fi
                fi
            fi
            if [[ ! -e "${BUNDLE_DIR}" && ! -L "${BUNDLE_DIR}" ]]; then
                if mv "${BUNDLE_BACKUP}" "${BUNDLE_DIR}"; then
                    BUNDLE_BACKUP=""
                    if [[ -n "${broken_bundle}" && -d "${broken_bundle}" ]]; then
                        rm -rf "${broken_bundle}" 2>/dev/null || true
                    fi
                else
                    rollback_ok=0
                fi
            else
                rollback_ok=0
            fi
        elif [[ -e "${BUNDLE_DIR}" || -L "${BUNDLE_DIR}" ]]; then
            if ! rm -rf "${BUNDLE_DIR}" || [[ -e "${BUNDLE_DIR}" || -L "${BUNDLE_DIR}" ]]; then
                rollback_ok=0
            fi
        fi

        # 2. Restore all external wrappers, desktop entries, and SPlayer/Wuxian configs safely:
        #    ALWAYS copy backup to a temp sibling in the target's parent BEFORE moving into place!
        local idx=0
        local tgt bak parent_dir restore_stage
        for tgt in "${EXT_TARGETS[@]}"; do
            bak="${EXT_BACKUP_DIR}/item_${idx}"
            if [[ -e "${bak}" || -L "${bak}" ]]; then
                parent_dir="$(dirname -- "${tgt}")"
                if ! mkdir -p "${parent_dir}"; then
                    rollback_ok=0
                else
                    restore_stage="$(mktemp -d "${parent_dir}/.wuxian_restore.XXXXXX" 2>/dev/null || true)"
                    if [[ -z "${restore_stage}" ]]; then
                        rollback_ok=0
                    elif ! cp -a "${bak}" "${restore_stage}/restored"; then
                        rm -rf "${restore_stage}" 2>/dev/null || true
                        rollback_ok=0
                    else
                        if [[ -d "${bak}" && ! -L "${bak}" ]]; then
                            # Directory restore: move partial/new target aside first, then swap restored dir in
                            if [[ -e "${tgt}" || -L "${tgt}" ]]; then
                                if ! mv "${tgt}" "${restore_stage}/failed"; then
                                    rm -rf "${restore_stage}" 2>/dev/null || true
                                    rollback_ok=0
                                    idx=$((idx + 1))
                                    continue
                                fi
                            fi
                            if mv "${restore_stage}/restored" "${tgt}"; then
                                rm -rf "${restore_stage}" 2>/dev/null || true
                            else
                                if [[ -e "${restore_stage}/failed" && ! -e "${tgt}" ]]; then
                                    mv "${restore_stage}/failed" "${tgt}" 2>/dev/null || true
                                fi
                                rm -rf "${restore_stage}" 2>/dev/null || true
                                rollback_ok=0
                            fi
                        else
                            # File/symlink restore: atomic mv -f after verified cp -a
                            if mv -f "${restore_stage}/restored" "${tgt}"; then
                                rmdir "${restore_stage}" 2>/dev/null || true
                            else
                                rm -rf "${restore_stage}" 2>/dev/null || true
                                rollback_ok=0
                            fi
                        fi
                    fi
                fi
            else
                # Target did not exist prior to install: clean up any newly created file/dir and verify removal
                if [[ -e "${tgt}" || -L "${tgt}" ]]; then
                    if ! rm -rf "${tgt}" || [[ -e "${tgt}" || -L "${tgt}" ]]; then
                        rollback_ok=0
                    fi
                fi
            fi
            idx=$((idx + 1))
        done

        refresh_desktop_caches

        if [[ "${rollback_ok}" == "1" ]]; then
            rm -rf "${EXT_BACKUP_DIR}"
            EXT_BACKUP_DIR=""
            log_warn "已完整回滚至安装前状态。"
        else
            KEEP_BACKUPS_ON_EXIT=1
            log_err "回滚过程中出现错误！为防止数据丢失，已保留备份目录，请手动检查恢复："
            [[ -n "${EXT_BACKUP_DIR}" ]] && log_err "  外部文件与配置备份：${EXT_BACKUP_DIR}"
            [[ -n "${BUNDLE_BACKUP}" ]] && log_err "  旧整合包目录备份  ：${BUNDLE_BACKUP}"
        fi
    }

    if [[ -e "${BUNDLE_DIR}" ]]; then
        BUNDLE_BACKUP="${BUNDLE_BASE_DIR}/.bundle_prev.$(date +%s).$$"
        if ! mv "${BUNDLE_DIR}" "${BUNDLE_BACKUP}"; then
            rm -rf "${EXT_BACKUP_DIR}"
            EXT_BACKUP_DIR=""
            log_err "无法备份旧整合包目录，原目录保持不变。"
            exit 1
        fi
    fi

    if ! mv "${EXTRACTED_ROOT}" "${BUNDLE_DIR}"; then
        log_err "切换整合包目录失败，正在自动回滚旧版本…"
        rollback_bundle_install
        exit 1
    fi
    if [[ "${STAGE_EXTRACT}" != "${EXTRACTED_ROOT}" ]]; then
        rm -rf "${STAGE_EXTRACT}"
    fi
    STAGE_EXTRACT=""

    # Run _bootstrap_linux.sh --install-shortcuts EXACTLY ONCE for plugin sync + wrappers + desktop entries
    log_info "正在配置 SPlayer-Next 插件、双语目录并注册双应用菜单图标…"
    if ! bash "${BUNDLE_DIR}/tools/_bootstrap_linux.sh" --install-shortcuts; then
        log_err "整合包初始化失败，正在自动回滚旧版本、配置与快捷方式…"
        rollback_bundle_install
        exit 1
    fi

    if [[ -n "${BUNDLE_BACKUP}" && -d "${BUNDLE_BACKUP}" ]]; then
        rm -rf "${BUNDLE_BACKUP}"
        BUNDLE_BACKUP=""
    fi
    rm -rf "${EXT_BACKUP_DIR}"
    EXT_BACKUP_DIR=""
    log_ok "完整整合包已安装至：${BUNDLE_DIR}"

    # Launch directly via the generated FUSE2-safe wrappers (never re-running _bootstrap_linux.sh a second time!)
    if [[ "${WUXIAN_NO_LAUNCH:-0}" == "1" ]]; then
        log_info "已按 WUXIAN_NO_LAUNCH=1 跳过自动启动。"
    elif [[ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]]; then
        log_info "正在启动 SPlayer-Next 与 无限歌词 WuxianLyric v${VERSION}…"
        nohup "${SPLAYER_WRAPPER_PATH}" >/dev/null 2>&1 &
        disown || true
        sleep 1.5
        nohup "${SYMLINK_PATH}" >/dev/null 2>&1 &
        disown || true
        log_ok "安装并启动完成！享受音乐吧 🎵"
    else
        log_info "未检测到图形会话 (DISPLAY/WAYLAND_DISPLAY)，整合包已安装完成；请在桌面菜单启动「SPlayer-Next」与「无限歌词」。"
    fi
    exit 0
fi

# ------------------------------------------------------------------------------
# Mode B: Single AppImage (Default)
# ------------------------------------------------------------------------------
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
            variant_reason = "按 WUXIAN_VARIANT=wayland 选用原生 Wayland (layer-shell) 版"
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

# Generate FUSE2-safe executable wrapper script (replaces bare symlink so Ubuntu 22.04/24.04 without libfuse2 launches seamlessly!)
write_fuse2_safe_wrapper "${SYMLINK_PATH}" "${APPIMAGE_PATH}"
log_ok "已安装至：${APPIMAGE_PATH}（FUSE2 安全启动包装器：${SYMLINK_PATH}）"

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

# Create Freedesktop application menu entry using FUSE2-safe wrapper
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
Exec=${SYMLINK_PATH} %U
Icon=${ICON_REF}
Terminal=false
Categories=AudioVideo;Audio;Music;Qt;
Keywords=lyrics;music;teleprompter;wuxian;limbus;歌词;提词器;桌面歌词;灵动岛;
StartupNotify=true
StartupWMClass=cc.aiwuxian.WuxianLyric
X-AppImage-Version=${VERSION}
EOF
chmod 0755 "${DESKTOP_FILE}"

refresh_desktop_caches
log_ok "已创建应用菜单入口：${DESKTOP_FILE}"

if [[ ":${PATH}:" != *":${BIN_DIR}:"* ]]; then
    log_warn "${BIN_DIR} 尚未加入 PATH；之后也可直接从应用菜单打开「无限歌词」。"
fi

if [[ "${WUXIAN_NO_LAUNCH:-0}" == "1" ]]; then
    log_info "已按 WUXIAN_NO_LAUNCH=1 跳过自动启动。"
elif [[ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]]; then
    log_info "正在启动 无限歌词 WuxianLyric v${VERSION}…"
    nohup "${SYMLINK_PATH}" >/dev/null 2>&1 &
    disown || true
    log_ok "安装并启动完成！享受音乐吧 🎵"
else
    log_info "未检测到图形会话 (DISPLAY/WAYLAND_DISPLAY)，安装已完成；请在桌面环境运行 ${SYMLINK_PATH}。"
fi
