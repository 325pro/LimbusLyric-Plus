"""PyInstaller + Inno Setup build script for unified WuxianLyric v3.0.0 on Windows."""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
DESKTOP_DIR = SCRIPT_DIR.parent.parent
REPO_ROOT = DESKTOP_DIR.parent
VERSION_FILE = DESKTOP_DIR / "wuxian_lyric" / "version.py"
SETUP_ISS_TEMPLATE = SCRIPT_DIR / "WuxianLyric_Setup.iss"

REQUIRED_SPLAYER_PLUGINS: tuple[str, ...] = (
    "limbus-lyric-bridge.js",
    "limbus-ai-assistant.js",
)
REQUIRED_WEB_COMPANION: tuple[str, ...] = (
    "wuxian-web-bridge.user.js",
    "browser-extension/manifest.json",
    "browser-extension/content.js",
    "browser-extension/page_probe.js",
    "browser-extension/background.js",
    "browser-extension/popup.html",
    "browser-extension/popup.js",
    "browser-extension/icons/icon128.png",
    "README.txt",
)
REQUIRED_ARTWORK_ASSETS: tuple[str, ...] = (
    "default_cover.jpg",
    "app_logo_256.png",
    "xiaofen.ico",
)
ASSETS_DIR = DESKTOP_DIR / "wuxian_lyric" / "assets"


def read_app_version() -> str:
    text = VERSION_FILE.read_text(encoding="utf-8")
    match = re.search(r'^APP_VERSION\s*=\s*["\']([^"\']+)["\']', text, re.MULTILINE)
    return match.group(1) if match else "3.0.0"


def _missing_web_companion(root: Path) -> list[str]:
    return [name for name in REQUIRED_WEB_COMPANION
            if not (root / name).is_file() or not (root / name).stat().st_size]


def resolve_web_companion_dir() -> Path:
    root = DESKTOP_DIR / "web_companion"
    missing = _missing_web_companion(root)
    if missing:
        raise FileNotFoundError(f"Missing required files in {root}: {', '.join(missing)}")
    return root


def resolve_splayer_plugins() -> list[Path]:
    """Locate required SPlayer JS plugins and assert every required file exists before freezing."""
    candidate_dirs = (
        DESKTOP_DIR / "splayer_plugin",
        REPO_ROOT / "splayer_plugin",
        REPO_ROOT / "pc-extension" / "plugins",
    )
    for directory in candidate_dirs:
        paths = [directory / name for name in REQUIRED_SPLAYER_PLUGINS]
        if all(p.is_file() and p.stat().st_size > 0 for p in paths):
            return paths
    searched = ", ".join(str(d) for d in candidate_dirs)
    raise FileNotFoundError(
        f"Missing required SPlayer plugin JS files ({', '.join(REQUIRED_SPLAYER_PLUGINS)}). "
        f"Searched: {searched}"
    )


def detect_windows_media_backends() -> list[str]:
    """Verify whether Windows GSMTC media bindings (winsdk or winrt) are importable."""
    backends: list[str] = []
    try:
        from winsdk.windows.media.control import (  # type: ignore[import-not-found]
            GlobalSystemMediaTransportControlsSessionManager as _WinSdkManager,
        )

        if _WinSdkManager is not None:
            backends.append("winsdk")
    except Exception:
        pass

    try:
        from winrt.windows.media.control import (  # type: ignore[import-not-found]
            GlobalSystemMediaTransportControlsSessionManager as _WinRtManager,
        )

        if _WinRtManager is not None:
            backends.append("winrt")
            try:
                # Media.Control can import successfully even if the lazy enum is unavailable.
                from winrt.windows.media import MediaPlaybackType  # type: ignore[import-not-found]  # noqa: F401
            except Exception as exc:
                print(
                    f"==> [WARN] Cannot load winrt.windows.media.MediaPlaybackType ({exc}). "
                    'Install with python -m pip install "winrt-Windows.Media>=2.0.0" before packaging.',
                    file=sys.stderr,
                )
    except Exception:
        pass
    return backends


def resolve_artwork_assets() -> list[Path]:
    """Locate and verify all required original Octagram artwork assets before freezing."""
    paths = [ASSETS_DIR / name for name in REQUIRED_ARTWORK_ASSETS]
    missing = [str(p) for p in paths if not (p.is_file() and p.stat().st_size > 0)]
    if missing:
        raise FileNotFoundError(
            f"Missing required bundled artwork assets in {ASSETS_DIR}: {', '.join(missing)}"
        )
    return paths


def resolve_or_generate_ico(build_dir: Path) -> Path | None:
    """Prefer bundled xiaofen.ico artwork; fallback to other .ico or Pillow PNG->ICO conversion."""
    for candidate in (
        ASSETS_DIR / "xiaofen.ico",
        DESKTOP_DIR / "assets" / "wuxianlyric.ico",
        DESKTOP_DIR / "assets" / "icon.ico",
        REPO_ROOT / "pc-extension" / "wuxianlyric.ico",
    ):
        if candidate.is_file():
            return candidate

    png_src: Path | None = None
    for candidate in (
        ASSETS_DIR / "app_logo_256.png",
        DESKTOP_DIR / "assets" / "wuxianlyric.png",
        REPO_ROOT / "web-portal" / "app_logo_256.png",
    ):
        if candidate.is_file():
            png_src = candidate
            break
    if png_src is None:
        return None

    ico_out = build_dir / "wuxianlyric.ico"
    try:
        from PIL import Image  # type: ignore[import-not-found]

        with Image.open(png_src) as img:
            img.save(
                ico_out,
                format="ICO",
                sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
            )
        return ico_out
    except Exception:
        return None


def compute_sha256(artifact: Path) -> str:
    digest = hashlib.sha256()
    with artifact.open("rb") as fh:
        while True:
            chunk = fh.read(256 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest().lower()


def write_sha256_file(artifact: Path) -> tuple[Path, str]:
    hex_digest = compute_sha256(artifact)
    sha_file = artifact.with_name(f"{artifact.name}.sha256")
    sha_file.write_text(f"{hex_digest}  {artifact.name}\n", encoding="utf-8")
    return sha_file, hex_digest


def zip_directory(source_dir: Path, zip_path: Path) -> None:
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for file_path in sorted(source_dir.rglob("*")):
            if file_path.is_file():
                rel = file_path.relative_to(source_dir.parent).as_posix()
                zf.write(file_path, arcname=rel)


def verify_onedir_web_companion(bundle_dir: Path) -> None:
    for root in (bundle_dir / "_internal" / "web_companion", bundle_dir / "web_companion"):
        missing = _missing_web_companion(root)
        if not missing:
            return
        if root.is_dir():
            raise RuntimeError(f"Incomplete web_companion in {root}: {', '.join(missing)}")
    raise RuntimeError(f"Frozen bundle is missing web_companion in {bundle_dir}")


def verify_zip_web_companion(zip_path: Path) -> None:
    with zipfile.ZipFile(zip_path) as archive:
        names = {entry.filename for entry in archive.infolist() if entry.file_size > 0}
    missing = [name for name in REQUIRED_WEB_COMPANION
               if not any(f"/{path}".endswith(f"/web_companion/{name}") for path in names)]
    if missing:
        raise RuntimeError(f"Portable ZIP {zip_path.name} is missing web_companion files: {', '.join(missing)}")


def verify_onedir_splayer_plugins(bundle_dir: Path) -> None:
    """Assert bundled SPlayer JS plugins exist inside the frozen onedir output."""
    candidate_roots = (
        bundle_dir / "_internal" / "splayer_plugin",
        bundle_dir / "splayer_plugin",
    )
    for root in candidate_roots:
        if all((root / name).is_file() and (root / name).stat().st_size > 0 for name in REQUIRED_SPLAYER_PLUGINS):
            print(f"==> Verified bundled SPlayer plugins in: {root}")
            return
    raise RuntimeError(
        f"Frozen bundle is missing required splayer_plugin JS files ({', '.join(REQUIRED_SPLAYER_PLUGINS)}). "
        f"Checked: {', '.join(str(r) for r in candidate_roots)}"
    )


def verify_onedir_artwork_assets(bundle_dir: Path) -> None:
    """Assert bundled original artwork assets exist inside the frozen onedir output."""
    candidate_roots = (
        bundle_dir / "_internal" / "wuxian_lyric" / "assets",
        bundle_dir / "wuxian_lyric" / "assets",
    )
    for root in candidate_roots:
        if all((root / name).is_file() and (root / name).stat().st_size > 0 for name in REQUIRED_ARTWORK_ASSETS):
            print(f"==> Verified bundled artwork assets in: {root}")
            return
    raise RuntimeError(
        f"Frozen bundle is missing required artwork assets ({', '.join(REQUIRED_ARTWORK_ASSETS)}). "
        f"Checked: {', '.join(str(r) for r in candidate_roots)}"
    )


def verify_zip_splayer_plugins(zip_path: Path) -> None:
    """Assert bundled SPlayer JS plugins & artwork assets exist inside the portable ZIP archive."""
    with zipfile.ZipFile(zip_path, "r") as zf:
        names = set(zf.namelist())
    missing = [
        plugin
        for plugin in REQUIRED_SPLAYER_PLUGINS
        if not any(n.endswith(f"/splayer_plugin/{plugin}") or n == f"splayer_plugin/{plugin}" for n in names)
    ]
    if missing:
        raise RuntimeError(f"Portable ZIP {zip_path.name} is missing splayer_plugin files: {', '.join(missing)}")
    missing_art = [
        asset
        for asset in REQUIRED_ARTWORK_ASSETS
        if not any(
            n.endswith(f"/wuxian_lyric/assets/{asset}") or n == f"wuxian_lyric/assets/{asset}"
            for n in names
        )
    ]
    if missing_art:
        raise RuntimeError(f"Portable ZIP {zip_path.name} is missing artwork assets: {', '.join(missing_art)}")
    print(f"==> Verified SPlayer plugins & artwork assets inside ZIP: {zip_path.name}")


def find_inno_setup_compiler() -> Path | None:
    """Locate Inno Setup 6 ISCC.exe on Windows."""
    from_path = shutil.which("iscc") or shutil.which("ISCC")
    if from_path:
        return Path(from_path)
    for candidate in (
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Inno Setup 6" / "ISCC.exe",
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Inno Setup 6" / "ISCC.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Inno Setup 6" / "ISCC.exe",
    ):
        if candidate.is_file():
            return candidate
    return None


def build_inno_installer(
    *,
    payload_dir: Path,
    output_dir: Path,
    build_root: Path,
    version: str,
    icon_path: Path | None,
) -> Path:
    iscc = find_inno_setup_compiler()
    if iscc is None:
        raise FileNotFoundError(
            "Inno Setup compiler (ISCC.exe) not found. Install Inno Setup 6 or omit --installer."
        )
    if not SETUP_ISS_TEMPLATE.is_file():
        raise FileNotFoundError(f"Inno Setup template missing: {SETUP_ISS_TEMPLATE}")

    # Write a UTF-8-with-BOM copy so Inno Setup 6 parses Simplified Chinese strings cleanly on all locales.
    iss_bom = build_root / "WuxianLyric_Setup_utf8bom.iss"
    iss_bom.write_text(SETUP_ISS_TEMPLATE.read_text(encoding="utf-8"), encoding="utf-8-sig")

    match = re.match(r"^([0-9]+\.[0-9]+\.[0-9]+)", version)
    if not match:
        raise ValueError(f"Expected a major.minor.patch version, got {version!r}")
    numeric_version = f"{match.group(1)}.0"
    base_name = f"WuxianLyric-v{version}-win64-Setup"
    cmd = [
        str(iscc),
        f"/DMyAppVersion={version}",
        f"/DMyAppNumericVersion={numeric_version}",
        f"/DPayloadDir={payload_dir.resolve()}",
        f"/DOutDir={output_dir.resolve()}",
        f"/DOutputBaseFilename={base_name}",
    ]
    if icon_path is not None and icon_path.is_file():
        cmd.append(f"/DSetupIcon={icon_path.resolve()}")
    cmd.append(str(iss_bom))

    print(f"==> Building Windows Setup installer via {iscc}...")
    subprocess.run(cmd, cwd=str(DESKTOP_DIR), check=True)

    setup_exe = output_dir / f"{base_name}.exe"
    if not setup_exe.is_file():
        raise FileNotFoundError(f"Expected Inno Setup output not found: {setup_exe}")
    sha_file, _ = write_sha256_file(setup_exe)
    print(f"==> Installer EXE: {setup_exe}")
    print(f"==> SHA256       : {sha_file.read_text(encoding='utf-8').strip()}")
    return setup_exe


def write_pc_version_manifest(
    manifest_path: Path,
    *,
    version: str,
    primary_artifact: Path,
    portable_zip: Path | None = None,
    release_base_url: str | None = None,
) -> Path:
    """Generate a draft pc_version.json manifest using real built artifact sizes and SHA-256."""
    base = (
        release_base_url
        or f"https://github.com/325pro/WuxianLyric/releases/download/v{version}"
    ).rstrip("/")
    primary_sha = compute_sha256(primary_artifact)
    primary_size = primary_artifact.stat().st_size
    primary_url = f"{base}/{primary_artifact.name}"

    payload: dict[str, Any] = {
        "tag_name": f"v{version}",
        "version": version,
        "name": f"无限歌词 WuxianLyric PC v{version}",
        "html_url": "https://aiwuxian.cc/app/",
        "github_url": f"https://github.com/325pro/WuxianLyric/releases/tag/v{version}",
        "download_url": primary_url,
        "filename": primary_artifact.name,
        "sha256": primary_sha,
        "size": primary_size,
        "installer_url": primary_url,
        "installer_name": primary_artifact.name,
        "installer_sha256": primary_sha,
        "installer_size": primary_size,
        "body": f"WuxianLyric v{version} Windows 正式构建（CI 自动生成草案清单，发布上线前请核对下载镜像）。",
    }
    if portable_zip is not None and portable_zip.is_file():
        payload["portable_url"] = f"{base}/{portable_zip.name}"
        payload["portable_name"] = portable_zip.name
        payload["portable_sha256"] = compute_sha256(portable_zip)
        payload["portable_size"] = portable_zip.stat().st_size

    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"==> Wrote Windows manifest draft: {manifest_path}")
    return manifest_path


def build_windows(
    *,
    onefile: bool = False,
    make_zip: bool = False,
    make_installer: bool = False,
    allow_missing_media: bool = False,
    clean: bool = True,
    dist_dir: Path | None = None,
    manifest_out: Path | None = None,
    release_base_url: str | None = None,
) -> Path:
    version = read_app_version()
    build_root = DESKTOP_DIR / "build" / "windows"
    output_dir = dist_dir or (DESKTOP_DIR / "dist")
    if clean and build_root.exists():
        shutil.rmtree(build_root)
    build_root.mkdir(parents=True, exist_ok=True)
    output_dir.mkdir(parents=True, exist_ok=True)

    # 1. P1-11 + Artwork: Assert SPlayer JS plugins & original artwork assets exist BEFORE freezing.
    splayer_plugins = resolve_splayer_plugins()
    web_companion_dir = resolve_web_companion_dir()
    print("==> Verified SPlayer JS sources:")
    for js_file in splayer_plugins:
        print(f"    - {js_file}")

    artwork_assets = resolve_artwork_assets()
    print("==> Verified original Octagram artwork assets:")
    for art_file in artwork_assets:
        print(f"    - {art_file}")

    # 2. P0-03: Require Windows GSMTC media backend unless explicitly overridden.
    media_backends = detect_windows_media_backends()
    if not media_backends:
        if not allow_missing_media:
            raise RuntimeError(
                "Windows GSMTC media dependency (winsdk or winrt-Windows.Media.Control) is NOT installed! "
                'Install it with `python -m pip install -e ".[windows]"` or pass --allow-missing-media to override.'
            )
        print(
            "==> [WARN] Windows GSMTC media dependency not found; continuing only because --allow-missing-media was passed."
        )
    else:
        print(f"==> Verified Windows GSMTC media backend(s): {', '.join(media_backends)}")

    entry_stub = build_root / "_pyinstaller_entry.py"
    entry_stub.write_text(
        "import sys\n"
        "from wuxian_lyric.app import main\n\n"
        "if __name__ == '__main__':\n"
        "    sys.exit(main() or 0)\n",
        encoding="utf-8",
    )

    icon_path = resolve_or_generate_ico(build_root)
    sep = ";" if os.name == "nt" else ":"

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--windowed",
        "--onefile" if onefile else "--onedir",
        "--name",
        "WuxianLyric",
        "--paths",
        str(DESKTOP_DIR),
        "--distpath",
        str(output_dir),
        "--workpath",
        str(build_root / "work"),
        "--specpath",
        str(build_root),
        "--collect-submodules",
        "wuxian_lyric",
        "--hidden-import",
        "PySide6.QtSvg",
        "--hidden-import",
        "PySide6.QtNetwork",
        "--hidden-import",
        "PySide6.QtOpenGL",
        "--hidden-import",
        "PySide6.QtOpenGLWidgets",
        "--hidden-import",
        "requests",
        "--hidden-import",
        "difflib",
        "--hidden-import",
        "concurrent.futures",
        "--hidden-import",
        "ctypes.wintypes",
        "--hidden-import",
        "winreg",
        "--hidden-import",
        "wuxian_lyric.plugins.qt_compat",
        "--exclude-module",
        "PyQt5",
        "--exclude-module",
        "PyQt6",
        "--exclude-module",
        "tkinter",
        "--exclude-module",
        "jeepney",
        "--exclude-module",
        "pulsectl",
    ]
    if clean:
        cmd.append("--clean")
    if icon_path is not None:
        cmd.extend(["--icon", str(icon_path)])

    # Collect verified Windows GSMTC media dependencies into frozen bundle.
    if "winsdk" in media_backends:
        cmd.extend(["--collect-submodules", "winsdk", "--collect-binaries", "winsdk"])
    if "winrt" in media_backends:
        cmd.extend(["--collect-submodules", "winrt", "--collect-binaries", "winrt"])
        for mod_name in (
            "winrt.runtime",
            "winrt.windows.foundation",
            "winrt.windows.foundation.collections",
            "winrt.windows.media",
            "winrt.windows.media.control",
            "winrt.windows.storage.streams",
        ):
            if importlib.util.find_spec(mod_name) is not None:
                cmd.extend(["--hidden-import", mod_name])

    # Bundle SPlayer JS bridge & AI assistant into splayer_plugin/ inside frozen bundle.
    for js_file in splayer_plugins:
        cmd.extend(["--add-data", f"{js_file}{sep}splayer_plugin"])
    cmd.extend(["--add-data", f"{web_companion_dir}{sep}web_companion"])

    # Bundle original Octagram artwork (default_cover.jpg, app_logo_256.png, xiaofen.ico)
    # into wuxian_lyric/assets/ so get_asset_path() resolves them identically in frozen builds.
    for art_file in artwork_assets:
        cmd.extend(["--add-data", f"{art_file}{sep}wuxian_lyric/assets"])

    cmd.append(str(entry_stub))
    print(f"==> Building WuxianLyric v{version} for Windows ({'onefile' if onefile else 'onedir'})...")
    subprocess.run(cmd, cwd=str(DESKTOP_DIR), check=True)

    artifact = (output_dir / "WuxianLyric.exe") if onefile else (output_dir / "WuxianLyric")
    if not artifact.exists():
        raise FileNotFoundError(f"Expected PyInstaller output not found: {artifact}")

    if onefile:
        versioned_exe = output_dir / f"WuxianLyric-v{version}-win64.exe"
        shutil.copy2(artifact, versioned_exe)
        sha_file, _ = write_sha256_file(versioned_exe)
        print(f"==> Built: {versioned_exe}")
        print(f"==> SHA256: {sha_file.read_text(encoding='utf-8').strip()}")
        if manifest_out is not None:
            write_pc_version_manifest(
                manifest_out,
                version=version,
                primary_artifact=versioned_exe,
                release_base_url=release_base_url,
            )
        return versioned_exe

    # Post-freeze verification for onedir bundle
    verify_onedir_splayer_plugins(artifact)
    verify_onedir_web_companion(artifact)
    verify_onedir_artwork_assets(artifact)

    zip_out: Path | None = None
    setup_exe: Path | None = None

    if make_zip:
        zip_out = output_dir / f"WuxianLyric-v{version}-win64-portable.zip"
        if zip_out.exists():
            zip_out.unlink()
        zip_directory(artifact, zip_out)
        verify_zip_splayer_plugins(zip_out)
        verify_zip_web_companion(zip_out)
        sha_file, _ = write_sha256_file(zip_out)
        print(f"==> Portable zip: {zip_out}")
        print(f"==> SHA256      : {sha_file.read_text(encoding='utf-8').strip()}")

    if make_installer:
        setup_exe = build_inno_installer(
            payload_dir=artifact,
            output_dir=output_dir,
            build_root=build_root,
            version=version,
            icon_path=icon_path,
        )

    primary_result = setup_exe or zip_out or artifact
    if manifest_out is not None:
        manifest_target = setup_exe or zip_out
        if manifest_target is None:
            raise RuntimeError("--manifest-out requires --installer, --zip, or --onefile to produce a distributable artifact.")
        write_pc_version_manifest(
            manifest_out,
            version=version,
            primary_artifact=manifest_target,
            portable_zip=zip_out,
            release_base_url=release_base_url,
        )

    print(f"==> Built Windows bundle: {primary_result}")
    return primary_result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build WuxianLyric v3.0.0 Windows package via PyInstaller.")
    parser.add_argument("--onefile", action="store_true", help="Build single-file .exe instead of --onedir.")
    parser.add_argument("--zip", dest="make_zip", action="store_true", help="Create portable .zip + .sha256.")
    parser.add_argument("--installer", dest="make_installer", action="store_true", help="Build Inno Setup .exe installer + .sha256.")
    parser.add_argument(
        "--allow-missing-media",
        action="store_true",
        help="Allow building without Windows GSMTC media backend (winsdk/winrt). NOT recommended for release builds.",
    )
    parser.add_argument("--no-clean", action="store_true", help="Skip cleaning previous PyInstaller work dir.")
    parser.add_argument("--dist-dir", type=Path, default=None, help="Override output dist directory.")
    parser.add_argument("--manifest-out", type=Path, default=None, help="Write draft pc_version.json manifest to path.")
    parser.add_argument("--release-base-url", type=str, default=None, help="Override download base URL in manifest.")
    args = parser.parse_args(argv)

    build_windows(
        onefile=args.onefile,
        make_zip=args.make_zip,
        make_installer=args.make_installer,
        allow_missing_media=args.allow_missing_media,
        clean=not args.no_clean,
        dist_dir=args.dist_dir,
        manifest_out=args.manifest_out,
        release_base_url=args.release_base_url,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
