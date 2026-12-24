package com.limbuslyric.android.overlay

import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.max
import kotlin.math.pow
import kotlin.math.roundToLong
import kotlin.math.sin
import kotlin.random.Random

data class GlyphEntrancePose(
    val alpha: Float,
    val dx: Float = 0f,
    val dy: Float = 0f,
    val scale: Float = 1f,
    val showCaret: Boolean = false
)

data class BlockExitPose(
    val alpha: Float,
    val dx: Float = 0f,
    val dy: Float = 0f,
    val scale: Float = 1f,
    val rotDeg: Float = 0f,
    val scatterRadiusPx: Float = 0f
)

data class GlyphExitPose(
    val alpha: Float,
    val dx: Float = 0f,
    val dy: Float = 0f,
    val scale: Float = 1f,
    val rotDeg: Float = 0f,
    val ghostAlpha: Float = 0f,
    val ghostDx: Float = 0f,
    val ghostDy: Float = 0f,
    val ghostScaleX: Float = 1f,
    val ghostScaleY: Float = 1f,
    val ghostRotDeg: Float = 0f
)

object LyricMotionEngine {
    private val entrancePool = listOf(
        EntranceStyle.SMART,
        EntranceStyle.SOFT,
        EntranceStyle.TYPEWRITER,
        EntranceStyle.RISE,
        EntranceStyle.SLIDE,
        EntranceStyle.BOUNCE,
        EntranceStyle.TOKEN
    )

    private val exitPool = listOf(
        ExitStyle.FADE,
        ExitStyle.PER_CHAR,
        ExitStyle.WIPE_LTR,
        ExitStyle.WIPE_RTL,
        ExitStyle.SHRINK,
        ExitStyle.HOP_DROP,
        ExitStyle.SOFT_DRIFT,
        ExitStyle.BLUR_DECAY
    )

    private fun mixSeed(seed: Int, salt: Int): Int {
        var x = seed xor salt
        x = (x xor (x ushr 16)) * 0x45D9F3B
        x = (x xor (x ushr 16)) * 0x45D9F3B
        return x xor (x ushr 16)
    }

    private fun unitHash(seed: Int, salt: Int): Float =
        (mixSeed(seed, salt) and 0x00FFFFFF).toFloat() / 0x00FFFFFF.toFloat()

    fun quadOut(p: Float): Float {
        val x = p.coerceIn(0f, 1f)
        val inv = 1f - x
        return 1f - inv * inv
    }

    fun smoothstep(p: Float): Float {
        val x = p.coerceIn(0f, 1f)
        return x * x * (3f - 2f * x)
    }

    fun resolveEntrance(style: EntranceStyle, seed: Int): EntranceStyle {
        if (style != EntranceStyle.RANDOM) return style
        val idx = (mixSeed(seed, 0x2E1A51) and 0x7FFFFFFF) % entrancePool.size
        return entrancePool[idx]
    }

    fun resolveExit(style: ExitStyle, seed: Int): ExitStyle {
        if (style != ExitStyle.RANDOM) return style
        val idx = (mixSeed(seed, 0x5E7B3D) and 0x7FFFFFFF) % exitPool.size
        return exitPool[idx]
    }

    fun shuffleRanks(count: Int, seed: Int): FloatArray {
        if (count <= 0) return FloatArray(0)
        if (count == 1) return floatArrayOf(0f)
        val indices = IntArray(count) { it }
        val rng = Random(mixSeed(seed, 0x6A09E667))
        for (i in count - 1 downTo 1) {
            val j = rng.nextInt(i + 1)
            val tmp = indices[i]
            indices[i] = indices[j]
            indices[j] = tmp
        }
        val ranks = FloatArray(count)
        val denom = (count - 1).toFloat()
        for (pos in 0 until count) {
            ranks[indices[pos]] = pos / denom
        }
        return ranks
    }

    fun attackDurationMs(style: EntranceStyle): Long = when (style) {
        EntranceStyle.TYPEWRITER -> 75L
        EntranceStyle.SOFT -> 240L
        EntranceStyle.SMART -> 220L
        EntranceStyle.RISE, EntranceStyle.SLIDE -> 240L
        EntranceStyle.BOUNCE -> 280L
        EntranceStyle.TOKEN -> 220L
        EntranceStyle.RANDOM -> 220L
    }

    fun glyphDelayMs(style: EntranceStyle, glyphIndex: Int, staggerMs: Int): Long {
        val idx = glyphIndex.coerceAtLeast(0)
        return when (style) {
            EntranceStyle.TOKEN -> 0L
            EntranceStyle.TYPEWRITER -> idx * staggerMs.coerceIn(28, 120).toLong()
            else -> idx * staggerMs.coerceIn(0, 120).toLong()
        }
    }

    fun sampleEntrance(
        style: EntranceStyle,
        elapsedMs: Long,
        attackMs: Long,
        density: Float,
        isSub: Boolean,
        isLeadingTyping: Boolean
    ): GlyphEntrancePose {
        val p = (elapsedMs.toFloat() / attackMs.coerceAtLeast(1L).toFloat()).coerceIn(0f, 1f)
        if (isSub) {
            val e = if (style == EntranceStyle.SMART || style == EntranceStyle.RANDOM) {
                smoothstep(p)
            } else {
                quadOut(p)
            }
            return GlyphEntrancePose(alpha = e, dx = 0f, dy = 0f, scale = 1f, showCaret = false)
        }
        return when (style) {
            EntranceStyle.SMART, EntranceStyle.RANDOM -> {
                val e = smoothstep(p)
                GlyphEntrancePose(
                    alpha = 0.24f + 0.76f * e,
                    dx = 0f,
                    dy = (1f - e) * 6f * density,
                    scale = 0.86f + 0.14f * e,
                    showCaret = false
                )
            }
            EntranceStyle.SOFT -> {
                val e = quadOut(p)
                GlyphEntrancePose(
                    alpha = 0.18f + 0.82f * e,
                    dx = 0f,
                    dy = 0f,
                    scale = 1f,
                    showCaret = false
                )
            }
            EntranceStyle.TYPEWRITER -> {
                val e = quadOut(p)
                GlyphEntrancePose(
                    alpha = 0.35f + 0.65f * e,
                    dx = 0f,
                    dy = 0f,
                    scale = 0.96f + 0.04f * e,
                    showCaret = isLeadingTyping && p < 0.95f
                )
            }
            EntranceStyle.RISE -> {
                val e = quadOut(p)
                GlyphEntrancePose(
                    alpha = 0.20f + 0.80f * e,
                    dx = 0f,
                    dy = 13f * density * (1f - e),
                    scale = 1f,
                    showCaret = false
                )
            }
            EntranceStyle.SLIDE -> {
                val e = quadOut(p)
                GlyphEntrancePose(
                    alpha = 0.20f + 0.80f * e,
                    dx = -15f * density * (1f - e),
                    dy = 0f,
                    scale = 1f,
                    showCaret = false
                )
            }
            EntranceStyle.BOUNCE -> {
                val e = quadOut(p)
                val inv = 1f - p
                val wave = sin(PI * p).toFloat() * inv
                GlyphEntrancePose(
                    alpha = 0.20f + 0.80f * e,
                    dx = 0f,
                    dy = (11f * inv * inv - 5f * wave) * density,
                    scale = 0.92f + 0.08f * e + 0.05f * wave,
                    showCaret = false
                )
            }
            EntranceStyle.TOKEN -> {
                val e = quadOut(p)
                GlyphEntrancePose(
                    alpha = e,
                    dx = 0f,
                    dy = (1f - e) * 4f * density,
                    scale = 0.96f + 0.04f * e,
                    showCaret = false
                )
            }
        }
    }

    fun isPerGlyphExit(style: ExitStyle): Boolean =
        style == ExitStyle.PER_CHAR || style == ExitStyle.WIPE_LTR || style == ExitStyle.WIPE_RTL

    fun effectiveExitDurationMs(style: ExitStyle, baseFadeMs: Int): Long = when (style) {
        ExitStyle.INSTANT -> 0L
        ExitStyle.SHRINK -> (baseFadeMs * 0.76f).roundToLong().coerceIn(240L, 1600L)
        ExitStyle.HOP_DROP -> (baseFadeMs * 1.45f).roundToLong().coerceIn(480L, 2800L)
        ExitStyle.BLUR_DECAY -> (baseFadeMs * 1.35f).roundToLong().coerceIn(480L, 2800L)
        else -> baseFadeMs.coerceAtLeast(120).toLong()
    }

    fun maxVisibleExitMs(style: ExitStyle, baseFadeMs: Int): Int = when (style) {
        ExitStyle.INSTANT -> 0
        ExitStyle.RANDOM -> exitPool.maxOf { effectiveExitDurationMs(it, baseFadeMs) }.toInt()
        else -> effectiveExitDurationMs(style, baseFadeMs).toInt()
    }

    fun sampleBlockExit(
        style: ExitStyle,
        rawP: Float,
        flavorPct: Int,
        seed: Int,
        density: Float
    ): BlockExitPose {
        val p = rawP.coerceIn(0f, 1f)
        val raw = flavorPct.coerceIn(0, 100) / 100f
        val f = if (raw > 0f) raw.pow(0.72f) else 0f
        val e = smoothstep(p)
        return when (style) {
            ExitStyle.INSTANT -> BlockExitPose(alpha = 0f)
            ExitStyle.FADE -> BlockExitPose(
                alpha = 1f - e,
                dy = -42f * density * raw * quadOut(p)
            )
            ExitStyle.SHRINK -> {
                val baseScale = 1f - 0.16f * e
                val scale = if (raw > 0f && p < 0.34f) {
                    val s = sin(PI * (p / 0.34f)).toFloat()
                    baseScale * (1f + 0.055f * raw * s) * (1f + 0.070f * f * s)
                } else {
                    baseScale
                }
                BlockExitPose(
                    alpha = 1f - e,
                    dy = 5f * density * e,
                    scale = scale
                )
            }
            ExitStyle.HOP_DROP -> {
                val fadeP = ((p - 0.16f) / 0.84f).coerceIn(0f, 1f)
                val alpha = 1f - smoothstep(fadeP)
                val up = (18f + 14f * raw + 18f * f) * density
                val drop = (36f + 24f * raw + 34f * f) * density
                val dy = if (p <= 0.30f) {
                    -up * sin((p / 0.30f) * (PI / 2.0)).toFloat()
                } else {
                    val q = (p - 0.30f) / 0.70f
                    -up * (1f - q) + drop * q * q
                }
                val sign = if ((seed and 1) == 0) 1f else -1f
                val rotAmp = 3.5f * f + if (raw > 0.55f) 3.0f * ((raw - 0.55f) / 0.45f) else 0f
                val rotDeg = sign * rotAmp * sin(PI * p).toFloat()
                BlockExitPose(
                    alpha = alpha,
                    dy = dy,
                    rotDeg = rotDeg
                )
            }
            ExitStyle.SOFT_DRIFT -> BlockExitPose(
                alpha = 1f - e,
                dy = (7f * e + 28f * raw * p.pow(2.25f) + 38f * f * p.pow(1.80f)) * density,
                scale = 1f - 0.018f * e
            )
            ExitStyle.BLUR_DECAY -> BlockExitPose(
                alpha = 1f - e,
                scale = (1f + 0.035f * raw * e) * (1f + 0.060f * f * e),
                scatterRadiusPx = (3.5f + 7.5f * f) * density * p.pow(1.15f)
            )
            else -> BlockExitPose(alpha = 1f - e)
        }
    }

    fun sampleGlyphExit(
        style: ExitStyle,
        rawP: Float,
        flavorPct: Int,
        order: Float,
        geomX: Float,
        glyphSeed: Int,
        density: Float
    ): GlyphExitPose {
        val p = rawP.coerceIn(0f, 1f)
        val raw = flavorPct.coerceIn(0, 100) / 100f
        val f = if (raw > 0f) raw.pow(0.72f) else 0f
        return when (style) {
            ExitStyle.PER_CHAR -> {
                val ord = order.coerceIn(0f, 1f)
                if (raw <= 0f) {
                    val start = ord * 0.58f
                    val lp = ((p - start) / 0.42f).coerceIn(0f, 1f)
                    val ease = smoothstep(lp)
                    val scale = 1f - 0.07f * ease
                    GlyphExitPose(
                        alpha = 1f - ease,
                        dx = 0f,
                        dy = 3f * density * ease,
                        scale = scale,
                        rotDeg = 0f,
                        ghostAlpha = 0f,
                        ghostScaleX = scale,
                        ghostScaleY = scale
                    )
                } else {
                    val jitter = (unitHash(glyphSeed, 17) - 0.5f) * 0.32f * f
                    val window = max(0.27f, 0.42f - 0.12f * f)
                    val orderSpan = 0.58f - 0.08f * f
                    val start = (ord * orderSpan + jitter).coerceIn(0f, 1f - window)
                    val lp = ((p - start) / window).coerceIn(0f, 1f)
                    val ease = smoothstep(lp)
                    val theta = unitHash(glyphSeed, 29) * (2.0 * PI).toFloat()
                    val drift = (10f + 28f * f) * f * ease.pow(1.12f) * density
                    val dx = cos(theta) * drift
                    val dy = (3f + 2f * f) * density * ease + sin(theta) * drift * 0.86f
                    val scale = 1f - (0.07f + 0.10f * f) * ease
                    val rotDeg = (unitHash(glyphSeed, 43) - 0.5f) * 2f * 7.5f * f * ease
                    val ghostAlpha = if (lp <= 0f || lp >= 1f) 0f
                        else (0.10f * f * sin(PI * lp).toFloat()).coerceAtLeast(0f)
                    val ghostDx = -cos(theta) * (4.5f + 8.5f * f) * density
                    val ghostDy = -sin(theta) * (3.5f + 6.0f * f) * density
                    GlyphExitPose(
                        alpha = 1f - ease,
                        dx = dx,
                        dy = dy,
                        scale = scale,
                        rotDeg = rotDeg,
                        ghostAlpha = ghostAlpha,
                        ghostDx = ghostDx,
                        ghostDy = ghostDy,
                        ghostScaleX = scale * 1.012f,
                        ghostScaleY = scale * 1.012f,
                        ghostRotDeg = rotDeg * 0.45f
                    )
                }
            }
            ExitStyle.WIPE_LTR, ExitStyle.WIPE_RTL -> {
                val g = geomX.coerceIn(0f, 1f)
                val wipeOrder = if (style == ExitStyle.WIPE_LTR) g else 1f - g
                val direction = if (style == ExitStyle.WIPE_LTR) 1f else -1f
                if (raw <= 0f) {
                    val start = wipeOrder * 0.56f
                    val lp = ((p - start) / 0.44f).coerceIn(0f, 1f)
                    val ease = smoothstep(lp)
                    val scale = 1f - 0.035f * ease
                    GlyphExitPose(
                        alpha = 1f - ease,
                        dx = 7f * density * direction * ease,
                        dy = 0f,
                        scale = scale,
                        rotDeg = 0f,
                        ghostAlpha = 0f,
                        ghostScaleX = scale,
                        ghostScaleY = scale
                    )
                } else {
                    val startSpan = 0.60f - 0.04f * f
                    val fadeSpan = 0.40f + 0.04f * f
                    val start = wipeOrder * startSpan
                    val lp = ((p - start) / fadeSpan.coerceAtLeast(0.10f)).coerceIn(0f, 1f)
                    val ease = smoothstep(lp)
                    val dx = direction * (6f + 1f * f) * density * ease.pow(1.20f)
                    val scale = 1f - (0.035f - 0.023f * f) * ease
                    val envelope = if (lp <= 0f || lp >= 1f) 0f
                        else sin(PI * lp).toFloat().coerceAtLeast(0f).pow(1.8f)
                    val ghostAlpha = 0.085f * f * envelope
                    val ghostDx = -direction * (3f + 6f * f) * density
                    GlyphExitPose(
                        alpha = 1f - ease,
                        dx = dx,
                        dy = 0f,
                        scale = scale,
                        rotDeg = 0f,
                        ghostAlpha = ghostAlpha,
                        ghostDx = ghostDx,
                        ghostDy = 0f,
                        ghostScaleX = scale * (1f + 0.028f * f),
                        ghostScaleY = scale,
                        ghostRotDeg = 0f
                    )
                }
            }
            else -> GlyphExitPose(alpha = 1f - smoothstep(p))
        }
    }
}
