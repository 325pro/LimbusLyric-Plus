package com.limbuslyric.android.overlay

import android.animation.TimeInterpolator
import android.animation.ValueAnimator
import android.content.Context
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.LinearGradient
import android.graphics.Matrix
import android.graphics.Paint
import android.graphics.Path
import android.graphics.Rect
import android.graphics.RectF
import android.graphics.Shader
import android.graphics.Typeface
import android.os.SystemClock
import android.text.TextPaint
import android.util.TypedValue
import android.view.MotionEvent
import android.view.View
import android.view.animation.DecelerateInterpolator
import android.view.animation.LinearInterpolator
import com.limbuslyric.android.lyrics.LyricLine
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.ceil
import kotlin.math.cos
import kotlin.math.exp
import kotlin.math.pow
import kotlin.math.roundToInt
import kotlin.math.sin

internal data class IslandMotionSample(
    val outAlpha: Float,
    val outX: Float,
    val outY: Float,
    val outScale: Float,
    val outBlurHalo: Float,
    val inAlpha: Float,
    val inX: Float,
    val inY: Float,
    val inScale: Float,
    val inSubAlpha: Float,
    val inSubX: Float,
    val inSubY: Float,
    val inSubScale: Float
)

internal object IslandMotion {
    fun durationMs(style: IslandMotionStyle): Long = when (style) {
        IslandMotionStyle.FLUID -> 360L
        IslandMotionStyle.DISSOLVE -> 320L
        IslandMotionStyle.SLIDE -> 360L
        IslandMotionStyle.SPRING -> 420L
    }

    private fun easeOutCubic(t: Float): Float {
        val x = t.coerceIn(0f, 1f)
        return 1f - (1f - x).pow(3)
    }

    private fun easeOutQuart(t: Float): Float {
        val x = t.coerceIn(0f, 1f)
        return 1f - (1f - x).pow(4)
    }

    private fun easeInOutSine(t: Float): Float {
        val x = t.coerceIn(0f, 1f)
        return 0.5f * (1f - cos(x * PI).toFloat())
    }

    private fun easeOutBack(t: Float, overshoot: Float = 1.12f): Float {
        val x = t.coerceIn(0f, 1f) - 1f
        return 1f + (overshoot + 1f) * x * x * x + overshoot * x * x
    }

    private fun ramp(t: Float, start: Float, end: Float = 1f): Float {
        if (end <= start) return if (t >= end) 1f else 0f
        return ((t - start) / (end - start)).coerceIn(0f, 1f)
    }

    fun sample(style: IslandMotionStyle, rawT: Float, travelDp: Float): IslandMotionSample {
        val t = rawT.coerceIn(0f, 1f)
        val travel = travelDp.coerceAtLeast(0f)
        return when (style) {
            IslandMotionStyle.FLUID -> {
                val outP = ramp(t, 0f, 0.52f)
                val outMove = easeOutCubic(outP)
                val outAlpha = 1f - easeInOutSine(outP)
                val outHalo = sin(PI * outP).toFloat().coerceAtLeast(0f) * 0.14f
                val inP = ramp(t, 0.08f, 1f)
                val inMove = easeOutQuart(inP)
                val inAlpha = easeOutCubic(inP)
                val subP = ramp(t, 0.14f, 1f)
                val subMove = easeOutQuart(subP)
                val subAlpha = easeOutCubic(subP)
                IslandMotionSample(
                    outAlpha = outAlpha,
                    outX = 0f,
                    outY = -travel * outMove,
                    outScale = 1f - 0.08f * outMove,
                    outBlurHalo = outHalo,
                    inAlpha = inAlpha,
                    inX = 0f,
                    inY = travel * (1f - inMove),
                    inScale = 0.93f + 0.07f * inMove,
                    inSubAlpha = subAlpha,
                    inSubX = 0f,
                    inSubY = travel * 0.78f * (1f - subMove),
                    inSubScale = 0.95f + 0.05f * subMove
                )
            }
            IslandMotionStyle.DISSOLVE -> {
                val outP = ramp(t, 0f, 0.55f)
                val outMove = easeInOutSine(outP)
                val inP = ramp(t, 0.10f, 1f)
                val inMove = easeOutCubic(inP)
                val subP = ramp(t, 0.16f, 1f)
                val subMove = easeOutCubic(subP)
                IslandMotionSample(
                    outAlpha = 1f - outMove,
                    outX = 0f,
                    outY = 0f,
                    outScale = 1f - 0.04f * outMove,
                    outBlurHalo = sin(PI * outP).toFloat().coerceAtLeast(0f) * 0.10f,
                    inAlpha = inMove,
                    inX = 0f,
                    inY = 0f,
                    inScale = 0.97f + 0.03f * inMove,
                    inSubAlpha = subMove,
                    inSubX = 0f,
                    inSubY = 0f,
                    inSubScale = 0.98f + 0.02f * subMove
                )
            }
            IslandMotionStyle.SLIDE -> {
                val slideDp = 28f
                val outP = ramp(t, 0f, 0.52f)
                val outMove = easeOutCubic(outP)
                val inP = ramp(t, 0.08f, 1f)
                val inMove = easeOutQuart(inP)
                val subP = ramp(t, 0.14f, 1f)
                val subMove = easeOutQuart(subP)
                IslandMotionSample(
                    outAlpha = 1f - easeInOutSine(outP),
                    outX = -slideDp * outMove,
                    outY = 0f,
                    outScale = 1f - 0.04f * outMove,
                    outBlurHalo = 0f,
                    inAlpha = easeOutCubic(inP),
                    inX = slideDp * (1f - inMove),
                    inY = 0f,
                    inScale = 0.96f + 0.04f * inMove,
                    inSubAlpha = easeOutCubic(subP),
                    inSubX = slideDp * 0.85f * (1f - subMove),
                    inSubY = 0f,
                    inSubScale = 0.97f + 0.03f * subMove
                )
            }
            IslandMotionStyle.SPRING -> {
                val outP = ramp(t, 0f, 0.50f)
                val outMove = easeOutCubic(outP)
                val inP = ramp(t, 0.08f, 1f)
                val inBack = easeOutBack(inP, 1.12f)
                val subP = ramp(t, 0.14f, 1f)
                val subBack = easeOutBack(subP, 0.90f)
                IslandMotionSample(
                    outAlpha = 1f - easeInOutSine(outP),
                    outX = 0f,
                    outY = -travel * 0.92f * outMove,
                    outScale = 1f - 0.09f * outMove,
                    outBlurHalo = sin(PI * outP).toFloat().coerceAtLeast(0f) * 0.10f,
                    inAlpha = easeOutCubic(inP),
                    inX = 0f,
                    inY = travel * (1f - inBack),
                    inScale = 0.91f + 0.09f * inBack,
                    inSubAlpha = easeOutCubic(subP),
                    inSubX = 0f,
                    inSubY = travel * 0.80f * (1f - subBack),
                    inSubScale = 0.93f + 0.07f * subBack
                )
            }
        }
    }
}

internal object DynamicIslandLayout {
    const val MIN_WIDTH_DP = 180
    const val MAX_WIDTH_DP = 420
    const val MIN_HEIGHT_DP = 32
    const val MAX_HEIGHT_DP = 110
    const val MIN_DUAL_HEIGHT_DP = 48f
    const val MIN_FONT_SP = 12
    const val MAX_FONT_SP = 22
    const val SCREEN_EDGE_MARGIN_DP = 16f
    const val SWEEP_FEATHER_DP = 10f

    fun sideInsetDp(notch: Boolean, coverSizeDp: Float = 32f): Float {
        val wingPad = maxOf(8f, coverSizeDp * 0.40f)
        val earReserve = if (notch) 12f else 0f
        return maxOf(if (notch) 54f else 44f, ceil(coverSizeDp + wingPad + 10f) + earReserve)
    }

    fun mainFontSp(fontSp: Int): Float = fontSp.coerceIn(MIN_FONT_SP, MAX_FONT_SP).toFloat()

    fun subFontSp(fontSp: Int): Float = maxOf(9f, mainFontSp(fontSp) * 0.72f)

    fun screenMaxWidthDp(screen: Float): Float =
        if (screen > SCREEN_EDGE_MARGIN_DP) screen - SCREEN_EDGE_MARGIN_DP else screen.coerceAtLeast(1f)

    fun compactWidthDp(
        main: Float,
        translation: Float,
        baseWidthDp: Int,
        screen: Float,
        notch: Boolean,
        sideInset: Float = if (notch) 64f else 52f
    ): Float {
        val base = baseWidthDp.coerceIn(MIN_WIDTH_DP, MAX_WIDTH_DP).toFloat()
        val content = ceil(maxOf(main, translation).coerceAtLeast(0f)) + 2f * sideInset
        return minOf(maxOf(base, content), screenMaxWidthDp(screen))
    }

    /** Hide translation automatically when custom height is below 48dp so the main lyric stays readable. */
    fun effectiveDual(wantsDual: Boolean, customHeightDp: Int): Boolean {
        if (!wantsDual) return false
        if (customHeightDp > 0 && customHeightDp.coerceIn(MIN_HEIGHT_DP, MAX_HEIGHT_DP) < MIN_DUAL_HEIGHT_DP) {
            return false
        }
        return true
    }

    fun compactHeightDp(mainDp: Float, subDp: Float, dual: Boolean, customHeightDp: Int = 0): Float {
        if (customHeightDp > 0) return customHeightDp.coerceIn(MIN_HEIGHT_DP, MAX_HEIGHT_DP).toFloat()
        return if (dual) maxOf(56f, (mainDp + subDp) * 1.45f + 20.5f)
        else maxOf(38f, mainDp * 1.4f + 19f)
    }

    fun coverSizeDp(heightDp: Float, dualMix: Float): Float {
        val mix = dualMix.coerceIn(0f, 1f)
        val ratio = 0.62f + (0.52f - 0.62f) * mix
        return minOf(44f, maxOf(18f, heightDp * ratio))
    }

    fun coverSizeDp(heightDp: Float, dual: Boolean): Float =
        coverSizeDp(heightDp, if (dual) 1f else 0f)

    fun coverSizeDp(dual: Boolean): Float = if (dual) 32f else 25f

    fun notchBottomCornerDp(w: Float, h: Float, ear: Float, dualMix: Float, expandedFraction: Float): Float {
        val mix = dualMix.coerceIn(0f, 1f)
        val frac = expandedFraction.coerceIn(0f, 1f)
        val baseCap = 20f + 4f * maxOf(mix, frac)
        val proportional = minOf(h * 0.36f, 36f)
        val target = maxOf(baseCap, proportional)
        return minOf(target, (w / 2f - ear).coerceAtLeast(4f), (h - ear).coerceAtLeast(4f))
    }

    fun pillCornerDp(h: Float): Float = minOf(h * 0.5f, maxOf(34f, minOf(h * 0.36f, 36f)))

    fun sweepEdgeDp(advance: Float, progress: Float, featherDp: Float = SWEEP_FEATHER_DP): Float {
        val p = progress.coerceIn(0f, 1f)
        val w = featherDp.coerceAtLeast(0f)
        return -w + (advance.coerceAtLeast(0f) + 2f * w) * p
    }

    fun fitTextSizesDp(mainDp: Float, subDp: Float, dual: Boolean, targetHeightDp: Float): Pair<Float, Float> {
        val avail = maxOf(20f, targetHeightDp - 8f)
        if (!dual) {
            val needed = mainDp * 1.24f
            val scale = if (needed > avail) (avail / needed).coerceAtLeast(0.55f) else 1f
            return (mainDp * scale) to (subDp * scale)
        }
        val gap = minOf(3f, avail * 0.10f)
        val needed = (mainDp + subDp) * 1.28f + gap
        val scale = if (needed > avail) ((avail - gap) / ((mainDp + subDp) * 1.28f)).coerceAtLeast(0.50f) else 1f
        return (mainDp * scale) to (subDp * scale)
    }

    /** Pure helper to resolve Dynamic Island (main, translation) strictly from style.islandDisplay. */
    fun resolveLines(line: LyricLine?, song: String, style: LyricStyle): Pair<String, String> {
        val original = line?.text.orEmpty()
        val translated = line?.translation.orEmpty()
        val islandDisplay = style.islandDisplay
        val main = if (islandDisplay == Display.TRANSLATION) translated.ifBlank { original } else original
        val finalMain = main.ifBlank { song.ifBlank { "等待音乐播放" } }
        val finalSub = if (islandDisplay == Display.BOTH && translated.isNotBlank() && translated != finalMain) {
            translated
        } else ""
        return finalMain to finalSub
    }

    fun lineProgress(position: Double, start: Long?, end: Long?): Float? {
        if (start == null || end == null || end <= start) return null
        return ((position - start) / (end - start)).coerceIn(0.0, 1.0).toFloat()
    }

    /**
     * Filter periodic MediaSession PlaybackState jitter during steady playback on the same line:
     * - >=280ms: hard-snap real seek
     * - [-25..25]ms: hold extrapolated clock (ignore sub-frame noise)
     * - [26..279]ms: gently track forward (30%) so sweep never suffers constant 75-100ms lag
     * - [-59..-26]ms: hold extrapolated clock (prevent tiny reverse sweep jitter)
     * - [-279..-60]ms: softly converge backward (20% of excess beyond -60ms) to avoid 280ms sawtooth snaps
     */
    fun smoothPlaybackPosition(extrapolatedMs: Long, incomingMs: Long): Long {
        val delta = incomingMs - extrapolatedMs
        if (abs(delta) >= 280L) return incomingMs
        return when {
            abs(delta) <= 25L -> extrapolatedMs
            delta > 25L -> extrapolatedMs + (delta * 0.30).toLong()
            delta >= -59L -> extrapolatedMs
            else -> extrapolatedMs + ((delta + 60L) * 0.20).toLong()
        }
    }

    /**
     * Center-relative horizontal offset for Gravity.TOP | Gravity.CENTER_HORIZONTAL so odd/even
     * width transitions never oscillate by 1px, while still clamping inside screen edges.
     */
    fun centeredWindowShiftX(
        screenWidthPx: Int,
        cutoutCenterX: Int?,
        cutoutTopPx: Int,
        cutoutBottomPx: Int,
        pillWidthPx: Int,
        offsetXPx: Int,
        screenHeightPx: Int = Int.MAX_VALUE
    ): Int {
        val width = screenWidthPx.coerceAtLeast(0)
        val height = screenHeightPx.coerceAtLeast(0)
        val hole = cutoutCenterX?.takeIf {
            it in 0 until width && cutoutTopPx >= 0 && cutoutBottomPx > cutoutTopPx && cutoutBottomPx <= height
        }
        val w = pillWidthPx.coerceIn(0, width)
        val targetCenter = hole ?: (width / 2)
        val rawShift = (targetCenter.toLong() - (width / 2).toLong()) + offsetXPx.toLong()
        val maxShift = ((width - w) / 2).coerceAtLeast(0).toLong()
        return rawShift.coerceIn(-maxShift, maxShift).toInt()
    }

    fun anchorFor(
        screenWidthPx: Int, cutoutCenterX: Int?, cutoutTopPx: Int, cutoutBottomPx: Int,
        pillWidthPx: Int, offsetXPx: Int, offsetYPx: Int,
        screenHeightPx: Int = Int.MAX_VALUE, pillHeightPx: Int = 0, notch: Boolean = true
    ): Pair<Int, Int> {
        val width = screenWidthPx.coerceAtLeast(0)
        val height = screenHeightPx.coerceAtLeast(0)
        val hole = cutoutCenterX?.takeIf {
            it in 0 until width && cutoutTopPx >= 0 && cutoutBottomPx > cutoutTopPx && cutoutBottomPx <= height
        }
        val w = pillWidthPx.coerceIn(0, width)
        val h = pillHeightPx.coerceIn(0, height)
        val left = if (hole == null) (width - w) / 2 else hole - w / 2
        val top = if (notch || hole == null) 0 else cutoutBottomPx
        val x = (left.toLong() + offsetXPx).coerceIn(0L, (width - w).toLong())
        val y = (top.toLong() + offsetYPx).coerceIn(0L, (height - h).toLong())
        return x.toInt() to y.toInt()
    }

    fun pauseHideDelayMs(pauseHideEnabled: Boolean, timeoutSec: Int): Long? {
        if (!pauseHideEnabled) return null
        return (timeoutSec.coerceIn(0, 300) * 1000L).coerceAtLeast(250L)
    }
}

/** Only the visible island occupies a touchable window. All coordinates in onDraw are dp. */
internal class DynamicIslandOverlayView(
    context: Context,
    previous: () -> Unit, playPause: () -> Unit, next: () -> Unit,
    lock: () -> Unit, openPanel: () -> Unit, stop: () -> Unit
) : View(context) {
    private val actions = listOf(previous, playPause, next, lock, openPanel, stop)
    private val ink = Paint(Paint.ANTI_ALIAS_FLAG or Paint.FILTER_BITMAP_FLAG)
    private val maskPaint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val textPaint = TextPaint(Paint.ANTI_ALIAS_FLAG or Paint.SUBPIXEL_TEXT_FLAG or Paint.LINEAR_TEXT_FLAG)
    private val sweepMatrix = Matrix()
    private val rect = RectF()
    private val clip = Path()
    private val crop = Rect()
    private val density get() = resources.displayMetrics.density
    private var screenWidth = resources.displayMetrics.widthPixels
    private var screenHeight = resources.displayMetrics.heightPixels
    private var safeTop = 0f
    private var style = LyricStyle()
    private fun sp(value: Float) =
        TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_SP, value, resources.displayMetrics) / density
    private var mainSize = sp(DynamicIslandLayout.mainFontSp(style.islandFontSp))
    private var subSize = sp(DynamicIslandLayout.subFontSp(style.islandFontSp))
    private var compactWidth = style.islandWidthDp.toFloat()
    private var widthGoal = style.islandWidthDp.toFloat()
    private var compactHeight = DynamicIslandLayout.compactHeightDp(mainSize, subSize, false, style.islandHeightDp)
    private var heightGoal = compactHeight
    private var heightFrom = compactHeight
    private var dualMix = 0f
    private var dualFrom = 0f
    private var dualGoal = 0f
    private val wantsDual get() = style.islandDisplay == Display.BOTH && translation.isNotBlank()
    private val effectiveDual get() = DynamicIslandLayout.effectiveDual(wantsDual, style.islandHeightDp)
    private val controlMargin get() = if (style.islandNotchStyle) 14f else 5f
    private var cover: Bitmap? = null
    private var prevCover: Bitmap? = null
    private var coverAlpha = 1f
    private var face: Typeface = Typeface.DEFAULT
    private var title = ""
    private var metadata = ""
    private var lyric = ""
    private var translation = ""
    private var prevLyric = ""
    private var prevTranslation = ""
    private var prevProgress: Float? = null
    private var prevAge = 0L
    private var prevDual = false
    private var prevOutAlphaBase = 1f
    private var prevOutXBase = 0f
    private var prevOutYBase = 0f
    private var prevOutScaleBase = 1f
    private var prevSubAlphaBase = 1f
    private var prevSubXBase = 0f
    private var prevSubYBase = 0f
    private var prevSubScaleBase = 1f
    private var transitionProgress = 1f
    private var activeMotion = IslandMotionStyle.FLUID
    private var playing = false
    private var durationMs = 0L
    private var positionMs = 0L
    private var lastInputPosition = 0L
    private var sampledAt = 0L
    private var speed = 1f
    private var lineStartMs: Long? = null
    private var lineEndMs: Long? = null
    private var marqueeAge = 0L
    private var waveLevel = 0f
    private val sweep = LinearGradient(
        -DynamicIslandLayout.SWEEP_FEATHER_DP, 0f, DynamicIslandLayout.SWEEP_FEATHER_DP, 0f,
        intArrayOf(Color.WHITE, 0xFFE8E9F0.toInt(), 0xFF6E6E78.toInt()),
        floatArrayOf(0f, 0.35f, 1f),
        Shader.TileMode.CLAMP
    )
    private val leftFadeShader = LinearGradient(
        0f, 0f, 10f, 0f,
        Color.BLACK, Color.TRANSPARENT,
        Shader.TileMode.CLAMP
    )
    private val rightFadeShader = LinearGradient(
        0f, 0f, 10f, 0f,
        Color.TRANSPARENT, Color.BLACK,
        Shader.TileMode.CLAMP
    )
    private val topFadeShader = LinearGradient(
        0f, 0f, 0f, 6f,
        Color.BLACK, Color.TRANSPARENT,
        Shader.TileMode.CLAMP
    )
    private val bottomFadeShader = LinearGradient(
        0f, 0f, 0f, 6f,
        Color.TRANSPARENT, Color.BLACK,
        Shader.TileMode.CLAMP
    )
    private var expanded = false
    private var fraction = 0f
    private var pressedAction = -1
    private var visibleNow = false
    private val collapse = Runnable { expand(false) }
    private val springInterpolator = TimeInterpolator { t ->
        val u = 8f * t
        if (t >= 1f) 1f else 1f - (1f + u) * exp(-u)
    }
    private val morph = ValueAnimator.ofFloat(0f, 1f).apply {
        duration = 320L
        interpolator = DecelerateInterpolator(1.7f)
        addUpdateListener {
            fraction = (it.animatedValue as Float).coerceAtLeast(0f)
            requestLayout()
            invalidate()
        }
    }
    private var lastRequestedWidthPx = -1
    private var lastRequestedHeightPx = -1
    private val resize = ValueAnimator.ofFloat(0f, 1f).apply {
        duration = 360L
        interpolator = springInterpolator
        addUpdateListener {
            compactWidth = it.animatedValue as Float
            val nextPx = measuredWidthPxFor(compactWidth, fraction)
            if (nextPx != lastRequestedWidthPx) {
                lastRequestedWidthPx = nextPx
                requestLayout()
            } else {
                invalidate()
            }
        }
    }
    private val resizeHeight = ValueAnimator.ofFloat(0f, 1f).apply {
        duration = 360L
        interpolator = springInterpolator
        addUpdateListener {
            val u = (it.animatedValue as Float).coerceIn(0f, 1f)
            compactHeight = heightFrom + (heightGoal - heightFrom) * u
            dualMix = dualFrom + (dualGoal - dualFrom) * u
            val nextH = measuredHeightPxFor(compactHeight, fraction)
            if (nextH != lastRequestedHeightPx) {
                lastRequestedHeightPx = nextH
                requestLayout()
            }
            invalidate()
        }
    }
    private val wave = ValueAnimator.ofFloat(0f, 1f).apply {
        duration = 220L
        addUpdateListener {
            waveLevel = it.animatedValue as Float
            invalidate()
        }
    }
    private val lineTransition = ValueAnimator.ofFloat(0f, 1f).apply {
        interpolator = LinearInterpolator()
        addUpdateListener {
            transitionProgress = (it.animatedValue as Float).coerceIn(0f, 1f)
            if (transitionProgress >= 1f) clearPreviousLine()
            invalidate()
        }
    }
    private val coverFade = ValueAnimator.ofFloat(0f, 1f).apply {
        duration = 300L
        interpolator = DecelerateInterpolator(1.5f)
        addUpdateListener {
            coverAlpha = (it.animatedValue as Float).coerceIn(0f, 1f)
            if (coverAlpha >= 1f) prevCover = null
            invalidate()
        }
    }
    private val pulse = ValueAnimator.ofFloat(0f, 1f).apply {
        duration = 1200L
        repeatCount = ValueAnimator.INFINITE
        interpolator = LinearInterpolator()
        addUpdateListener { invalidate() }
    }

    init {
        setWillNotDraw(false)
        isClickable = true
        contentDescription = "灵动岛歌词，轻触展开播放控制"
    }

    private fun clearPreviousLine() {
        prevLyric = ""
        prevTranslation = ""
        prevProgress = null
        prevOutAlphaBase = 1f
        prevOutXBase = 0f
        prevOutYBase = 0f
        prevOutScaleBase = 1f
        prevSubAlphaBase = 1f
        prevSubXBase = 0f
        prevSubYBase = 0f
        prevSubScaleBase = 1f
    }

    private fun sideInsetFor(heightDp: Float, mix: Float): Float =
        DynamicIslandLayout.sideInsetDp(style.islandNotchStyle, DynamicIslandLayout.coverSizeDp(heightDp, mix))

    private fun currentLineProgress(now: Long): Float? {
        val elapsed = if (playing) now - sampledAt else 0L
        val pos = positionMs + elapsed * speed.toDouble()
        return DynamicIslandLayout.lineProgress(pos, lineStartMs, lineEndMs)
    }

    fun configure(settings: LyricStyle, widthPx: Int, heightPx: Int, cutoutBottomPx: Int) {
        val top = if (settings.islandNotchStyle)
            (cutoutBottomPx / density - settings.islandOffsetYDp).coerceAtLeast(0f) else 0f
        val nextMain = sp(DynamicIslandLayout.mainFontSp(settings.islandFontSp))
        val nextSub = sp(DynamicIslandLayout.subFontSp(settings.islandFontSp))
        val remeasure = screenWidth != widthPx || screenHeight != heightPx || top != safeTop ||
            style != settings || mainSize != nextMain || subSize != nextSub
        val instantHeight = style.islandHeightDp != settings.islandHeightDp ||
            style.islandFontSp != settings.islandFontSp ||
            style.islandDualLine != settings.islandDualLine ||
            style.islandDisplay != settings.islandDisplay ||
            style.islandNotchStyle != settings.islandNotchStyle
        style = settings
        screenWidth = widthPx
        screenHeight = heightPx
        safeTop = top
        mainSize = nextMain
        subSize = nextSub
        if (settings.islandLocked && (expanded || fraction != 0f)) resetShape()
        if (remeasure) updateSize(immediateHeight = instantHeight)
        invalidate()
    }

    private fun prepareText(size: Float, main: Boolean) {
        textPaint.typeface = if (main) face else Typeface.DEFAULT
        textPaint.isFakeBoldText = main
        textPaint.textSize = size
        textPaint.textAlign = Paint.Align.LEFT
    }

    private fun updateSize(immediateHeight: Boolean = false) {
        val dualNow = effectiveDual
        val targetHeight = DynamicIslandLayout.compactHeightDp(mainSize, subSize, dualNow, style.islandHeightDp)
        val targetDualMix = if (dualNow) 1f else 0f
        if (immediateHeight || !visibleNow || !ValueAnimator.areAnimatorsEnabled()) {
            resizeHeight.cancel()
            compactHeight = targetHeight
            heightFrom = targetHeight
            heightGoal = targetHeight
            dualMix = targetDualMix
            dualFrom = targetDualMix
            dualGoal = targetDualMix
        } else if (abs(targetHeight - heightGoal) > 0.25f || abs(targetDualMix - dualGoal) > 0.005f) {
            resizeHeight.cancel()
            heightFrom = compactHeight
            heightGoal = targetHeight
            dualFrom = dualMix
            dualGoal = targetDualMix
            resizeHeight.setFloatValues(0f, 1f)
            resizeHeight.start()
        }

        // Fit text against heightGoal so font size never twitches mid-spring.
        val (fitMain, fitSub) = DynamicIslandLayout.fitTextSizesDp(mainSize, subSize, dualNow, heightGoal)
        prepareText(fitMain, true)
        val primary = textPaint.measureText(lyric)
        prepareText(fitSub, false)
        val secondary = if (dualNow) textPaint.measureText(translation) else 0f
        val targetWidth = DynamicIslandLayout.compactWidthDp(
            primary,
            secondary,
            style.islandWidthDp,
            screenWidth / density,
            style.islandNotchStyle,
            sideInsetFor(heightGoal, targetDualMix)
        )
        if (!visibleNow || !ValueAnimator.areAnimatorsEnabled()) {
            resize.cancel()
            compactWidth = targetWidth
        } else if (abs(targetWidth - widthGoal) > 0.25f) {
            resize.cancel()
            resize.setFloatValues(compactWidth, targetWidth)
            resize.start()
        }
        widthGoal = targetWidth
        requestLayout()
    }

    fun setCover(bitmap: Bitmap?) {
        if (cover === bitmap) return
        val old = cover?.takeIf { !it.isRecycled }
        cover = bitmap
        coverFade.cancel()
        if (visibleNow && ValueAnimator.areAnimatorsEnabled() && (old != null || bitmap != null)) {
            prevCover = old
            coverAlpha = 0f
            coverFade.setFloatValues(0f, 1f)
            coverFade.start()
        } else {
            prevCover = null
            coverAlpha = 1f
        }
        invalidate()
    }

    fun render(
        song: String, singer: String, running: Boolean, line: LyricLine?, typeface: Typeface,
        position: Long, duration: Long, playbackSpeed: Float, lineStartMs: Long?, lineEndMs: Long?
    ) {
        val (newText, newTranslation) = DynamicIslandLayout.resolveLines(line, song, style)
        val hasLyric = !line?.text.isNullOrBlank() ||
            (style.islandDisplay == Display.TRANSLATION && !line?.translation.isNullOrBlank())
        val start = lineStartMs.takeIf { hasLyric }
        val changed = newText != lyric || song != title || this.lineStartMs != start
        val remeasure = changed || translation != newTranslation || face != typeface
        val now = SystemClock.elapsedRealtime()
        val frozenPrevProgress = if (changed) currentLineProgress(now) else null
        val frozenPrevLyric = lyric
        val frozenPrevTranslation = translation
        val frozenPrevAge = marqueeAge + (if (playing) now - sampledAt else 0L)
        val frozenPrevDual = effectiveDual
        // Capture current incoming pose if a rapid line cut interrupts an in-flight transition.
        val interruptedSample = if (changed && transitionProgress < 1f && prevLyric.isNotBlank()) {
            val travel = minOf(14f, heightGoal * 0.34f)
            IslandMotion.sample(activeMotion, transitionProgress, travel)
        } else null

        if (changed) marqueeAge = 0L else if (playing) marqueeAge += now - sampledAt
        this.lineStartMs = start
        this.lineEndMs = lineEndMs
        title = song
        metadata = listOf(song, singer).filter { it.isNotBlank() }.joinToString(" · ")
        lyric = newText
        translation = newTranslation
        face = typeface
        if (remeasure) updateSize(immediateHeight = false)
        if (playing != running) {
            wave.cancel()
            val level = if (running) 1f else 0f
            if (visibleNow && ValueAnimator.areAnimatorsEnabled()) {
                wave.setFloatValues(waveLevel, level)
                wave.start()
            } else waveLevel = level
        }
        // Players that clear their clock on pause should leave the sweep where it stopped,
        // and steady playback on the same line filters small MediaSession timestamp jitter.
        if (!running && !changed && position == lastInputPosition) {
            if (playing) positionMs += ((now - sampledAt) * speed).toLong()
        } else if (running && playing && !changed && position > 0L) {
            val extrapolated = positionMs + ((now - sampledAt) * speed).roundToInt().toLong()
            positionMs = DynamicIslandLayout.smoothPlaybackPosition(extrapolated, position)
        } else {
            positionMs = position
        }
        lastInputPosition = position
        playing = running
        durationMs = duration
        sampledAt = now
        speed = playbackSpeed
        if (changed) {
            lineTransition.cancel()
            if (visibleNow && running && ValueAnimator.areAnimatorsEnabled() && frozenPrevLyric.isNotBlank()) {
                prevLyric = frozenPrevLyric
                prevTranslation = frozenPrevTranslation
                prevProgress = frozenPrevProgress
                prevAge = frozenPrevAge
                prevDual = frozenPrevDual
                if (interruptedSample != null) {
                    prevOutAlphaBase = interruptedSample.inAlpha
                    prevOutXBase = interruptedSample.inX
                    prevOutYBase = interruptedSample.inY
                    prevOutScaleBase = interruptedSample.inScale
                    prevSubAlphaBase = interruptedSample.inSubAlpha
                    prevSubXBase = interruptedSample.inSubX
                    prevSubYBase = interruptedSample.inSubY
                    prevSubScaleBase = interruptedSample.inSubScale
                } else {
                    prevOutAlphaBase = 1f
                    prevOutXBase = 0f
                    prevOutYBase = 0f
                    prevOutScaleBase = 1f
                    prevSubAlphaBase = 1f
                    prevSubXBase = 0f
                    prevSubYBase = 0f
                    prevSubScaleBase = 1f
                }
                activeMotion = style.islandMotion
                transitionProgress = 0f
                lineTransition.duration = IslandMotion.durationMs(activeMotion)
                lineTransition.setFloatValues(0f, 1f)
                lineTransition.start()
            } else {
                clearPreviousLine()
                transitionProgress = 1f
            }
        } else if (!running && transitionProgress < 1f) {
            lineTransition.cancel()
            clearPreviousLine()
            transitionProgress = 1f
        }
        updatePulse()
        invalidate()
    }

    private fun updatePulse() {
        if (visibleNow && playing && ValueAnimator.areAnimatorsEnabled()) {
            if (!pulse.isStarted) pulse.start()
        } else pulse.cancel()
    }

    private fun resetShape() {
        removeCallbacks(collapse)
        morph.cancel()
        pressedAction = -1
        expanded = false
        fraction = 0f
        requestLayout()
    }

    private fun stopAnimations() {
        visibleNow = false
        pulse.cancel()
        resize.cancel()
        compactWidth = widthGoal
        resizeHeight.cancel()
        compactHeight = heightGoal
        heightFrom = heightGoal
        dualMix = dualGoal
        dualFrom = dualGoal
        wave.cancel()
        waveLevel = if (playing) 1f else 0f
        lineTransition.cancel()
        clearPreviousLine()
        transitionProgress = 1f
        coverFade.cancel()
        prevCover = null
        coverAlpha = 1f
        resetShape()
    }

    fun hideForPause() {
        if (visibility == GONE) return
        stopAnimations()
        visibility = GONE
    }

    override fun onVisibilityAggregated(isVisible: Boolean) {
        super.onVisibilityAggregated(isVisible)
        if (!isVisible) stopAnimations() else {
            visibleNow = true
            updatePulse()
        }
    }

    override fun onDetachedFromWindow() {
        stopAnimations()
        cover = null
        prevCover = null
        super.onDetachedFromWindow()
    }

    private fun expand(open: Boolean) {
        removeCallbacks(collapse)
        if (!visibleNow || style.islandLocked) return
        if (open) postDelayed(collapse, 4500L)
        if (open == expanded) return
        expanded = open
        morph.cancel()
        val target = if (open) 1f else 0f
        if (ValueAnimator.areAnimatorsEnabled()) {
            morph.setFloatValues(fraction, target)
            morph.start()
        } else {
            fraction = target
            requestLayout()
            invalidate()
        }
    }

    private fun expandedHeightDp(): Float = maxOf(134f, compactHeight + 68f)

    private fun measuredWidthPxFor(cw: Float, frac: Float): Int {
        val d = density
        val screenCapDp = DynamicIslandLayout.screenMaxWidthDp(screenWidth / d)
        val baseWidthDp = style.islandWidthDp
            .coerceIn(DynamicIslandLayout.MIN_WIDTH_DP, DynamicIslandLayout.MAX_WIDTH_DP).toFloat()
        val expandedWidthDp = minOf(screenCapDp, maxOf(cw, baseWidthDp, 300f))
        val widthDp = (cw + (expandedWidthDp - cw) * frac).coerceAtMost(screenCapDp)
        val rawPx = (widthDp * d).roundToInt().coerceIn(2, screenWidth.coerceAtLeast(2))
        // Keep sub-fullscreen width even so CENTER_HORIZONTAL alignment never dithers by 1px.
        return if (rawPx < screenWidth) (rawPx and 1.inv()).coerceAtLeast(2) else rawPx
    }

    private fun measuredHeightPxFor(ch: Float, frac: Float): Int {
        val d = density
        val expandedH = maxOf(134f, ch + 68f)
        return ((safeTop + ch + frac * (expandedH - ch)) * d).roundToInt()
            .coerceIn(1, screenHeight.coerceAtLeast(1))
    }

    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        val wPx = measuredWidthPxFor(compactWidth, fraction)
        val hPx = measuredHeightPxFor(compactHeight, fraction)
        lastRequestedWidthPx = wPx
        lastRequestedHeightPx = hPx
        setMeasuredDimension(resolveSize(wPx, widthMeasureSpec), resolveSize(hPx, heightMeasureSpec))
    }

    private fun hit(event: MotionEvent): Int {
        if (event.x !in 0f..width.toFloat() || event.y !in 0f..height.toFloat()) return -1
        val controlsTopDp = safeTop + expandedHeightDp() - 48f
        if (!expanded || fraction < .96f || event.y < controlsTopDp * density) return actions.size
        return ((event.x / density - controlMargin) * actions.size / (width / density - 2 * controlMargin).coerceAtLeast(1f))
            .toInt().coerceIn(actions.indices)
    }

    override fun onTouchEvent(event: MotionEvent): Boolean {
        if (style.islandLocked) return false
        when (event.actionMasked) {
            MotionEvent.ACTION_OUTSIDE -> {
                pressedAction = -1
                expand(false)
            }
            MotionEvent.ACTION_DOWN -> {
                pressedAction = hit(event)
                if (expanded) expand(true)
                invalidate()
            }
            MotionEvent.ACTION_UP -> {
                val index = pressedAction
                pressedAction = -1
                invalidate()
                if (index >= 0 && hit(event) == index) {
                    if (index == actions.size) performClick() else {
                        expand(true)
                        actions[index]()
                    }
                }
            }
            MotionEvent.ACTION_CANCEL -> {
                pressedAction = -1
                invalidate()
            }
        }
        return true
    }

    override fun performClick(): Boolean {
        if (style.islandLocked) return false
        super.performClick()
        expand(!expanded)
        return true
    }

    private fun drawCoverBitmap(
        canvas: Canvas,
        bmp: Bitmap?,
        left: Float,
        top: Float,
        size: Float,
        cornerRadius: Float,
        alpha: Float
    ) {
        val alphaInt = (255f * alpha.coerceIn(0f, 1f)).roundToInt()
        if (alphaInt <= 0) return
        rect.set(left, top, left + size, top + size)
        ink.style = Paint.Style.FILL
        if (bmp == null || bmp.isRecycled) {
            val cx = rect.centerX()
            val cy = rect.centerY()
            ink.color = 0xFF2B2930.toInt()
            ink.alpha = alphaInt
            canvas.drawCircle(cx, cy, size * .49f, ink)
            ink.style = Paint.Style.STROKE
            ink.strokeWidth = .7f
            ink.color = 0x52FFFFFF
            ink.alpha = (0x52 * alpha.coerceIn(0f, 1f)).roundToInt()
            for (i in 3..5) canvas.drawCircle(cx, cy, size * (.08f * i), ink)
            ink.style = Paint.Style.FILL
            ink.color = style.islandAccentColor
            ink.alpha = alphaInt
            canvas.drawCircle(cx, cy, size * .2f, ink)
            ink.color = Color.BLACK
            ink.alpha = alphaInt
            canvas.drawCircle(cx, cy, size * .052f, ink)
            ink.alpha = 255
            return
        }
        clip.reset()
        clip.addRoundRect(rect, cornerRadius, cornerRadius, Path.Direction.CW)
        val side = minOf(bmp.width, bmp.height)
        val x = (bmp.width - side) / 2
        val y = (bmp.height - side) / 2
        crop.set(x, y, x + side, y + side)
        ink.alpha = alphaInt
        canvas.save()
        canvas.clipPath(clip)
        canvas.drawBitmap(bmp, crop, rect, ink)
        canvas.restore()
        ink.alpha = 255
    }

    private fun drawCover(canvas: Canvas, left: Float, top: Float, size: Float, cornerRadius: Float = 7f) {
        val old = prevCover
        if (coverAlpha < 1f && (old != null || cover != null)) {
            drawCoverBitmap(canvas, old, left, top, size, cornerRadius, 1f - coverAlpha)
            drawCoverBitmap(canvas, cover, left, top, size, cornerRadius, coverAlpha)
        } else {
            drawCoverBitmap(canvas, cover, left, top, size, cornerRadius, 1f)
        }
    }

    private fun label(
        canvas: Canvas,
        value: String,
        x: Float,
        cy: Float,
        room: Float,
        size: Float,
        color: Int,
        progress: Float? = null,
        main: Boolean = false,
        ageMs: Long = 0L,
        alpha: Float = 1f,
        offsetX: Float = 0f,
        offsetY: Float = 0f,
        scale: Float = 1f,
        blurHalo: Float = 0f,
        clipTop: Float = cy - size * 0.9f,
        clipBottom: Float = cy + size * 0.9f,
        drawEdgeMask: Boolean = true
    ): Pair<Boolean, Boolean> {
        val clampedAlpha = alpha.coerceIn(0f, 1f)
        if (value.isBlank() || room <= 0f || clampedAlpha <= 0.005f || clipBottom <= clipTop) return false to false
        prepareText(size, main)
        textPaint.color = color
        val baseline = cy - (textPaint.ascent() + textPaint.descent()) * .5f
        val advance = textPaint.measureText(value)
        val overflow = advance - room
        val left = when {
            overflow <= 0f -> x - overflow / 2
            progress != null -> x - (advance * progress - room / 2).coerceIn(0f, overflow)
            else -> {
                val phase = (ageMs - 600L).coerceAtLeast(0L) * .024 / maxOf(36f, overflow)
                x - overflow * (.5f - .5f * cos(phase * PI / 2).toFloat())
            }
        }
        val showLeft = left + offsetX < x - 0.5f
        val showRight = left + advance + offsetX > x + room + 0.5f
        val stationary = offsetX == 0f && offsetY == 0f && scale == 1f && overflow <= 0f
        val d = density
        val drawLeft = if (stationary) (left * d).roundToInt() / d else left
        val drawBaseline = if (stationary) (baseline * d).roundToInt() / d else baseline
        val baseAlpha = (color ushr 24) and 0xFF
        val effectiveAlpha = (baseAlpha * clampedAlpha).roundToInt().coerceIn(0, 255)
        canvas.save()
        canvas.clipRect(x, clipTop, x + room, clipBottom)
        if (offsetX != 0f || offsetY != 0f) canvas.translate(offsetX, offsetY)
        if (scale != 1f) canvas.scale(scale, scale, x + room / 2f, cy)
        val useSweep = main && progress != null && progress < 1f
        val edge = if (useSweep) DynamicIslandLayout.sweepEdgeDp(advance, progress!!) else 0f
        if (useSweep) {
            sweepMatrix.setTranslate(drawLeft + edge, 0f)
            sweep.setLocalMatrix(sweepMatrix)
        }
        if (main && blurHalo > 0.005f) {
            val haloAlpha = (255f * blurHalo * clampedAlpha * clampedAlpha).roundToInt().coerceIn(0, 255)
            if (haloAlpha > 1) {
                textPaint.color = color
                textPaint.alpha = haloAlpha
                textPaint.shader = if (useSweep) sweep else null
                canvas.drawText(value, drawLeft, drawBaseline - 0.5f, textPaint)
                canvas.drawText(value, drawLeft, drawBaseline + 0.5f, textPaint)
                textPaint.shader = null
            }
        }
        textPaint.color = color
        textPaint.alpha = effectiveAlpha
        if (useSweep) {
            // Move only the shader local matrix so glyph positions stay pixel-locked without Skia subpixel jitter.
            textPaint.shader = sweep
            canvas.drawText(value, drawLeft, drawBaseline, textPaint)
            textPaint.shader = null
        } else {
            canvas.drawText(value, drawLeft, drawBaseline, textPaint)
        }
        // Soft 10dp black edge feather masks when long lyrics scroll horizontally.
        if (drawEdgeMask && (showLeft || showRight) && clampedAlpha > 0.2f) {
            val fadeW = minOf(10f, room * 0.25f)
            canvas.restore()
            canvas.save()
            canvas.clipRect(x, clipTop, x + room, clipBottom)
            if (showLeft) {
                canvas.save()
                canvas.translate(x, 0f)
                maskPaint.shader = leftFadeShader
                maskPaint.alpha = (255f * clampedAlpha).roundToInt().coerceIn(0, 255)
                canvas.drawRect(0f, clipTop, fadeW, clipBottom, maskPaint)
                canvas.restore()
            }
            if (showRight) {
                canvas.save()
                canvas.translate(x + room - fadeW, 0f)
                maskPaint.shader = rightFadeShader
                maskPaint.alpha = (255f * clampedAlpha).roundToInt().coerceIn(0, 255)
                canvas.drawRect(0f, clipTop, fadeW, clipBottom, maskPaint)
                canvas.restore()
            }
            maskPaint.shader = null
        }
        canvas.restore()
        return showLeft to showRight
    }

    private fun drawShape(canvas: Canvas, w: Float, h: Float) {
        ink.style = Paint.Style.FILL
        ink.color = Color.BLACK
        ink.alpha = 255
        if (!style.islandNotchStyle) {
            val radius = DynamicIslandLayout.pillCornerDp(h)
            canvas.drawRoundRect(0f, 0f, w, h, radius, radius, ink)
            return
        }
        val ear = minOf(14f, w / 6f, h * 0.36f)
        val r = DynamicIslandLayout.notchBottomCornerDp(w, h, ear, dualMix, fraction)
        clip.reset()
        clip.moveTo(0f, 0f)
        clip.lineTo(w, 0f)
        clip.arcTo(w - ear, 0f, w + ear, 2 * ear, 270f, -90f, false)
        clip.lineTo(w - ear, h - r)
        clip.arcTo(w - ear - 2 * r, h - 2 * r, w - ear, h, 0f, 90f, false)
        clip.lineTo(ear + r, h)
        clip.arcTo(ear, h - 2 * r, ear + 2 * r, h, 90f, 90f, false)
        clip.lineTo(ear, ear)
        clip.arcTo(-ear, 0f, ear, 2 * ear, 0f, -90f, false)
        clip.close()
        canvas.drawPath(clip, ink)
    }

    private fun drawWave(canvas: Canvas, x: Float, cy: Float, now: Long, scale: Float = 1f) {
        canvas.save()
        canvas.translate(x, cy)
        if (scale != 1f) canvas.scale(scale, scale)
        ink.style = Paint.Style.FILL
        ink.alpha = 255
        ink.color = style.islandAccentColor
        val phase = (now % 1200L) * PI / 600.0
        val spacing = if (scale < 0.78f) 6.2f else 5.6f
        val halfW = if (scale < 0.78f) 1.45f else 1.6f
        for (i in 0..4) {
            val bar = 3f + waveLevel * (12f + 8f * sin(phase + i * 1.6).toFloat())
            val cx = (i - 2) * spacing
            canvas.drawRoundRect(cx - halfW, -bar / 2, cx + halfW, bar / 2, halfW, halfW, ink)
        }
        clip.reset()
        clip.moveTo(-1.5f, 5f)
        clip.lineTo(-1.5f, -7f)
        clip.lineTo(7f, -9.5f)
        clip.lineTo(7f, -5.5f)
        clip.lineTo(1f, -3.7f)
        clip.lineTo(1f, 5f)
        clip.close()
        // Subtle black knockout stroke around the note so slim scales keep crisp separation from bars.
        ink.style = Paint.Style.STROKE
        ink.strokeWidth = if (scale < 0.78f) 2.2f else 1.5f
        ink.color = Color.BLACK
        canvas.drawPath(clip, ink)
        canvas.drawOval(-7f, 2.4f, 1f, 8.6f, ink)
        ink.style = Paint.Style.FILL
        ink.color = Color.WHITE
        canvas.drawPath(clip, ink)
        canvas.drawOval(-7f, 2.4f, 1f, 8.6f, ink)
        canvas.restore()
    }

    private fun drawControls(canvas: Canvas, w: Float, controlsY: Float) {
        val slot = (w - 2 * controlMargin) / actions.size
        val radius = minOf(17f, slot * .46f)
        textPaint.typeface = Typeface.DEFAULT
        textPaint.textAlign = Paint.Align.CENTER
        textPaint.isFakeBoldText = true
        ink.style = Paint.Style.FILL
        ink.alpha = 255
        for (i in actions.indices) {
            val x = controlMargin + (i + .5f) * slot
            ink.color = when {
                i == pressedAction -> 0x66FFFFFF
                i == 1 -> style.islandAccentColor
                else -> 0x20FFFFFF
            }
            canvas.drawCircle(x, controlsY, radius, ink)
            if (i < 3) {
                // Draw transport symbols directly so imported fonts cannot replace the icons.
                canvas.save()
                canvas.translate(x, controlsY)
                ink.color = if (i == 1) Color.BLACK else Color.WHITE
                if (i == 1 && playing) {
                    canvas.drawRoundRect(-5f, -6f, -1.5f, 6f, 1f, 1f, ink)
                    canvas.drawRoundRect(1.5f, -6f, 5f, 6f, 1f, 1f, ink)
                } else {
                    if (i == 0) canvas.scale(-1f, 1f)
                    if (i != 1) {
                        canvas.drawRoundRect(4f, -6f, 6f, 6f, 1f, 1f, ink)
                        canvas.translate(-2f, 0f)
                    }
                    clip.reset()
                    clip.moveTo(-4f, -6f)
                    clip.lineTo(5f, 0f)
                    clip.lineTo(-4f, 6f)
                    clip.close()
                    canvas.drawPath(clip, ink)
                }
                canvas.restore()
            } else {
                textPaint.color = Color.WHITE
                textPaint.textSize = minOf(11f, radius * .79f)
                val text = when (i) { 3 -> "锁定"; 4 -> "面板"; else -> "停止" }
                canvas.drawText(text, x, controlsY - (textPaint.ascent() + textPaint.descent()) / 2, textPaint)
            }
        }
    }

    private fun computeSplitY(center: Float, mainPx: Float, subPx: Float, clipTop: Float, clipBottom: Float): Float {
        val mainCy = center - subPx * 0.62f
        val subCy = center + mainPx * 0.62f
        prepareText(mainPx, true)
        val mainInkBottom = mainCy + (textPaint.descent() - textPaint.ascent()) * 0.5f + 1.5f
        prepareText(subPx, false)
        val subInkTop = subCy - (textPaint.descent() - textPaint.ascent()) * 0.5f
        return ((mainInkBottom + subInkTop) * 0.5f).coerceIn(clipTop + 4f, clipBottom - 4f)
    }

    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        val d = density
        val w = width / d
        val h = height / d
        val accent = style.islandAccentColor
        val muted = 0xFFA8A8B2.toInt()
        val now = SystemClock.elapsedRealtime()
        val elapsed = if (playing) now - sampledAt else 0L
        val position = positionMs + elapsed * speed.toDouble()
        val age = marqueeAge + elapsed
        val progress = DynamicIslandLayout.lineProgress(position, lineStartMs, lineEndMs)
        canvas.save()
        canvas.scale(d, d)
        drawShape(canvas, w, h)
        canvas.translate(0f, safeTop)
        val contentH = (h - safeTop).coerceAtLeast(1f)
        val expandedH = expandedHeightDp()
        val progressBarY = expandedH - 56f
        val controlsY = expandedH - 26f
        val expandedLyricCenter = (24f + progressBarY) * 0.5f
        val cy = contentH * 0.5f
        val center = cy + fraction * (expandedLyricCenter - cy)
        val dualNow = effectiveDual

        // Smoothly interpolate cover, inset, and waveform using dualMix to avoid snaps.
        val compactCover = DynamicIslandLayout.coverSizeDp(compactHeight, dualMix)
        val expandedCover = minOf(36f, maxOf(compactCover, 32f))
        val coverSize = compactCover + fraction * (expandedCover - compactCover)
        val coverRadius = (coverSize * 0.22f).coerceIn(4.5f, 9f)
        val activeInset = sideInsetFor(compactHeight, dualMix)
        val wingX = (if (style.islandNotchStyle) 12f else 6f) + maxOf(6f, coverSize * 0.28f) + coverSize * 0.5f
        val waveScale = (coverSize / 32f).coerceIn(0.62f, 1.32f)
        drawWave(canvas, wingX, center, now, waveScale)
        drawCover(canvas, w - wingX - coverSize * 0.5f, center - coverSize * 0.5f, coverSize, coverRadius)

        // Fit text sizes against heightGoal so fonts never twitch during height spring animations.
        val (fitMain, fitSub) = DynamicIslandLayout.fitTextSizesDp(mainSize, subSize, dualNow, heightGoal)
        val expandedMain = minOf(mainSize, 18f)
        val expandedSub = minOf(subSize, 13f)
        val mainPx = fitMain + fraction * (expandedMain - fitMain)
        val subPx = fitSub + fraction * (expandedSub - fitSub)
        val room = (w - 2f * activeInset).coerceAtLeast(0f)
        val clipTop = maxOf(2f, center - (if (fraction > 0.2f) 28f else contentH * 0.46f))
        val clipBottom = minOf(contentH - 2f, center + (if (fraction > 0.2f) 28f else contentH * 0.46f))

        if (transitionProgress < 1f && prevLyric.isNotBlank()) {
            val travel = minOf(14f, heightGoal * 0.34f)
            val sample = IslandMotion.sample(activeMotion, transitionProgress, travel)
            var needsLeftFade = false
            var needsRightFade = false

            val dualTransition = (dualNow || prevDual) && (clipBottom - clipTop) > 16f
            val splitY = if (dualTransition) {
                computeSplitY(center, mainPx, subPx, clipTop, clipBottom)
            } else clipBottom
            val mainClipBottom = if (dualNow && dualTransition) splitY else clipBottom
            val prevMainClipBottom = if (prevDual && dualTransition) splitY else clipBottom

            if (sample.outAlpha > 0.005f) {
                val (prevFitMain, prevFitSub) = DynamicIslandLayout.fitTextSizesDp(mainSize, subSize, prevDual, heightGoal)
                val prevMainPx = prevFitMain + fraction * (expandedMain - prevFitMain)
                val prevSubPx = prevFitSub + fraction * (expandedSub - prevFitSub)
                val prevMainCy = center - (if (prevDual) prevSubPx * 0.62f else 0f)
                val outMainAlpha = sample.outAlpha * prevOutAlphaBase
                val outMainX = prevOutXBase + sample.outX
                val outMainY = prevOutYBase + sample.outY
                val outMainScale = prevOutScaleBase * sample.outScale
                val (ol, or) = label(
                    canvas, prevLyric, activeInset, prevMainCy, room, prevMainPx, Color.WHITE,
                    progress = prevProgress, main = true, ageMs = prevAge,
                    alpha = outMainAlpha, offsetX = outMainX, offsetY = outMainY,
                    scale = outMainScale, blurHalo = sample.outBlurHalo,
                    clipTop = clipTop, clipBottom = prevMainClipBottom, drawEdgeMask = false
                )
                needsLeftFade = needsLeftFade || ol
                needsRightFade = needsRightFade || or
                if (prevDual && prevTranslation.isNotBlank()) {
                    // Isolate outgoing translation in the lower lane and dissolve it faster to prevent ghosting.
                    val outSubAlpha = sample.outAlpha * sample.outAlpha * prevSubAlphaBase
                    val outSubX = prevSubXBase + sample.outX
                    val outSubY = prevSubYBase + sample.outY * 0.65f
                    val outSubScale = prevSubScaleBase * sample.outScale
                    val (osl, osr) = label(
                        canvas, prevTranslation, activeInset, center + prevMainPx * 0.62f, room, prevSubPx, muted,
                        progress = prevProgress, main = false, ageMs = prevAge,
                        alpha = outSubAlpha, offsetX = outSubX, offsetY = outSubY,
                        scale = outSubScale, clipTop = splitY, clipBottom = clipBottom, drawEdgeMask = false
                    )
                    needsLeftFade = needsLeftFade || osl
                    needsRightFade = needsRightFade || osr
                }
            }
            if (sample.inAlpha > 0.005f) {
                val mainCy = center - (if (dualNow) subPx * 0.62f else 0f)
                val (il, ir) = label(
                    canvas, lyric, activeInset, mainCy, room, mainPx, Color.WHITE,
                    progress = progress, main = true, ageMs = age,
                    alpha = sample.inAlpha, offsetX = sample.inX, offsetY = sample.inY,
                    scale = sample.inScale, clipTop = clipTop, clipBottom = mainClipBottom, drawEdgeMask = false
                )
                needsLeftFade = needsLeftFade || il
                needsRightFade = needsRightFade || ir
            }
            if (dualNow && sample.inSubAlpha > 0.005f) {
                val (isl, isr) = label(
                    canvas, translation, activeInset, center + mainPx * 0.62f, room, subPx, muted,
                    progress = progress, main = false, ageMs = age,
                    alpha = sample.inSubAlpha, offsetX = sample.inSubX, offsetY = sample.inSubY,
                    scale = sample.inSubScale, clipTop = splitY, clipBottom = clipBottom, drawEdgeMask = false
                )
                needsLeftFade = needsLeftFade || isl
                needsRightFade = needsRightFade || isr
            }

            // Smooth sin(pi*t) envelope on transition vertical feather bands so t=1 never snaps.
            val verticalEnvelope = sin(PI * transitionProgress).toFloat().coerceIn(0f, 1f)
            if (verticalEnvelope > 0.01f && activeMotion != IslandMotionStyle.DISSOLVE && activeMotion != IslandMotionStyle.SLIDE && room > 10f) {
                val bandH = minOf(6f, (clipBottom - clipTop) * 0.22f)
                val bandAlpha = (210f * verticalEnvelope).roundToInt().coerceIn(0, 255)
                if (bandH >= 1.5f && bandAlpha > 1) {
                    canvas.save()
                    canvas.clipRect(activeInset, clipTop, activeInset + room, clipBottom)
                    canvas.save()
                    canvas.translate(activeInset, clipTop)
                    canvas.scale(1f, bandH / 6f)
                    maskPaint.shader = topFadeShader
                    maskPaint.alpha = bandAlpha
                    canvas.drawRect(0f, 0f, room, 6f, maskPaint)
                    canvas.restore()
                    canvas.save()
                    canvas.translate(activeInset, clipBottom - bandH)
                    canvas.scale(1f, bandH / 6f)
                    maskPaint.shader = bottomFadeShader
                    maskPaint.alpha = bandAlpha
                    canvas.drawRect(0f, 0f, room, 6f, maskPaint)
                    canvas.restore()
                    maskPaint.shader = null
                    canvas.restore()
                }
            }

            if ((needsLeftFade || needsRightFade) && room > 20f) {
                val fadeW = minOf(10f, room * 0.25f)
                canvas.save()
                canvas.clipRect(activeInset, clipTop, activeInset + room, clipBottom)
                if (needsLeftFade) {
                    canvas.save()
                    canvas.translate(activeInset, 0f)
                    maskPaint.shader = leftFadeShader
                    maskPaint.alpha = 255
                    canvas.drawRect(0f, clipTop, fadeW, clipBottom, maskPaint)
                    canvas.restore()
                }
                if (needsRightFade) {
                    canvas.save()
                    canvas.translate(activeInset + room - fadeW, 0f)
                    maskPaint.shader = rightFadeShader
                    maskPaint.alpha = 255
                    canvas.drawRect(0f, clipTop, fadeW, clipBottom, maskPaint)
                    canvas.restore()
                }
                maskPaint.shader = null
                canvas.restore()
            }
        } else {
            val mainCy = center - (if (dualNow) subPx * 0.62f else 0f)
            label(
                canvas, lyric, activeInset, mainCy, room, mainPx, Color.WHITE,
                progress = progress, main = true, ageMs = age,
                clipTop = clipTop, clipBottom = clipBottom, drawEdgeMask = true
            )
            if (dualNow) {
                label(
                    canvas, translation, activeInset, center + mainPx * 0.62f, room, subPx, muted,
                    progress = progress, main = false, ageMs = age,
                    clipTop = clipTop, clipBottom = clipBottom, drawEdgeMask = true
                )
            }
        }

        if (fraction > .87f) {
            label(canvas, metadata, 24f, 15f, w - 48f, 12f, accent, ageMs = age, clipTop = 4f, clipBottom = 26f)
            val ratio = if (durationMs > 0) (position / durationMs).coerceIn(0.0, 1.0).toFloat() else 0f
            ink.style = Paint.Style.FILL
            ink.alpha = 255
            ink.color = 0x35FFFFFF
            canvas.drawRoundRect(24f, progressBarY, w - 24f, progressBarY + 3f, 1.5f, 1.5f, ink)
            ink.color = accent
            canvas.drawRoundRect(24f, progressBarY, 24f + (w - 48f) * ratio, progressBarY + 3f, 1.5f, 1.5f, ink)
            if (fraction >= .96f) drawControls(canvas, w, controlsY)
        }
        canvas.restore()
    }
}
