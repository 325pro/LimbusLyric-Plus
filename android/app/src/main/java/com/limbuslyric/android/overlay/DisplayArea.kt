package com.limbuslyric.android.overlay

import kotlin.math.nextDown
import kotlin.math.nextUp
import kotlin.math.roundToInt

enum class DisplayAreaAnchor(val label: String, val shortLabel: String) {
    TOP("顶部区域", "顶部"),
    CENTER("居中区域", "居中"),
    BOTTOM("底部区域", "底部"),
    CUSTOM("自定义范围", "自定义")
}

data class NormalizedArea(
    val left: Float,
    val top: Float,
    val right: Float,
    val bottom: Float
) {
    val width: Float get() = (right - left).coerceAtLeast(0f)
    val height: Float get() = (bottom - top).coerceAtLeast(0f)
}

data class PixelBounds(
    val left: Float,
    val top: Float,
    val right: Float,
    val bottom: Float
) {
    val width: Float get() = (right - left).coerceAtLeast(0f)
    val height: Float get() = (bottom - top).coerceAtLeast(0f)
    val isEmpty: Boolean get() = width <= 0f || height <= 0f
}

data class DisplayAreaPreset(
    val percent: Int,
    val label: String,
    val shortLabel: String
)

object DisplayAreaMath {
    const val MIN_PERCENT = 20
    const val MAX_PERCENT = 100
    const val MIN_HEIGHT_FRAC = 0.20f
    const val MIN_WIDTH_FRAC = 0.30f

    val PRESETS = listOf(
        DisplayAreaPreset(25, "1/4 屏", "25%"),
        DisplayAreaPreset(50, "半屏", "50%"),
        DisplayAreaPreset(75, "3/4 屏", "75%"),
        DisplayAreaPreset(100, "全屏", "100%")
    )

    private fun enforceSpan(lo: Float, hi: Float, minSpan: Float): Pair<Float, Float> {
        val span = minSpan.coerceIn(0f, 1f)
        var a = lo.coerceIn(0f, 1f)
        var b = hi.coerceIn(0f, 1f)
        if (b - a < span) {
            val center = (a + b) * 0.5f
            a = (center - span * 0.5f).coerceIn(0f, 1f - span)
            b = (a + span).coerceAtMost(1f)
            if (b - a < span) {
                if (b < 1f) b = b.nextUp().coerceAtMost(1f)
                if (b - a < span && a > 0f) a = a.nextDown().coerceAtLeast(0f)
            }
        }
        return a.coerceIn(0f, 1f) to b.coerceIn(0f, 1f)
    }

    fun sanitizeCustom(left: Float, top: Float, right: Float, bottom: Float): NormalizedArea {
        val rawLeft = left.takeIf { it.isFinite() }?.coerceIn(0f, 1f) ?: 0f
        val rawRight = right.takeIf { it.isFinite() }?.coerceIn(0f, 1f) ?: 1f
        val rawTop = top.takeIf { it.isFinite() }?.coerceIn(0f, 1f) ?: 0f
        val rawBottom = bottom.takeIf { it.isFinite() }?.coerceIn(0f, 1f) ?: 1f

        val (l, r) = enforceSpan(minOf(rawLeft, rawRight), maxOf(rawLeft, rawRight), MIN_WIDTH_FRAC)
        val (t, b) = enforceSpan(minOf(rawTop, rawBottom), maxOf(rawTop, rawBottom), MIN_HEIGHT_FRAC)
        return NormalizedArea(l, t, r, b)
    }

    fun resolveNormalized(style: LyricStyle): NormalizedArea {
        if (style.displayAreaAnchor == DisplayAreaAnchor.CUSTOM) {
            return sanitizeCustom(
                style.displayAreaLeft,
                style.displayAreaTop,
                style.displayAreaRight,
                style.displayAreaBottom
            )
        }
        val frac = style.displayAreaPercent.coerceIn(MIN_PERCENT, MAX_PERCENT) / 100f
        return when (style.displayAreaAnchor) {
            DisplayAreaAnchor.TOP -> NormalizedArea(0f, 0f, 1f, frac)
            DisplayAreaAnchor.CENTER -> {
                val pad = (1f - frac) / 2f
                NormalizedArea(0f, pad, 1f, 1f - pad)
            }
            DisplayAreaAnchor.BOTTOM -> NormalizedArea(0f, 1f - frac, 1f, 1f)
            DisplayAreaAnchor.CUSTOM -> sanitizeCustom(
                style.displayAreaLeft,
                style.displayAreaTop,
                style.displayAreaRight,
                style.displayAreaBottom
            )
        }
    }

    fun computePixelBounds(
        safeLeft: Float,
        safeTop: Float,
        safeRight: Float,
        safeBottom: Float,
        style: LyricStyle
    ): PixelBounds {
        if (!safeLeft.isFinite() || !safeTop.isFinite() ||
            !safeRight.isFinite() || !safeBottom.isFinite()
        ) {
            return PixelBounds(0f, 0f, 0f, 0f)
        }
        if (safeRight <= safeLeft || safeBottom <= safeTop) {
            return PixelBounds(safeLeft, safeTop, safeLeft, safeTop)
        }
        val norm = resolveNormalized(style)
        val w = safeRight - safeLeft
        val h = safeBottom - safeTop
        return PixelBounds(
            left = safeLeft + norm.left * w,
            top = safeTop + norm.top * h,
            right = safeLeft + norm.right * w,
            bottom = safeTop + norm.bottom * h
        )
    }

    fun shortBadge(style: LyricStyle): String {
        if (style.displayAreaAnchor == DisplayAreaAnchor.CUSTOM) {
            val n = resolveNormalized(style)
            return if (n.left > 0.005f || n.right < 0.995f) {
                val wPct = ((n.right - n.left) * 100f).roundToInt()
                val hPct = ((n.bottom - n.top) * 100f).roundToInt()
                "自定义 ${wPct}%×${hPct}%"
            } else {
                val tPct = (n.top * 100f).roundToInt()
                val bPct = (n.bottom * 100f).roundToInt()
                "自定义 ${tPct}%–${bPct}%"
            }
        }
        val pct = style.displayAreaPercent.coerceIn(MIN_PERCENT, MAX_PERCENT)
        return if (pct >= 100) {
            "全屏 100%"
        } else {
            "${style.displayAreaAnchor.shortLabel} ${pct}%"
        }
    }

    fun friendlyTitle(style: LyricStyle): String {
        if (style.displayAreaAnchor == DisplayAreaAnchor.CUSTOM) {
            return "自定义范围"
        }
        val pct = style.displayAreaPercent.coerceIn(MIN_PERCENT, MAX_PERCENT)
        if (pct >= 100) return "全屏 100%"
        val anchor = style.displayAreaAnchor.shortLabel
        return when (pct) {
            25 -> "$anchor 1/4 屏 (25%)"
            50 -> "${anchor}半屏 (50%)"
            75 -> "$anchor 3/4 屏 (75%)"
            else -> "$anchor ${pct}%"
        }
    }

    fun summary(style: LyricStyle): String {
        val n = resolveNormalized(style)
        val l = (n.left * 100f).roundToInt()
        val r = (n.right * 100f).roundToInt()
        val t = (n.top * 100f).roundToInt()
        val b = (n.bottom * 100f).roundToInt()
        return "${friendlyTitle(style)} · 纵向 ${t}%–${b}% · 横向 ${l}%–${r}%"
    }
}
