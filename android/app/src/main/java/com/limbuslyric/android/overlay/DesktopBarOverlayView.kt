package com.limbuslyric.android.overlay

import android.animation.ValueAnimator
import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Path
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.text.TextPaint
import android.text.TextUtils
import android.util.TypedValue
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.ViewConfiguration
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.view.animation.LinearInterpolator
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.TextView
import com.limbuslyric.android.lyrics.LyricLine
import java.text.BreakIterator
import kotlin.math.abs
import kotlin.math.ceil
import kotlin.math.floor
import kotlin.math.pow
import kotlin.math.roundToInt

internal fun desktopBarLines(
    lines: List<LyricLine>, index: Int, style: LyricStyle, title: String, artist: String
): Pair<String, String> {
    fun primary(line: LyricLine) = if (style.display == Display.TRANSLATION)
        line.translation.ifBlank { line.text } else line.text
    val current = lines.getOrNull(index)
    if (current == null) return title to if (style.desktopBarDualLine) artist else ""
    val main = primary(current)
    val second = when {
        !style.desktopBarDualLine -> ""
        style.display == Display.BOTH && current.translation.isNotBlank() && current.translation != main ->
            current.translation
        else -> lines.getOrNull(index + 1)?.let(::primary).orEmpty()
    }
    return main to second
}

internal enum class DesktopBarTransitionKind {
    NONE,
    REVEAL,
    PROMOTE,
    CROSS_SLIDE
}

internal data class DesktopBarMotionSample(
    val outMainAlpha: Float,
    val outMainOffset: Float,
    val outMainScale: Float,
    val outSecondAlpha: Float,
    val outSecondOffset: Float,
    val outSecondScale: Float,
    val inMainAlpha: Float,
    val inMainProgress: Float,
    val inMainOffset: Float,
    val inMainScale: Float,
    val inSecondAlpha: Float,
    val inSecondOffset: Float,
    val inSecondScale: Float,
    val outMainOffsetX: Float = 0f,
    val outSecondOffsetX: Float = 0f,
    val inMainOffsetX: Float = 0f,
    val inSecondOffsetX: Float = 0f,
    val inMainRevealFraction: Float = 1f
)

internal object DesktopBarMotion {
    const val REVEAL_MS = 280L
    const val PROMOTE_MS = 420L
    const val CROSS_SLIDE_MS = 380L

    private val stylePool = listOf(
        DesktopBarMotionStyle.GLIDE,
        DesktopBarMotionStyle.TYPEWRITER,
        DesktopBarMotionStyle.BOUNCE,
        DesktopBarMotionStyle.SLIDE,
        DesktopBarMotionStyle.FADE
    )

    fun resolveStyle(style: DesktopBarMotionStyle, seedText: String): DesktopBarMotionStyle {
        if (style != DesktopBarMotionStyle.RANDOM) return style
        var h = seedText.hashCode() xor 0x3C6EF372
        h = (h xor (h ushr 16)) * 0x45D9F3B
        h = (h xor (h ushr 16)) * 0x45D9F3B
        h = h xor (h ushr 16)
        return stylePool[(h and 0x7FFFFFFF) % stylePool.size]
    }

    fun classify(
        oldMain: String, oldSecond: String,
        newMain: String, newSecond: String,
        reset: Boolean
    ): DesktopBarTransitionKind = when {
        newMain.isEmpty() && newSecond.isEmpty() -> DesktopBarTransitionKind.NONE
        oldMain == newMain && oldSecond == newSecond -> DesktopBarTransitionKind.NONE
        reset || (oldMain.isEmpty() && oldSecond.isEmpty()) -> DesktopBarTransitionKind.REVEAL
        oldSecond.isNotEmpty() && newMain == oldSecond && newMain != oldMain -> DesktopBarTransitionKind.PROMOTE
        else -> DesktopBarTransitionKind.CROSS_SLIDE
    }

    fun durationFor(
        kind: DesktopBarTransitionKind,
        style: DesktopBarMotionStyle = DesktopBarMotionStyle.GLIDE,
        mainLength: Int = 12
    ): Long {
        if (kind == DesktopBarTransitionKind.NONE) return 0L
        return when (style) {
            DesktopBarMotionStyle.TYPEWRITER ->
                (mainLength.coerceIn(4, 24) * 34L + 160L).coerceIn(300L, 980L)
            DesktopBarMotionStyle.BOUNCE -> when (kind) {
                DesktopBarTransitionKind.PROMOTE -> 440L
                DesktopBarTransitionKind.CROSS_SLIDE -> 400L
                DesktopBarTransitionKind.REVEAL -> 300L
                DesktopBarTransitionKind.NONE -> 0L
            }
            DesktopBarMotionStyle.SLIDE -> when (kind) {
                DesktopBarTransitionKind.PROMOTE -> 380L
                DesktopBarTransitionKind.CROSS_SLIDE -> 360L
                DesktopBarTransitionKind.REVEAL -> 280L
                DesktopBarTransitionKind.NONE -> 0L
            }
            DesktopBarMotionStyle.FADE -> when (kind) {
                DesktopBarTransitionKind.PROMOTE -> 320L
                DesktopBarTransitionKind.CROSS_SLIDE -> 320L
                DesktopBarTransitionKind.REVEAL -> 260L
                DesktopBarTransitionKind.NONE -> 0L
            }
            DesktopBarMotionStyle.GLIDE, DesktopBarMotionStyle.RANDOM -> when (kind) {
                DesktopBarTransitionKind.REVEAL -> REVEAL_MS
                DesktopBarTransitionKind.PROMOTE -> PROMOTE_MS
                DesktopBarTransitionKind.CROSS_SLIDE -> CROSS_SLIDE_MS
                DesktopBarTransitionKind.NONE -> 0L
            }
        }
    }

    // Smooth deceleration curve closely matching cubic-bezier(0.22, 1, 0.36, 1).
    fun easeOutQuart(t: Float): Float {
        val x = t.coerceIn(0f, 1f)
        return 1f - (1f - x).pow(4)
    }

    fun easeOutCubic(t: Float): Float {
        val x = t.coerceIn(0f, 1f)
        return 1f - (1f - x).pow(3)
    }

    fun easeInOutSine(t: Float): Float {
        val x = t.coerceIn(0f, 1f)
        return 0.5f * (1f - kotlin.math.cos(x * Math.PI).toFloat())
    }

    fun easeOutBack(t: Float, overshoot: Float = 1.45f): Float {
        val x = t.coerceIn(0f, 1f) - 1f
        return 1f + (overshoot + 1f) * x * x * x + overshoot * x * x
    }

    fun blendColor(fromColor: Int, toColor: Int, fraction: Float): Int {
        val t = fraction.coerceIn(0f, 1f)
        val a1 = (fromColor ushr 24) and 0xFF
        val r1 = (fromColor ushr 16) and 0xFF
        val g1 = (fromColor ushr 8) and 0xFF
        val b1 = fromColor and 0xFF
        val a2 = (toColor ushr 24) and 0xFF
        val r2 = (toColor ushr 16) and 0xFF
        val g2 = (toColor ushr 8) and 0xFF
        val b2 = toColor and 0xFF
        return ((a1 + ((a2 - a1) * t).roundToInt()) shl 24) or
            ((r1 + ((r2 - r1) * t).roundToInt()) shl 16) or
            ((g1 + ((g2 - g1) * t).roundToInt()) shl 8) or
            (b1 + ((b2 - b1) * t).roundToInt())
    }

    fun sample(
        kind: DesktopBarTransitionKind,
        rawT: Float,
        travelPx: Float,
        style: DesktopBarMotionStyle = DesktopBarMotionStyle.GLIDE,
        slidePx: Float = travelPx * 1.6f
    ): DesktopBarMotionSample {
        val t = rawT.coerceIn(0f, 1f)
        if (kind == DesktopBarTransitionKind.NONE) {
            return DesktopBarMotionSample(
                outMainAlpha = 0f, outMainOffset = 0f, outMainScale = 1f,
                outSecondAlpha = 0f, outSecondOffset = 0f, outSecondScale = 1f,
                inMainAlpha = 1f, inMainProgress = 1f, inMainOffset = 0f, inMainScale = 1f,
                inSecondAlpha = 1f, inSecondOffset = 0f, inSecondScale = 1f
            )
        }
        return when (style) {
            DesktopBarMotionStyle.TYPEWRITER -> sampleTypewriter(kind, t, travelPx)
            DesktopBarMotionStyle.BOUNCE -> sampleBounce(kind, t, travelPx)
            DesktopBarMotionStyle.SLIDE -> sampleSlide(kind, t, slidePx)
            DesktopBarMotionStyle.FADE -> sampleFade(kind, t)
            DesktopBarMotionStyle.GLIDE, DesktopBarMotionStyle.RANDOM -> sampleGlide(kind, t, travelPx)
        }
    }

    private fun sampleGlide(kind: DesktopBarTransitionKind, t: Float, travelPx: Float): DesktopBarMotionSample =
        when (kind) {
            DesktopBarTransitionKind.NONE -> DesktopBarMotionSample(
                outMainAlpha = 0f, outMainOffset = 0f, outMainScale = 1f,
                outSecondAlpha = 0f, outSecondOffset = 0f, outSecondScale = 1f,
                inMainAlpha = 1f, inMainProgress = 1f, inMainOffset = 0f, inMainScale = 1f,
                inSecondAlpha = 1f, inSecondOffset = 0f, inSecondScale = 1f
            )
            DesktopBarTransitionKind.REVEAL -> {
                val pMain = easeOutCubic(t)
                val pSec = easeOutCubic(((t - 0.12f) / 0.88f).coerceIn(0f, 1f))
                DesktopBarMotionSample(
                    outMainAlpha = 0f, outMainOffset = 0f, outMainScale = 1f,
                    outSecondAlpha = 0f, outSecondOffset = 0f, outSecondScale = 1f,
                    inMainAlpha = pMain,
                    inMainProgress = 1f,
                    inMainOffset = (1f - pMain) * travelPx * 0.42f,
                    inMainScale = 0.965f + 0.035f * pMain,
                    inSecondAlpha = pSec,
                    inSecondOffset = (1f - pSec) * travelPx * 0.48f,
                    inSecondScale = 0.97f + 0.03f * pSec
                )
            }
            DesktopBarTransitionKind.PROMOTE -> {
                // Outgoing upper line gently floats up and dissolves early to leave clean headroom.
                val outPhase = (t / 0.62f).coerceIn(0f, 1f)
                val outMove = easeOutCubic(outPhase)
                val outAlpha = 1f - easeInOutSine(outPhase)
                // Promoted line glides seamlessly from lowerY -> upperY while scaling and tinting.
                val promo = easeOutQuart(t)
                // New preview line rises gently from below after a subtle beat.
                val secPhase = ((t - 0.16f) / 0.84f).coerceIn(0f, 1f)
                val secEase = easeOutCubic(secPhase)
                DesktopBarMotionSample(
                    outMainAlpha = outAlpha,
                    outMainOffset = -outMove * travelPx * 0.72f,
                    outMainScale = 1f - 0.06f * outMove,
                    outSecondAlpha = 0f,
                    outSecondOffset = 0f,
                    outSecondScale = 1f,
                    inMainAlpha = 1f,
                    inMainProgress = promo,
                    inMainOffset = 0f,
                    inMainScale = 1f,
                    inSecondAlpha = secEase,
                    inSecondOffset = (1f - secEase) * travelPx * 0.68f,
                    inSecondScale = 0.94f + 0.06f * secEase
                )
            }
            DesktopBarTransitionKind.CROSS_SLIDE -> {
                val outPhase = (t / 0.56f).coerceIn(0f, 1f)
                val outMove = easeOutCubic(outPhase)
                val outAlpha = 1f - easeInOutSine(outPhase)
                val inMainPhase = ((t - 0.08f) / 0.84f).coerceIn(0f, 1f)
                val inMainEase = easeOutQuart(inMainPhase)
                val inSecPhase = ((t - 0.18f) / 0.82f).coerceIn(0f, 1f)
                val inSecEase = easeOutQuart(inSecPhase)
                DesktopBarMotionSample(
                    outMainAlpha = outAlpha,
                    outMainOffset = -outMove * travelPx * 0.62f,
                    outMainScale = 1f - 0.05f * outMove,
                    outSecondAlpha = outAlpha * 0.9f,
                    outSecondOffset = -outMove * travelPx * 0.52f,
                    outSecondScale = 1f - 0.04f * outMove,
                    inMainAlpha = easeOutCubic(inMainPhase),
                    inMainProgress = 1f,
                    inMainOffset = (1f - inMainEase) * travelPx * 0.62f,
                    inMainScale = 0.955f + 0.045f * inMainEase,
                    inSecondAlpha = easeOutCubic(inSecPhase),
                    inSecondOffset = (1f - inSecEase) * travelPx * 0.68f,
                    inSecondScale = 0.955f + 0.045f * inSecEase
                )
            }
        }

    private fun sampleTypewriter(kind: DesktopBarTransitionKind, t: Float, travelPx: Float): DesktopBarMotionSample {
        val hasOutgoing = kind != DesktopBarTransitionKind.REVEAL
        val outPhase = (t / 0.28f).coerceIn(0f, 1f)
        val outAlpha = if (hasOutgoing) 1f - easeInOutSine(outPhase) else 0f
        val outOffset = if (hasOutgoing) -easeOutCubic(outPhase) * travelPx * 0.16f else 0f
        val typeStart = if (hasOutgoing) 0.10f else 0f
        val reveal = ((t - typeStart) / (1f - typeStart)).coerceIn(0f, 1f)
        val inMainAlpha = if (!hasOutgoing) 1f else easeOutCubic(((t - 0.06f) / 0.14f).coerceIn(0f, 1f))
        val secPhase = ((t - 0.28f) / 0.64f).coerceIn(0f, 1f)
        val secEase = easeOutCubic(secPhase)
        return DesktopBarMotionSample(
            outMainAlpha = outAlpha,
            outMainOffset = outOffset,
            outMainScale = 1f,
            outSecondAlpha = if (hasOutgoing) outAlpha * 0.85f else 0f,
            outSecondOffset = 0f,
            outSecondScale = 1f,
            inMainAlpha = inMainAlpha,
            inMainProgress = 1f,
            inMainOffset = 0f,
            inMainScale = 1f,
            inSecondAlpha = secEase,
            inSecondOffset = (1f - secEase) * travelPx * 0.20f,
            inSecondScale = 0.98f + 0.02f * secEase,
            inMainRevealFraction = reveal
        )
    }

    private fun sampleBounce(kind: DesktopBarTransitionKind, t: Float, travelPx: Float): DesktopBarMotionSample =
        when (kind) {
            DesktopBarTransitionKind.REVEAL -> {
                val pMain = easeOutBack(t, 1.35f)
                val secPhase = ((t - 0.12f) / 0.88f).coerceIn(0f, 1f)
                val pSec = easeOutBack(secPhase, 1.20f)
                DesktopBarMotionSample(
                    outMainAlpha = 0f, outMainOffset = 0f, outMainScale = 1f,
                    outSecondAlpha = 0f, outSecondOffset = 0f, outSecondScale = 1f,
                    inMainAlpha = easeOutCubic(t),
                    inMainProgress = 1f,
                    inMainOffset = (1f - pMain) * travelPx * 0.48f,
                    inMainScale = (0.94f + 0.06f * pMain).coerceAtLeast(0.85f),
                    inSecondAlpha = easeOutCubic(secPhase),
                    inSecondOffset = (1f - pSec) * travelPx * 0.52f,
                    inSecondScale = (0.95f + 0.05f * pSec).coerceAtLeast(0.85f)
                )
            }
            DesktopBarTransitionKind.PROMOTE -> {
                val outPhase = (t / 0.56f).coerceIn(0f, 1f)
                val outMove = easeOutCubic(outPhase)
                val outAlpha = 1f - easeInOutSine(outPhase)
                val promo = easeOutBack(t, 1.45f)
                val secPhase = ((t - 0.16f) / 0.84f).coerceIn(0f, 1f)
                val secSpring = easeOutBack(secPhase, 1.25f)
                DesktopBarMotionSample(
                    outMainAlpha = outAlpha,
                    outMainOffset = -outMove * travelPx * 0.72f,
                    outMainScale = 1f - 0.06f * outMove,
                    outSecondAlpha = 0f,
                    outSecondOffset = 0f,
                    outSecondScale = 1f,
                    inMainAlpha = 1f,
                    inMainProgress = promo,
                    inMainOffset = 0f,
                    inMainScale = 1f,
                    inSecondAlpha = easeOutCubic(secPhase),
                    inSecondOffset = (1f - secSpring) * travelPx * 0.68f,
                    inSecondScale = (0.94f + 0.06f * secSpring).coerceAtLeast(0.85f)
                )
            }
            else -> {
                val outPhase = (t / 0.54f).coerceIn(0f, 1f)
                val outMove = easeOutCubic(outPhase)
                val outAlpha = 1f - easeInOutSine(outPhase)
                val inMainPhase = ((t - 0.08f) / 0.86f).coerceIn(0f, 1f)
                val inMainSpring = easeOutBack(inMainPhase, 1.40f)
                val inSecPhase = ((t - 0.18f) / 0.82f).coerceIn(0f, 1f)
                val inSecSpring = easeOutBack(inSecPhase, 1.25f)
                DesktopBarMotionSample(
                    outMainAlpha = outAlpha,
                    outMainOffset = -outMove * travelPx * 0.62f,
                    outMainScale = 1f - 0.05f * outMove,
                    outSecondAlpha = outAlpha * 0.9f,
                    outSecondOffset = -outMove * travelPx * 0.52f,
                    outSecondScale = 1f - 0.04f * outMove,
                    inMainAlpha = easeOutCubic(inMainPhase),
                    inMainProgress = 1f,
                    inMainOffset = (1f - inMainSpring) * travelPx * 0.64f,
                    inMainScale = (0.94f + 0.06f * inMainSpring).coerceAtLeast(0.85f),
                    inSecondAlpha = easeOutCubic(inSecPhase),
                    inSecondOffset = (1f - inSecSpring) * travelPx * 0.68f,
                    inSecondScale = (0.95f + 0.05f * inSecSpring).coerceAtLeast(0.85f)
                )
            }
        }

    private fun sampleSlide(kind: DesktopBarTransitionKind, t: Float, slidePx: Float): DesktopBarMotionSample {
        if (kind == DesktopBarTransitionKind.REVEAL) {
            val inMainEase = easeOutQuart(t)
            val inSecPhase = ((t - 0.12f) / 0.88f).coerceIn(0f, 1f)
            val inSecEase = easeOutQuart(inSecPhase)
            return DesktopBarMotionSample(
                outMainAlpha = 0f, outMainOffset = 0f, outMainScale = 1f,
                outSecondAlpha = 0f, outSecondOffset = 0f, outSecondScale = 1f,
                inMainAlpha = easeOutCubic(t),
                inMainProgress = 1f,
                inMainOffset = 0f,
                inMainScale = 0.98f + 0.02f * inMainEase,
                inSecondAlpha = easeOutCubic(inSecPhase),
                inSecondOffset = 0f,
                inSecondScale = 0.98f + 0.02f * inSecEase,
                inMainOffsetX = (1f - inMainEase) * slidePx,
                inSecondOffsetX = (1f - inSecEase) * slidePx * 0.85f
            )
        }
        val outPhase = (t / 0.56f).coerceIn(0f, 1f)
        val outEase = easeOutCubic(outPhase)
        val outAlpha = 1f - easeInOutSine(outPhase)
        val inMainPhase = ((t - 0.08f) / 0.86f).coerceIn(0f, 1f)
        val inMainEase = easeOutQuart(inMainPhase)
        val inSecPhase = ((t - 0.16f) / 0.84f).coerceIn(0f, 1f)
        val inSecEase = easeOutQuart(inSecPhase)
        return DesktopBarMotionSample(
            outMainAlpha = outAlpha,
            outMainOffset = 0f,
            outMainScale = 1f - 0.03f * outEase,
            outSecondAlpha = outAlpha * 0.9f,
            outSecondOffset = 0f,
            outSecondScale = 1f - 0.03f * outEase,
            inMainAlpha = easeOutCubic(inMainPhase),
            inMainProgress = 1f,
            inMainOffset = 0f,
            inMainScale = 0.98f + 0.02f * inMainEase,
            inSecondAlpha = easeOutCubic(inSecPhase),
            inSecondOffset = 0f,
            inSecondScale = 0.98f + 0.02f * inSecEase,
            outMainOffsetX = -outEase * slidePx,
            outSecondOffsetX = -outEase * slidePx * 0.85f,
            inMainOffsetX = (1f - inMainEase) * slidePx,
            inSecondOffsetX = (1f - inSecEase) * slidePx * 0.85f
        )
    }

    private fun sampleFade(kind: DesktopBarTransitionKind, t: Float): DesktopBarMotionSample {
        if (kind == DesktopBarTransitionKind.REVEAL) {
            return DesktopBarMotionSample(
                outMainAlpha = 0f, outMainOffset = 0f, outMainScale = 1f,
                outSecondAlpha = 0f, outSecondOffset = 0f, outSecondScale = 1f,
                inMainAlpha = easeInOutSine(t),
                inMainProgress = 1f,
                inMainOffset = 0f,
                inMainScale = 1f,
                inSecondAlpha = easeInOutSine(((t - 0.10f) / 0.90f).coerceIn(0f, 1f)),
                inSecondOffset = 0f,
                inSecondScale = 1f
            )
        }
        val outAlpha = 1f - easeInOutSine((t / 0.58f).coerceIn(0f, 1f))
        val inMainAlpha = easeInOutSine(((t - 0.14f) / 0.86f).coerceIn(0f, 1f))
        val inSecAlpha = easeInOutSine(((t - 0.22f) / 0.78f).coerceIn(0f, 1f))
        return DesktopBarMotionSample(
            outMainAlpha = outAlpha, outMainOffset = 0f, outMainScale = 1f,
            outSecondAlpha = outAlpha, outSecondOffset = 0f, outSecondScale = 1f,
            inMainAlpha = inMainAlpha, inMainProgress = 1f, inMainOffset = 0f, inMainScale = 1f,
            inSecondAlpha = inSecAlpha, inSecondOffset = 0f, inSecondScale = 1f
        )
    }
}

internal class DesktopBarOverlayView(
    context: Context,
    previous: () -> Unit, toggle: () -> Unit, next: () -> Unit,
    settings: () -> Unit, lock: () -> Unit, close: () -> Unit,
    private val drag: (deltaPx: Float, finished: Boolean) -> Unit
) : FrameLayout(context) {
    private fun dp(value: Int) = (value * resources.displayMetrics.density).roundToInt()
    private val glass = GradientDrawable().apply {
        setColor(0xB816171C.toInt())
        setStroke(dp(1), 0x28FFFFFF)
        cornerRadius = dp(16).toFloat()
    }
    private val column = LinearLayout(context).apply { orientation = LinearLayout.VERTICAL }
    private val controls = LinearLayout(context).apply {
        orientation = LinearLayout.VERTICAL
        setPadding(dp(6), dp(4), dp(6), 0)
    }
    private val header = LinearLayout(context).apply { gravity = Gravity.CENTER_VERTICAL }
    private val media = LinearLayout(context).apply { gravity = Gravity.CENTER }
    private val title = caption(13, Color.WHITE).apply { typeface = Typeface.DEFAULT_BOLD }
    private val artist = caption(11, 0xFFD3D3DC.toInt())
    private val lyrics = Lyrics(context)
    private val play = Control(context, Symbol.PLAY, "播放", toggle)
    private var stacked = false
    private var locked = false
    private val slop = ViewConfiguration.get(context).scaledTouchSlop
    private var lastY = 0f
    private var dragging = false
    private var hidingLocked = false

    private fun caption(sp: Int, tint: Int) = TextView(context).apply {
        setTextColor(tint)
        textSize = sp.toFloat()
        setSingleLine()
        ellipsize = TextUtils.TruncateAt.END
        includeFontPadding = false
    }

    init {
        addView(column, LayoutParams(MATCH_PARENT, WRAP_CONTENT))
        column.addView(controls, MATCH_PARENT, WRAP_CONTENT)
        column.addView(lyrics, MATCH_PARENT, WRAP_CONTENT)
        header.addView(caption(23, 0xFFFFA49D.toInt()).apply {
            text = "♪"
            gravity = Gravity.CENTER
        }, dp(26), dp(40))
        header.addView(LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            addView(title, MATCH_PARENT, WRAP_CONTENT)
            addView(artist, MATCH_PARENT, WRAP_CONTENT)
        }, LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f))
        media.addView(Control(context, Symbol.PREVIOUS, "上一首", previous), dp(40), dp(40))
        media.addView(play, dp(40), dp(40))
        media.addView(Control(context, Symbol.NEXT, "下一首", next), dp(40), dp(40))
        header.addView(media, WRAP_CONTENT, WRAP_CONTENT)
        header.addView(Control(context, Symbol.SETTINGS, "打开提词器设置", settings), dp(40), dp(40))
        header.addView(Control(context, Symbol.LOCK, "锁定桌面歌词", lock), dp(40), dp(40))
        header.addView(Control(context, Symbol.CLOSE, "停止悬浮提词", close), dp(40), dp(40))
        controls.addView(header, MATCH_PARENT, WRAP_CONTENT)
        background = glass
    }

    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        val compact = MeasureSpec.getSize(widthMeasureSpec) < dp(360)
        if (stacked != compact) {
            stacked = compact
            if (compact) {
                header.removeView(media)
                controls.addView(media, MATCH_PARENT, WRAP_CONTENT)
            } else {
                controls.removeView(media)
                header.addView(media, 2, LinearLayout.LayoutParams(WRAP_CONTENT, WRAP_CONTENT))
            }
        }
        super.onMeasure(widthMeasureSpec, heightMeasureSpec)
    }

    override fun onDetachedFromWindow() {
        animate().cancel()
        lyrics.stopAnimation()
        super.onDetachedFromWindow()
    }

    fun render(
        song: String, singer: String, playing: Boolean, lines: List<LyricLine>, index: Int,
        style: LyricStyle, face: Typeface, reset: Boolean = false
    ) {
        if (locked != style.desktopBarLocked) {
            locked = style.desktopBarLocked
            dragging = false
            background = if (locked) null else glass
            controls.visibility = if (locked) GONE else VISIBLE
        }
        if (locked && (!playing || index !in lines.indices)) {
            if (visibility == VISIBLE && !hidingLocked) {
                hidingLocked = true
                animate().cancel()
                animate().alpha(0f).setDuration(220L).withEndAction {
                    hidingLocked = false
                    visibility = INVISIBLE
                    alpha = 1f
                    lyrics.clear()
                }.start()
            } else if (visibility != VISIBLE) {
                lyrics.clear()
            }
            return
        }
        if (hidingLocked || visibility != VISIBLE) {
            hidingLocked = false
            animate().cancel()
            val wasHidden = visibility != VISIBLE
            visibility = VISIBLE
            if (locked && wasHidden) {
                alpha = 0f
                animate().alpha(1f).setDuration(240L).start()
            } else {
                alpha = 1f
            }
        }
        val name = song.ifBlank { "等待音乐播放" }
        if (!locked) {
            if (title.text.toString() != name) title.text = name
            if (artist.text.toString() != singer) artist.text = singer
            play.showPlayback(playing)
        }
        val (main, secondary) = desktopBarLines(lines, index, style, name, singer)
        val isBilingualSecond = style.desktopBarDualLine && style.display == Display.BOTH &&
            lines.getOrNull(index)?.let { it.translation.isNotBlank() && it.translation != main } == true
        lyrics.bind(main, secondary, face, style, reset = reset, bilingualSecond = isBilingualSecond)
    }

    // Clickable children handle their own gestures. Only the remaining surface drags.
    override fun onTouchEvent(event: MotionEvent): Boolean {
        if (locked) return false
        when (event.actionMasked) {
            MotionEvent.ACTION_DOWN -> {
                lastY = event.rawY
                dragging = false
            }
            MotionEvent.ACTION_MOVE -> {
                if (event.pointerCount > 1) return true
                val delta = event.rawY - lastY
                if (dragging || abs(delta) > slop) {
                    dragging = true
                    lastY = event.rawY
                    drag(delta, false)
                }
            }
            MotionEvent.ACTION_POINTER_UP -> {
                if (event.pointerCount == 2) lastY = event.getY(1 - event.actionIndex) + event.rawY - event.y
            }
            MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                if (dragging) drag(0f, true)
                dragging = false
            }
        }
        return true
    }

    private enum class Symbol { PREVIOUS, PLAY, PAUSE, NEXT, SETTINGS, LOCK, CLOSE }

    private class Control(context: Context, private var symbol: Symbol, label: String, action: () -> Unit) : View(context) {
        private val ink = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            strokeCap = Paint.Cap.ROUND
            strokeJoin = Paint.Join.ROUND
            strokeWidth = 2f
        }
        private val triangle = Path().apply {
            moveTo(6f, 4f); lineTo(19f, 12f); lineTo(6f, 20f); close()
        }

        init {
            contentDescription = label
            setOnClickListener { action() }
        }

        fun showPlayback(playing: Boolean) {
            val next = if (playing) Symbol.PAUSE else Symbol.PLAY
            if (next == symbol) return
            symbol = next
            contentDescription = if (playing) "暂停" else "播放"
            invalidate()
        }

        override fun drawableStateChanged() {
            super.drawableStateChanged()
            invalidate()
        }

        override fun onDraw(canvas: Canvas) = with(canvas) {
            val factor = minOf(this@Control.width, this@Control.height) / 40f
            save()
            scale(factor, factor)
            ink.style = Paint.Style.FILL
            val primary = symbol == Symbol.PLAY || symbol == Symbol.PAUSE
            if (primary || isPressed) {
                ink.color = if (isPressed) 0x55FFFFFF else 0x38EF6B6B
                drawCircle(20f, 20f, 17f, ink)
            }
            translate(8f, 8f)
            ink.color = if (primary) 0xFFFFA59F.toInt() else Color.WHITE
            when (symbol) {
                Symbol.PLAY -> drawPath(triangle, ink)
                Symbol.PAUSE -> {
                    drawRoundRect(6f, 4f, 10f, 20f, 1f, 1f, ink)
                    drawRoundRect(14f, 4f, 18f, 20f, 1f, 1f, ink)
                }
                Symbol.PREVIOUS, Symbol.NEXT -> {
                    if (symbol == Symbol.PREVIOUS) scale(-1f, 1f, 12f, 12f)
                    translate(-2f, 0f)
                    drawPath(triangle, ink)
                    drawRoundRect(19f, 4f, 22f, 20f, 1f, 1f, ink)
                }
                Symbol.SETTINGS -> {
                    ink.style = Paint.Style.STROKE
                    drawCircle(12f, 12f, 3f, ink)
                    drawCircle(12f, 12f, 7f, ink)
                    ink.strokeWidth = 3f
                    repeat(8) {
                        drawLine(12f, 4f, 12f, 2.5f, ink)
                        rotate(45f, 12f, 12f)
                    }
                    ink.strokeWidth = 2f
                }
                Symbol.LOCK -> {
                    ink.style = Paint.Style.STROKE
                    drawRoundRect(5f, 10f, 19f, 21f, 2f, 2f, ink)
                    drawArc(8f, 3f, 16f, 16f, 180f, 180f, false, ink)
                    drawLine(12f, 14f, 12f, 17f, ink)
                }
                Symbol.CLOSE -> {
                    drawLine(5f, 5f, 19f, 19f, ink)
                    drawLine(5f, 19f, 19f, 5f, ink)
                }
            }
            restore()
        }
    }

    private data class FittedLine(
        val text: String,
        val scaleX: Float,
        val textSizePx: Float,
        val graphemes: List<String> = emptyList(),
        val totalWidth: Float = 0f
    )

    private class Lyrics(context: Context) : View(context) {
        private val density = resources.displayMetrics.density
        private val paint = TextPaint(Paint.ANTI_ALIAS_FLAG or Paint.SUBPIXEL_TEXT_FLAG).apply {
            textAlign = Paint.Align.CENTER
        }
        private var main = ""
        private var secondary = ""
        private var prevMain = ""
        private var prevSecondary = ""
        private var sizeSp = 20
        private var dualLine = true
        private var bilingualSecond = false
        private var highlightColor = 0xFFEF6B6B.toInt()
        private var motionStyle = DesktopBarMotionStyle.GLIDE
        private var activeStyle = DesktopBarMotionStyle.GLIDE
        private var face: Typeface = Typeface.DEFAULT
        private var upperFace: Typeface = Typeface.DEFAULT_BOLD
        private var lowerFace: Typeface = Typeface.DEFAULT

        private var upperY = 0f
        private var lowerY = 0f
        private var upperSizePx = 0f
        private var lowerSizePx = 0f
        private var availableWidth = 1f

        private var fittedMain = FittedLine("", 1f, 0f)
        private var fittedSecond = FittedLine("", 1f, 0f)
        private var fittedPrevMain = FittedLine("", 1f, 0f)
        private var fittedPrevSecond = FittedLine("", 1f, 0f)

        private var transition = DesktopBarTransitionKind.NONE
        private var progress = 1f
        private var animator: ValueAnimator? = null

        private fun secondaryColor(): Int = if (bilingualSecond) 0xF0F4F4F8.toInt() else 0xDCEBEBF2.toInt()

        private fun splitGraphemes(value: String): List<String> {
            if (value.isEmpty()) return emptyList()
            val iterator = BreakIterator.getCharacterInstance()
            iterator.setText(value)
            val result = ArrayList<String>(value.length)
            var start = iterator.first()
            var end = iterator.next()
            while (end != BreakIterator.DONE) {
                result.add(value.substring(start, end))
                start = end
                end = iterator.next()
            }
            return result
        }

        fun stopAnimation() {
            animator?.cancel()
            animator = null
            transition = DesktopBarTransitionKind.NONE
            progress = 1f
            prevMain = ""
            prevSecondary = ""
            fittedPrevMain = FittedLine("", 1f, 0f)
            fittedPrevSecond = FittedLine("", 1f, 0f)
        }

        fun clear() {
            stopAnimation()
            main = ""
            secondary = ""
            fittedMain = FittedLine("", 1f, 0f)
            fittedSecond = FittedLine("", 1f, 0f)
            contentDescription = null
            invalidate()
        }

        fun bind(
            first: String, second: String, font: Typeface, style: LyricStyle,
            reset: Boolean = false, bilingualSecond: Boolean = false
        ) {
            val size = style.desktopBarFontSp.coerceIn(14, 34)
            val dual = style.desktopBarDualLine
            val textChanged = main != first || secondary != second
            val styleChanged = face != font || sizeSp != size || dualLine != dual ||
                highlightColor != style.desktopBarHighlightColor || this.bilingualSecond != bilingualSecond ||
                motionStyle != style.desktopBarMotion
            if (!textChanged && !styleChanged) return

            val oldMain = main
            val oldSecond = secondary
            val layoutDirty = sizeSp != size || dualLine != dual || face != font

            face = font
            upperFace = Typeface.create(font, Typeface.BOLD)
            lowerFace = font
            sizeSp = size
            dualLine = dual
            this.bilingualSecond = bilingualSecond
            highlightColor = style.desktopBarHighlightColor
            motionStyle = style.desktopBarMotion
            main = first
            secondary = second
            contentDescription = if (second.isEmpty()) first else "$first\n$second"

            if (textChanged) {
                val kind = DesktopBarMotion.classify(oldMain, oldSecond, first, second, reset)
                if (kind != DesktopBarTransitionKind.NONE) {
                    prevMain = oldMain
                    prevSecondary = oldSecond
                    transition = kind
                    activeStyle = DesktopBarMotion.resolveStyle(motionStyle, "$first|$second")
                    val mainLen = splitGraphemes(first).size
                    startTransition(DesktopBarMotion.durationFor(kind, activeStyle, mainLen))
                } else {
                    stopAnimation()
                }
            }

            if (width > 0 && !layoutDirty) {
                refitAll()
                invalidate()
            } else {
                requestLayout()
                invalidate()
            }
        }

        private fun startTransition(durationMs: Long) {
            animator?.cancel()
            progress = 0f
            animator = ValueAnimator.ofFloat(0f, 1f).apply {
                duration = durationMs
                interpolator = LinearInterpolator()
                addUpdateListener { anim ->
                    progress = anim.animatedValue as Float
                    if (progress >= 1f) {
                        transition = DesktopBarTransitionKind.NONE
                        prevMain = ""
                        prevSecondary = ""
                        fittedPrevMain = FittedLine("", 1f, 0f)
                        fittedPrevSecond = FittedLine("", 1f, 0f)
                    }
                    invalidate()
                }
                start()
            }
        }

        private fun fit(value: String, tf: Typeface, sizePx: Float, available: Float): FittedLine {
            if (value.isEmpty()) return FittedLine("", 1f, sizePx)
            paint.typeface = tf
            paint.textSize = sizePx
            paint.textScaleX = 1f
            val measured = paint.measureText(value)
            if (measured <= available) {
                return FittedLine(value, 1f, sizePx, splitGraphemes(value), measured)
            }
            val scaleX = (available / measured).coerceAtLeast(0.78f)
            paint.textScaleX = scaleX
            val ellipsized = TextUtils.ellipsize(value, paint, available, TextUtils.TruncateAt.END).toString()
            val finalWidth = paint.measureText(ellipsized)
            return FittedLine(ellipsized, scaleX, sizePx, splitGraphemes(ellipsized), finalWidth)
        }

        private fun refitAll() {
            fittedMain = fit(main, upperFace, upperSizePx, availableWidth)
            fittedSecond = if (dualLine) fit(secondary, lowerFace, lowerSizePx, availableWidth) else FittedLine("", 1f, lowerSizePx)
            fittedPrevMain = fit(prevMain, upperFace, upperSizePx, availableWidth)
            fittedPrevSecond = if (dualLine) fit(prevSecondary, lowerFace, lowerSizePx, availableWidth) else FittedLine("", 1f, lowerSizePx)
        }

        override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
            val width = MeasureSpec.getSize(widthMeasureSpec)
            availableWidth = (width - 24 * density).coerceAtLeast(1f)
            upperSizePx = TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_SP, sizeSp.toFloat(), resources.displayMetrics)
            lowerSizePx = TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_SP, maxOf(12f, sizeSp * 0.74f), resources.displayMetrics)

            paint.typeface = upperFace
            paint.textSize = upperSizePx
            paint.textScaleX = 1f
            val firstMetrics = paint.fontMetrics
            // Extra vertical headroom allows silky upward/downward glide without edge clipping.
            upperY = 12 * density - firstMetrics.ascent
            var bottom = upperY + firstMetrics.descent

            if (dualLine) {
                paint.typeface = lowerFace
                paint.textSize = lowerSizePx
                val secondMetrics = paint.fontMetrics
                lowerY = bottom + 5 * density - secondMetrics.ascent
                bottom = lowerY + secondMetrics.descent
            } else {
                lowerY = bottom
            }

            refitAll()
            setMeasuredDimension(width, resolveSize(ceil(bottom + 14 * density).toInt(), heightMeasureSpec))
        }

        private fun drawGlyphLine(
            canvas: Canvas,
            fitted: FittedLine,
            tf: Typeface,
            y: Float,
            fillColor: Int,
            alpha: Float,
            scale: Float,
            anchorBaseline: Boolean = false,
            offsetX: Float = 0f
        ) {
            if (fitted.text.isEmpty() || alpha <= 0.01f) return
            val clampedAlpha = alpha.coerceIn(0f, 1f)
            val cx = width / 2f + offsetX
            val layerNeeded = clampedAlpha < 0.995f
            val saveCount = if (layerNeeded) {
                canvas.saveLayerAlpha(0f, 0f, width.toFloat(), height.toFloat(), (clampedAlpha * 255f).roundToInt())
            } else {
                canvas.save()
            }
            if (abs(scale - 1f) > 0.001f) {
                val pivotY = if (anchorBaseline) y else (y - fitted.textSizePx * 0.32f)
                canvas.scale(scale, scale, cx, pivotY)
            }
            paint.typeface = tf
            paint.textSize = fitted.textSizePx
            paint.textScaleX = fitted.scaleX
            paint.style = Paint.Style.STROKE
            paint.strokeJoin = Paint.Join.ROUND
            paint.strokeWidth = maxOf(2.4f * density, fitted.textSizePx * 0.12f)
            paint.color = 0xEC101015.toInt()
            val shadowAlpha = (0xCA * clampedAlpha).roundToInt().coerceIn(0, 255)
            paint.setShadowLayer(3f * density, 0f, 1.5f * density, (shadowAlpha shl 24))
            canvas.drawText(fitted.text, cx, y, paint)
            paint.clearShadowLayer()
            paint.style = Paint.Style.FILL
            paint.color = fillColor
            canvas.drawText(fitted.text, cx, y, paint)
            canvas.restoreToCount(saveCount)
        }

        private fun drawTypewriterLine(
            canvas: Canvas,
            fitted: FittedLine,
            tf: Typeface,
            y: Float,
            fillColor: Int,
            alpha: Float,
            revealFraction: Float
        ) {
            if (fitted.graphemes.isEmpty() || alpha <= 0.01f || revealFraction <= 0.001f) return
            val clampedAlpha = alpha.coerceIn(0f, 1f)
            val n = fitted.graphemes.size
            val exact = revealFraction.coerceIn(0f, 1f) * n
            val fullCount = floor(exact).toInt().coerceIn(0, n)
            val leadingFrac = (exact - fullCount).coerceIn(0f, 1f)

            paint.typeface = tf
            paint.textSize = fitted.textSizePx
            paint.textScaleX = fitted.scaleX
            paint.textAlign = Paint.Align.LEFT
            val startX = width / 2f - fitted.totalWidth / 2f

            fun drawSlice(slice: String, drawX: Float, sliceAlpha: Float) {
                if (slice.isEmpty() || sliceAlpha <= 0.01f) return
                val a = sliceAlpha.coerceIn(0f, 1f)
                val save = if (a < 0.995f) {
                    canvas.saveLayerAlpha(0f, 0f, width.toFloat(), height.toFloat(), (a * 255f).roundToInt())
                } else {
                    canvas.save()
                }
                paint.style = Paint.Style.STROKE
                paint.strokeJoin = Paint.Join.ROUND
                paint.strokeWidth = maxOf(2.4f * density, fitted.textSizePx * 0.12f)
                paint.color = 0xEC101015.toInt()
                val shadowAlpha = (0xCA * a).roundToInt().coerceIn(0, 255)
                paint.setShadowLayer(3f * density, 0f, 1.5f * density, shadowAlpha shl 24)
                canvas.drawText(slice, drawX, y, paint)
                paint.clearShadowLayer()
                paint.style = Paint.Style.FILL
                paint.color = fillColor
                canvas.drawText(slice, drawX, y, paint)
                canvas.restoreToCount(save)
            }

            try {
                val stableText = if (fullCount > 0) fitted.graphemes.subList(0, fullCount).joinToString("") else ""
                val stableWidth = if (stableText.isEmpty()) 0f else paint.measureText(stableText)
                if (stableText.isNotEmpty()) {
                    drawSlice(stableText, startX, clampedAlpha)
                }
                var caretX = startX + stableWidth
                if (fullCount < n && leadingFrac > 0.001f) {
                    val leadChar = fitted.graphemes[fullCount]
                    val leadAlpha = clampedAlpha * (0.25f + 0.75f * leadingFrac)
                    drawSlice(leadChar, startX + stableWidth, leadAlpha)
                    caretX = startX + paint.measureText(stableText + leadChar)
                }
                if (revealFraction < 0.99f) {
                    val caretW = maxOf(2.0f * density, fitted.textSizePx * 0.08f)
                    val caretTop = y - fitted.textSizePx * 0.82f
                    val caretBottom = y + fitted.textSizePx * 0.14f
                    val drawCaretX = (caretX + 2f * density).coerceAtMost(width - caretW - 4f * density)
                    paint.clearShadowLayer()
                    paint.style = Paint.Style.FILL
                    paint.color = fillColor
                    paint.alpha = (clampedAlpha * 240f).roundToInt().coerceIn(0, 255)
                    canvas.drawRoundRect(
                        drawCaretX, caretTop, drawCaretX + caretW, caretBottom,
                        caretW * 0.5f, caretW * 0.5f, paint
                    )
                }
            } finally {
                paint.textAlign = Paint.Align.CENTER
                paint.alpha = 255
            }
        }

        override fun onDraw(canvas: Canvas) {
            val secColor = secondaryColor()
            if (transition == DesktopBarTransitionKind.NONE || progress >= 1f) {
                drawGlyphLine(canvas, fittedMain, upperFace, upperY, highlightColor, 1f, 1f)
                if (dualLine) drawGlyphLine(canvas, fittedSecond, lowerFace, lowerY, secColor, 1f, 1f)
                return
            }

            val travel = if (dualLine && lowerY > upperY) (lowerY - upperY) else (upperSizePx * 1.1f).coerceAtLeast(20f * density)
            val slidePx = minOf(availableWidth * 0.28f, 64f * density).coerceAtLeast(24f * density)
            val s = DesktopBarMotion.sample(transition, progress, travel, activeStyle, slidePx)

            when (activeStyle) {
                DesktopBarMotionStyle.TYPEWRITER -> {
                    drawGlyphLine(
                        canvas, fittedPrevMain, upperFace,
                        upperY + s.outMainOffset, highlightColor,
                        s.outMainAlpha, s.outMainScale
                    )
                    if (dualLine) {
                        drawGlyphLine(
                            canvas, fittedPrevSecond, lowerFace,
                            lowerY + s.outSecondOffset, secColor,
                            s.outSecondAlpha, s.outSecondScale
                        )
                    }
                    drawTypewriterLine(
                        canvas, fittedMain, upperFace,
                        upperY + s.inMainOffset, highlightColor,
                        s.inMainAlpha, s.inMainRevealFraction
                    )
                    if (dualLine) {
                        drawGlyphLine(
                            canvas, fittedSecond, lowerFace,
                            lowerY + s.inSecondOffset, secColor,
                            s.inSecondAlpha, s.inSecondScale
                        )
                    }
                }
                DesktopBarMotionStyle.SLIDE, DesktopBarMotionStyle.FADE -> {
                    drawGlyphLine(
                        canvas, fittedPrevMain, upperFace,
                        upperY + s.outMainOffset, highlightColor,
                        s.outMainAlpha, s.outMainScale,
                        offsetX = s.outMainOffsetX
                    )
                    if (dualLine) {
                        drawGlyphLine(
                            canvas, fittedPrevSecond, lowerFace,
                            lowerY + s.outSecondOffset, secColor,
                            s.outSecondAlpha, s.outSecondScale,
                            offsetX = s.outSecondOffsetX
                        )
                    }
                    drawGlyphLine(
                        canvas, fittedMain, upperFace,
                        upperY + s.inMainOffset, highlightColor,
                        s.inMainAlpha, s.inMainScale,
                        offsetX = s.inMainOffsetX
                    )
                    if (dualLine) {
                        drawGlyphLine(
                            canvas, fittedSecond, lowerFace,
                            lowerY + s.inSecondOffset, secColor,
                            s.inSecondAlpha, s.inSecondScale,
                            offsetX = s.inSecondOffsetX
                        )
                    }
                }
                DesktopBarMotionStyle.GLIDE, DesktopBarMotionStyle.BOUNCE, DesktopBarMotionStyle.RANDOM -> {
                    when (transition) {
                        DesktopBarTransitionKind.PROMOTE -> {
                            // 1. Outgoing upper line glides up and dissolves cleanly.
                            drawGlyphLine(
                                canvas, fittedPrevMain, upperFace,
                                upperY + s.outMainOffset, highlightColor,
                                s.outMainAlpha, s.outMainScale,
                                offsetX = s.outMainOffsetX
                            )
                            // 2. Promoted line glides smoothly from lowerY -> upperY while scaling up & tinting.
                            val p = s.inMainProgress
                            val promoY = lowerY + (upperY - lowerY) * p
                            val baseRatio = if (upperSizePx > 0f) (lowerSizePx / upperSizePx).coerceIn(0.6f, 1f) else 0.74f
                            val promoScale = (baseRatio + (1f - baseRatio) * p).coerceAtLeast(0.5f)
                            val promoColor = DesktopBarMotion.blendColor(
                                secColor, highlightColor, DesktopBarMotion.easeOutCubic(p.coerceIn(0f, 1f))
                            )
                            drawGlyphLine(
                                canvas, fittedMain, upperFace,
                                promoY, promoColor,
                                s.inMainAlpha, promoScale,
                                anchorBaseline = true,
                                offsetX = s.inMainOffsetX
                            )
                            // 3. New next-line preview glides gently in from below.
                            if (dualLine) {
                                drawGlyphLine(
                                    canvas, fittedSecond, lowerFace,
                                    lowerY + s.inSecondOffset, secColor,
                                    s.inSecondAlpha, s.inSecondScale,
                                    offsetX = s.inSecondOffsetX
                                )
                            }
                        }
                        DesktopBarTransitionKind.CROSS_SLIDE -> {
                            drawGlyphLine(
                                canvas, fittedPrevMain, upperFace,
                                upperY + s.outMainOffset, highlightColor,
                                s.outMainAlpha, s.outMainScale,
                                offsetX = s.outMainOffsetX
                            )
                            if (dualLine) {
                                drawGlyphLine(
                                    canvas, fittedPrevSecond, lowerFace,
                                    lowerY + s.outSecondOffset, secColor,
                                    s.outSecondAlpha, s.outSecondScale,
                                    offsetX = s.outSecondOffsetX
                                )
                            }
                            drawGlyphLine(
                                canvas, fittedMain, upperFace,
                                upperY + s.inMainOffset, highlightColor,
                                s.inMainAlpha, s.inMainScale,
                                offsetX = s.inMainOffsetX
                            )
                            if (dualLine) {
                                drawGlyphLine(
                                    canvas, fittedSecond, lowerFace,
                                    lowerY + s.inSecondOffset, secColor,
                                    s.inSecondAlpha, s.inSecondScale,
                                    offsetX = s.inSecondOffsetX
                                )
                            }
                        }
                        DesktopBarTransitionKind.REVEAL -> {
                            drawGlyphLine(
                                canvas, fittedMain, upperFace,
                                upperY + s.inMainOffset, highlightColor,
                                s.inMainAlpha, s.inMainScale,
                                offsetX = s.inMainOffsetX
                            )
                            if (dualLine) {
                                drawGlyphLine(
                                    canvas, fittedSecond, lowerFace,
                                    lowerY + s.inSecondOffset, secColor,
                                    s.inSecondAlpha, s.inSecondScale,
                                    offsetX = s.inSecondOffsetX
                                )
                            }
                        }
                        DesktopBarTransitionKind.NONE -> Unit
                    }
                }
            }
        }
    }
}
