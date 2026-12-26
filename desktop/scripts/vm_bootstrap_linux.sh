#!/usr/bin/env bash
# ==============================================================================
# WuxianLyric (无限歌词) v3.0.0 — Safe Linux VM Bootstrap Script
# Supports: Fedora 45 KDE (dnf) & Ubuntu 24.04 LTS (apt) (plus derivatives)
# Safety invariants:
#   - NEVER recursively deletes an unverified WUXIAN_VENV_DIR (refuses /, $HOME,
#     repo root, shared folder mountpoints, and non-empty dirs lacking pyvenv.cfg)
#   - Builds new venvs in a unique temp directory and swaps cleanly
#   - SSH server installation/enabling is strictly opt-in via --enable-ssh
# ==============================================================================

set -euo pipefail

# ------------------------------------------------------------------------------
# Pretty Logging Helpers
# ------------------------------------------------------------------------------
if [[ -t 1 ]]; then
    C_RESET=$'\033[0m'
    C_BOLD=$'\033[1m'
    C_PURPLE=$'\033[38;5;183m'
    C_GREEN=$'\033[38;5;114m'
    C_YELLOW=$'\033[38;5;221m'
    C_RED=$'\033[38;5;203m'
    C_CYAN=$'\033[38;5;117m'
else
    C_RESET="" C_BOLD="" C_PURPLE="" C_GREEN="" C_YELLOW="" C_RED="" C_CYAN=""
fi

log_step() { echo -e "\n${C_PURPLE}${C_BOLD}==>${C_RESET} ${C_BOLD}$*${C_RESET}"; }
log_ok()   { echo -e "  ${C_GREEN}[OK]${C_RESET} $*"; }
log_info() { echo -e "  ${C_CYAN}[INFO]${C_RESET} $*"; }
log_warn() { echo -e "  ${C_YELLOW}[WARN]${C_RESET} $*"; }
log_err()  { echo -e "  ${C_RED}[ERR]${C_RESET} $*" >&2; }

# ------------------------------------------------------------------------------
# CLI Flags
# ------------------------------------------------------------------------------
SKIP_PACKAGES=0
SKIP_NATIVE=0
REINSTALL_VENV=0
SKIP_SHORTCUT=0
ENABLE_SSH=0

usage() {
    cat <<'EOF'
WuxianLyric (无限歌词) v3.0.0 Linux VM Bootstrap

Usage:
  bash scripts/vm_bootstrap_linux.sh [options]

Options:
  --skip-packages        Skip distro package installation (dnf/apt)
  --skip-native          Skip native Wayland layer-shell C++ build
  --reinstall-venv       Recreate a verified venv (must contain pyvenv.cfg)
  --no-desktop-shortcut  Skip creating Desktop / Application Menu .desktop files
  --enable-ssh           Opt-in: install and enable openssh-server (OFF by default)
  --no-enable-ssh        (Legacy no-op; SSH is disabled by default)
  -h, --help             Show this help text

Environment overrides:
  WUXIAN_VENV_DIR        Override virtual environment directory path (strictly validated)
  PIP_MIRROR_URL         Override primary PyPI mirror (default: Tsinghua TUNA)
EOF
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --skip-packages)       SKIP_PACKAGES=1 ;;
        --skip-native)         SKIP_NATIVE=1 ;;
        --reinstall-venv)      REINSTALL_VENV=1 ;;
        --no-desktop-shortcut) SKIP_SHORTCUT=1 ;;
        --enable-ssh)          ENABLE_SSH=1 ;;
        --no-enable-ssh)       ENABLE_SSH=0 ;;
        -h|--help)             usage; exit 0 ;;
        *)
            log_err "Unknown option: $1"
            usage
            exit 2
            ;;
    esac
    shift
done

# ------------------------------------------------------------------------------
# Resolve Paths & Cleanup Traps
# ------------------------------------------------------------------------------
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
DESKTOP_DIR="$(cd -- "${SCRIPT_DIR}/.." && pwd)"
REPO_ROOT="$(cd -- "${DESKTOP_DIR}/.." && pwd)"
NATIVE_DIR="${DESKTOP_DIR}/native/wayland_layershell"
PLATFORM_DIR="${DESKTOP_DIR}/wuxian_lyric/platform"
TARGET_SO="${PLATFORM_DIR}/libwuxian_layershell.so"
TSINGHUA_PYPI="${PIP_MIRROR_URL:-https://pypi.tuna.tsinghua.edu.cn/simple}"
DEFAULT_PYPI="https://pypi.org/simple"

TMP_DIRS_TO_CLEAN=()
cleanup_tmp_dirs() {
    local d
    for d in "${TMP_DIRS_TO_CLEAN[@]:-}"; do
        if [[ -n "${d}" && -d "${d}" ]]; then
            rm -rf "${d}" 2>/dev/null || true
        fi
    done
}
trap cleanup_tmp_dirs EXIT

echo -e "${C_PURPLE}${C_BOLD}"
echo "╔══════════════════════════════════════════════════════════════╗"
echo "║    无限歌词 WuxianLyric v3.0.0 · Linux VM 安全初始化脚本     ║"
echo "╚══════════════════════════════════════════════════════════════╝"
echo -e "${C_RESET}"
log_info "Desktop root : ${DESKTOP_DIR}"
log_info "Display env  : XDG_SESSION_TYPE=${XDG_SESSION_TYPE:-unset}, XDG_CURRENT_DESKTOP=${XDG_CURRENT_DESKTOP:-unset}"
log_info "SSH opt-in   : $( [[ "${ENABLE_SSH}" -eq 1 ]] && echo "enabled (--enable-ssh)" || echo "disabled (default)" )"

if [[ ! -d "${DESKTOP_DIR}/wuxian_lyric" ]]; then
    log_err "Expected package directory not found: ${DESKTOP_DIR}/wuxian_lyric"
    exit 1
fi

# ------------------------------------------------------------------------------
# 1. Detect Distro via /etc/os-release
# ------------------------------------------------------------------------------
log_step "1/5 检测 Linux 发行版 (/etc/os-release)"

DISTRO_ID="unknown"
DISTRO_ID_LIKE=""
DISTRO_NAME="Unknown Linux"
DISTRO_VERSION=""

if [[ -r /etc/os-release ]]; then
    # shellcheck disable=SC1091
    source /etc/os-release
    DISTRO_ID="${ID:-unknown}"
    DISTRO_ID_LIKE="${ID_LIKE:-}"
    DISTRO_NAME="${PRETTY_NAME:-${NAME:-Unknown Linux}}"
    DISTRO_VERSION="${VERSION_ID:-}"
fi

PKG_FAMILY="unsupported"
case "${DISTRO_ID}" in
    fedora|rhel|centos|rocky|almalinux)
        PKG_FAMILY="dnf"
        ;;
    ubuntu|debian|linuxmint|pop|neon|kubuntu)
        PKG_FAMILY="apt"
        ;;
    *)
        if [[ "${DISTRO_ID_LIKE}" == *fedora* || "${DISTRO_ID_LIKE}" == *rhel* ]]; then
            PKG_FAMILY="dnf"
        elif [[ "${DISTRO_ID_LIKE}" == *ubuntu* || "${DISTRO_ID_LIKE}" == *debian* ]]; then
            PKG_FAMILY="apt"
        elif command -v dnf >/dev/null 2>&1; then
            PKG_FAMILY="dnf"
        elif command -v apt-get >/dev/null 2>&1; then
            PKG_FAMILY="apt"
        fi
        ;;
esac

log_ok "检测到系统: ${DISTRO_NAME} (id=${DISTRO_ID}, version=${DISTRO_VERSION:-n/a}, family=${PKG_FAMILY})"

# Privilege helper (supports running either as normal user with sudo or directly as root)
SUDO=""
if [[ "${EUID:-$(id -u)}" -ne 0 ]]; then
    if command -v sudo >/dev/null 2>&1; then
        SUDO="sudo"
    else
        log_warn "非 root 运行且未找到 sudo，系统包安装步骤可能会失败。"
    fi
fi

# ------------------------------------------------------------------------------
# 2. Install Distro Build & Runtime Dependencies (SSH strictly opt-in)
# ------------------------------------------------------------------------------
install_dnf_packages() {
    local core_pkgs=(
        python3
        python3-pip
        cmake
        gcc-c++
        wayland-devel
        dbus
        desktop-file-utils
    )
    if [[ "${ENABLE_SSH}" -eq 1 ]]; then
        core_pkgs+=(openssh-server)
    fi
    local optional_pkgs=(
        qt6-qtbase-devel
        qt6-qtbase-private-devel
        qt6-qtwayland-devel
        layer-shell-qt-devel
        pkgconf-pkg-config
        pipewire-pulseaudio
        pulseaudio-utils
        dbus-tools
        xcb-util-cursor
        google-noto-sans-cjk-sc-fonts
    )

    local dnf_extra_flags=()
    if [[ "$(id -un 2>/dev/null || true)" == "liveuser" || -e /run/rootfsbase ]]; then
        dnf_extra_flags+=(--disablerepo=updates)
        log_info "检测到 Fedora Live ISO 会话：使用 --disablerepo=updates 避免拉取全量更新耗尽 Live 内存盘"
    fi

    log_info "使用 dnf 安装基础依赖 (${#core_pkgs[@]} 个核心包)..."
    ${SUDO} dnf install -y ${dnf_extra_flags[@]+"${dnf_extra_flags[@]}"} "${core_pkgs[@]}"

    log_info "使用 dnf 安装 Qt6 / Wayland layer-shell / 音频扩展包（按可用性安装）..."
    if ! ${SUDO} dnf install -y --skip-unavailable ${dnf_extra_flags[@]+"${dnf_extra_flags[@]}"} "${optional_pkgs[@]}" 2>/dev/null; then
        for pkg in "${optional_pkgs[@]}"; do
            if ${SUDO} dnf install -y ${dnf_extra_flags[@]+"${dnf_extra_flags[@]}"} "${pkg}" >/dev/null 2>&1; then
                log_ok "已安装可选包: ${pkg}"
            else
                log_warn "可选包暂不可用或已有冲突替代（可安全跳过）: ${pkg}"
            fi
        done
    else
        log_ok "Fedora Qt6 / Wayland / 音频依赖已就绪"
    fi

    ${SUDO} dnf clean all >/dev/null 2>&1 || true
}

install_apt_packages() {
    local core_pkgs=(
        python3
        python3-venv
        python3-pip
        cmake
        g++
        libwayland-dev
        dbus
        desktop-file-utils
        pulseaudio-utils
    )
    if [[ "${ENABLE_SSH}" -eq 1 ]]; then
        core_pkgs+=(openssh-server)
    fi
    local optional_pkgs=(
        qt6-base-dev
        qt6-base-private-dev
        qt6-wayland-dev
        pkg-config
        libxcb-cursor0
        libegl1
        libgl1
        libxkbcommon-x11-0
        fonts-noto-cjk
    )

    log_info "更新 apt 索引..."
    ${SUDO} apt-get update -y

    log_info "使用 apt-get 安装基础依赖 (${#core_pkgs[@]} 个核心包)..."
    DEBIAN_FRONTEND=noninteractive ${SUDO} apt-get install -y --no-install-recommends "${core_pkgs[@]}"

    # Only install liblayershellqtinterface-dev when the apt repo genuinely provides Qt6 (>= 6.x),
    # NEVER Ubuntu 22.04/24.04's Qt5 liblayershellqtinterface5 package!
    local ls_apt_ver=""
    ls_apt_ver="$(apt-cache policy liblayershellqtinterface-dev 2>/dev/null | awk '/Candidate:/ {print $2; exit}' || true)"
    if [[ "${ls_apt_ver}" =~ ^([0-9]+:)?6\. ]]; then
        optional_pkgs+=(liblayershellqtinterface-dev)
        log_info "检测到 Qt6 版 liblayershellqtinterface-dev (${ls_apt_ver})，将纳入安装"
    else
        log_info "当前 apt 仓库无 Qt6 (>= 6.0) LayerShellQt 开发包 (候选: ${ls_apt_ver:-none})，跳过 Qt5 旧包以避免 ABI 冲突"
    fi

    log_info "使用 apt-get 安装 Qt6 / Wayland / Qt 运行时依赖..."
    for pkg in "${optional_pkgs[@]}"; do
        if DEBIAN_FRONTEND=noninteractive ${SUDO} apt-get install -y --no-install-recommends "${pkg}" >/dev/null 2>&1; then
            log_ok "已安装: ${pkg}"
        else
            log_warn "可选包不可用（可安全跳过）: ${pkg}"
        fi
    done
}

if [[ "${SKIP_PACKAGES}" -eq 1 ]]; then
    log_step "2/5 跳过系统包安装 (--skip-packages)"
else
    log_step "2/5 安装系统构建与运行依赖"
    case "${PKG_FAMILY}" in
        dnf) install_dnf_packages ;;
        apt) install_apt_packages ;;
        *)
            log_warn "未识别的包管理器 (${DISTRO_ID})，跳过自动装包；请确保已手动安装 Python3 / cmake / g++ / Qt6 / layer-shell-qt。"
            ;;
    esac

    if [[ "${ENABLE_SSH}" -eq 1 ]] && command -v systemctl >/dev/null 2>&1; then
        if systemctl list-unit-files 2>/dev/null | grep -q '^sshd\.service'; then
            ${SUDO} systemctl enable --now sshd >/dev/null 2>&1 && log_ok "SSH 服务 (sshd) 已按 --enable-ssh 启用" || log_warn "启用 sshd 失败（不影响提词器运行）"
        elif systemctl list-unit-files 2>/dev/null | grep -q '^ssh\.service'; then
            ${SUDO} systemctl enable --now ssh >/dev/null 2>&1 && log_ok "SSH 服务 (ssh) 已按 --enable-ssh 启用" || log_warn "启用 ssh 失败（不影响提词器运行）"
        fi
    fi
fi

# ------------------------------------------------------------------------------
# 3. Safely Create .venv-linux & Install Python Dependencies
#    (Run BEFORE native bridge compilation so we can pass the real PySide6 Qt
#     runtime version into CMake's -DWUXIAN_EXPECTED_QT_VERSION ABI check!)
# ------------------------------------------------------------------------------
log_step "3/5 安全创建 Python 虚拟环境 (.venv-linux) 并安装依赖"

PYTHON_BIN="$(command -v python3 || true)"
if [[ -z "${PYTHON_BIN}" ]]; then
    log_err "未找到 python3，请先安装 Python 3.10+。"
    exit 1
fi
log_info "Python 版本: $(${PYTHON_BIN} --version)"

# Strict canonicalization & safety guard for any target venv directory.
# Outputs "<ACTION>|<CANONICAL_PATH>" where ACTION is one of:
#   REUSE   - verified existing venv with executable bin/python (and REINSTALL_VENV=0)
#   CREATE  - non-existent or empty safe path ready for atomic creation
#   REPLACE - verified existing venv (contains pyvenv.cfg) and REINSTALL_VENV=1
# Exits non-zero on ANY unsafe path (/, $HOME, repo root, shared folder root,
# mountpoint, symlink, non-dir, or non-empty dir without pyvenv.cfg).
inspect_venv_target() {
    local raw_target="$1"
    "${PYTHON_BIN}" - "${raw_target}" "${DESKTOP_DIR}" "${REPO_ROOT}" "${REINSTALL_VENV}" <<'PY'
import os, pathlib, sys

raw_target, desktop_dir, repo_root, reinstall_flag = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4] == "1"
if not raw_target or not raw_target.strip():
    raise SystemExit("虚拟环境路径不能为空")

expanded = os.path.expanduser(raw_target.strip())
if not os.path.isabs(expanded):
    expanded = os.path.abspath(expanded)

# Check symlink on target itself BEFORE realpath dereferences it
if os.path.islink(expanded):
    raise SystemExit(f"拒绝使用符号链接作为虚拟环境目录：{expanded}")

parent_real = os.path.realpath(os.path.dirname(expanded))
base_name = os.path.basename(expanded.rstrip(os.sep))
if not base_name or base_name in (".", ".."):
    raise SystemExit(f"拒绝使用根目录或非法路径作为虚拟环境：{expanded}")

canonical = os.path.normpath(os.path.join(parent_real, base_name))
p = pathlib.Path(canonical)

home_real = pathlib.Path(os.path.realpath(os.path.expanduser("~")))
desktop_real = pathlib.Path(os.path.realpath(desktop_dir))
repo_real = pathlib.Path(os.path.realpath(repo_root))
cwd_real = pathlib.Path(os.path.realpath(os.getcwd()))

protected_exact = {
    pathlib.Path("/"),
    home_real,
    desktop_real,
    repo_real,
    cwd_real,
    *(pathlib.Path(d) for d in (
        "/bin", "/boot", "/dev", "/etc", "/home", "/lib", "/lib64",
        "/media", "/mnt", "/opt", "/proc", "/root", "/run", "/sbin",
        "/srv", "/sys", "/tmp", "/usr", "/var",
    )),
}
if p in protected_exact:
    raise SystemExit(f"安全拦截：拒绝将受保护路径用作虚拟环境目录：{p}")

# Refuse any ancestor of $HOME, repo root, or desktop root (e.g. shared folder parent)
for anchor in (home_real, repo_real, desktop_real):
    if p in anchor.parents:
        raise SystemExit(f"安全拦截：目标路径 {p} 是关键目录 {anchor} 的上级目录，已拒绝")

# Refuse mount points / shared folder roots (e.g. /media/sf_*, /mnt/hgfs/*, etc.)
if os.path.ismount(canonical):
    raise SystemExit(f"安全拦截：目标路径 {p} 是挂载点/共享目录根路径，已拒绝")
if p.parent in (pathlib.Path("/media"), pathlib.Path("/mnt")):
    raise SystemExit(f"安全拦截：拒绝直接使用挂载根目录下的共享路径：{p}")

if p.exists():
    if not p.is_dir():
        raise SystemExit(f"安全拦截：目标路径已存在且不是目录：{p}")
    entries = list(p.iterdir())
    if entries:
        pyvenv_cfg = p / "pyvenv.cfg"
        is_verified_venv = pyvenv_cfg.is_file() and not pyvenv_cfg.is_symlink()
        if not is_verified_venv:
            raise SystemExit(
                f"安全拦截：目标目录 {p} 非空且缺少 pyvenv.cfg，绝不执行删除或覆盖！"
            )
        py_bin = p / "bin" / "python"
        if not reinstall_flag:
            if py_bin.exists() and os.access(py_bin, os.X_OK):
                print(f"REUSE|{canonical}")
                sys.exit(0)
            raise SystemExit(
                f"检测到已有虚拟环境 {p}（含 pyvenv.cfg）但 bin/python 不可执行；"
                "为防止误删，请显式传入 --reinstall-venv 以重建该虚拟环境。"
            )
        print(f"REPLACE|{canonical}")
        sys.exit(0)

print(f"CREATE|{canonical}")
PY
}

rewrite_staged_venv_paths() {
    local stage_dir="$1"
    local final_dir="$2"
    "${PYTHON_BIN}" - "${stage_dir}" "${final_dir}" <<'PY'
import pathlib, sys

stage = sys.argv[1].rstrip("/")
final = sys.argv[2].rstrip("/")
bin_dir = pathlib.Path(stage) / "bin"
if not bin_dir.is_dir():
    sys.exit(0)

for child in bin_dir.iterdir():
    if child.is_symlink() or not child.is_file():
        continue
    try:
        raw = child.read_bytes()
    except OSError:
        continue
    if b"\x00" in raw:
        continue
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        continue
    if stage in text:
        child.write_text(text.replace(stage, final), encoding="utf-8")
PY
}

# Build a fresh venv into an exclusive temp directory inside target's parent and swap atomically.
create_venv_safely() {
    local raw_target="$1"
    local inspected=""
    if ! inspected="$(inspect_venv_target "${raw_target}")"; then
        return 2
    fi

    local action="${inspected%%|*}"
    local target="${inspected#*|}"

    if [[ "${action}" == "REUSE" ]]; then
        log_ok "复用已验证虚拟环境: ${target}"
        VENV_DIR="${target}"
        return 0
    fi

    local parent_dir
    parent_dir="$(dirname -- "${target}")"
    mkdir -p "${parent_dir}" || return 1

    local stage_dir=""
    stage_dir="$(mktemp -d "${parent_dir}/.wuxian_venv_stage.XXXXXX")" || return 1
    local created_mode=""

    if "${PYTHON_BIN}" -m venv "${stage_dir}" 2>/dev/null \
        && [[ -f "${stage_dir}/pyvenv.cfg" && -x "${stage_dir}/bin/python" ]]; then
        created_mode="standard"
    else
        rm -rf "${stage_dir}" 2>/dev/null || true
        stage_dir="$(mktemp -d "${parent_dir}/.wuxian_venv_stage.XXXXXX")" || return 1
        # VirtualBox vboxsf shares often disallow symlinks -> retry with --copies
        if "${PYTHON_BIN}" -m venv --copies "${stage_dir}" 2>/dev/null \
            && [[ -f "${stage_dir}/pyvenv.cfg" && -x "${stage_dir}/bin/python" ]]; then
            created_mode="copies"
        else
            rm -rf "${stage_dir}" 2>/dev/null || true
            return 1
        fi
    fi

    rewrite_staged_venv_paths "${stage_dir}" "${target}"

    local backup_dir=""
    if [[ -e "${target}" ]]; then
        # Only reachable for empty dir (CREATE) or verified venv with --reinstall-venv (REPLACE)
        backup_dir="$(mktemp -d "${parent_dir}/.wuxian_venv_backup.XXXXXX")"
        if ! mv "${target}" "${backup_dir}/old"; then
            rmdir "${backup_dir}" 2>/dev/null || true
            rm -rf "${stage_dir}" 2>/dev/null || true
            return 1
        fi
    fi

    if ! mv "${stage_dir}" "${target}"; then
        rm -rf "${stage_dir}" 2>/dev/null || true
        if [[ -n "${backup_dir}" && -d "${backup_dir}/old" && ! -e "${target}" ]]; then
            mv "${backup_dir}/old" "${target}" 2>/dev/null || true
            rmdir "${backup_dir}" 2>/dev/null || true
        fi
        return 1
    fi

    # Delete verified old backup ONLY after the new venv has swapped into place cleanly
    if [[ -n "${backup_dir}" && -d "${backup_dir}" ]]; then
        rm -rf "${backup_dir}" 2>/dev/null || true
    fi

    VENV_DIR="${target}"
    if [[ "${created_mode}" == "copies" ]]; then
        log_ok "已使用 --copies 模式安全创建虚拟环境: ${target}"
    else
        log_ok "已安全创建虚拟环境: ${target}"
    fi
    return 0
}

REQUESTED_VENV_DIR="${WUXIAN_VENV_DIR:-${DESKTOP_DIR}/.venv-linux}"
FALLBACK_VENV_DIR="${HOME}/.local/share/wuxian-lyric/.venv-linux"
VENV_DIR=""

create_rc=0
create_venv_safely "${REQUESTED_VENV_DIR}" || create_rc=$?
if [[ "${create_rc}" -eq 2 ]]; then
    # Security validation failure: NEVER silently bypass or delete!
    log_err "虚拟环境路径校验未通过，已终止以保护数据安全。"
    exit 1
elif [[ "${create_rc}" -ne 0 ]]; then
    if [[ -n "${WUXIAN_VENV_DIR:-}" ]]; then
        log_err "无法在显式指定的 WUXIAN_VENV_DIR (${REQUESTED_VENV_DIR}) 创建虚拟环境，请检查目录权限或可执行挂载选项。"
        exit 1
    fi
    log_warn "无法在 ${REQUESTED_VENV_DIR} 创建可执行虚拟环境（常见于只读/noexec 的 VirtualBox 共享目录），自动回退到本机路径: ${FALLBACK_VENV_DIR}"
    mkdir -p "$(dirname -- "${FALLBACK_VENV_DIR}")"
    if ! create_venv_safely "${FALLBACK_VENV_DIR}"; then
        log_err "回退路径 ${FALLBACK_VENV_DIR} 虚拟环境创建也失败。"
        exit 1
    fi
fi

VENV_PYTHON="${VENV_DIR}/bin/python"
VENV_PIP=("${VENV_PYTHON}" -m pip)

pip_install_with_mirror() {
    local pkgs=("$@")
    log_info "优先使用清华 PyPI 镜像安装: ${pkgs[*]}"
    if "${VENV_PIP[@]}" install --upgrade \
        -i "${TSINGHUA_PYPI}" \
        --trusted-host pypi.tuna.tsinghua.edu.cn \
        "${pkgs[@]}"; then
        return 0
    fi
    log_warn "清华镜像安装失败，自动回退到官方 PyPI (${DEFAULT_PYPI})..."
    "${VENV_PIP[@]}" install --upgrade -i "${DEFAULT_PYPI}" "${pkgs[@]}"
}

REQUIRED_PY_PKGS=("PySide6-Essentials" "requests" "jeepney" "pytest")
MISSING_CHECK_SCRIPT='
import importlib.util, sys
mods = ["PySide6", "requests", "jeepney", "pytest"]
missing = [m for m in mods if importlib.util.find_spec(m) is None]
sys.exit(0 if not missing else 1)
'

if [[ "${REINSTALL_VENV}" -eq 0 ]] && "${VENV_PYTHON}" -c "${MISSING_CHECK_SCRIPT}" >/dev/null 2>&1; then
    log_ok "所有核心 Python 依赖 (PySide6-Essentials / requests / jeepney / pytest) 已安装，跳过重复下载。"
else
    pip_install_with_mirror pip wheel >/dev/null 2>&1 || true
    pip_install_with_mirror "${REQUIRED_PY_PKGS[@]}"
    log_ok "核心 Python 依赖安装完成"
fi

# Editable install without re-resolving network dependencies
if [[ -f "${DESKTOP_DIR}/pyproject.toml" ]]; then
    if "${VENV_PIP[@]}" install --no-deps --no-build-isolation -e "${DESKTOP_DIR}" >/dev/null 2>&1; then
        log_ok "已以可编辑模式注册 wuxian-lyric 包"
    else
        log_warn "可编辑安装失败（请检查 pyproject.toml 或目录写权限）；启动器将继续通过 PYTHONPATH=${DESKTOP_DIR} 运行"
    fi
fi

# ------------------------------------------------------------------------------
# 4. Compile Optional Native Wayland Layer-Shell Shim (Qt6 >= 6.0 verified)
# ------------------------------------------------------------------------------
NATIVE_STATUS="skipped"
REQUIRE_LAYERSHELL="${REQUIRE_LAYERSHELL:-0}"
if [[ -z "${WUXIAN_STRICT_QT_ABI:-}" ]]; then
    if [[ "${REQUIRE_LAYERSHELL}" == "1" ]]; then
        WUXIAN_STRICT_QT_ABI="ON"
    else
        WUXIAN_STRICT_QT_ABI="OFF"
    fi
fi

detect_layershell_qt6_vm() {
    "${VENV_PYTHON}" - <<'PY'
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
        combined = ""
        for f in (cfg_file, tgt_file):
            if f.is_file():
                combined += "\n" + f.read_text(encoding="utf-8", errors="ignore")
        version = ""
        if ver_file.is_file():
            m = re.search(r'set\s*\(\s*PACKAGE_VERSION\s+"?([0-9]+(?:\.[0-9]+)*)"?\s*\)', ver_file.read_text(encoding="utf-8", errors="ignore"))
            if m:
                version = m.group(1)
        major = int(version.split(".")[0]) if version and version[0].isdigit() else 0
        has_qt5_ref = bool(re.search(r'Qt5::|libLayerShellQtInterface\.so\.5|\bQt5Gui\b', combined))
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

if [[ "${SKIP_NATIVE}" -eq 1 ]]; then
    log_step "4/5 跳过原生 Wayland layer-shell 编译 (--skip-native)"
else
    log_step "4/5 编译原生 Wayland layer-shell 辅助库 (Qt6 >= 6.0)"
    PYSIDE_QT_RUNTIME_VER="$("${VENV_PYTHON}" -c "from PySide6.QtCore import qVersion; print(qVersion())" 2>/dev/null || true)"
    LS_PROBE="$(detect_layershell_qt6_vm || echo "MISSING|")"
    LS_KIND="${LS_PROBE%%|*}"
    LS_DETAIL="${LS_PROBE#*|}"
    log_info "PySide6 Qt 运行时: ${PYSIDE_QT_RUNTIME_VER:-unknown} | LayerShellQt 探测: ${LS_KIND} ${LS_DETAIL} | STRICT_QT_ABI=${WUXIAN_STRICT_QT_ABI}"

    if [[ "${LS_KIND}" == "QT5_ONLY" ]]; then
        log_warn "检测到系统安装的 LayerShellQt 为 Qt5 版本 (${LS_DETAIL})，拒绝链接至 Qt6/PySide6 桥（已安全跳过，X11/常规降级可用）。"
        NATIVE_STATUS="qt5_rejected"
        if [[ "${REQUIRE_LAYERSHELL}" == "1" ]]; then
            log_err "REQUIRE_LAYERSHELL=1 但系统缺少 Qt6 (>= 6.0) LayerShellQt。"
            exit 1
        fi
    elif [[ "${LS_KIND}" == "MISSING" ]]; then
        log_warn "未检测到 Qt6 (>= 6.0) LayerShellQt 开发包，跳过编译（X11 / GNOME 降级路径不受影响）。"
        NATIVE_STATUS="headers_missing"
        if [[ "${REQUIRE_LAYERSHELL}" == "1" ]]; then
            log_err "REQUIRE_LAYERSHELL=1 但未找到 Qt6 LayerShellQt 开发包。"
            exit 1
        fi
    elif [[ ! -f "${NATIVE_DIR}/CMakeLists.txt" ]]; then
        log_warn "未找到 ${NATIVE_DIR}/CMakeLists.txt，跳过编译（X11 / 标准 Qt Wayland 仍可正常工作）。"
        NATIVE_STATUS="missing_source"
    elif ! command -v cmake >/dev/null 2>&1 || ! command -v g++ >/dev/null 2>&1; then
        log_warn "缺少 cmake 或 g++，跳过 layer-shell 编译。"
        NATIVE_STATUS="missing_toolchain"
    else
        # Build inside an exclusive temporary directory to avoid vboxsf & /tmp races
        BUILD_DIR="$(mktemp -d "${TMPDIR:-/tmp}/wuxian_layershell_build.XXXXXX")"
        TMP_DIRS_TO_CLEAN+=("${BUILD_DIR}")

        CMAKE_ARGS=(
            -S "${NATIVE_DIR}"
            -B "${BUILD_DIR}"
            -DCMAKE_BUILD_TYPE=Release
            "-DWUXIAN_STRICT_QT_ABI=${WUXIAN_STRICT_QT_ABI}"
        )
        if [[ -n "${PYSIDE_QT_RUNTIME_VER}" ]]; then
            CMAKE_ARGS+=("-DWUXIAN_EXPECTED_QT_VERSION=${PYSIDE_QT_RUNTIME_VER}")
        fi

        log_info "CMake 配置中 (source=${NATIVE_DIR}, build=${BUILD_DIR})..."
        if cmake "${CMAKE_ARGS[@]}"; then
            JOBS="$(nproc 2>/dev/null || echo 2)"
            log_info "正在编译 libwuxian_layershell.so (-j${JOBS})..."
            if cmake --build "${BUILD_DIR}" --parallel "${JOBS}"; then
                BUILT_SO="$(find "${BUILD_DIR}" -maxdepth 3 \( -name 'libwuxian_layershell.so' -o -name 'libwuxian_layershell.so.*' \) \( -type f -o -type l \) | sort | head -n 1 || true)"
                if [[ -n "${BUILT_SO}" && -e "${BUILT_SO}" ]]; then
                    mkdir -p "${PLATFORM_DIR}"
                    if cp -fL "${BUILT_SO}" "${TARGET_SO}"; then
                        log_ok "原生 layer-shell 编译成功 -> ${TARGET_SO}"
                        NATIVE_STATUS="compiled"
                    else
                        log_warn "无法复制到 ${TARGET_SO}（共享目录可能只读）；未写入仓库目录"
                        NATIVE_STATUS="compiled_readonly"
                    fi
                elif [[ -f "${TARGET_SO}" ]]; then
                    log_ok "原生 layer-shell 已生成 -> ${TARGET_SO}"
                    NATIVE_STATUS="compiled"
                else
                    log_warn "CMake 构建完成但未找到 libwuxian_layershell.so，请检查 CMakeLists.txt 目标名称。"
                    NATIVE_STATUS="artifact_not_found"
                fi
            else
                log_warn "layer-shell C++ 编译未通过（请检查 Qt6/LayerShellQt6 头文件与 ABI 匹配）。"
                NATIVE_STATUS="build_failed"
                if [[ "${REQUIRE_LAYERSHELL}" == "1" ]]; then
                    exit 1
                fi
            fi
        else
            log_warn "CMake 配置未通过（可能因 Qt6 版本与 PySide6 ABI 不匹配或缺少 Qt6 LayerShellQt6 头文件）；本地 VM 开发可继续以 X11/降级模式运行。"
            NATIVE_STATUS="headers_missing"
            if [[ "${REQUIRE_LAYERSHELL}" == "1" ]]; then
                exit 1
            fi
        fi
    fi
fi

# ------------------------------------------------------------------------------
# 5. Install Launcher, Octagram SVG Icon, and Desktop Shortcut (.desktop)
# ------------------------------------------------------------------------------
if [[ "${SKIP_SHORTCUT}" -eq 1 ]]; then
    log_step "5/5 跳过桌面快捷方式安装 (--no-desktop-shortcut)"
else
    log_step "5/5 安装应用图标与 VM 桌面双击快捷方式"

    BIN_DIR="${HOME}/.local/bin"
    ICON_PNG_DIR="${HOME}/.local/share/icons/hicolor/256x256/apps"
    ICON_DIR="${HOME}/.local/share/icons/hicolor/scalable/apps"
    APP_DIR="${HOME}/.local/share/applications"
    mkdir -p "${BIN_DIR}" "${ICON_PNG_DIR}" "${ICON_DIR}" "${APP_DIR}"

    LAUNCHER_PATH="${BIN_DIR}/wuxian-lyric-vm"
    MENU_DESKTOP_FILE="${APP_DIR}/cc.aiwuxian.WuxianLyric.desktop"
    ORIG_LOGO_PNG="${DESKTOP_DIR}/wuxian_lyric/assets/app_logo_256.png"

    if [[ -s "${ORIG_LOGO_PNG}" ]]; then
        ICON_PATH="${ICON_PNG_DIR}/cc.aiwuxian.WuxianLyric.png"
        cp -f "${ORIG_LOGO_PNG}" "${ICON_PATH}"
    else
        ICON_PATH="${ICON_DIR}/cc.aiwuxian.WuxianLyric.svg"
        # Fallback crisp Octagram plum-violet vector icon when PNG asset is absent
        cat > "${ICON_PATH}" <<'SVG'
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
    fi

    # Write wrapper script to safely handle spaces / CJK characters in repo paths
    cat > "${LAUNCHER_PATH}" <<EOF
#!/usr/bin/env bash
set -euo pipefail
export PYTHONPATH="${DESKTOP_DIR}\${PYTHONPATH:+:\$PYTHONPATH}"
VENV_PY="${VENV_PYTHON}"
if [[ ! -x "\${VENV_PY}" ]]; then
    echo "WuxianLyric venv python missing: \${VENV_PY}" >&2
    exit 1
fi
exec "\${VENV_PY}" -m wuxian_lyric "\$@"
EOF
    chmod +x "${LAUNCHER_PATH}"

    DESKTOP_CONTENT="[Desktop Entry]
Type=Application
Version=1.0
Name=无限歌词 WuxianLyric
Name[zh_CN]=无限歌词 WuxianLyric
GenericName=Desktop Floating Lyrics
GenericName[zh_CN]=桌面三形态悬浮歌词
Comment=WuxianLyric v3.0.0 — 跨平台三形态全屏艺术字 / 桌面歌词 / 灵动岛提词器
Exec=${LAUNCHER_PATH}
Icon=${ICON_PATH}
Terminal=false
Categories=AudioVideo;Audio;Music;Qt;
Keywords=lyrics;music;teleprompter;wuxian;limbus;歌词;提词器;
StartupNotify=true
StartupWMClass=cc.aiwuxian.WuxianLyric
"

    printf '%s' "${DESKTOP_CONTENT}" > "${MENU_DESKTOP_FILE}"
    chmod +x "${MENU_DESKTOP_FILE}"

    if command -v update-desktop-database >/dev/null 2>&1; then
        update-desktop-database "${APP_DIR}" >/dev/null 2>&1 || true
    fi

    # Resolve user's Desktop directory (supports localized ~/桌面 and ~/Desktop)
    USER_DESKTOP_DIR=""
    if command -v xdg-user-dir >/dev/null 2>&1; then
        USER_DESKTOP_DIR="$(xdg-user-dir DESKTOP 2>/dev/null || true)"
    fi
    if [[ -z "${USER_DESKTOP_DIR}" || "${USER_DESKTOP_DIR}" == "${HOME}" ]]; then
        USER_DESKTOP_DIR="${HOME}/Desktop"
    fi
    mkdir -p "${USER_DESKTOP_DIR}"

    DESKTOP_SHORTCUT="${USER_DESKTOP_DIR}/WuxianLyric.desktop"
    printf '%s' "${DESKTOP_CONTENT}" > "${DESKTOP_SHORTCUT}"
    chmod +x "${DESKTOP_SHORTCUT}"

    # Mark shortcut trusted on GNOME / Nautilus desktops (non-fatal on KDE/headless)
    if command -v gio >/dev/null 2>&1; then
        gio set "${DESKTOP_SHORTCUT}" metadata::trusted true >/dev/null 2>&1 || true
    fi

    log_ok "已安装启动器     : ${LAUNCHER_PATH}"
    log_ok "已安装应用菜单项 : ${MENU_DESKTOP_FILE}"
    log_ok "已安装桌面图标   : ${DESKTOP_SHORTCUT}（可直接双击启动）"
fi

# ------------------------------------------------------------------------------
# Final Summary
# ------------------------------------------------------------------------------
echo ""
echo -e "${C_GREEN}${C_BOLD}══════════════════════════════════════════════════════════════${C_RESET}"
echo -e "${C_GREEN}${C_BOLD}  ✔ WuxianLyric v3.0.0 Linux VM 环境初始化完成！${C_RESET}"
echo -e "${C_GREEN}${C_BOLD}══════════════════════════════════════════════════════════════${C_RESET}"
echo "  • 发行版          : ${DISTRO_NAME} (${PKG_FAMILY})"
echo "  • Python 虚拟环境 : ${VENV_DIR}"
echo "  • Layer-Shell SO  : ${NATIVE_STATUS} ($( [[ -f "${TARGET_SO}" ]] && echo "已存在: ${TARGET_SO}" || echo "未生成，将自动走 X11/Qt 兼容路径" ))"
echo ""
echo "  下一步快速验证命令："
echo "    1) 无头自检 (SSH/CI) :"
echo "       QT_QPA_PLATFORM=offscreen \"${VENV_PYTHON}\" \"${DESKTOP_DIR}/scripts/vm_smoke_check.py\""
echo "    2) 实机 GUI 5 秒烟雾测试 + 截图 :"
echo "       \"${VENV_PYTHON}\" \"${DESKTOP_DIR}/scripts/vm_smoke_check.py\" --save-screenshots"
echo "    3) 直接启动主程序 (或双击桌面「无限歌词 WuxianLyric」图标) :"
echo "       \"${HOME}/.local/bin/wuxian-lyric-vm\""
echo ""
