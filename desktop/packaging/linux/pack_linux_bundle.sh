#!/usr/bin/env bash
# ==============================================================================
# WuxianLyric (无限歌词) — Reproducible Linux SPlayer-Next AI Bundle Packager
# Packages SPlayer-Next AppImage + WuxianLyric Universal/Wayland AppImages +
# SPlayer JS plugins + beginner-friendly bootstrap & desktop icon scripts into:
#   WuxianLyric_Linux_SPlayer_AI_v<VERSION>.tar.gz (+ .sha256)
#
# Environment overrides:
#   APP_VERSION           Override version (default: parsed from version.py)
#   SRC_DIR               Repo root (default: auto-detected from script location)
#   OUT_DIR               Directory containing built AppImages & output .tar.gz
#   SPLAYER_APPIMAGE      Explicit path to SPlayer-Next-*.AppImage
#   BUILD_STAGE_ROOT      Temporary staging root (default: desktop/build/linux_bundle)
#   PUBLISH_TO_SITE=1     Copy built artifacts into SITE_APP (OFF by default)
#   SITE_APP              Website /app directory (when PUBLISH_TO_SITE=1)
# ==============================================================================

set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
DESKTOP_DIR="$(cd -- "${SCRIPT_DIR}/../.." && pwd)"
REPO_ROOT="$(cd -- "${DESKTOP_DIR}/.." && pwd)"

SRC_DIR="${SRC_DIR:-${REPO_ROOT}}"
OUT_DIR="${OUT_DIR:-${DESKTOP_DIR}/dist}"
SITE_APP="${SITE_APP:-/opt/1panel/www/sites/aiwuxian.cc/app}"
PUBLISH_TO_SITE="${PUBLISH_TO_SITE:-0}"
BUILD_STAGE_ROOT="${BUILD_STAGE_ROOT:-${DESKTOP_DIR}/build/linux_bundle}"
PYTHON_BIN="${PYTHON_BIN:-python3}"

VERSION="${APP_VERSION:-$("${PYTHON_BIN}" -c "
import pathlib, re
text = pathlib.Path('${DESKTOP_DIR}/wuxian_lyric/version.py').read_text(encoding='utf-8')
m = re.search(r'^APP_VERSION\s*=\s*[\"\x27]([^\"\x27]+)[\"\x27]', text, re.M)
print(m.group(1) if m else '3.0.1')
")}"

UNIV_SRC="${OUT_DIR}/WuxianLyric-v${VERSION}-x86_64.AppImage"
WL_SRC="${OUT_DIR}/WuxianLyric-v${VERSION}-wayland-x86_64.AppImage"
if [[ -z "${SPLAYER_APPIMAGE:-}" ]]; then
    SPLAYER_APPIMAGE="$(find "${OUT_DIR}" -maxdepth 1 -name 'SPlayer-Next-*-x86_64.AppImage' -type f 2>/dev/null | sort | tail -n 1 || true)"
fi

if [[ ! -f "${UNIV_SRC}" ]]; then
    echo "[ERROR] Universal WuxianLyric AppImage not found: ${UNIV_SRC}" >&2
    exit 1
fi
if [[ -z "${SPLAYER_APPIMAGE}" || ! -f "${SPLAYER_APPIMAGE}" ]]; then
    echo "[ERROR] SPlayer-Next AppImage not found in ${OUT_DIR}. Set SPLAYER_APPIMAGE=<path>." >&2
    exit 1
fi
SP_FILENAME="$(basename -- "${SPLAYER_APPIMAGE}")"

PLUGINS_SRC=""
for candidate in \
    "${SRC_DIR}/pc-extension/plugins" \
    "${DESKTOP_DIR}/splayer_plugin" \
    "${SRC_DIR}/splayer_plugin"; do
    if [[ -s "${candidate}/limbus-lyric-bridge.js" && -s "${candidate}/limbus-ai-assistant.js" ]]; then
        PLUGINS_SRC="${candidate}"
        break
    fi
done
if [[ -z "${PLUGINS_SRC}" ]]; then
    echo "[ERROR] Missing SPlayer JS plugins (limbus-lyric-bridge.js, limbus-ai-assistant.js)." >&2
    exit 1
fi

BUNDLE_NAME="WuxianLyric_Linux_SPlayer_AI_v${VERSION}"
STAGE="${BUILD_STAGE_ROOT}/${BUNDLE_NAME}"
TAR_OUT="${OUT_DIR}/${BUNDLE_NAME}.tar.gz"

echo "==> Packaging ${BUNDLE_NAME}.tar.gz"
echo "    VERSION  = ${VERSION}"
echo "    OUT_DIR  = ${OUT_DIR}"
echo "    SPLAYER  = ${SP_FILENAME}"

mkdir -p "${BUILD_STAGE_ROOT}" "${OUT_DIR}"
rm -rf "${STAGE}"
mkdir -p "${STAGE}/plugins" "${STAGE}/tools"

cp -f "${UNIV_SRC}" "${STAGE}/WuxianLyric-v${VERSION}-x86_64.AppImage"
if [[ -f "${WL_SRC}" ]]; then
    cp -f "${WL_SRC}" "${STAGE}/WuxianLyric-v${VERSION}-wayland-x86_64.AppImage"
else
    echo "    [WARN] Wayland AppImage not found (${WL_SRC}); bundle will use universal AppImage only."
fi
cp -f "${SPLAYER_APPIMAGE}" "${STAGE}/${SP_FILENAME}"
cp -f "${PLUGINS_SRC}/limbus-lyric-bridge.js" "${STAGE}/plugins/limbus-lyric-bridge.js"
cp -f "${PLUGINS_SRC}/limbus-ai-assistant.js" "${STAGE}/plugins/limbus-ai-assistant.js"
if [[ -s "${DESKTOP_DIR}/wuxian_lyric/assets/app_logo_256.png" ]]; then
    cp -f "${DESKTOP_DIR}/wuxian_lyric/assets/app_logo_256.png" "${STAGE}/tools/wuxianlyric.png"
fi
chmod 0755 "${STAGE}"/*.AppImage

MIN_GLIBC="$(cat "${OUT_DIR}/wayland_min_glibc.txt" 2>/dev/null | tr -d '[:space:]' || echo "2.38")"
if [[ ! "${MIN_GLIBC}" =~ ^[0-9]+\.[0-9]+$ ]]; then
    MIN_GLIBC="2.38"
fi

cat > "${STAGE}/tools/_bootstrap_linux.sh" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
BUNDLE_ROOT="$(cd -- "${SCRIPT_DIR}/.." && pwd)"

MODE="launch"
case "${1:-}" in
    --install-shortcuts) MODE="install_shortcuts" ;;
    --repair-only)       MODE="repair_only" ;;
    --remove-shortcuts)  MODE="remove_shortcuts" ;;
    "" )                 MODE="launch" ;;
    -h|--help)
        echo "Usage: bash tools/_bootstrap_linux.sh [--install-shortcuts|--repair-only|--remove-shortcuts]"
        exit 0
        ;;
    *)
        echo "[ERR] 未知参数：$1" >&2
        exit 2
        ;;
esac

APP_VERSION="__APP_VERSION__"
SP_APPIMAGE="${BUNDLE_ROOT}/__SP_FILENAME__"
WL_APPIMAGE="${BUNDLE_ROOT}/WuxianLyric-v${APP_VERSION}-wayland-x86_64.AppImage"
UNIV_APPIMAGE="${BUNDLE_ROOT}/WuxianLyric-v${APP_VERSION}-x86_64.AppImage"
PLUGINS_SRC="${BUNDLE_ROOT}/plugins"
WAYLAND_MIN_GLIBC="__WAYLAND_MIN_GLIBC__"

XDG_DATA_HOME="${XDG_DATA_HOME:-${HOME}/.local/share}"
XDG_CONFIG_HOME="${XDG_CONFIG_HOME:-${HOME}/.config}"
export XDG_DATA_HOME XDG_CONFIG_HOME

BIN_DIR="${HOME}/.local/bin"
APP_DIR="${XDG_DATA_HOME}/applications"
ICON_PNG_DIR="${XDG_DATA_HOME}/icons/hicolor/256x256/apps"
ICON_SVG_DIR="${XDG_DATA_HOME}/icons/hicolor/scalable/apps"
WX_WRAPPER="${BIN_DIR}/wuxian-lyric"
SP_WRAPPER="${BIN_DIR}/splayer-next-wuxian"
WX_DESKTOP="${APP_DIR}/wuxianlyric.desktop"
SP_DESKTOP="${APP_DIR}/splayer-next-wuxian.desktop"

refresh_desktop_caches() {
    if command -v update-desktop-database >/dev/null 2>&1; then
        update-desktop-database "${APP_DIR}" >/dev/null 2>&1 || true
    fi
    if command -v gtk-update-icon-cache >/dev/null 2>&1; then
        gtk-update-icon-cache -q -t -f "${XDG_DATA_HOME}/icons/hicolor" >/dev/null 2>&1 || true
    fi
}

if [[ "${MODE}" == "remove_shortcuts" ]]; then
    for f in \
        "${WX_WRAPPER}" \
        "${SP_WRAPPER}" \
        "${WX_DESKTOP}" \
        "${SP_DESKTOP}" \
        "${ICON_PNG_DIR}/wuxianlyric.png" \
        "${ICON_SVG_DIR}/wuxianlyric.svg" \
        "${ICON_PNG_DIR}/splayer-next-wuxian.png" \
        "${ICON_SVG_DIR}/splayer-next-wuxian.svg"; do
        if [[ -e "${f}" || -L "${f}" ]]; then
            rm -f "${f}"
            echo "[OK] 已移除：${f}"
        fi
    done
    refresh_desktop_caches
    echo "[OK] 应用菜单图标与启动包装脚本已清理完成（整合包本体与个人配置均保留）。"
    exit 0
fi

printf '\033[1;35m============================================================\033[0m\n'
printf '\033[1;35m  无限歌词 + SPlayer-Next AI Linux 整合包 v%s · 初始化\033[0m\n' "${APP_VERSION}"
printf '\033[1;35m============================================================\033[0m\n\n'

if [[ ! -f "${SP_APPIMAGE}" || ! -f "${UNIV_APPIMAGE}" ]]; then
    echo "[ERR] 未找到完整的 SPlayer-Next 或 WuxianLyric AppImage，请先完整解压压缩包后再运行！" >&2
    exit 1
fi
chmod +x "${SP_APPIMAGE}" "${UNIV_APPIMAGE}"
[[ -f "${WL_APPIMAGE}" ]] && chmod +x "${WL_APPIMAGE}"

# 1. Configure SPlayer-Next plugins, External API (14558), MCP (14559), local bilingual lyrics & WuxianLyric v3 starter config
python3 - "${PLUGINS_SRC}" "${WAYLAND_MIN_GLIBC}" "${APP_VERSION}" <<'PY'
import hashlib, json, os, pathlib, re, shutil, sys, tempfile, time

plugins_src = pathlib.Path(sys.argv[1])
app_version = sys.argv[3]

xdg_cfg = pathlib.Path(os.environ.get("XDG_CONFIG_HOME") or (pathlib.Path.home() / ".config"))
xdg_data = pathlib.Path(os.environ.get("XDG_DATA_HOME") or (pathlib.Path.home() / ".local" / "share"))

wuxian_cfg_dir = xdg_cfg / "WuxianLyric"
wuxian_lyrics_dir = xdg_data / "WuxianLyric" / "splayer_lyrics"
wuxian_cfg_dir.mkdir(parents=True, exist_ok=True)
wuxian_lyrics_dir.mkdir(parents=True, exist_ok=True)

# SPlayer-Next Linux AppImage package.json name is "splayer-next" -> ~/.config/splayer-next/app-data.
# If ~/.config/SPlayer-Next already exists, sync it too so both layouts stay consistent.
sp_roots = [xdg_cfg / "splayer-next" / "app-data"]
legacy_root = xdg_cfg / "SPlayer-Next" / "app-data"
if (xdg_cfg / "SPlayer-Next").exists() and legacy_root not in sp_roots:
    sp_roots.append(legacy_root)

def atomic_write_bytes(path: pathlib.Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=str(path.parent),
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as fh:
            tmp_path = pathlib.Path(fh.name)
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, path)
        tmp_path = None
    finally:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)

def atomic_write_json(path: pathlib.Path, obj: dict) -> None:
    atomic_write_bytes(path, (json.dumps(obj, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))

def parse_ver(raw: str) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", str(raw or ""))[:4])

specs = [
    ("limbus-lyric-bridge.js", "limbus.lyric.bridge.js"),
    ("limbus-ai-assistant.js", "limbus.ai.assistant.js"),
]

api_port = 14558

for sp_app_data in sp_roots:
    sp_plugins_dir = sp_app_data / "plugins"
    sp_scripts_dir = sp_plugins_dir / "scripts"
    sp_config_dir = sp_app_data / "config"
    sp_scripts_dir.mkdir(parents=True, exist_ok=True)
    sp_config_dir.mkdir(parents=True, exist_ok=True)

    # P0-02: If manifest.json exists but is unreadable or structurally invalid, preserve it untouched
    # and skip plugin sync rather than overwriting with an empty manifest!
    manifest_path = sp_plugins_dir / "manifest.json"
    manifest = None
    manifest_valid = True
    if manifest_path.is_file():
        try:
            loaded_manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
        except Exception as exc:
            print(f"[WARN] {manifest_path} JSON 解析失败（{exc}），已完整保留原文件并跳过插件同步。")
            manifest_valid = False
        else:
            if not isinstance(loaded_manifest, dict):
                print(f"[WARN] {manifest_path} 根节点不是 JSON 对象，已完整保留原文件并跳过插件同步。")
                manifest_valid = False
            elif "plugins" in loaded_manifest and not isinstance(loaded_manifest.get("plugins"), dict):
                print(f"[WARN] {manifest_path} 中 plugins 字段结构无效，已完整保留原文件并跳过插件同步。")
                manifest_valid = False
            else:
                manifest = loaded_manifest
    else:
        manifest = {"version": 1, "plugins": {}}

    installed_ids = []
    if manifest_valid and manifest is not None:
        manifest.setdefault("version", 1)
        plugins_map = manifest.setdefault("plugins", {})
        manifest_dirty = not manifest_path.is_file()

        for src_name, dst_name in specs:
            src_file = plugins_src / src_name
            if not src_file.is_file():
                continue
            blob = src_file.read_bytes()
            header = blob.decode("utf-8-sig", errors="ignore").split("*/", 1)[0]
            tags = dict(re.findall(r"(?m)^\s*\*\s*@(\w+)[ \t]+(.+?)\s*$", header))
            pid = tags.get("id", dst_name[:-3])
            sha1 = hashlib.sha1(blob).hexdigest()
            existing = plugins_map.get(pid) if isinstance(plugins_map.get(pid), dict) else None
            dst_file = sp_scripts_dir / dst_name
            if existing and parse_ver(existing.get("version")) > parse_ver(tags.get("version")):
                print(f"[INFO] 保留更新版本的插件 {pid} v{existing.get('version')}")
                installed_ids.append(pid)
                continue
            if dst_file.is_file():
                cur_hash = hashlib.sha1(dst_file.read_bytes()).hexdigest()
                if existing is None:
                    if cur_hash != sha1:
                        sidecar = dst_file.with_name(f"{dst_file.stem}.wuxian-new.js")
                        atomic_write_bytes(sidecar, blob)
                        print(f"[WARN] 检测到未登记在 manifest.json 中的已有插件文件 {dst_file}，已保留原件不覆盖（新版已另存为 {sidecar.name}）。")
                        continue
                elif cur_hash != sha1 and cur_hash != existing.get("hash"):
                    print(f"[WARN] 保留用户手动修改的插件 {pid}")
                    installed_ids.append(pid)
                    continue
            atomic_write_bytes(dst_file, blob)
            now_ms = int(time.time() * 1000)
            plugins_map[pid] = {
                **(existing or {}),
                "id": pid,
                "name": tags.get("name", pid),
                "version": tags.get("version", "1.0.0"),
                "description": tags.get("description", ""),
                "author": tags.get("author", "WuxianLyric"),
                "homepage": tags.get("homepage", ""),
                "apiLevel": int(tags.get("apiLevel", 2) or 2),
                "grant": (tags.get("grant") or "").split(),
                "hash": sha1,
                "fileName": dst_name,
                "installedAt": (existing or {}).get("installedAt", now_ms),
                "updatedAt": now_ms,
            }
            installed_ids.append(pid)
            manifest_dirty = True
            print(f"[OK] 已同步 SPlayer-Next 插件：{pid} v{tags.get('version', '1.0.0')} ({sp_app_data})")

        if manifest_dirty:
            atomic_write_json(manifest_path, manifest)

    sp_settings_path = sp_config_dir / "settings.json"
    sp_settings = None
    if sp_settings_path.is_file():
        try:
            loaded = json.loads(sp_settings_path.read_text(encoding="utf-8-sig"))
            if isinstance(loaded, dict):
                bak = sp_settings_path.with_name("settings.json.bak_before_limbus")
                if not bak.exists():
                    shutil.copy2(sp_settings_path, bak)
                sp_settings = loaded
            else:
                print(f"[WARN] {sp_settings_path} 格式异常，已保留原文件不覆盖。")
        except Exception:
            print(f"[WARN] {sp_settings_path} 解析失败，已保留原文件不覆盖。")
    else:
        sp_settings = {"__configVersion": 3}

    if sp_settings is not None:
        ext_api = sp_settings.get("externalApi")
        if not isinstance(ext_api, dict):
            ext_api = {}
            sp_settings["externalApi"] = ext_api
        ext_api["enabled"] = True
        ext_api.setdefault("wsEnabled", False)
        ext_api.setdefault("allowLan", False)
        if not ext_api.get("port"):
            ext_api["port"] = 14558
        api_port = int(ext_api["port"])

        mcp_cfg = sp_settings.get("mcp")
        if not isinstance(mcp_cfg, dict):
            mcp_cfg = {}
            sp_settings["mcp"] = mcp_cfg
        mcp_cfg.setdefault("enabled", True)
        if not mcp_cfg.get("port"):
            mcp_cfg["port"] = 14559
        mcp_cfg.setdefault("accessKey", "")

        local_lyric = sp_settings.get("localLyric")
        if not isinstance(local_lyric, dict):
            local_lyric = {}
            sp_settings["localLyric"] = local_lyric
        local_lyric["enableLocalLyricOverride"] = True
        dirs = local_lyric.get("repoDirs")
        if not isinstance(dirs, list):
            dirs = []
        lyrics_dir_str = str(wuxian_lyrics_dir)
        if lyrics_dir_str not in [str(x) for x in dirs]:
            dirs.append(lyrics_dir_str)
        local_lyric["repoDirs"] = dirs

        plugins_cfg = sp_settings.get("plugins")
        if not isinstance(plugins_cfg, dict):
            plugins_cfg = {}
            sp_settings["plugins"] = plugins_cfg
        enabled_map = plugins_cfg.get("enabled")
        if not isinstance(enabled_map, dict):
            enabled_map = {}
            plugins_cfg["enabled"] = enabled_map
        for pid in installed_ids:
            enabled_map.setdefault(pid, True)

        atomic_write_json(sp_settings_path, sp_settings)
        print(f"[OK] 已启用 SPlayer-Next 外部 API ({api_port}) 与本地双语歌词目录：{lyrics_dir_str}")

v3_cfg_path = wuxian_cfg_dir / "wuxian_v3_settings.json"
if not v3_cfg_path.is_file():
    atomic_write_json(v3_cfg_path, {
        "general": {
            "selected_player": "splayer",
            "mode_preference": "super",
        },
        "splayer": {
            "enabled": True,
            "host": "127.0.0.1",
            "port": api_port,
            "auto_discover": True,
            "bridge_port": 14568,
        },
    })
    print(f"[OK] 已写入无限歌词 v{app_version} 首次配置（默认直连 SPlayer-Next 超级模式）")
else:
    print("[INFO] 检测到已有无限歌词配置，已完整保留你的个人设置。")
PY

# 2. Choose Native Wayland vs Universal WuxianLyric AppImage automatically
CHOSEN_WUXIAN="$(python3 - "${WL_APPIMAGE}" "${UNIV_APPIMAGE}" "${WAYLAND_MIN_GLIBC}" <<'PY'
import os, pathlib, platform, re, sys
wl_path, univ_path, min_glibc_s = sys.argv[1], sys.argv[2], sys.argv[3]
req = (os.environ.get("WUXIAN_VARIANT") or "").strip().lower()
def pv(s): return tuple(int(x) for x in re.findall(r"\d+", str(s or ""))[:3])
libc_name, libc_ver = platform.libc_ver()
host_glibc = pv(libc_ver) if "glibc" in (libc_name or "").lower() else ()
min_glibc = pv(min_glibc_s) or (2, 38)
is_wl = (os.environ.get("XDG_SESSION_TYPE") or "").strip().lower() == "wayland" or bool((os.environ.get("WAYLAND_DISPLAY") or "").strip())
raw_de = " ".join(os.environ.get(k, "") for k in ("XDG_CURRENT_DESKTOP", "XDG_SESSION_DESKTOP", "DESKTOP_SESSION")).lower()
ls_de = bool(os.environ.get("HYPRLAND_INSTANCE_SIGNATURE") or os.environ.get("SWAYSOCK") or os.environ.get("NIRI_SOCKET") or os.environ.get("WAYFIRE_CONFIG_FILE") or any(k in raw_de for k in ("kde", "plasma", "hyprland", "sway", "niri", "river", "labwc", "wayfire")))
if req in ("universal", "x11", "fallback") or not pathlib.Path(wl_path).is_file():
    print(univ_path)
elif req == "wayland" and (not host_glibc or host_glibc >= min_glibc):
    print(wl_path)
elif is_wl and ls_de and host_glibc and host_glibc >= min_glibc:
    print(wl_path)
else:
    print(univ_path)
PY
)"

echo "[OK] 选定无限歌词本体：${CHOSEN_WUXIAN##*/}"

# 3. Install FUSE2-safe wrappers & desktop application menu icons for BOTH apps
# P1-05: Keep SPlayer-Next Electron sandbox enabled by default; opt-in --no-sandbox ONLY via WUXIAN_SPLAYER_NO_SANDBOX=1.
# P2-3: Require /dev/fuse to be a readable+writable character device AND libfuse.so.2 present.
write_fuse2_wrapper() {
    local dst="$1"
    local target_bin="$2"
    local wrapper_kind="${3:-wuxian}"
    local tmp_w
    tmp_w="$(mktemp "${BIN_DIR}/.wuxian_wrap.XXXXXX")"
    cat > "${tmp_w}" <<WRAP
#!/usr/bin/env bash
set -euo pipefail
APPIMAGE=$(printf '%q' "${target_bin}")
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
EXTRA_ARGS=()
WRAP
    if [[ "${wrapper_kind}" == "splayer" ]]; then
        cat >> "${tmp_w}" <<'WRAP_SP'
if [[ "${WUXIAN_SPLAYER_NO_SANDBOX:-0}" == "1" ]]; then
    EXTRA_ARGS+=(--no-sandbox)
fi
WRAP_SP
    fi
    cat >> "${tmp_w}" <<'WRAP_TAIL'
if has_fuse2; then
    exec "${APPIMAGE}" ${EXTRA_ARGS[@]+"${EXTRA_ARGS[@]}"} "$@"
else
    exec env APPIMAGE_EXTRACT_AND_RUN=1 "${APPIMAGE}" ${EXTRA_ARGS[@]+"${EXTRA_ARGS[@]}"} "$@"
fi
WRAP_TAIL
    chmod 0755 "${tmp_w}"
    mv -f "${tmp_w}" "${dst}"
}

install_bundle_shortcuts() {
    mkdir -p "${BIN_DIR}" "${APP_DIR}" "${ICON_PNG_DIR}" "${ICON_SVG_DIR}"

    write_fuse2_wrapper "${WX_WRAPPER}" "${CHOSEN_WUXIAN}" "wuxian"
    write_fuse2_wrapper "${SP_WRAPPER}" "${SP_APPIMAGE}" "splayer"

    local extract_tmp
    extract_tmp="$(mktemp -d "${TMPDIR:-/tmp}/wuxian_icon_ext.XXXXXX")"

    # WuxianLyric icon
    local wx_icon_ref="wuxianlyric"
    if [[ -s "${BUNDLE_ROOT}/tools/wuxianlyric.png" ]]; then
        cp -f "${BUNDLE_ROOT}/tools/wuxianlyric.png" "${ICON_PNG_DIR}/wuxianlyric.png"
        wx_icon_ref="${ICON_PNG_DIR}/wuxianlyric.png"
    elif (cd "${extract_tmp}" && APPIMAGE_EXTRACT_AND_RUN=1 "${CHOSEN_WUXIAN}" --appimage-extract wuxianlyric.png >/dev/null 2>&1) \
        && [[ -s "${extract_tmp}/squashfs-root/wuxianlyric.png" ]]; then
        cp -f "${extract_tmp}/squashfs-root/wuxianlyric.png" "${ICON_PNG_DIR}/wuxianlyric.png"
        wx_icon_ref="${ICON_PNG_DIR}/wuxianlyric.png"
    else
        cat > "${ICON_SVG_DIR}/wuxianlyric.svg" <<'SVG'
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128">
  <rect x="6" y="6" width="116" height="116" rx="28" fill="#1A1124" stroke="#E6A9CC" stroke-width="3"/>
  <path d="M64 18 L74 44 L100 34 L84 58 L110 64 L84 70 L100 94 L74 84 L64 110 L54 84 L28 94 L44 70 L18 64 L44 58 L28 34 L54 44 Z" fill="#E6A9CC"/>
  <circle cx="64" cy="64" r="9" fill="#1A1124"/>
</svg>
SVG
        wx_icon_ref="${ICON_SVG_DIR}/wuxianlyric.svg"
    fi

    # SPlayer-Next icon (extract from AppImage when runnable, with crisp SVG fallback)
    local sp_icon_ref="splayer-next-wuxian"
    rm -rf "${extract_tmp}/squashfs-root"
    if (cd "${extract_tmp}" && APPIMAGE_EXTRACT_AND_RUN=1 "${SP_APPIMAGE}" --appimage-extract '.DirIcon' >/dev/null 2>&1) \
        && [[ -s "${extract_tmp}/squashfs-root/.DirIcon" ]]; then
        cp -fL "${extract_tmp}/squashfs-root/.DirIcon" "${ICON_PNG_DIR}/splayer-next-wuxian.png"
        sp_icon_ref="${ICON_PNG_DIR}/splayer-next-wuxian.png"
    elif (cd "${extract_tmp}" && APPIMAGE_EXTRACT_AND_RUN=1 "${SP_APPIMAGE}" --appimage-extract 'usr/share/icons/hicolor/256x256/apps/*.png' >/dev/null 2>&1); then
        local found_sp_png
        found_sp_png="$(find "${extract_tmp}/squashfs-root" -name '*.png' -size +0c 2>/dev/null | head -n 1 || true)"
        if [[ -n "${found_sp_png}" ]]; then
            cp -fL "${found_sp_png}" "${ICON_PNG_DIR}/splayer-next-wuxian.png"
            sp_icon_ref="${ICON_PNG_DIR}/splayer-next-wuxian.png"
        fi
    fi
    if [[ "${sp_icon_ref}" == "splayer-next-wuxian" ]]; then
        cat > "${ICON_SVG_DIR}/splayer-next-wuxian.svg" <<'SVG'
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128">
  <rect x="6" y="6" width="116" height="116" rx="28" fill="#18122B" stroke="#8CE4FF" stroke-width="3"/>
  <path d="M52 84 V38 L92 30 V74" fill="none" stroke="#8CE4FF" stroke-width="8" stroke-linecap="round" stroke-linejoin="round"/>
  <circle cx="42" cy="86" r="12" fill="#E6A9CC"/>
  <circle cx="82" cy="76" r="12" fill="#8CE4FF"/>
</svg>
SVG
        sp_icon_ref="${ICON_SVG_DIR}/splayer-next-wuxian.svg"
    fi
    rm -rf "${extract_tmp}"

    cat > "${WX_DESKTOP}" <<DESK
[Desktop Entry]
Type=Application
Version=1.0
Name=WuxianLyric
Name[zh_CN]=无限歌词
GenericName=Desktop Floating Lyrics
GenericName[zh_CN]=桌面三形态悬浮歌词提词器
Comment=Cross-platform 3-mode floating lyrics teleprompter, desktop bar & dynamic island
Comment[zh_CN]=跨平台三形态全屏艺术字 / 经典桌面歌词 / 顶部灵动岛提词器
Exec=${WX_WRAPPER} %U
Icon=${wx_icon_ref}
Terminal=false
Categories=AudioVideo;Audio;Music;Qt;
Keywords=lyrics;music;teleprompter;wuxian;limbus;歌词;提词器;桌面歌词;灵动岛;
StartupNotify=true
StartupWMClass=cc.aiwuxian.WuxianLyric
X-AppImage-Version=${APP_VERSION}
DESK

    cat > "${SP_DESKTOP}" <<DESK
[Desktop Entry]
Type=Application
Version=1.0
Name=SPlayer-Next (WuxianLyric)
Name[zh_CN]=SPlayer-Next 音乐（无限歌词超级模式）
GenericName=Music Player
GenericName[zh_CN]=配套 SPlayer-Next 超级模式播放器
Comment=SPlayer-Next bundled with WuxianLyric lyric bridge & AI assistant
Comment[zh_CN]=内置无限歌词直连桥接与 AI 音乐助手的 SPlayer-Next 播放器
Exec=${SP_WRAPPER} %U
Icon=${sp_icon_ref}
Terminal=false
Categories=AudioVideo;Audio;Music;Player;
Keywords=music;player;splayer;wuxian;lyrics;音乐;播放器;
StartupNotify=true
DESK

    chmod 0755 "${WX_DESKTOP}" "${SP_DESKTOP}"
    refresh_desktop_caches
    echo "[OK] 已生成 FUSE2 安全启动包装器与双应用菜单图标："
    echo "     • ${WX_WRAPPER} -> ${WX_DESKTOP}"
    echo "     • ${SP_WRAPPER} -> ${SP_DESKTOP}"
}

install_bundle_shortcuts

if [[ "${MODE}" == "install_shortcuts" ]]; then
    echo ""
    echo "[OK] 整合包插件配置与双应用菜单图标已就绪！"
    exit 0
fi

if [[ "${MODE}" == "repair_only" ]]; then
    echo ""
    echo "[OK] 插件、连接配置与菜单图标修复完成！如 SPlayer-Next 正在运行，请完全退出后重新启动生效。"
    exit 0
fi

if [[ "${WUXIAN_NO_LAUNCH:-0}" == "1" ]]; then
    echo "[INFO] 已按 WUXIAN_NO_LAUNCH=1 跳过自动启动。"
    exit 0
fi

# 4. Precise per-UID process check (P1-01): NEVER match shell scripts like _bootstrap_linux.sh or install_lazy.sh!
is_app_running() {
    local target_kind="$1"
    python3 - "${target_kind}" "$$" "${PPID:-0}" <<'PY'
import os, pathlib, sys

kind = sys.argv[1]
skip_pids = {os.getpid(), int(sys.argv[2]), int(sys.argv[3])}
my_uid = os.getuid()
shell_exes = {"sh", "bash", "dash", "zsh", "fish", "ash", "ksh", "python", "python3"}
script_markers = ("_bootstrap_linux.sh", "install_lazy.sh", "1-一键初始化并启动.sh", "2-修复连接与插件.sh")

proc_root = pathlib.Path("/proc")
if not proc_root.is_dir():
    sys.exit(1)

for entry in proc_root.iterdir():
    if not entry.name.isdigit():
        continue
    pid = int(entry.name)
    if pid in skip_pids:
        continue
    try:
        if entry.stat().st_uid != my_uid:
            continue
        raw_cmd = (entry / "cmdline").read_bytes()
    except OSError:
        continue
    if not raw_cmd:
        continue
    parts = [p.decode("utf-8", errors="ignore") for p in raw_cmd.split(b"\x00") if p]
    if not parts:
        continue
    joined = " ".join(parts)
    if any(marker in joined for marker in script_markers):
        continue
    exe0 = os.path.basename(parts[0]).lower()
    if exe0 in shell_exes or exe0.startswith("python3."):
        continue
    try:
        comm = (entry / "comm").read_text(encoding="utf-8", errors="ignore").strip().lower()
    except OSError:
        comm = ""
    if kind == "splayer":
        if exe0 in ("splayer-next", "splayer") or exe0.startswith("splayer-next") or comm.startswith("splayer"):
            sys.exit(0)
    elif kind == "wuxian":
        if exe0 == "wuxian-lyric" or exe0.startswith("wuxianlyric") or comm in ("wuxian-lyric", "wuxianlyric"):
            sys.exit(0)

sys.exit(1)
PY
}

# Launch SPlayer-Next & WuxianLyric via FUSE2-safe wrappers
if ! is_app_running "splayer"; then
    echo "[INFO] 正在启动 SPlayer-Next 音乐播放器..."
    nohup "${SP_WRAPPER}" >/dev/null 2>&1 &
    disown || true
    sleep 1.5
else
    echo "[INFO] SPlayer-Next 已在运行中。"
fi

if ! is_app_running "wuxian"; then
    echo "[INFO] 正在启动 无限歌词 WuxianLyric v${APP_VERSION}..."
    nohup "${WX_WRAPPER}" >/dev/null 2>&1 &
    disown || true
else
    echo "[INFO] 无限歌词已在运行中。"
fi

echo ""
echo "[OK] 全部就绪！以后也可以直接从系统应用菜单点击「SPlayer-Next」和「无限歌词」启动。"
EOF

sed -i \
    -e "s|__WAYLAND_MIN_GLIBC__|${MIN_GLIBC}|g" \
    -e "s|__APP_VERSION__|${VERSION}|g" \
    -e "s|__SP_FILENAME__|${SP_FILENAME}|g" \
    "${STAGE}/tools/_bootstrap_linux.sh"

cat > "${STAGE}/1-一键初始化并启动.sh" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
SELF_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
exec bash "${SELF_DIR}/tools/_bootstrap_linux.sh" "$@"
EOF

cat > "${STAGE}/2-修复连接与插件.sh" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
SELF_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
exec bash "${SELF_DIR}/tools/_bootstrap_linux.sh" --repair-only
EOF

cat > "${STAGE}/3-移除应用菜单图标.sh" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
SELF_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
exec bash "${SELF_DIR}/tools/_bootstrap_linux.sh" --remove-shortcuts
EOF

chmod 0755 \
    "${STAGE}/tools/_bootstrap_linux.sh" \
    "${STAGE}/1-一键初始化并启动.sh" \
    "${STAGE}/2-修复连接与插件.sh" \
    "${STAGE}/3-移除应用菜单图标.sh"

# Strict syntax validation + isolated HOME/XDG functional smoke test
bash -n "${STAGE}/tools/_bootstrap_linux.sh"
bash -n "${STAGE}/1-一键初始化并启动.sh"
bash -n "${STAGE}/2-修复连接与插件.sh"
bash -n "${STAGE}/3-移除应用菜单图标.sh"

DRY_DIR="$(mktemp -d "${TMPDIR:-/tmp}/wuxian_bundle_dry.XXXXXX")"
trap 'rm -rf "${DRY_DIR}"' EXIT
HOME="${DRY_DIR}/home" XDG_CONFIG_HOME="${DRY_DIR}/cfg" XDG_DATA_HOME="${DRY_DIR}/data" \
    bash "${STAGE}/tools/_bootstrap_linux.sh" --install-shortcuts

"${PYTHON_BIN}" - "${DRY_DIR}" <<'PY'
import json, pathlib, subprocess, sys

d = pathlib.Path(sys.argv[1])
manifest = json.loads((d / "cfg/splayer-next/app-data/plugins/manifest.json").read_text("utf-8"))
settings = json.loads((d / "cfg/splayer-next/app-data/config/settings.json").read_text("utf-8"))
v3 = json.loads((d / "cfg/WuxianLyric/wuxian_v3_settings.json").read_text("utf-8"))
assert "limbus.lyric.bridge" in manifest["plugins"]
assert "limbus.ai.assistant" in manifest["plugins"]
assert (d / "cfg/splayer-next/app-data/plugins/scripts/limbus.lyric.bridge.js").is_file()
assert (d / "cfg/splayer-next/app-data/plugins/scripts/limbus.ai.assistant.js").is_file()
assert settings["externalApi"]["enabled"] is True
assert settings["externalApi"]["port"] == 14558
assert settings["localLyric"]["enableLocalLyricOverride"] is True
assert settings["plugins"]["enabled"]["limbus.lyric.bridge"] is True
assert v3["general"]["selected_player"] == "splayer"

wx_wrap = d / "home/.local/bin/wuxian-lyric"
sp_wrap = d / "home/.local/bin/splayer-next-wuxian"
wx_desk = d / "data/applications/wuxianlyric.desktop"
sp_desk = d / "data/applications/splayer-next-wuxian.desktop"
for p in (wx_wrap, sp_wrap, wx_desk, sp_desk):
    assert p.is_file(), f"Missing generated shortcut file: {p}"
wx_wrap_text = wx_wrap.read_text("utf-8")
sp_wrap_text = sp_wrap.read_text("utf-8")
assert "APPIMAGE_EXTRACT_AND_RUN=1" in wx_wrap_text
assert "-c /dev/fuse && -r /dev/fuse && -w /dev/fuse" in wx_wrap_text
assert "APPIMAGE_EXTRACT_AND_RUN=1" in sp_wrap_text
assert "-c /dev/fuse && -r /dev/fuse && -w /dev/fuse" in sp_wrap_text
assert "WUXIAN_SPLAYER_NO_SANDBOX" in sp_wrap_text
assert "EXTRA_ARGS+=(--no-sandbox)" in sp_wrap_text
assert 'if [[ "${WUXIAN_SPLAYER_NO_SANDBOX:-0}" == "1" ]]; then' in sp_wrap_text
assert str(wx_wrap) in wx_desk.read_text("utf-8")
assert str(sp_wrap) in sp_desk.read_text("utf-8")
subprocess.run(["bash", "-n", str(wx_wrap)], check=True)
subprocess.run(["bash", "-n", str(sp_wrap)], check=True)
print("[VERIFY OK] Isolated --install-shortcuts smoke test passed 100%!")
PY

HOME="${DRY_DIR}/home" XDG_CONFIG_HOME="${DRY_DIR}/cfg" XDG_DATA_HOME="${DRY_DIR}/data" \
    bash "${STAGE}/3-移除应用菜单图标.sh"
test ! -e "${DRY_DIR}/home/.local/bin/wuxian-lyric"
test ! -e "${DRY_DIR}/home/.local/bin/splayer-next-wuxian"
test ! -e "${DRY_DIR}/data/applications/wuxianlyric.desktop"
test ! -e "${DRY_DIR}/data/applications/splayer-next-wuxian.desktop"
rm -rf "${DRY_DIR}"
trap - EXIT

cat > "${STAGE}/0-必看_Linux安装与使用说明.txt" <<EOF
无限歌词 WuxianLyric + SPlayer-Next AI Linux 整合包 v${VERSION} 安装与使用说明
================================================================================

一、纯新手 2 步上手（无需安装 libfuse2，无需手配插件）
1. 把本压缩包完整解压到一个普通文件夹（例如：~/Apps/WuxianLyric）。
   ※ 注意：请不要直接在压缩包预览窗口里双击运行脚本，务必先解压！
2. 在解压后的文件夹内右键选择「在此处打开终端」，输入并回车：
     ./1-一键初始化并启动.sh

脚本会自动为你做好全部准备工作：
  • 自动同步 SPlayer-Next 歌词直连桥接插件 + AI 音乐助手 v1.5.1；
  • 自动开启 SPlayer-Next 外部 API（14558）与本地双语歌词目录；
  • 自动识别桌面环境（KDE Plasma 6 / Hyprland / Sway / Niri 原生 Wayland 或 X11 / i3wm / GNOME）并选择最合适的无限歌词版本；
  • 自动生成无 FUSE2 依赖的安全启动脚本，并在系统应用菜单创建「无限歌词」与「SPlayer-Next」两个图标；
  • 立刻同时启动 SPlayer-Next 与 无限歌词 v${VERSION}！

之后日常使用：直接从系统应用菜单（或桌面启动器）点击「无限歌词」和「SPlayer-Next」即可，不再需要开终端。

二、各 Linux 桌面环境贴士
- Ubuntu 22.04 / 24.04 / Debian / Mint（GNOME / X11）：
  无需手动安装 libfuse2！启动脚本会自动在缺少 libfuse2 时启用 APPIMAGE_EXTRACT_AND_RUN=1 兜底。
  GNOME Wayland 会自动走 XWayland 兼容置顶，确保悬浮歌词正常置顶与穿透。
- Fedora 41+ / Arch / KDE Plasma 6 / Hyprland / Sway / Niri（原生 Wayland，glibc >= ${MIN_GLIBC}）：
  自动启用内置原生 zwlr_layer_shell_v1 桥接的 Wayland 增强版，原生置顶 + 全局点击穿透。
- i3wm / bspwm / awesome 等 X11 平铺窗口管理器：
  内置防平铺覆盖（override_redirect），建议先运行 picom -b 启用透明合成器以免出现黑底框。
  ※ 老核显 / 老独显（如 Intel GMA X3100、ATI RV515）更推荐极省资源的 XRender 后端：
    picom --backend xrender -b

二-补充、老硬件 / 复古本（Intel GMA X3100 / ATI RV515 / 弱 CPU）极速与排障速查
- 卡顿 / 高占用（强烈推荐）：在「设置」页勾选「🕹️ 复古极速模式」，或命令行加 --retro 启动：
    wuxian-lyric --retro
  （零显存纯 2D 直绘 + 每句 1 帧瞬切 0 FPS 休眠 + 4 MB 低内存上限 + 480×320 小屏适配，关闭即无损恢复原画质与 GPU）
- 老显卡 GLX 异常 / 强制纯 CPU 兼容模式：
    QT_XCB_GL_INTEGRATION=none wuxian-lyric --retro
- 老显卡尝试 X11 EGL 硬件加速通道：
    QT_XCB_GL_INTEGRATION=xcb_egl wuxian-lyric
- 隔离自检当前显卡 OpenGL 2.0 硬件加速能力：
    wuxian-lyric --probe-gpu

- 如需手动指定版本变体：
    WUXIAN_VARIANT=wayland ./1-一键初始化并启动.sh
    WUXIAN_VARIANT=universal ./1-一键初始化并启动.sh
- SPlayer-Next 默认保留 Electron 沙箱安全保护；若在 Ubuntu 24.04 AppArmor 限制下遇到 SPlayer-Next 无法启动，可按需开启无沙箱开关：
    WUXIAN_SPLAYER_NO_SANDBOX=1 splayer-next-wuxian
    或：WUXIAN_SPLAYER_NO_SANDBOX=1 ./1-一键初始化并启动.sh

三、修复、移除菜单图标与卸载
- 仅修复 SPlayer 插件/端口或重建应用菜单图标：运行 ./2-修复连接与插件.sh
- 移除本整合包创建的系统应用菜单图标（保留文件夹与配置）：运行 ./3-移除应用菜单图标.sh
- 彻底删除：运行 ./3-移除应用菜单图标.sh 后，直接删除本解压文件夹即可（个人配置位于 ~/.config/WuxianLyric）。

四、反馈与乐友广场
- v${VERSION} 是持续打磨中的跨平台实验重构版，欢迎在主界面点击「提交反馈」（自动附带今日脱敏日志）！
- 也欢迎点击顶栏「✦ 巴士乐友广场」来社区逛逛、推歌交流！
- 官网：https://aiwuxian.cc/app/
- 开源仓库：https://github.com/325pro/WuxianLyric
EOF

cat > "${STAGE}/更新说明.txt" <<EOF
无限歌词 WuxianLyric Linux v${VERSION} 正式版
（跨平台 Qt6 统一重构架构 · 配套 ${SP_FILENAME} + AI 音乐助手 1.5.1）

【v${VERSION} 新手友好与稳定性升级】
· Linux 无 libfuse2 自动兜底：所有启动包装脚本、应用菜单图标与原子更新重启均自动检测 /dev/fuse 与 libfuse.so.2，在 Ubuntu 22.04/24.04 上零折腾直接打开。
· 整合包自动建双图标：运行 ./1-一键初始化并启动.sh 自动同步插件并创建「无限歌词」+「SPlayer-Next」双系统菜单图标，并附带 ./3-移除应用菜单图标.sh。
· 一行命令全支持：支持 --bundle 直接安装整合包、--uninstall / --purge 一键卸载，以及原生的 .deb / .rpm 双击安装包。
· 同步合入桌面实机 3 项热修：开机无播放不弹空白黑条灵动岛、Windows 开机自启同步防双开、自选艺术字体库自动迁移并过滤工程符号字体。

【反馈与社区】
· 非常欢迎体验后在主界面点击「提交反馈」（自动附带今日脱敏排障日志），也欢迎去顶栏「✦ 巴士乐友广场」逛逛、推歌与交流！
EOF

rm -f "${TAR_OUT}" "${TAR_OUT}.sha256"
tar -C "${BUILD_STAGE_ROOT}" -czf "${TAR_OUT}" "${BUNDLE_NAME}"
(cd "${OUT_DIR}" && sha256sum "${BUNDLE_NAME}.tar.gz" > "${BUNDLE_NAME}.tar.gz.sha256")

echo ""
echo "==> Bundle built successfully!"
echo "    Tarball : ${TAR_OUT}"
echo "    SHA-256 : $(cat "${TAR_OUT}.sha256")"

if [[ "${PUBLISH_TO_SITE}" == "1" ]]; then
    mkdir -p "${SITE_APP}"
    for f in \
        "WuxianLyric-v${VERSION}-x86_64.AppImage" \
        "WuxianLyric-v${VERSION}-wayland-x86_64.AppImage" \
        "${BUNDLE_NAME}.tar.gz"; do
        if [[ -f "${OUT_DIR}/${f}" ]]; then
            cp -f "${OUT_DIR}/${f}" "${SITE_APP}/${f}"
            chmod 0644 "${SITE_APP}/${f}"
        fi
        if [[ -f "${OUT_DIR}/${f}.sha256" ]]; then
            cp -f "${OUT_DIR}/${f}.sha256" "${SITE_APP}/${f}.sha256"
            chmod 0644 "${SITE_APP}/${f}.sha256"
        fi
    done
    echo "==> Published artifacts to ${SITE_APP}"
fi
