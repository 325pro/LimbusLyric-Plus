// WuxianLyric v3.0.0 — Minimal Wayland wlr-layer-shell bridge for PySide6/Qt6.
// Exposes a small C ABI callable from Python ctypes + shiboken6.Shiboken.getCppPointer().

#include <QEvent>
#include <QGuiApplication>
#include <QMargins>
#include <QObject>
#include <QPlatformSurfaceEvent>
#include <QPointer>
#include <QRegion>
#include <QString>
#include <QWindow>
#include <QtGlobal>

#include <cstdint>
#include <cstring>
#include <mutex>

#include <LayerShellQt/Shell>
#include <LayerShellQt/Window>

#include <wayland-client.h>

#if QT_VERSION >= QT_VERSION_CHECK(6, 5, 0) && __has_include(<QtGui/qguiapplication_platform.h>)
#include <QtGui/qguiapplication_platform.h>
#ifndef WUXIAN_HAS_QT_WAYLAND_NATIVE_IFACE
#if defined(QT_FEATURE_wayland)
#if QT_CONFIG(wayland)
#define WUXIAN_HAS_QT_WAYLAND_NATIVE_IFACE 1
#else
#define WUXIAN_HAS_QT_WAYLAND_NATIVE_IFACE 0
#endif
#else
#define WUXIAN_HAS_QT_WAYLAND_NATIVE_IFACE 1
#endif
#endif
#else
#ifndef WUXIAN_HAS_QT_WAYLAND_NATIVE_IFACE
#define WUXIAN_HAS_QT_WAYLAND_NATIVE_IFACE 0
#endif
#endif

#if __has_include(<qpa/qplatformnativeinterface.h>)
#include <qpa/qplatformnativeinterface.h>
#define WUXIAN_HAS_QPA_NATIVE 1
#else
#define WUXIAN_HAS_QPA_NATIVE 0
#endif

#if defined(__GNUC__) || defined(__clang__)
#define WUXIAN_EXPORT __attribute__((visibility("default")))
#else
#define WUXIAN_EXPORT
#endif

namespace {

template <typename T>
auto set_exclusive_zone_compat(T *win, int zone, int)
    -> decltype(win->setExclusiveZone(zone), void()) {
    win->setExclusiveZone(zone);
}

template <typename T>
auto set_exclusive_zone_compat(T *win, int zone, long)
    -> decltype(win->setExclusionZone(zone), void()) {
    win->setExclusionZone(zone);
}

template <typename T>
auto set_wants_layer_shell_compat(T *win, bool wants, int)
    -> decltype(win->setWantsToBeOnTheLayerShell(wants), void()) {
    win->setWantsToBeOnTheLayerShell(wants);
}

template <typename T>
void set_wants_layer_shell_compat(T *, bool, long) {}

template <typename T>
auto set_margins_compat(T *win, const QMargins &margins, int)
    -> decltype(win->setMargins(margins), void()) {
    win->setMargins(margins);
}

template <typename T>
void set_margins_compat(T *, const QMargins &, long) {}

template <typename T>
auto set_screen_configuration_compat(T *win, int)
    -> decltype(win->setScreenConfiguration(T::ScreenFromQWindow), void()) {
    win->setScreenConfiguration(T::ScreenFromQWindow);
}

template <typename T>
void set_screen_configuration_compat(T *, long) {}

bool is_wayland_qpa_active() {
    if (qGuiApp == nullptr) {
        return false;
    }
    return QGuiApplication::platformName().startsWith(QStringLiteral("wayland"), Qt::CaseInsensitive);
}

wl_display *get_wl_display() {
    if (qGuiApp == nullptr) {
        return nullptr;
    }
#if QT_VERSION >= QT_VERSION_CHECK(6, 5, 0) && __has_include(<QtGui/qguiapplication_platform.h>) && WUXIAN_HAS_QT_WAYLAND_NATIVE_IFACE
    if (auto *wlApp = qGuiApp ? qGuiApp->nativeInterface<QNativeInterface::QWaylandApplication>() : nullptr) {
        if (auto *disp = wlApp->display()) {
            return disp;
        }
    }
#endif
#if WUXIAN_HAS_QPA_NATIVE
    if (auto *pni = QGuiApplication::platformNativeInterface()) {
        if (auto *disp = static_cast<wl_display *>(pni->nativeResourceForIntegration("display"))) {
            return disp;
        }
        if (auto *disp = static_cast<wl_display *>(pni->nativeResourceForIntegration("wl_display"))) {
            return disp;
        }
    }
#endif
    return nullptr;
}

wl_compositor *get_wl_compositor() {
    if (qGuiApp == nullptr) {
        return nullptr;
    }
#if QT_VERSION >= QT_VERSION_CHECK(6, 5, 0) && __has_include(<QtGui/qguiapplication_platform.h>) && WUXIAN_HAS_QT_WAYLAND_NATIVE_IFACE
    if (auto *wlApp = qGuiApp ? qGuiApp->nativeInterface<QNativeInterface::QWaylandApplication>() : nullptr) {
        if (auto *comp = wlApp->compositor()) {
            return comp;
        }
    }
#endif
#if WUXIAN_HAS_QPA_NATIVE
    if (auto *pni = QGuiApplication::platformNativeInterface()) {
        if (auto *comp = static_cast<wl_compositor *>(pni->nativeResourceForIntegration("compositor"))) {
            return comp;
        }
    }
#endif
    return nullptr;
}

wl_surface *get_wl_surface(QWindow *window) {
    if (!window || qGuiApp == nullptr) {
        return nullptr;
    }
#if WUXIAN_HAS_QPA_NATIVE
    if (auto *pni = QGuiApplication::platformNativeInterface()) {
        return static_cast<wl_surface *>(pni->nativeResourceForWindow("surface", window));
    }
#endif
    return nullptr;
}

struct RegistryProbeState {
    bool has_layer_shell = false;
};

void registry_handle_global(
    void *data,
    wl_registry * /*registry*/,
    uint32_t /*name*/,
    const char *interface,
    uint32_t /*version*/
) {
    auto *state = static_cast<RegistryProbeState *>(data);
    if (state && interface && std::strcmp(interface, "zwlr_layer_shell_v1") == 0) {
        state->has_layer_shell = true;
    }
}

void registry_handle_global_remove(void *, wl_registry *, uint32_t) {}

const wl_registry_listener kRegistryListener = {
    registry_handle_global,
    registry_handle_global_remove,
};

bool probe_zwlr_layer_shell_active() {
    if (!is_wayland_qpa_active()) {
        return false;
    }
    wl_display *display = get_wl_display();
    if (!display) {
        return false;
    }

    static std::mutex probe_mutex;
    static wl_display *cached_display = nullptr;
    static bool cached_active = false;

    std::lock_guard<std::mutex> guard(probe_mutex);
    if (cached_display == display) {
        return cached_active;
    }

    RegistryProbeState state{};
    wl_event_queue *queue = wl_display_create_queue(display);
    if (!queue) {
        return false;
    }
    auto *display_wrapper = static_cast<wl_display *>(wl_proxy_create_wrapper(display));
    if (!display_wrapper) {
        wl_event_queue_destroy(queue);
        return false;
    }
    wl_proxy_set_queue(reinterpret_cast<wl_proxy *>(display_wrapper), queue);

    wl_registry *registry = wl_display_get_registry(display_wrapper);
    if (registry) {
        wl_registry_add_listener(registry, &kRegistryListener, &state);
        wl_display_roundtrip_queue(display, queue);
        wl_registry_destroy(registry);
    }
    wl_proxy_wrapper_destroy(display_wrapper);
    wl_event_queue_destroy(queue);

    cached_display = display;
    cached_active = state.has_layer_shell;
    return cached_active;
}

LayerShellQt::Window::Layer map_layer(int layer) {
    switch (layer) {
    case 0:
        return LayerShellQt::Window::LayerBackground;
    case 1:
        return LayerShellQt::Window::LayerBottom;
    case 2:
        return LayerShellQt::Window::LayerTop;
    case 3:
    default:
        return LayerShellQt::Window::LayerOverlay;
    }
}

LayerShellQt::Window::Anchors map_anchors(int mask) {
    LayerShellQt::Window::Anchors out = LayerShellQt::Window::AnchorNone;
    if (mask & 1) out |= LayerShellQt::Window::AnchorTop;
    if (mask & 2) out |= LayerShellQt::Window::AnchorBottom;
    if (mask & 4) out |= LayerShellQt::Window::AnchorLeft;
    if (mask & 8) out |= LayerShellQt::Window::AnchorRight;
    return out;
}

void apply_surface_input_region(QWindow *window, bool pass_through, bool commit_surface) {
    if (!window) {
        return;
    }
    window->setFlag(Qt::WindowTransparentForInput, pass_through);
    // Always keep visual mask cleared so Qt never clips lyric rendering.
    window->setMask(QRegion());

    if (!commit_surface) {
        return;
    }
    if (wl_surface *surface = get_wl_surface(window)) {
        if (pass_through) {
            if (wl_compositor *compositor = get_wl_compositor()) {
                wl_region *empty_region = wl_compositor_create_region(compositor);
                if (empty_region) {
                    wl_surface_set_input_region(surface, empty_region);
                    wl_region_destroy(empty_region);
                    wl_surface_commit(surface);
                }
            }
        } else {
            wl_surface_set_input_region(surface, nullptr);
            wl_surface_commit(surface);
        }
    }
}

// Per-QWindow tracker that re-applies layer-shell role, margins, and input region
// whenever Qt recreates the native Wayland platform surface or exposes the window.
class LayerSurfaceTracker final : public QObject {
public:
    explicit LayerSurfaceTracker(QWindow *win)
        : QObject(win), window(win) {
        setObjectName(QStringLiteral("__wuxian_layershell_tracker"));
        if (win) {
            win->installEventFilter(this);
        }
    }

    QPointer<QWindow> window;
    bool configured = false;
    int layer = 3;
    int anchors = 0;
    bool click_through = true;
    int exclusive_zone = -1;
    QString scope = QStringLiteral("wuxian-lyric");
    bool has_margins = false;
    QMargins margins{0, 0, 0, 0};
    bool reapplying = false;

    bool apply_layer_properties() {
        QWindow *win = window.data();
        if (!win || !probe_zwlr_layer_shell_active()) {
            return false;
        }
        auto *layerWin = LayerShellQt::Window::get(win);
        if (!layerWin) {
            return false;
        }
        set_wants_layer_shell_compat(layerWin, true, 0);
        set_screen_configuration_compat(layerWin, 0);
        layerWin->setLayer(map_layer(layer));
        layerWin->setAnchors(map_anchors(anchors));
        set_exclusive_zone_compat(layerWin, exclusive_zone, 0);
        layerWin->setKeyboardInteractivity(LayerShellQt::Window::KeyboardInteractivityNone);
        layerWin->setScope(scope.isEmpty() ? QStringLiteral("wuxian-lyric") : scope);
        if (has_margins) {
            set_margins_compat(layerWin, margins, 0);
        }
        return true;
    }

    bool eventFilter(QObject *watched, QEvent *event) override {
        QWindow *win = window.data();
        if (!win || watched != win || !configured || reapplying) {
            return false;
        }
        if (event->type() == QEvent::PlatformSurface) {
            auto *pse = static_cast<QPlatformSurfaceEvent *>(event);
            if (pse->surfaceEventType() == QPlatformSurfaceEvent::SurfaceCreated) {
                reapplying = true;
                apply_layer_properties();
                apply_surface_input_region(win, click_through, false);
                reapplying = false;
            }
        } else if (event->type() == QEvent::Expose) {
            if (win->isExposed()) {
                reapplying = true;
                apply_surface_input_region(win, click_through, true);
                reapplying = false;
            }
        }
        return false;
    }
};

LayerSurfaceTracker *get_or_create_tracker(QWindow *window) {
    if (!window) {
        return nullptr;
    }
    if (QObject *existing = window->findChild<QObject *>(
            QStringLiteral("__wuxian_layershell_tracker"),
            Qt::FindDirectChildrenOnly)) {
        return static_cast<LayerSurfaceTracker *>(existing);
    }
    return new LayerSurfaceTracker(window);
}

}  // namespace

extern "C" {

WUXIAN_EXPORT const char *wuxian_ls_qt_version() {
    return QT_VERSION_STR;
}

WUXIAN_EXPORT int wuxian_ls_protocol_active() {
    return probe_zwlr_layer_shell_active() ? 1 : 0;
}

WUXIAN_EXPORT int wuxian_ls_is_supported() {
    return probe_zwlr_layer_shell_active() ? 1 : 0;
}

WUXIAN_EXPORT int wuxian_ls_set_click_through(void *qwindow_ptr, int enabled) {
    auto *window = static_cast<QWindow *>(qwindow_ptr);
    if (!window) {
        return 0;
    }
    const bool pass_through = (enabled != 0);
    if (LayerSurfaceTracker *tracker = get_or_create_tracker(window)) {
        tracker->click_through = pass_through;
    }
    const bool commit_now = window->isVisible() || window->isExposed();
    apply_surface_input_region(window, pass_through, commit_now);
    return 1;
}

WUXIAN_EXPORT int wuxian_ls_set_margins(
    void *qwindow_ptr,
    int top,
    int right,
    int bottom,
    int left
) {
    auto *window = static_cast<QWindow *>(qwindow_ptr);
    if (!window || !probe_zwlr_layer_shell_active()) {
        return 0;
    }
    auto *layerWin = LayerShellQt::Window::get(window);
    if (!layerWin) {
        return 0;
    }
    // QMargins constructor order is (left, top, right, bottom).
    const QMargins margins(left, top, right, bottom);
    if (LayerSurfaceTracker *tracker = get_or_create_tracker(window)) {
        tracker->has_margins = true;
        tracker->margins = margins;
    }
    set_margins_compat(layerWin, margins, 0);
    if (window->isVisible() || window->isExposed()) {
        if (wl_surface *surface = get_wl_surface(window)) {
            wl_surface_commit(surface);
        }
        window->requestUpdate();
    }
    return 1;
}

WUXIAN_EXPORT int wuxian_ls_configure_window(
    void *qwindow_ptr,
    int layer,
    int anchors,
    int click_through,
    int exclusive_zone,
    const char *ns
) {
    auto *window = static_cast<QWindow *>(qwindow_ptr);
    if (!window || !probe_zwlr_layer_shell_active()) {
        return 0;
    }
    LayerSurfaceTracker *tracker = get_or_create_tracker(window);
    if (!tracker) {
        return 0;
    }
    tracker->configured = true;
    tracker->layer = layer;
    tracker->anchors = anchors;
    tracker->click_through = (click_through != 0);
    tracker->exclusive_zone = exclusive_zone;
    tracker->scope = (ns && ns[0] != '\0')
        ? QString::fromUtf8(ns)
        : QStringLiteral("wuxian-lyric");

    if (!tracker->apply_layer_properties()) {
        return 0;
    }
    const bool commit_now = window->isVisible() || window->isExposed();
    apply_surface_input_region(window, tracker->click_through, commit_now);
    return 1;
}

}  // extern "C"
