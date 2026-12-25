package com.limbuslyric.android.overlay

import kotlin.math.*
import kotlin.random.Random

enum class SizeMode { RELATIVE, ABSOLUTE }
enum class Pattern { UNIFORM, WAVE, CENTER, EDGES }
enum class Palette { WARM, COOL, ALL, FIXED }
enum class Display { BOTH, ORIGINAL, TRANSLATION }
enum class OverlayMode { TELEPROMPTER, DESKTOP_BAR, DYNAMIC_ISLAND }

enum class EntranceStyle(val label: String, val hint: String) {
    SMART("智能平滑", "推荐 · 柔润丝滑逐字浮现"),
    SOFT("柔和淡入", "全字原地柔光渐显"),
    TYPEWRITER("打字机", "清脆逐字敲击显现"),
    RISE("轻轻上浮", "从下方轻盈浮起"),
    SLIDE("侧滑淡入", "从左侧流畅滑入"),
    BOUNCE("轻弹入场", "轻跃回落更有律动"),
    TOKEN("整句齐出", "不拆分 · 整行同步浮现"),
    RANDOM("随机入场", "每句自动轮换入场风格")
}

enum class ExitStyle(val label: String, val hint: String, val flavorLabel: String) {
    FADE("整行淡出", "经典舒缓原地或微升淡出", "上升距离"),
    PER_CHAR("逐字消失", "错落飘散柔化消隐", "离散度"),
    WIPE_LTR("从左到右", "字形自左向右波浪渐隐", "拖尾"),
    WIPE_RTL("从右到左", "字形自右向左波浪渐隐", "拖尾"),
    SHRINK("快速收缩", "利落收拢淡出", "蓄力"),
    HOP_DROP("轻跃下坠", "上抛弧线轻盈下坠", "弹性"),
    SOFT_DRIFT("柔和下沉", "重力舒缓下沉淡出", "重力感"),
    BLUR_DECAY("渐进失焦", "景深光学扩散消隐", "景深扩散"),
    INSTANT("直接消失", "零拖影瞬间切换", ""),
    RANDOM("随机退场", "每句自动轮换退场风格", "风味强度")
}

enum class DesktopBarMotionStyle(val label: String, val hint: String) {
    GLIDE("丝滑上推", "推荐 · 下一句无缝接力上浮"),
    TYPEWRITER("打字机", "主句逐字清脆敲击显现"),
    BOUNCE("轻弹跃动", "微弹接力 · 律动更鲜明"),
    SLIDE("侧滑切换", "从右侧优雅滑入接替"),
    FADE("柔光淡入", "极简原地交叉淡化"),
    RANDOM("随机风格", "每句自动变换转场风格")
}

enum class IslandMotionStyle(val label: String, val hint: String) {
    FLUID("灵动上浮", "推荐 · 苹果风上下接力柔淡"),
    DISSOLVE("柔光淡融", "原地呼吸交叉溶隐"),
    SLIDE("清风横滑", "左右柔和滑动切句"),
    SPRING("果冻弹跃", "轻盈微弹灵动切换")
}

enum class LyricSource(val label: String) {
    NETEASE("网易云音乐"), QQ("QQ音乐"), KUGOU("酷狗音乐"), LRCLIB("LRCLIB");

    companion object {
        fun normalize(priority: List<LyricSource>): List<LyricSource> =
            (priority + entries).distinct()
    }
}

fun adjustedOffset(current: Int, delta: Int): Int =
    (current.toLong() + delta).coerceIn(-10_000L, 10_000L).toInt()

data class LyricStyle(
    val baseFontSizeSp: Int = 30,
    val lineRandomEnabled: Boolean = false,
    val lineMode: SizeMode = SizeMode.RELATIVE,
    val lineDelta: Int = 20,
    val lineMin: Int = 24,
    val lineMax: Int = 40,
    val charRandomEnabled: Boolean = true,
    val charMode: SizeMode = SizeMode.RELATIVE,
    val charDelta: Int = 25,
    val charMin: Int = 22,
    val charMax: Int = 40,
    val pattern: Pattern = Pattern.UNIFORM,
    val palette: Palette = Palette.WARM,
    val fixedColor: Int = 0xFFFFEBDF.toInt(),
    val seed: Int = 0,
    val font: String = "",
    val randomFont: Boolean = false,
    val spacing: Int = 5,
    val minStayMs: Int = 1200,
    val fadeMs: Int = 520,
    val randomPosition: Boolean = true,
    val edgeGuard: Boolean = true,
    val stroke: Boolean = false,
    val glow: Boolean = true,
    val display: Display = Display.BOTH,
    val tiltEnabled: Boolean = true,
    val maxTiltDeg: Int = 18,
    val perspectiveEnabled: Boolean = true,
    val perspectiveStrength: Int = 26,
    val staggerMs: Int = 45,
    val mixedSource: Boolean = true,
    val primarySource: LyricSource = LyricSource.NETEASE,
    val sourcePriority: List<LyricSource> = LyricSource.entries.toList(),
    val overlayMode: OverlayMode = OverlayMode.TELEPROMPTER,
    val desktopBarLocked: Boolean = false,
    val desktopBarDoubleTapUnlock: Boolean = true,
    val desktopBarYFraction: Float = 0.14f,
    val desktopBarFontSp: Int = 20,
    val desktopBarHighlightColor: Int = 0xFFEF6B6B.toInt(),
    val desktopBarDualLine: Boolean = true,
    val desktopBarDisplay: Display = Display.BOTH,
    val entranceStyle: EntranceStyle = EntranceStyle.SMART,
    val exitStyle: ExitStyle = ExitStyle.FADE,
    val exitFlavor: Int = 20,
    val desktopBarMotion: DesktopBarMotionStyle = DesktopBarMotionStyle.GLIDE,
    val displayAreaAnchor: DisplayAreaAnchor = DisplayAreaAnchor.TOP,
    val displayAreaPercent: Int = 100,
    val displayAreaTop: Float = 0f,
    val displayAreaBottom: Float = 1f,
    val displayAreaLeft: Float = 0f,
    val displayAreaRight: Float = 1f,
    val pauseHideEnabled: Boolean = true,
    val pauseHideTimeoutSec: Int = 45,
    val islandLocked: Boolean = false,
    val islandNotchStyle: Boolean = true,
    val islandDualLine: Boolean = true,
    val islandDisplay: Display = Display.BOTH,
    val islandWidthDp: Int = 300,
    val islandHeightDp: Int = 0,
    val islandFontSp: Int = 15,
    val islandMotion: IslandMotionStyle = IslandMotionStyle.FLUID,
    val islandOffsetXDp: Int = 0,
    val islandOffsetYDp: Int = 0,
    val islandAccentColor: Int = 0xFF29A8F5.toInt()
) {
    val activeDisplay: Display
        get() = when (overlayMode) {
            OverlayMode.TELEPROMPTER -> display
            OverlayMode.DESKTOP_BAR -> desktopBarDisplay
            OverlayMode.DYNAMIC_ISLAND -> islandDisplay
        }
    val searchOrder: List<LyricSource>
        get() = if (mixedSource) LyricSource.normalize(sourcePriority) else listOf(primarySource)
    val routeKey: String
        get() = (if (mixedSource) "mixed:" else "single:") + searchOrder.joinToString(",") { it.name }
}

data class LineTransform(val tiltDeg: Float, val rotX: Float, val rotY: Float)

data class Typography(val lineSp: Int, val sizes: List<Int>, val color: Int)

object TypographyEngine {
    private val warm = listOf(0xFFFFE4CF, 0xFFFFC2C9, 0xFFFFDB9F, 0xFFFFEDE4).map { it.toInt() }
    private val cool = listOf(0xFFC4E5FF, 0xFFB6F1DD, 0xFFDED2FF, 0xFFCBF6FF).map { it.toInt() }
    private val all = warm + cool

    fun songSeed(song: String, style: LyricStyle) = song.hashCode() * 31 + style.seed

    fun resolveTransform(song: String, lineIndex: Int, style: LyricStyle): LineTransform {
        val seed = songSeed(song, style)
        val rng = Random((seed * 31 + lineIndex) xor 0x4D4F54)
        val sign = if (((seed xor lineIndex) and 1) == 0) 1f else -1f
        val tilt = style.maxTiltDeg.coerceIn(0, 35)
        val depth = style.perspectiveStrength.coerceIn(0, 55)
        // Sample each axis independently so toggling one effect preserves the others.
        val magnitude = (0.35f + 0.65f * rng.nextFloat()) * tilt
        val pitch = (rng.nextFloat() - 0.5f) * depth
        val yaw = -sign * (0.35f + 0.55f * rng.nextFloat()) * depth
        return LineTransform(
            if (style.tiltEnabled && tilt > 0) sign * magnitude else 0f,
            if (style.perspectiveEnabled && depth > 0) pitch else 0f,
            if (style.perspectiveEnabled && depth > 0) yaw else 0f
        )
    }

    private fun range(base: Int, mode: SizeMode, low: Int, high: Int, delta: Int, char: Boolean): IntRange {
        if (mode == SizeMode.ABSOLUTE)
            return min(low, high).coerceIn(16, 64)..max(low, high).coerceIn(16, 64)
        val d = delta.coerceIn(5, 80) / 100.0
        val lo = (base * (1 - d * if (char) 0.5 else 1.0)).roundToInt().coerceIn(16, 64)
        val hi = (base * (1 + d)).roundToInt().coerceIn(lo, 64)
        return lo..hi
    }

    fun resolve(song: String, index: Int, count: Int, style: LyricStyle): Typography {
        val seed = songSeed(song, style) * 31 + index
        val base = style.baseFontSizeSp.coerceIn(16, 64)
        val line = if (style.lineRandomEnabled) range(base, style.lineMode, style.lineMin,
            style.lineMax, style.lineDelta, false).random(Random(seed)) else base
        val span = range(line, style.charMode, style.charMin, style.charMax, style.charDelta, true)
        val random = Random(seed xor 0x5EED)
        val phase = random.nextDouble() * PI * 2
        val sizes = List(count.coerceAtLeast(0)) { i ->
            if (!style.charRandomEnabled) line else {
                val t = if (count <= 1) 0.5 else i.toDouble() / (count - 1)
                val weight = when (style.pattern) {
                    Pattern.UNIFORM -> random.nextDouble()
                    Pattern.WAVE -> 0.5 + 0.5 * sin(phase + t * 3 * PI)
                    Pattern.CENTER -> 1 - abs(2 * t - 1)
                    Pattern.EDGES -> abs(2 * t - 1)
                }
                span.first + ((span.last - span.first) * weight).roundToInt()
            }
        }
        val colors = when (style.palette) {
            Palette.WARM -> warm
            Palette.COOL -> cool
            Palette.ALL -> all
            Palette.FIXED -> listOf(style.fixedColor)
        }
        return Typography(line, sizes, colors.random(Random(seed xor 0xC011)))
    }
}
