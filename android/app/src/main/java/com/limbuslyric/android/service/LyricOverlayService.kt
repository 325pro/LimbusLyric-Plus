package com.limbuslyric.android.service

import android.app.*
import android.content.Context
import android.content.Intent
import android.content.res.Configuration
import android.content.pm.ServiceInfo
import android.graphics.PixelFormat
import android.graphics.Point
import android.graphics.Rect
import android.hardware.input.InputManager
import android.os.Build
import android.os.IBinder
import android.os.SystemClock
import android.provider.Settings
import android.util.TypedValue
import android.view.Gravity
import android.view.View
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.view.WindowInsets
import android.view.WindowManager
import android.view.WindowManager.LayoutParams
import android.widget.Toast
import com.limbuslyric.android.*
import com.limbuslyric.android.feedback.AppLogger
import com.limbuslyric.android.lyrics.LyricLine
import com.limbuslyric.android.lyrics.LyricResult
import com.limbuslyric.android.media.PlaybackSnapshot
import com.limbuslyric.android.overlay.Display
import com.limbuslyric.android.overlay.DesktopBarOverlayView
import com.limbuslyric.android.overlay.desktopBarAnchorY
import com.limbuslyric.android.overlay.desktopBarMaxSafeHeightPx
import com.limbuslyric.android.overlay.desktopBarTravelPx
import com.limbuslyric.android.overlay.desktopBarPassthrough
import com.limbuslyric.android.overlay.DynamicIslandLayout
import com.limbuslyric.android.overlay.DynamicIslandOverlayView
import com.limbuslyric.android.overlay.OverlayMode
import com.limbuslyric.android.overlay.LyricOverlayView
import com.limbuslyric.android.overlay.LyricSource
import com.limbuslyric.android.overlay.LyricStyle
import kotlinx.coroutines.*
import kotlinx.coroutines.flow.*
import kotlin.math.ceil
import kotlin.math.roundToInt

class LyricOverlayService : Service() {
    private val app get() = application as LimbusApp
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private val windows by lazy { getSystemService(Context.WINDOW_SERVICE) as WindowManager }
    private var overlay: View? = null
    private var windowParams: LayoutParams? = null
    private var barLocked = false
    private var barDoubleTapUnlock = true
    private var barFraction = 0.14f
    private var savedBarFraction = barFraction
    private var barSongKey: String? = null
    private var barAreaHeight = 1
    private var barMaxWidthPx = 1
    private val loaded = MutableStateFlow(Loaded("", LyricResult("")))
    private data class Loaded(val key: String, val value: LyricResult)
    private data class Search(
        val key: String, val demo: Boolean, val route: String,
        val retry: Int, val skip: Int, val custom: Int
    )
    private data class Frame(
        val clock: Clock, val data: Loaded, val style: LyricStyle,
        val face: android.graphics.Typeface, val offsetMs: Int
    )
    private data class Presented(
        val key: String, val title: String, val artist: String, val lines: List<LyricLine>,
        val index: Int, val position: Long, val duration: Long, val offsetMs: Int
    ) {
        // Convert lyric timestamps to the playback clock without shifting the song progress bar.
        val lineStartMs get() = lines.getOrNull(index)?.timeMs?.minus(offsetMs)
        val lineEndMs get() = lines.getOrNull(index + 1)?.timeMs?.minus(offsetMs)
            ?: duration.takeIf { it > 0L }
    }
    private var lastOffset = 0

    private fun publish(key: String, result: LyricResult) {
        loaded.value = Loaded(key, result)
        app.activeLyrics.value = key to result
    }
    private data class Clock(val snapshot: PlaybackSnapshot, val demo: Boolean)
    private var demoStart = 0L
    private var lastSerial = Long.MIN_VALUE
    private var lastKey = ""
    private var lastIndex = -1
    private var lastLines: List<LyricLine>? = null

    override fun onBind(intent: Intent?): IBinder? = null

    private fun notification(style: LyricStyle = app.style.value): Notification {
        val manager = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        manager.createNotificationChannel(NotificationChannel(CHANNEL, "悬浮歌词", NotificationManager.IMPORTANCE_LOW))
        val flags = PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
        val panel = PendingIntent.getActivity(this, 1, Intent(this, MainActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP), flags)
        val stop = PendingIntent.getService(this, 2,
            Intent(this, LyricOverlayService::class.java).setAction(STOP), flags)
        val island = style.overlayMode == OverlayMode.DYNAMIC_ISLAND
        val compact = style.overlayMode != OverlayMode.TELEPROMPTER
        val locked = if (island) style.islandLocked else style.desktopBarLocked
        val label = if (island) "灵动岛歌词" else "桌面歌词"
        val icon = android.graphics.drawable.Icon.createWithResource(this, R.drawable.ic_lyric)
        val builder = Notification.Builder(this, CHANNEL)
            .setSmallIcon(R.drawable.ic_lyric)
            .setContentTitle(when (style.overlayMode) {
                OverlayMode.DYNAMIC_ISLAND -> "无限歌词 · 灵动岛歌词"
                OverlayMode.DESKTOP_BAR -> "无限歌词 · 经典桌面歌词"
                OverlayMode.TELEPROMPTER -> "无限歌词 · 3D 艺术提词"
            })
            .setContentText(when {
                !compact -> "轻触返回控制面板，歌词层不拦截点击"
                locked && !island && style.desktopBarDoubleTapUnlock ->
                    "已锁定桌面歌词，双击歌词或点通知栏按钮即可解锁"
                locked -> "已锁定，点击可穿透歌词。轻触返回控制面板"
                island -> "轻触灵动岛展开播放控制。轻触通知返回控制面板"
                else -> "按住歌词条背景上下拖动。轻触返回控制面板"
            })
            .setContentIntent(panel).setOngoing(true).setOnlyAlertOnce(true)
        if (compact) {
            val toggle = PendingIntent.getService(this, 3,
                Intent(this, LyricOverlayService::class.java).setAction(ACTION_TOGGLE_LOCK), flags)
            val action = (if (locked) "解锁" else "锁定") + label
            builder.addAction(Notification.Action.Builder(icon, action, toggle).build())
        }
        return builder.addAction(Notification.Action.Builder(icon, "停止悬浮提词", stop).build()).build()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_TOGGLE_LOCK) {
            // A stale notification action must never start a new overlay.
            if (overlay == null) stopSelf() else toggleLock()
            return START_NOT_STICKY
        }
        if (intent?.action == STOP || !scope.isActive) {
            AppLogger.i("OverlayService", "收到停止悬浮提词请求")
            shutdown()
            stopSelf()
            return START_NOT_STICKY
        }
        try {
            if (Build.VERSION.SDK_INT >= 34) {
                startForeground(ID, notification(), ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE)
            } else startForeground(ID, notification())
            if (!Settings.canDrawOverlays(this)) throw SecurityException("缺少悬浮窗权限")
            if (overlay == null) {
                val initial = app.style.value
                attach(initial)
                app.status.value = OverlayStatus(true)
                AppLogger.i("OverlayService", "悬浮提词服务已启动 · mode=${initial.overlayMode.name}")
                observe()
            }
        } catch (e: RuntimeException) {
            AppLogger.e("OverlayService", "启动悬浮窗服务失败", e)
            windowFailure()
        }
        return START_NOT_STICKY
    }

    private fun windowFailure() {
        AppLogger.w("OverlayService", "悬浮窗展示异常，正在停止服务")
        shutdown()
        Toast.makeText(this, "无法显示悬浮歌词，请检查悬浮窗权限和后台限制", Toast.LENGTH_LONG).show()
        stopSelf()
    }

    private fun toggleLock() {
        val style = app.style.value
        val island = style.overlayMode == OverlayMode.DYNAMIC_ISLAND
        if (!island && style.overlayMode != OverlayMode.DESKTOP_BAR) return
        val lock = !(if (island) style.islandLocked else style.desktopBarLocked)
        app.change(if (island) style.copy(islandLocked = lock) else style.copy(desktopBarLocked = lock))
        if (lock) {
            val message = when {
                island -> "已锁定灵动岛歌词，可在通知栏或主界面解锁"
                style.desktopBarDoubleTapUnlock -> "已锁定桌面歌词，双击歌词即可解锁（也可在通知栏解锁）"
                else -> "已锁定并穿透桌面歌词，可在通知栏或主界面解锁"
            }
            Toast.makeText(this, message, Toast.LENGTH_SHORT).show()
        }
    }

    private fun unlockDesktopBarByDoubleTap() {
        val style = app.style.value
        if (style.overlayMode != OverlayMode.DESKTOP_BAR || !style.desktopBarLocked) return
        app.change(style.copy(desktopBarLocked = false))
        Toast.makeText(this, "已解除桌面歌词锁定", Toast.LENGTH_SHORT).show()
    }

    private fun openPanel() {
        runCatching {
            startActivity(Intent(this, MainActivity::class.java).addFlags(
                Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP))
        }.onFailure {
            Toast.makeText(this, "请从通知栏或桌面打开提词器", Toast.LENGTH_SHORT).show()
        }
    }

    private fun setPassthrough(params: LayoutParams, enabled: Boolean) {
        params.flags = if (enabled) params.flags or LayoutParams.FLAG_NOT_TOUCHABLE
            else params.flags and LayoutParams.FLAG_NOT_TOUCHABLE.inv()
        // Android 12 checks the whole window's opacity, including transparent pixels.
        params.alpha = if (enabled && Build.VERSION.SDK_INT >= 31) {
            minOf(0.79f, getSystemService(InputManager::class.java)?.maximumObscuringOpacityForTouch ?: 0.8f)
        } else 1f
    }

    private fun measureBarArea(params: LayoutParams, locked: Boolean = barLocked, doubleTapUnlock: Boolean = barDoubleTapUnlock) {
        val metrics = resources.displayMetrics
        var width = metrics.widthPixels
        barAreaHeight = metrics.heightPixels
        if (Build.VERSION.SDK_INT >= 30) {
            // Some devices only provide window metrics to activity contexts.
            runCatching {
                val screen = windows.currentWindowMetrics
                val insets = screen.windowInsets.getInsetsIgnoringVisibility(
                    WindowInsets.Type.systemBars() or WindowInsets.Type.displayCutout())
                width = screen.bounds.width() - insets.left - insets.right
                barAreaHeight = screen.bounds.height() - insets.top - insets.bottom
            }
        }
        barMaxWidthPx = (width - (24 * metrics.density).roundToInt()).coerceAtLeast(1)
        // Shrink locked double-tap bar to WRAP_CONTENT so left/right whitespace stays touch-transparent.
        params.width = if (locked && doubleTapUnlock) WRAP_CONTENT else barMaxWidthPx
    }

    private fun barReferenceHeight(style: LyricStyle, view: DesktopBarOverlayView? = null): Int {
        // After layout the view knows the exact unshrunk typeface metrics and header height.
        view?.maxSafeHeightPx?.takeIf { it > 0 }?.let { return it }
        // Until the first layout, reserve all lanes and the stacked controls on narrow screens.
        val metrics = resources.displayMetrics
        fun fontHeight(sp: Float) =
            1.35f * TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_SP, sp, metrics)
        val size = style.desktopBarFontSp.coerceIn(14, 34).toFloat()
        val headerDp = when {
            style.desktopBarLocked -> 0
            barMaxWidthPx < (360 * metrics.density).roundToInt() -> 84
            else -> 44
        }
        return desktopBarMaxSafeHeightPx(
            metrics.density, fontHeight(size),
            if (style.desktopBarDualLine) fontHeight(maxOf(12f, size * .74f)) else null,
            (headerDp * metrics.density).roundToInt()
        )
    }

    private fun positionBar(force: Boolean = false) {
        val view = overlay as? DesktopBarOverlayView ?: return
        val params = windowParams ?: return
        val y = desktopBarAnchorY(barFraction, barAreaHeight, view.height, barReferenceHeight(app.style.value, view))
        if (!force && params.y == y) return
        params.y = y
        try {
            windows.updateViewLayout(view, params)
        } catch (_: RuntimeException) {
            windowFailure()
        }
    }

    private fun dragBar(delta: Float, finished: Boolean) {
        val view = overlay as? DesktopBarOverlayView ?: return
        if (barLocked) return
        val travel = desktopBarTravelPx(barAreaHeight, barReferenceHeight(app.style.value, view))
        if (travel == 0) return
        barFraction = (barFraction + delta / travel).coerceIn(0.04f, 0.88f)
        positionBar()
        if (finished) app.change(app.style.value.copy(desktopBarYFraction = barFraction))
    }

    private var islandScreen = Point()
    private var topCutout: Rect? = null
    private var coverKey: String? = null
    private var coverJob: Job? = null

    private fun updateCover(view: DynamicIslandOverlayView, key: String) {
        if (key == coverKey) return
        coverJob?.cancel()
        coverKey = key
        view.setCover(null)
        if (key == DEMO || key.isBlank()) return
        coverJob = scope.launch {
            // Some players publish artwork in a later metadata callback.
            for (wait in listOf(0L, 450L, 1200L)) {
                delay(wait)
                val bitmap = withContext(Dispatchers.IO) {
                    app.tracker.readCurrentCoverSource()?.takeIf { it.songKey == key }?.bitmap
                }
                if (view !== overlay || coverKey != key) return@launch
                if (bitmap != null && !bitmap.isRecycled) {
                    view.setCover(bitmap)
                    return@launch
                }
            }
        }
    }

    private fun readTopCutout(rects: List<Rect>): Rect? =
        rects.filter { !it.isEmpty && it.top >= 0 && it.top < islandScreen.y / 6 &&
            it.bottom < islandScreen.y / 3 && it.centerX() in 0 until islandScreen.x }
            .minByOrNull { it.top }?.let { Rect(it) }

    @Suppress("DEPRECATION")
    private fun measureIsland(view: DynamicIslandOverlayView, style: LyricStyle) {
        val metrics = resources.displayMetrics
        islandScreen = Point(metrics.widthPixels, metrics.heightPixels)
        topCutout = null
        runCatching {
            if (Build.VERSION.SDK_INT >= 30) {
                val screen = windows.currentWindowMetrics
                islandScreen.set(screen.bounds.width(), screen.bounds.height())
                topCutout = readTopCutout(screen.windowInsets.displayCutout?.boundingRects.orEmpty())
            } else {
                windows.defaultDisplay.getRealSize(islandScreen)
                if (Build.VERSION.SDK_INT >= 29) {
                    topCutout = readTopCutout(windows.defaultDisplay.cutout?.boundingRects.orEmpty())
                }
            }
        }
        view.configure(style, islandScreen.x, islandScreen.y, topCutout?.bottom ?: 0)
    }

    private fun anchorIsland(params: LayoutParams, width: Int, height: Int, style: LyricStyle) {
        val d = resources.displayMetrics.density
        val hole = topCutout
        val offsetXPx = (style.islandOffsetXDp * d).roundToInt()
        val offsetYPx = ((style.islandOffsetYDp + if (style.islandNotchStyle) 0 else 6) * d).roundToInt()
        val (_, top) = DynamicIslandLayout.anchorFor(
            islandScreen.x, hole?.centerX(), hole?.top ?: 0, hole?.bottom ?: 0,
            width, offsetXPx, offsetYPx,
            islandScreen.y, height, style.islandNotchStyle
        )
        // Compute center-relative shift directly so odd/even width updates never dither params.x by 1px.
        params.x = DynamicIslandLayout.centeredWindowShiftX(
            islandScreen.x, hole?.centerX(), hole?.top ?: 0, hole?.bottom ?: 0,
            width, offsetXPx, islandScreen.y
        )
        params.y = top
    }

    private fun positionIsland(force: Boolean = false) {
        val view = overlay as? DynamicIslandOverlayView ?: return
        val params = windowParams ?: return
        val oldX = params.x
        val oldY = params.y
        val style = app.style.value
        val d = resources.displayMetrics.density
        anchorIsland(params, view.width.takeIf { it > 0 } ?: (style.islandWidthDp * d).roundToInt(),
            view.height.takeIf { it > 0 } ?: (40 * d).roundToInt(), style)
        if (force || oldX != params.x || oldY != params.y) {
            try {
                windows.updateViewLayout(view, params)
            } catch (_: RuntimeException) {
                windowFailure()
            }
        }
    }

    private fun createIsland(params: LayoutParams, style: LyricStyle): DynamicIslandOverlayView {
        params.width = WRAP_CONTENT
        params.height = WRAP_CONTENT
        params.gravity = Gravity.TOP or Gravity.CENTER_HORIZONTAL
        params.flags = params.flags or LayoutParams.FLAG_NOT_TOUCH_MODAL or LayoutParams.FLAG_LAYOUT_IN_SCREEN or
            LayoutParams.FLAG_LAYOUT_NO_LIMITS or LayoutParams.FLAG_WATCH_OUTSIDE_TOUCH
        if (Build.VERSION.SDK_INT >= 30) {
            params.layoutInDisplayCutoutMode = LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_ALWAYS
            params.setFitInsetsTypes(0)
        } else if (Build.VERSION.SDK_INT >= 28) {
            params.layoutInDisplayCutoutMode = LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_SHORT_EDGES
        }
        val view = DynamicIslandOverlayView(this, app.tracker::skipPrevious, app.tracker::togglePlayPause,
            app.tracker::skipNext, ::toggleLock, ::openPanel, { shutdown(); stopSelf() })
        view.visibility = View.INVISIBLE
        measureIsland(view, style)
        val d = resources.displayMetrics.density
        anchorIsland(params, (style.islandWidthDp * d).roundToInt(), (40 * d).roundToInt(), style)
        view.addOnLayoutChangeListener { v, l, t, r, b, ol, ot, oright, ob ->
            if (v === overlay && (r - l != oright - ol || b - t != ob - ot)) positionIsland()
        }
        if (Build.VERSION.SDK_INT >= 28) {
            view.setOnApplyWindowInsetsListener { v, insets ->
                if (topCutout == null && v === overlay) {
                    // WindowInsets reports window-relative rectangles, unlike display metrics.
                    val origin = IntArray(2)
                    v.getLocationOnScreen(origin)
                    topCutout = readTopCutout(insets.displayCutout?.boundingRects.orEmpty().map {
                        Rect(it).apply { offset(origin[0], origin[1]) }
                    })
                    topCutout?.let { hole ->
                        view.configure(app.style.value, islandScreen.x, islandScreen.y, hole.bottom)
                        positionIsland()
                    }
                }
                insets
            }
        }
        return view
    }

    override fun onConfigurationChanged(newConfig: Configuration) {
        super.onConfigurationChanged(newConfig)
        val island = overlay as? DynamicIslandOverlayView
        if (island != null) {
            measureIsland(island, app.style.value)
            positionIsland(force = true)
            island.requestLayout()
            island.requestApplyInsets()
        } else if (overlay is DesktopBarOverlayView) {
            try {
                measureBarArea(windowParams ?: return)
                (overlay as DesktopBarOverlayView).setMaxBarWidthPx(barMaxWidthPx, configurationChanged = true)
                positionBar(force = true)
            } catch (_: RuntimeException) {
                windowFailure()
            }
        }
    }

    private fun attach(style: LyricStyle) {
        val desktop = style.overlayMode == OverlayMode.DESKTOP_BAR
        val params = LayoutParams(MATCH_PARENT, if (desktop) WRAP_CONTENT else MATCH_PARENT,
            LayoutParams.TYPE_APPLICATION_OVERLAY,
            LayoutParams.FLAG_NOT_FOCUSABLE or LayoutParams.FLAG_HARDWARE_ACCELERATED, PixelFormat.TRANSLUCENT)
        val view: View = if (style.overlayMode == OverlayMode.DYNAMIC_ISLAND) {
            createIsland(params, style)
        } else if (desktop) {
            barSongKey = null
            barLocked = style.desktopBarLocked
            barDoubleTapUnlock = style.desktopBarDoubleTapUnlock
            barFraction = style.desktopBarYFraction
            savedBarFraction = barFraction
            params.gravity = Gravity.TOP or Gravity.CENTER_HORIZONTAL
            params.flags = params.flags or LayoutParams.FLAG_NOT_TOUCH_MODAL
            measureBarArea(params, barLocked, barDoubleTapUnlock)
            params.y = desktopBarAnchorY(barFraction, barAreaHeight, 0, barReferenceHeight(style))
            DesktopBarOverlayView(
                this, app.tracker::skipPrevious, app.tracker::togglePlayPause,
                app.tracker::skipNext, ::openPanel, ::toggleLock, { shutdown(); stopSelf() },
                ::dragBar, ::unlockDesktopBarByDoubleTap
            ).apply {
                setMaxBarWidthPx(barMaxWidthPx)
                // Start GONE so hidden locked bars never intercept touches before lyrics appear.
                visibility = View.GONE
                // A style change can alter the safe range even if the live height is unchanged.
                addOnLayoutChangeListener { v, _, _, _, _, _, _, _, _ ->
                    if (v === this@LyricOverlayService.overlay) positionBar()
                }
            }
        } else {
            params.gravity = Gravity.TOP or Gravity.START
            params.flags = params.flags or LayoutParams.FLAG_LAYOUT_IN_SCREEN or LayoutParams.FLAG_LAYOUT_NO_LIMITS
            LyricOverlayView(this)
        }
        setPassthrough(params, when (style.overlayMode) {
            OverlayMode.TELEPROMPTER -> true
            OverlayMode.DESKTOP_BAR -> desktopBarPassthrough(barLocked, barDoubleTapUnlock)
            OverlayMode.DYNAMIC_ISLAND -> style.islandLocked
        })
        windows.addView(view, params)
        windowParams = params
        overlay = view
        view.requestApplyInsets()
    }

    private fun detach() {
        val view = overlay ?: return
        overlay = null
        windowParams = null
        coverJob?.cancel()
        coverJob = null
        coverKey = null
        (view as? LyricOverlayView)?.clearAll()
        runCatching { windows.removeViewImmediate(view) }
        lastLines = null
        lastAppearance = null
    }

    private fun syncWindow(style: LyricStyle) {
        val current = when (overlay) {
            is DynamicIslandOverlayView -> OverlayMode.DYNAMIC_ISLAND
            is DesktopBarOverlayView -> OverlayMode.DESKTOP_BAR
            else -> OverlayMode.TELEPROMPTER
        }
        if (current != style.overlayMode) {
            AppLogger.i("OverlayService", "切换悬浮窗形态 -> ${style.overlayMode.name}")
            detach()
            attach(style)
        } else if (current == OverlayMode.DYNAMIC_ISLAND) {
            val params = windowParams ?: return
            val locked = (params.flags and LayoutParams.FLAG_NOT_TOUCHABLE) != 0
            val island = overlay as DynamicIslandOverlayView
            island.configure(style, islandScreen.x, islandScreen.y, topCutout?.bottom ?: 0)
            val changed = locked != style.islandLocked
            if (changed) setPassthrough(params, style.islandLocked)
            positionIsland(force = changed)
            if (!changed) return
        } else if (current == OverlayMode.DESKTOP_BAR) {
            if (savedBarFraction != style.desktopBarYFraction) {
                savedBarFraction = style.desktopBarYFraction
                barFraction = savedBarFraction
            }
            if (barLocked == style.desktopBarLocked && barDoubleTapUnlock == style.desktopBarDoubleTapUnlock) {
                positionBar()
                return
            }
            barLocked = style.desktopBarLocked
            barDoubleTapUnlock = style.desktopBarDoubleTapUnlock
            val params = windowParams ?: return
            setPassthrough(params, desktopBarPassthrough(barLocked, barDoubleTapUnlock))
            measureBarArea(params, barLocked, barDoubleTapUnlock)
            (overlay as? DesktopBarOverlayView)?.setMaxBarWidthPx(barMaxWidthPx)
            positionBar(force = true)
        } else return
        getSystemService(NotificationManager::class.java)?.notify(ID, notification(style))
    }

    private fun lineIndex(lines: List<LyricLine>, position: Long): Int {
        val found = lines.binarySearchBy(position.coerceAtLeast(0L)) { it.timeMs }
        return if (found >= 0) found else -found - 2
    }

    private fun observe() {
        scope.launch {
            app.displayAreaGuidePulse
                .drop(1)
                .filter { it != 0L }
                .collect {
                    val currentStyle = app.style.value
                    if (currentStyle.overlayMode == OverlayMode.TELEPROMPTER) {
                        (overlay as? LyricOverlayView)?.showAreaGuide(currentStyle)
                    }
                }
        }
        val clocks = combine(app.tracker.playback, app.demo) { snapshot, requested ->
            val real = snapshot.isPlaying && snapshot.title.isNotBlank()
            if (real && requested) app.demo.value = false
            if (requested && !real) Clock(PlaybackSnapshot(), true) else Clock(snapshot, false)
        }.distinctUntilChanged()
        scope.launch {
            var previousRetry = app.retry.value
            var previousSkip = app.skipNextSource.value
            var previousCustom = app.customChanged.value
            var previousRoute = ""
            val skipped = mutableSetOf<LyricSource>()
            // Appearance and clock ticks must not restart the online request.
            combine(clocks, app.style, app.retry, app.skipNextSource, app.customChanged) {
                    clock, style, retry, skip, custom ->
                Search(if (clock.demo) DEMO else clock.snapshot.songKey, clock.demo,
                    if (clock.demo) "" else style.routeKey, retry, skip, custom)
            }.distinctUntilChanged().collectLatest { request ->
                val song = app.tracker.playback.value
                val style = app.style.value
                if (!request.demo && (request.key != song.songKey || request.route != style.routeKey)) {
                    return@collectLatest
                }
                val sameRoute = loaded.value.key == request.key && previousRoute == request.route
                val changingCustom = request.custom != previousCustom
                val switch = loaded.value.key == request.key && request.skip != previousSkip && !changingCustom
                val retry = request.retry != previousRetry
                previousRetry = request.retry
                previousSkip = request.skip
                previousCustom = request.custom
                previousRoute = request.route
                if (!switch || !sameRoute) skipped.clear()
                if (request.demo) {
                    demoStart = SystemClock.elapsedRealtime()
                    publish(DEMO, LyricResult("屏幕演示", DEMO_LINES))
                } else if (song.title.isBlank()) {
                    publish(request.key, LyricResult("等待播放器"))
                } else {
                    val previous = loaded.value.value.takeIf {
                        val manualPreview = switch && loaded.value.key == request.key && it.provider == null
                        (sameRoute || manualPreview) && !changingCustom && it.lines.isNotEmpty()
                    }
                    if (switch) {
                        previous?.provider?.let { skipped.add(it) }
                        if (skipped.containsAll(style.searchOrder)) skipped.clear()
                    }
                    val loading = if (switch) "正在换词源…" else "正在搜词…"
                    publish(request.key, previous?.copy(source = loading, loading = true) ?: LyricResult(loading, loading = true))
                    val result = try {
                        app.repository.find(song, style, force = retry || switch || changingCustom,
                            skipSources = skipped.toSet(), ignoreCustom = switch)
                    } catch (e: CancellationException) { throw e }
                    catch (e: Exception) {
                        AppLogger.w("OverlayService", "歌词查询异常", e)
                        LyricResult("搜词失败，请稍后重试")
                    }
                    currentCoroutineContext().ensureActive()
                    if (result.lines.isEmpty()) {
                        AppLogger.i("OverlayService", "歌词匹配未命中 · source=${result.source}")
                    } else {
                        AppLogger.i("OverlayService", "歌词匹配成功 · source=${result.source} · lines=${result.lines.size}")
                    }
                    if (result.lines.isEmpty() && previous != null) {
                        skipped.clear()
                        publish(request.key, previous.copy(source = "未找到新版本 · 保留原词", loading = false))
                    } else {
                        publish(request.key, result)
                    }
                }
            }
        }
        scope.launch {
            var pausedSince: Long? = null
            var retained: Presented? = null
            combine(clocks, loaded, app.style, app.fonts, app.offsets) { clock, data, style, fonts, offsets ->
                val offset = if (clock.demo) 0 else offsets[clock.snapshot.songKey] ?: 0
                Frame(clock, data, style, app.faceFor(data.key, style, fonts), offset)
            }.collectLatest { (clock, data, style, face, offsetMs) ->
                try {
                    syncWindow(style)
                } catch (e: RuntimeException) {
                    AppLogger.e("OverlayService", "同步悬浮窗状态失败", e)
                    windowFailure()
                    return@collectLatest
                }
                val art = overlay as? LyricOverlayView
                val bar = overlay as? DesktopBarOverlayView
                val island = overlay as? DynamicIslandOverlayView
                val appearance = style to face
                val song = clock.snapshot
                val key = if (clock.demo) DEMO else song.songKey
                val match = data.key == key
                val lines = if (match) data.value.lines else emptyList()
                val playing = clock.demo || (song.isPlaying && song.title.isNotBlank())
                val title = if (clock.demo) "月光练习曲" else song.title
                val artist = if (clock.demo) "屏幕演示" else song.artist
                val duration = if (clock.demo) DEMO_MS else song.durationMs
                if (!playing) {
                    // collectLatest cancels the pending delay on resume. Metadata, layout and
                    // style changes re-enter here with the same monotonic pause origin.
                    val now = SystemClock.elapsedRealtime()
                    val started = pausedSince ?: now.also { pausedSince = it }
                    val timeout = DynamicIslandLayout.pauseHideDelayMs(style.pauseHideEnabled, style.pauseHideTimeoutSec)
                    val remaining = timeout?.let { it - (now - started) }
                    lastPlaying = false
                    app.status.value = OverlayStatus(true, if (title.isBlank()) "等待播放器" else "已暂停")
                    if (remaining == null || remaining > 0L) {
                        val pos = song.currentPositionMs(now)
                        val index = lineIndex(lines, pos + offsetMs)
                        // Some players clear metadata or rewind to zero on pause. Keep the
                        // last presented line, but accept a different song or newly loaded lyrics.
                        val frame = retained?.takeIf {
                            title.isBlank() || (it.key == key && it.index in it.lines.indices)
                        } ?: Presented(key, title, artist, lines, index, pos, duration, offsetMs)
                        val timelineChanged = frame.lines !== retained?.lines
                        retained = frame
                        if (frame.index in frame.lines.indices) {
                            // The two legacy views treat running=false as a request to clear.
                            // The locked bar has no play icon, so keep its valid line bound.
                            art?.render(frame.key, frame.lines, frame.index, true, style, face, reset = false)
                        }
                        if (bar != null) {
                            val changedSong = frame.key != barSongKey
                            bar.render(frame.title, frame.artist, style.desktopBarLocked, frame.lines,
                                frame.index, style, face, resetAnimation = changedSong || timelineChanged,
                                resetWidth = changedSong)
                            barSongKey = frame.key
                        }
                        if (island != null) {
                            updateCover(island, frame.key.takeIf { frame.title.isNotBlank() }.orEmpty())
                            val frozenPosition = if (key == frame.key && pos > 0L) pos else frame.position
                            island.render(frame.title, frame.artist, false, frame.lines.getOrNull(frame.index),
                                face, frozenPosition, frame.duration, 0f, frame.lineStartMs, frame.lineEndMs)
                            island.visibility = View.VISIBLE
                        }
                        if (remaining == null) return@collectLatest
                        delay(remaining)
                    }
                    val latest = app.tracker.playback.value
                    if (app.demo.value || (latest.isPlaying && latest.title.isNotBlank())) return@collectLatest
                    val currentStyle = app.style.value
                    if (!currentStyle.pauseHideEnabled || currentStyle.pauseHideTimeoutSec != style.pauseHideTimeoutSec)
                        return@collectLatest
                    art?.clearAll()
                    bar?.animate()?.cancel()
                    bar?.visibility = View.GONE
                    island?.hideForPause()
                    if (coverJob?.isActive == true) {
                        coverJob?.cancel()
                        coverKey = null
                    }
                    lastLines = null
                    return@collectLatest
                }
                pausedSince = null
                if (island != null) updateCover(island, key)
                while (currentCoroutineContext().isActive) {
                    val live = app.tracker.playback.value
                    if (clock.demo != app.demo.value ||
                        (clock.demo && live.isPlaying && live.title.isNotBlank()) ||
                        (!clock.demo && (!live.isPlaying || live.songKey != key))) {
                        // The next clock emission decides whether to retain, replace or hide.
                        return@collectLatest
                    }
                    val now = SystemClock.elapsedRealtime()
                    val pos = if (clock.demo) (now - demoStart).coerceAtLeast(0) % DEMO_MS else song.currentPositionMs(now)
                    val index = lineIndex(lines, pos + offsetMs)
                    val serial = if (clock.demo) -1L else song.discontinuity
                    val reset = key != lastKey || lastSerial != serial || lines !== lastLines || index < lastIndex ||
                        (offsetMs != lastOffset && index != lastIndex)
                    lastOffset = offsetMs
                    val current = Presented(key, title, artist, lines, index, pos, duration, offsetMs)
                    retained = current
                    if (reset || index != lastIndex || lastPlaying != playing || lastAppearance != appearance) {
                        art?.render(key, lines, index, true, style, face, reset)
                        if (bar != null) {
                            bar.render(title, artist, true, lines, index, style, face,
                                resetAnimation = reset, resetWidth = key != barSongKey)
                            barSongKey = key
                        }
                        lastKey = key
                        lastSerial = serial
                        lastIndex = index
                        lastLines = lines
                        lastPlaying = playing
                        lastAppearance = appearance
                    }
                    val line = lines.getOrNull(index)
                    if (island != null) {
                        island.render(title, artist, true, line, face, pos, duration,
                            if (clock.demo) 1f else song.playbackSpeed, current.lineStartMs, current.lineEndMs)
                        island.visibility = View.VISIBLE
                    }
                    val text = if (style.activeDisplay == Display.TRANSLATION && !line?.translation.isNullOrBlank())
                        line!!.translation else line?.text.orEmpty()
                    app.status.value = OverlayStatus(true, if (match) data.value.source else "正在切歌…", text)
                    if (lines.isEmpty()) break
                    val next = lines.getOrNull(index + 1)?.timeMs ?: if (clock.demo) DEMO_MS else break
                    val speed = if (clock.demo) 1.0 else song.playbackSpeed.toDouble()
                    // Use the unclamped clock here: a negative offset can precede time zero.
                    delay(ceil((next - offsetMs - pos) / speed).toLong().coerceAtLeast(1L))
                }
            }
        }
    }

    private var lastPlaying = false
    private var lastAppearance: Pair<com.limbuslyric.android.overlay.LyricStyle, android.graphics.Typeface>? = null

    private fun shutdown() {
        if (!scope.isActive) return
        scope.cancel()
        detach()
        app.demo.value = false
        app.activeLyrics.value = "" to LyricResult("")
        app.status.value = OverlayStatus()
        stopForeground(STOP_FOREGROUND_REMOVE)
    }

    override fun onDestroy() {
        shutdown()
        super.onDestroy()
    }

    companion object {
        private const val CHANNEL = "limbus_overlay"
        private const val ID = 1701
        const val STOP = "com.limbuslyric.android.STOP"
        const val ACTION_TOGGLE_LOCK = "com.limbuslyric.android.TOGGLE_LOCK"
        private const val DEMO = "demo"
        private const val DEMO_MS = 14000L
        private val DEMO_LINES = listOf(
            LyricLine(0, "月光落在窗沿", "Moonlight rests on the windowsill"),
            LyricLine(3500, "让晚风翻过这一页", "Let the evening breeze turn the page"),
            LyricLine(7000, "城市在耳边轻轻呼吸", "The city breathes softly in my ear"),
            LyricLine(10500, "下一拍，我们再相遇", "Meet me again on the next beat")
        )
    }
}
