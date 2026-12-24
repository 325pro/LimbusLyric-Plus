package com.limbuslyric.android.service

import android.app.*
import android.content.Context
import android.content.Intent
import android.content.res.Configuration
import android.content.pm.ServiceInfo
import android.graphics.PixelFormat
import android.hardware.input.InputManager
import android.os.Build
import android.os.IBinder
import android.os.SystemClock
import android.provider.Settings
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
    private var barFraction = 0.14f
    private var savedBarFraction = barFraction
    private var barAreaHeight = 1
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
        val desktop = style.overlayMode == OverlayMode.DESKTOP_BAR
        val icon = android.graphics.drawable.Icon.createWithResource(this, R.drawable.ic_lyric)
        val builder = Notification.Builder(this, CHANNEL)
            .setSmallIcon(R.drawable.ic_lyric)
            .setContentTitle(if (desktop) "LimbusLyric · 经典桌面歌词" else "LimbusLyric · 悬浮提词已启动")
            .setContentText(when {
                !desktop -> "轻触返回控制面板，歌词层不拦截点击"
                style.desktopBarLocked -> "已锁定，点击可穿透歌词。轻触返回控制面板"
                else -> "按住歌词条背景上下拖动。轻触返回控制面板"
            })
            .setContentIntent(panel).setOngoing(true).setOnlyAlertOnce(true)
        if (desktop) {
            val toggle = PendingIntent.getService(this, 3,
                Intent(this, LyricOverlayService::class.java).setAction(ACTION_TOGGLE_LOCK), flags)
            val label = if (style.desktopBarLocked) "解锁桌面歌词" else "锁定桌面歌词"
            builder.addAction(Notification.Action.Builder(icon, label, toggle).build())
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
        if (style.overlayMode != OverlayMode.DESKTOP_BAR) return
        app.change(style.copy(desktopBarLocked = !style.desktopBarLocked))
        if (!style.desktopBarLocked) {
            Toast.makeText(this, "已锁定桌面歌词，可在通知栏或主界面解锁", Toast.LENGTH_SHORT).show()
        }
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

    private fun measureBarArea(params: LayoutParams) {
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
        params.width = (width - (24 * metrics.density).roundToInt()).coerceAtLeast(1)
    }

    private fun travel(view: View) = (barAreaHeight - view.height).coerceAtLeast(1)

    private fun positionBar(force: Boolean = false) {
        val view = overlay as? DesktopBarOverlayView ?: return
        val params = windowParams ?: return
        val y = (barFraction * travel(view)).roundToInt()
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
        barFraction = (barFraction + delta / travel(view)).coerceIn(0.04f, 0.88f)
        positionBar()
        if (finished) app.change(app.style.value.copy(desktopBarYFraction = barFraction))
    }

    override fun onConfigurationChanged(newConfig: Configuration) {
        super.onConfigurationChanged(newConfig)
        if (overlay is DesktopBarOverlayView) {
            try {
                measureBarArea(windowParams ?: return)
                positionBar(force = true)
                overlay?.requestLayout()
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
        val view = if (desktop) {
            barLocked = style.desktopBarLocked
            barFraction = style.desktopBarYFraction
            savedBarFraction = barFraction
            params.gravity = Gravity.TOP or Gravity.CENTER_HORIZONTAL
            params.flags = params.flags or LayoutParams.FLAG_NOT_TOUCH_MODAL
            measureBarArea(params)
            params.y = (barFraction * barAreaHeight).roundToInt()
            DesktopBarOverlayView(this, app.tracker::skipPrevious, app.tracker::togglePlayPause,
                app.tracker::skipNext, ::openPanel, ::toggleLock, { shutdown(); stopSelf() }, ::dragBar).apply {
                visibility = View.INVISIBLE
                addOnLayoutChangeListener { v, _, top, _, bottom, _, oldTop, _, oldBottom ->
                    if (v === this@LyricOverlayService.overlay && bottom - top != oldBottom - oldTop) positionBar()
                }
            }
        } else {
            params.gravity = Gravity.TOP or Gravity.START
            params.flags = params.flags or LayoutParams.FLAG_LAYOUT_IN_SCREEN or LayoutParams.FLAG_LAYOUT_NO_LIMITS
            LyricOverlayView(this)
        }
        setPassthrough(params, !desktop || barLocked)
        windows.addView(view, params)
        windowParams = params
        overlay = view
        view.requestApplyInsets()
    }

    private fun detach() {
        val view = overlay ?: return
        overlay = null
        windowParams = null
        (view as? LyricOverlayView)?.clearAll()
        runCatching { windows.removeViewImmediate(view) }
        lastLines = null
        lastAppearance = null
    }

    private fun syncWindow(style: LyricStyle) {
        val desktop = style.overlayMode == OverlayMode.DESKTOP_BAR
        if (desktop != (overlay is DesktopBarOverlayView)) {
            AppLogger.i("OverlayService", "切换悬浮窗形态 -> ${style.overlayMode.name}")
            detach()
            attach(style)
        } else if (desktop) {
            if (savedBarFraction != style.desktopBarYFraction) {
                savedBarFraction = style.desktopBarYFraction
                barFraction = savedBarFraction
                positionBar()
            }
            if (barLocked == style.desktopBarLocked) return
            barLocked = style.desktopBarLocked
            setPassthrough(windowParams ?: return, barLocked)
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
            var resumeAt = 0L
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
                val appearance = style to face
                val song = clock.snapshot
                val key = if (clock.demo) DEMO else song.songKey
                val match = data.key == key
                val lines = if (match) data.value.lines else emptyList()
                val playing = clock.demo || (song.isPlaying && song.title.isNotBlank())
                if (!playing) {
                    art?.clearAll()
                    bar?.render(song.title, song.artist, false, lines,
                        lineIndex(lines, song.currentPositionMs() + offsetMs), style, face, reset = true)
                    lastPlaying = false
                    lastLines = null
                    resumeAt = 0L
                    app.status.value = OverlayStatus(true, if (song.title.isBlank()) "等待播放器" else "已暂停")
                    return@collectLatest
                }
                // Require a stable PLAYING edge before re-entering the animated overlay.
                // The deadline survives metadata updates that restart collectLatest.
                if (art != null && !clock.demo && !lastPlaying) {
                    if (resumeAt == 0L) resumeAt = SystemClock.elapsedRealtime() + 120L
                    delay((resumeAt - SystemClock.elapsedRealtime()).coerceAtLeast(0L))
                }
                while (currentCoroutineContext().isActive) {
                    val live = app.tracker.playback.value
                    if (clock.demo != app.demo.value ||
                        (clock.demo && live.isPlaying && live.title.isNotBlank()) ||
                        (!clock.demo && (!live.isPlaying || live.songKey != key))) {
                        art?.clearAll()
                        lastPlaying = false
                        lastLines = null
                        resumeAt = 0L
                        return@collectLatest
                    }
                    val now = SystemClock.elapsedRealtime()
                    val pos = if (clock.demo) (now - demoStart).coerceAtLeast(0) % DEMO_MS else song.currentPositionMs(now)
                    val index = lineIndex(lines, pos + offsetMs)
                    val serial = if (clock.demo) -1L else song.discontinuity
                    val reset = key != lastKey || lastSerial != serial || lines !== lastLines || index < lastIndex ||
                        (offsetMs != lastOffset && index != lastIndex)
                    lastOffset = offsetMs
                    if (reset || index != lastIndex || lastPlaying != playing || lastAppearance != appearance) {
                        art?.render(key, lines, index, playing, style, face, reset)
                        bar?.render(if (clock.demo) "月光练习曲" else song.title,
                            if (clock.demo) "屏幕演示" else song.artist, playing, lines, index, style, face, reset = reset)
                        lastKey = key
                        lastSerial = serial
                        lastIndex = index
                        lastLines = lines
                        lastPlaying = playing
                        lastAppearance = appearance
                    }
                    val line = lines.getOrNull(index)
                    val text = if (style.display == Display.TRANSLATION && !line?.translation.isNullOrBlank())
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
