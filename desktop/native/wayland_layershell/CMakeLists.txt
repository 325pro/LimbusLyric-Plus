cmake_minimum_required(VERSION 3.16)
project(wuxian_layershell VERSION 3.0.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)
set(CMAKE_CXX_VISIBILITY_PRESET hidden)
set(CMAKE_POSITION_INDEPENDENT_CODE ON)

include(GNUInstallDirs)
include(CheckCXXSourceCompiles)

option(WUXIAN_STRICT_QT_ABI "Fail build if Qt6 major.minor mismatches WUXIAN_EXPECTED_QT_VERSION" OFF)
set(WUXIAN_EXPECTED_QT_VERSION "" CACHE STRING "Optional runtime PySide6 Qt version (e.g. 6.8.3) for ABI check")

find_package(Qt6 REQUIRED COMPONENTS Gui WaylandClient)

# Strictly require Qt6 LayerShellQt (>= 6.0).
# Ubuntu 22.04 / 24.04 package `liblayershellqtinterface-dev` ships Qt5-linked LayerShellQt 5.x
# (`liblayershellqtinterface5`), which CANNOT be linked into a Qt6/PySide6 bridge.
find_package(LayerShellQt 6.0 QUIET)

if(NOT LayerShellQt_FOUND)
    if(LayerShellQt_CONSIDERED_VERSIONS)
        message(FATAL_ERROR
            "WuxianLyric requires Qt6 LayerShellQt (>= 6.0), but only incompatible LayerShellQt version(s) "
            "[${LayerShellQt_CONSIDERED_VERSIONS}] were found (configs: ${LayerShellQt_CONSIDERED_CONFIGS}). "
            "Qt5-linked LayerShellQt (such as Ubuntu 22.04/24.04 liblayershellqtinterface5) is NOT compatible "
            "with Qt6/PySide6. Install Qt6 LayerShellQt (>= 6.0) or build without native Wayland LayerShellQt."
        )
    else()
        message(FATAL_ERROR
            "Qt6 LayerShellQt (>= 6.0) was not found. "
            "Install Qt6 LayerShellQt development files (e.g. Fedora 'layer-shell-qt-devel' >= 6, "
            "Arch 'layer-shell-qt', or Plasma 6 'liblayershellqtinterface-dev' >= 6)."
        )
    endif()
endif()

# Defensive check even if a mispackaged ConfigVersion.cmake accepted LayerShellQt < 6.
set(_wuxian_ls_major "${LayerShellQt_VERSION_MAJOR}")
if(NOT _wuxian_ls_major AND LayerShellQt_VERSION)
    string(REGEX MATCH "^[0-9]+" _wuxian_ls_major "${LayerShellQt_VERSION}")
endif()
if(NOT _wuxian_ls_major OR _wuxian_ls_major LESS 6)
    message(FATAL_ERROR
        "Refusing incompatible LayerShellQt '${LayerShellQt_VERSION}' (major='${_wuxian_ls_major}'): "
        "Qt6 LayerShellQt (>= 6.0) is strictly required; Qt5 LayerShellQt cannot be linked with Qt6/PySide6."
    )
endif()

if(NOT TARGET LayerShellQt::Interface)
    message(FATAL_ERROR
        "LayerShellQt ${LayerShellQt_VERSION} was found, but CMake target LayerShellQt::Interface is missing."
    )
endif()

if(TARGET Qt5::Core OR TARGET Qt5::Gui OR TARGET Qt5::WaylandClient)
    message(FATAL_ERROR
        "Detected Qt5 targets pulled in by LayerShellQt ${LayerShellQt_VERSION}. "
        "WuxianLyric requires Qt6-linked LayerShellQt (>= 6.0) and rejects Qt5 linkage."
    )
endif()

foreach(_ls_prop
    INTERFACE_LINK_LIBRARIES
    IMPORTED_LINK_INTERFACE_LIBRARIES
    IMPORTED_LINK_DEPENDENT_LIBRARIES
    IMPORTED_LINK_DEPENDENT_LIBRARIES_NOCONFIG
    IMPORTED_LOCATION
    IMPORTED_LOCATION_RELEASE
    IMPORTED_LOCATION_RELWITHDEBINFO
    IMPORTED_LOCATION_DEBUG
    IMPORTED_LOCATION_NOCONFIG
    IMPORTED_SONAME
    IMPORTED_SONAME_RELEASE
    IMPORTED_SONAME_NOCONFIG
    INTERFACE_INCLUDE_DIRECTORIES
)
    get_target_property(_ls_val LayerShellQt::Interface ${_ls_prop})
    if(_ls_val AND _ls_val MATCHES "(Qt5::|libQt5|LayerShellQtInterface\\.so\\.5|[/\\\\][Qq]t5([/\\\\;]|$))")
        message(FATAL_ERROR
            "Detected Qt5-linked LayerShellQt::Interface (${_ls_prop}='${_ls_val}'). "
            "WuxianLyric requires Qt6 LayerShellQt (>= 6.0) and rejects Qt5-linked libraries."
        )
    endif()
endforeach()

message(STATUS
    "WuxianLyric Wayland bridge: Qt6=${Qt6_VERSION}, LayerShellQt=${LayerShellQt_VERSION}, "
    "WUXIAN_EXPECTED_QT_VERSION='${WUXIAN_EXPECTED_QT_VERSION}', WUXIAN_STRICT_QT_ABI=${WUXIAN_STRICT_QT_ABI}"
)

if(WUXIAN_EXPECTED_QT_VERSION)
    string(REGEX MATCH "^([0-9]+)\\.([0-9]+)" _wuxian_expected_mm "${WUXIAN_EXPECTED_QT_VERSION}")
    set(_wuxian_expected_major "${CMAKE_MATCH_1}")
    string(REGEX MATCH "^([0-9]+)\\.([0-9]+)" _wuxian_found_mm "${Qt6_VERSION}")
    set(_wuxian_found_major "${CMAKE_MATCH_1}")

    if(NOT _wuxian_expected_mm)
        string(CONCAT _bad_ver_msg
            "Invalid WUXIAN_EXPECTED_QT_VERSION='${WUXIAN_EXPECTED_QT_VERSION}' "
            "(expected semantic version such as '6.8.3')."
        )
        if(WUXIAN_STRICT_QT_ABI)
            message(FATAL_ERROR "${_bad_ver_msg}")
        else()
            message(WARNING "${_bad_ver_msg}")
        endif()
    elseif(_wuxian_found_major AND NOT _wuxian_expected_major STREQUAL _wuxian_found_major)
        message(FATAL_ERROR
            "Qt major version mismatch: CMake found Qt ${Qt6_VERSION} (major ${_wuxian_found_major}), "
            "but runtime PySide6 expects ${WUXIAN_EXPECTED_QT_VERSION} (major ${_wuxian_expected_major})."
        )
    elseif(_wuxian_found_mm AND NOT _wuxian_expected_mm STREQUAL _wuxian_found_mm)
        string(CONCAT _abi_msg
            "Qt6 ABI minor version mismatch: CMake found system Qt6 ${_wuxian_found_mm} (${Qt6_VERSION}) "
            "with LayerShellQt ${LayerShellQt_VERSION}, but runtime PySide6 expects Qt ${_wuxian_expected_mm} "
            "(${WUXIAN_EXPECTED_QT_VERSION}). Rebuild against matching Qt6 for release builds, or pass "
            "-DWUXIAN_STRICT_QT_ABI=OFF for local development builds."
        )
        if(WUXIAN_STRICT_QT_ABI)
            message(FATAL_ERROR "${_abi_msg}")
        else()
            message(WARNING "${_abi_msg}")
        endif()
    else()
        message(STATUS
            "WuxianLyric Wayland bridge: Qt6 ABI major.minor matches runtime PySide6 "
            "(${_wuxian_found_mm} == ${_wuxian_expected_mm})."
        )
    endif()
endif()

find_package(PkgConfig QUIET)
if(PkgConfig_FOUND)
    pkg_check_modules(WAYLAND_CLIENT QUIET IMPORTED_TARGET wayland-client)
endif()

if(NOT TARGET PkgConfig::WAYLAND_CLIENT)
    find_library(WAYLAND_CLIENT_LIBRARY NAMES wayland-client REQUIRED)
    find_path(WAYLAND_CLIENT_INCLUDE_DIR NAMES wayland-client.h REQUIRED)
    add_library(Wayland::Client UNKNOWN IMPORTED)
    set_target_properties(Wayland::Client PROPERTIES
        IMPORTED_LOCATION "${WAYLAND_CLIENT_LIBRARY}"
        INTERFACE_INCLUDE_DIRECTORIES "${WAYLAND_CLIENT_INCLUDE_DIR}"
    )
    set(WUXIAN_WAYLAND_TARGET Wayland::Client)
else()
    set(WUXIAN_WAYLAND_TARGET PkgConfig::WAYLAND_CLIENT)
endif()

# Verify LayerShellQt::Interface compiles and links cleanly against Qt6::Gui + Qt6::WaylandClient.
set(CMAKE_REQUIRED_LIBRARIES Qt6::Gui Qt6::WaylandClient LayerShellQt::Interface)
check_cxx_source_compiles("
    #include <QWindow>
    #include <QtGlobal>
    #include <LayerShellQt/Window>
    #if QT_VERSION < QT_VERSION_CHECK(6, 0, 0)
    #error Qt6 is required for LayerShellQt bridge
    #endif
    int main() {
        QWindow *w = nullptr;
        auto *lw = w ? LayerShellQt::Window::get(w) : nullptr;
        return lw == nullptr ? 0 : 1;
    }
" WUXIAN_LAYERSHELL_QT6_COMPATIBLE)
unset(CMAKE_REQUIRED_LIBRARIES)

if(NOT WUXIAN_LAYERSHELL_QT6_COMPATIBLE)
    message(FATAL_ERROR
        "LayerShellQt::Interface (${LayerShellQt_VERSION}) failed Qt6 compile/link compatibility probe "
        "against Qt6::Gui (${Qt6_VERSION}) and Qt6::WaylandClient. Ensure Qt6-built LayerShellQt (>= 6.0) is installed."
    )
endif()

set(CMAKE_REQUIRED_LIBRARIES Qt6::Gui Qt6::WaylandClient)
check_cxx_source_compiles("
    #include <QGuiApplication>
    #include <QtGlobal>
    #if QT_VERSION >= QT_VERSION_CHECK(6, 5, 0) && __has_include(<QtGui/qguiapplication_platform.h>)
    #include <QtGui/qguiapplication_platform.h>
    int main() {
        auto *wl = qGuiApp ? qGuiApp->nativeInterface<QNativeInterface::QWaylandApplication>() : nullptr;
        return (wl && wl->compositor() && wl->display()) ? 0 : 1;
    }
    #else
    #error Qt6.5 QWaylandApplication unavailable
    #endif
" WUXIAN_HAVE_QT_WAYLAND_NATIVE_IFACE)
unset(CMAKE_REQUIRED_LIBRARIES)

add_library(wuxian_layershell SHARED
    wuxian_layershell.cpp
)

set_target_properties(wuxian_layershell PROPERTIES
    OUTPUT_NAME "wuxian_layershell"
    SOVERSION 1
)

target_link_libraries(wuxian_layershell PRIVATE
    Qt6::Gui
    Qt6::WaylandClient
    LayerShellQt::Interface
    ${WUXIAN_WAYLAND_TARGET}
)

if(WUXIAN_HAVE_QT_WAYLAND_NATIVE_IFACE)
    target_compile_definitions(wuxian_layershell PRIVATE WUXIAN_HAS_QT_WAYLAND_NATIVE_IFACE=1)
else()
    target_compile_definitions(wuxian_layershell PRIVATE WUXIAN_HAS_QT_WAYLAND_NATIVE_IFACE=0)
endif()

if(TARGET Qt6::GuiPrivate)
    target_link_libraries(wuxian_layershell PRIVATE Qt6::GuiPrivate)
endif()

install(TARGETS wuxian_layershell
    LIBRARY DESTINATION ${CMAKE_INSTALL_LIBDIR}
)
