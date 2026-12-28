#!/usr/bin/env bash
set -euo pipefail
export LC_ALL=C
cd -- "$(dirname -- "$0")"

die() { printf 'Legacy x86: %s\n' "$*" >&2; exit 1; }
cc=$(command -v i686-w64-mingw32-gcc-win32 || command -v i686-w64-mingw32-gcc) ||
    die "install the i686 MinGW-w64 C compiler (Win32 threading, MSVCRT)"
rc=i686-w64-mingw32-windres
dump=i686-w64-mingw32-objdump
for tool in "$rc" "$dump" file awk sha256sum mktemp; do
    command -v "$tool" >/dev/null || die "missing tool: $tool"
done

mkdir -p dist
name=WuxianLyric_Legacy_Win32_x86.exe
tmp=$(mktemp -d dist/.legacy.XXXXXXXX)
trap 'rm -f -- "$tmp/res.o" "$tmp/$name" "$tmp/imports" "$tmp/$name.sha256"; rmdir -- "$tmp"' EXIT
exe=$tmp/$name
"$rc" --codepage=65001 -F pe-i386 -O coff -i wuxian_legacy.rc -o "$tmp/res.o"
"$cc" -std=c99 -Os -Wall -Wextra -finput-charset=UTF-8 -march=i686 \
    -DUNICODE -D_UNICODE -D_WIN32_WINNT=0x0501 -DWINVER=0x0501 -DPSAPI_VERSION=1 \
    -mwindows -static -s -Wl,--subsystem,windows:5.01 -Wl,--major-os-version,5,--minor-os-version,1 \
    -o "$exe" wuxian_legacy.c "$tmp/res.o" \
    -lgdi32 -luser32 -lshell32 -lcomdlg32 -lws2_32 -lwininet -lpsapi

info=$(file -b "$exe")
printf '%s\n' "$info"
[[ $info == *"PE32 executable"*"Intel 80386"* ]] || die "expected an x86 PE32 executable"
"$dump" -p "$exe" > "$tmp/imports"
# Reject unknown runtime DLLs (including UCRT, libgcc and libwinpthread).
awk '
    $1 == "Magic" { pe = ($2 == "010b") }
    $1 == "MajorSubsystemVersion" { major = ($2 == 5) }
    $1 == "MinorSubsystemVersion" { minor = ($2 == 1) }
    $1 == "Subsystem" { gui = ($2 == "00000002") }
    /DLL Name:/ {
        dll = tolower($3)
        print "Import: " dll
        imports++
        if (dll !~ /^(kernel32|msvcrt|advapi32|user32|gdi32|shell32|comdlg32|ws2_32|wininet|psapi)\.dll$/)
            bad = 1
    }
    $NF ~ /^(GetTickCount64|QueryFullProcessImageName[AW]|K32.*|InitializeCriticalSectionEx|SetThreadDescription|GetSystemTimePreciseAsFileTime)$/ {
        print "Unsupported XP import: " $NF
        bad = 1
    }
    END { if (bad || !imports || !pe || !gui || !major || !minor) exit 1 }
' "$tmp/imports" || die "PE32, Windows GUI 5.01 or system import check failed"
(cd "$tmp" && sha256sum "$name" > "$name.sha256")
mv -f -- "$exe" "$tmp/$name.sha256" dist/
printf 'Ready: dist/%s and .sha256\n' "$name"
