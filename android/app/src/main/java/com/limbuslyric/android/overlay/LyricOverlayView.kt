package com.limbuslyric.android.overlay

import android.content.Context
import android.graphics.*
import android.os.Build
import android.os.SystemClock
import android.util.TypedValue
import android.view.View
import android.view.WindowInsets
import com.limbuslyric.android.lyrics.LyricLine
import java.text.BreakIterator
import kotlin.math.*
import kotlin.random.Random

class LyricOverlayView(context: Context) : View(context) {
    private data class Glyph(
        val text: String, val size: Float, val x: Float, val baseline: Float,
        val centerOffset: Float, val glyphWidth: Float, val sub: Boolean, val delayMs: Long,
        val index: Int = 0, val total: Int = 1, val geomX: Float = 0.5f,
        val shuffleOrder: Float = 0f, val glyphSeed: Int = 0
    )
    private data class Block(
        val box: RectF, val transform: Matrix, val color: Int,
        val glyphs: List<Glyph>, val width: Float, val height: Float,
        val seed: Int, val enterStyle: EntranceStyle, val exitStyle: ExitStyle,
        val attackMs: Long, val exitMs: Long, val entryMs: Long
    )
    private val paint = Paint(Paint.ANTI_ALIAS_FLAG or Paint.SUBPIXEL_TEXT_FLAG).apply { strokeJoin = Paint.Join.ROUND }
    private val density = resources.displayMetrics.density
    private val guideFillPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.FILL }
    private val guideDashPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        strokeWidth = 1.8f * density
        pathEffect = DashPathEffect(floatArrayOf(8f * density, 6f * density), 0f)
    }
    private val guideCornerPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        strokeWidth = 3f * density
        strokeCap = Paint.Cap.ROUND
        strokeJoin = Paint.Join.ROUND
    }
    private val guidePillPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.FILL }
    private val guidePillStrokePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        strokeWidth = 1f * density
    }
    private val guideTextPaint = Paint(Paint.ANTI_ALIAS_FLAG or Paint.SUBPIXEL_TEXT_FLAG).apply {
        textAlign = Paint.Align.CENTER
        typeface = Typeface.DEFAULT_BOLD
    }
    private val guideInsetRect = RectF()
    private val guideCornerPath = Path()
    private val guidePillRect = RectF()
    private val insets = Rect()
    private val blocks = mutableMapOf<Int, Block>()
    private val controller = MinStayController()
    private var style = LyricStyle()
    private var guideStyle = LyricStyle()
    private var guideUntilMs = 0L
    private var song = ""
    private var lines: List<LyricLine> = emptyList()
    private var face = Typeface.DEFAULT_BOLD
    private var playing = false
    private val wake = Runnable { if (playing || SystemClock.elapsedRealtime() < guideUntilMs) invalidate() }

    init {
        importantForAccessibility = IMPORTANT_FOR_ACCESSIBILITY_NO_HIDE_DESCENDANTS
        isClickable = false
        isFocusable = false
    }

    fun render(key: String, lyrics: List<LyricLine>, index: Int, running: Boolean,
               settings: LyricStyle, typeface: Typeface, reset: Boolean) {
        if (!running || index !in lyrics.indices) {
            clearAll()
            return
        }
        playing = true
        val fresh = reset || song != key || lines !== lyrics
        val restyle = settings != style || face != typeface
        if (fresh || restyle) blocks.clear()
        if (fresh) controller.clear()
        song = key
        lines = lyrics
        style = settings
        face = typeface
        if (controller.current != index) controller.change(index, SystemClock.elapsedRealtime(), style.minStayMs)
        removeCallbacks(wake)
        invalidate()
    }

    fun showAreaGuide(settings: LyricStyle, durationMs: Long = 2400L) {
        val now = SystemClock.elapsedRealtime()
        guideStyle = settings
        if (!playing) style = settings
        guideUntilMs = now + durationMs.coerceAtLeast(600L)
        removeCallbacks(wake)
        invalidate()
    }

    fun clearAll() {
        removeCallbacks(wake)
        val hadContent = playing || blocks.isNotEmpty() || lines.isNotEmpty()
        playing = false
        controller.clear()
        blocks.clear()
        lines = emptyList()
        song = ""
        if (hadContent || SystemClock.elapsedRealtime() < guideUntilMs) invalidate()
    }

    override fun onDetachedFromWindow() {
        guideUntilMs = 0L
        removeCallbacks(wake)
        super.onDetachedFromWindow()
    }

    override fun onSizeChanged(w: Int, h: Int, oldw: Int, oldh: Int) {
        blocks.clear()
        super.onSizeChanged(w, h, oldw, oldh)
    }

    @Suppress("DEPRECATION")
    override fun onApplyWindowInsets(value: WindowInsets): WindowInsets {
        if (Build.VERSION.SDK_INT >= 30) {
            val safe = value.getInsetsIgnoringVisibility(WindowInsets.Type.systemBars() or WindowInsets.Type.displayCutout())
            insets.set(safe.left, safe.top, safe.right, safe.bottom)
        } else {
            val cut = if (Build.VERSION.SDK_INT >= 28) value.displayCutout else null
            insets.set(max(value.stableInsetLeft, cut?.safeInsetLeft ?: 0),
                max(value.stableInsetTop, cut?.safeInsetTop ?: 0),
                max(value.stableInsetRight, cut?.safeInsetRight ?: 0),
                max(value.stableInsetBottom, cut?.safeInsetBottom ?: 0))
        }
        blocks.clear()
        invalidate()
        return value
    }

    private fun sp(size: Float) = TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_SP, size, resources.displayMetrics)

    private fun split(text: String): List<String> {
        val iterator = BreakIterator.getCharacterInstance()
        iterator.setText(text)
        val result = ArrayList<String>()
        var start = iterator.first()
        var end = iterator.next()
        while (end != BreakIterator.DONE) {
            result.add(text.substring(start, end))
            start = end
            end = iterator.next()
        }
        return result
    }

    private data class Measure(
        val text: String, val size: Float, val left: Float, val width: Float,
        val ascent: Float, val descent: Float, val start: Float
    )

    /** Break only between graphemes, at language-aware line boundaries. */
    private fun balancedRows(glyphs: List<Measure>, limit: Float): List<IntRange> {
        val n = glyphs.size
        if (n == 0) return emptyList()
        fun width(start: Int, end: Int): Float {
            val last = glyphs[end - 1]
            return last.start + last.width - glyphs[start].start
        }
        val full = width(0, n)
        if (full <= limit) return listOf(0 until n)

        val breaks = BreakIterator.getLineInstance()
        breaks.setText(glyphs.joinToString("") { it.text })
        val stops = mutableListOf(0)
        var offset = 0
        for (i in 1 until n) {
            offset += glyphs[i - 1].text.length
            if (!breaks.isBoundary(offset)) continue
            val left = glyphs[i - 1].text.first()
            val right = glyphs[i].text.first()
            if (right.isWhitespace() || right in "，。、！？；：）》」』】…,.!?;:%)]") continue
            if (left in "（《「『【([") continue
            if (latinPart(left) && latinPart(right)) continue
            stops.add(i)
        }
        stops.add(n)
        // Minimize width variance over the entire stanza, including its last row.
        // A single oversized word is scaled with the whole block, never split.
        val target = full / ceil(full / limit)
        val costs = FloatArray(stops.size) { Float.POSITIVE_INFINITY }
        val path = IntArray(stops.size)
        costs[0] = 0f
        for (j in 1 until stops.size) {
            var end = stops[j]
            while (end > stops[j - 1] && glyphs[end - 1].text.isBlank()) end--
            for (k in j - 1 downTo 0) {
                val start = stops[k]
                if (start >= end) continue
                val span = width(start, end)
                if (span > limit && k < j - 1) break
                val delta = (span - target) / target.coerceAtLeast(1f)
                val orphan = if (end - start <= 2 && n > 4 && span < target * 0.74f) 2f else 0f
                val score = costs[k] + delta * delta + orphan + 0.18f
                if (score < costs[j]) {
                    costs[j] = score
                    path[j] = k
                }
            }
        }
        val rows = mutableListOf<IntRange>()
        var j = stops.lastIndex
        while (j > 0) {
            val k = path[j]
            val start = stops[k]
            var end = stops[j]
            while (end > start && glyphs[end - 1].text.isBlank()) end--
            if (end > start) rows.add(start until end)
            j = k
        }
        return rows.asReversed()
    }

    private fun latinPart(c: Char): Boolean =
        (c.code <= 0x024F && c.isLetterOrDigit()) || c in "'’-"

    /** Normalize very wide blocks before projection so no corner crosses the camera plane. */
    private fun projection(w: Float, h: Float, transform: LineTransform): Matrix {
        val matrix = Matrix()
        if (transform.rotX == 0f && transform.rotY == 0f) {
            // Android Camera uses an upward Y axis, opposite to the 2D canvas.
            matrix.setRotate(-transform.tiltDeg, w / 2f, h / 2f)
        } else {
            val camera = Camera()
            camera.setLocation(0f, 0f, -14f)
            camera.rotateX(transform.rotX)
            camera.rotateY(transform.rotY)
            camera.rotateZ(transform.tiltDeg)
            camera.getMatrix(matrix)
            val normal = 820f / max(w, h).coerceAtLeast(1f)
            matrix.preScale(normal, normal)
            matrix.preTranslate(-w / 2f, -h / 2f)
            matrix.postScale(1f / normal, 1f / normal)
            matrix.postTranslate(w / 2f, h / 2f)
        }
        return matrix
    }

    private fun layoutLine(index: Int, area: RectF): Block {
        val line = lines[index]
        val original = if (style.display == Display.TRANSLATION) line.translation.ifBlank { line.text } else line.text
        val chars = split(original.trim())
        val type = TypographyEngine.resolve(song, index, chars.size, style)
        paint.typeface = face
        paint.style = Paint.Style.FILL
        paint.clearShadowLayer()
        // Include the vertical entry offset and the shadow in the projected footprint.
        val pad = density * (if (style.glow) 14f else 3f)
        val limit = (area.width() * 1.18f).coerceAtLeast(1f)
        val translationSize = sp((type.sizes.average().takeIf { it.isFinite() }?.toFloat()
            ?: type.lineSp.toFloat()) * 0.74f)
        val output = ArrayList<Glyph>()
        val widths = mutableListOf<Triple<Int, Int, Float>>()
        val bounds = Rect()
        var widest = 0f
        var y = 0f
        var order = 0
        val lineSeed = TypographyEngine.songSeed(song, style) * 31 + index
        val enterStyle = LyricMotionEngine.resolveEntrance(style.entranceStyle, lineSeed)
        val exitStyle = LyricMotionEngine.resolveExit(style.exitStyle, lineSeed)
        val attackMs = LyricMotionEngine.attackDurationMs(enterStyle)
        val exitMs = LyricMotionEngine.effectiveExitDurationMs(exitStyle, style.fadeMs)

        fun paragraph(units: List<String>, secondary: Boolean) {
            val gap = style.spacing * density * if (secondary) 0.6f else 1f
            val measured = ArrayList<Measure>(units.size)
            for ((i, text) in units.withIndex()) {
                val size = if (secondary) translationSize else sp(type.sizes[i].toFloat())
                paint.textSize = size
                paint.getTextBounds(text, 0, text.length, bounds)
                val left = min(0f, bounds.left.toFloat())
                val advance = max(paint.measureText(text), bounds.right.toFloat()) - left
                val start = measured.lastOrNull()?.let { prev ->
                    prev.start + prev.width + max(gap, -0.5f * min(prev.width, advance))
                } ?: 0f
                measured.add(Measure(text, size, left, advance, max(-paint.ascent(), -bounds.top.toFloat()),
                    max(paint.descent(), bounds.bottom.toFloat()), start))
            }
            val translationDelay = minOf(
                200L,
                LyricMotionEngine.glyphDelayMs(enterStyle, (order - 1).coerceAtLeast(0), style.staggerMs) / 2L
            )
            for (range in balancedRows(measured, limit)) {
                val start = output.size
                val top = range.maxOf { measured[it].ascent }
                val bottom = range.maxOf { measured[it].descent }
                val origin = measured[range.first].start
                val last = measured[range.last]
                val rowWidth = last.start + last.width - origin
                for (i in range) {
                    val m = measured[i]
                    if (m.text.isBlank()) continue
                    val delay = if (secondary) translationDelay
                        else LyricMotionEngine.glyphDelayMs(enterStyle, order++, style.staggerMs)
                    output.add(Glyph(m.text, m.size, m.start - origin - m.left, y + top,
                        m.left + m.width / 2f, m.width, secondary, delay))
                }
                widths.add(Triple(start, output.size, rowWidth))
                widest = max(widest, rowWidth)
                y += top + bottom + 3f * density
            }
        }
        paragraph(chars, false)
        if (style.display == Display.BOTH && line.translation.isNotBlank()) {
            y += 3f * density
            paragraph(split(line.translation.trim()), true)
        }
        for ((start, end, rowWidth) in widths) {
            for (i in start until end) {
                val glyph = output[i]
                output[i] = glyph.copy(x = pad + glyph.x + (widest - rowWidth) / 2, baseline = pad + glyph.baseline)
            }
        }
        val totalGlyphs = output.size
        val shuffleOrders = LyricMotionEngine.shuffleRanks(totalGlyphs, lineSeed)
        var minCenter = Float.POSITIVE_INFINITY
        var maxCenter = Float.NEGATIVE_INFINITY
        for (g in output) {
            val c = g.x + g.centerOffset
            if (c < minCenter) minCenter = c
            if (c > maxCenter) maxCenter = c
        }
        val centerSpan = if (minCenter.isFinite() && maxCenter.isFinite()) max(1f, maxCenter - minCenter) else 1f
        for (i in 0 until totalGlyphs) {
            val g = output[i]
            val geomX = if (totalGlyphs <= 1) 0.5f
                else (((g.x + g.centerOffset) - minCenter) / centerSpan).coerceIn(0f, 1f)
            output[i] = g.copy(
                index = i,
                total = totalGlyphs,
                geomX = geomX,
                shuffleOrder = shuffleOrders[i],
                glyphSeed = lineSeed * 31 + i
            )
        }
        val w = widest + pad * 2
        val h = y + pad * 2 + 6f * density
        val matrix = projection(w, h, TypographyEngine.resolveTransform(song, index, style))
        val projected = RectF(0f, 0f, w, h)
        matrix.mapRect(projected)
        val fit = minOf(1f, area.width() / projected.width(), area.height() / projected.height())
        matrix.postTranslate(-projected.left, -projected.top)
        matrix.postScale(fit, fit)
        val boxWidth = min(area.width(), projected.width() * fit)
        val boxHeight = min(area.height(), projected.height() * fit)
        val dx = area.width() - boxWidth
        val dy = area.height() - boxHeight
        val rng = Random(TypographyEngine.songSeed(song, style) xor (index * 7919))
        fun candidate(xf: Float, yf: Float): RectF {
            val left = area.left + xf.coerceIn(0f, 1f) * dx
            val top = area.top + yf.coerceIn(0f, 1f) * dy
            return RectF(left, top, left + boxWidth, top + boxHeight)
        }
        fun overlap(rect: RectF): Float = blocks.values.fold(0f) { total, other ->
            val r = other.box
            total + max(0f, min(rect.right, r.right) - max(rect.left, r.left)) *
                max(0f, min(rect.bottom, r.bottom) - max(rect.top, r.top))
        }
        var box = candidate(0.5f, 0.5f)
        if (style.randomPosition) {
            var best = Float.MAX_VALUE
            for (i in 0 until 20) {
                val option = candidate(rng.nextFloat(), rng.nextFloat())
                val cost = overlap(option)
                if (cost < best) { best = cost; box = option }
                if (cost == 0f) break
            }
        } else {
            // Keep the new lyric centered, moving an older held lyric to a free lane.
            var above = box.top
            var below = box.bottom
            blocks.values.sortedByDescending { it.box.height() }.forEach { old ->
                val r = old.box
                if (above - r.height() >= area.top) {
                    above -= r.height()
                    r.offsetTo(r.left, above)
                } else if (below + r.height() <= area.bottom) {
                    r.offsetTo(r.left, below)
                    below += r.height()
                }
            }
        }
        val entryMs = (output.maxOfOrNull { it.delayMs } ?: 0L) + attackMs
        return Block(box, matrix, type.color, output, w, h, lineSeed, enterStyle, exitStyle, attackMs, exitMs, entryMs)
    }

    private fun drawSoftGlyph(
        canvas: Canvas, glyph: Glyph, color: Int, opacity: Int,
        dx: Float, dy: Float, scaleX: Float, scaleY: Float, rotDeg: Float
    ) {
        if (opacity <= 0) return
        val pivotX = glyph.x + glyph.centerOffset
        val pivotY = glyph.baseline - glyph.size * 0.18f
        val transformed = abs(dx) > 0.05f || abs(dy) > 0.05f ||
            abs(scaleX - 1f) > 0.001f || abs(scaleY - 1f) > 0.001f || abs(rotDeg) > 0.01f
        if (transformed) {
            canvas.save()
            if (dx != 0f || dy != 0f) canvas.translate(dx, dy)
            if (abs(rotDeg) > 0.01f) canvas.rotate(rotDeg, pivotX, pivotY)
            if (abs(scaleX - 1f) > 0.001f || abs(scaleY - 1f) > 0.001f) {
                canvas.scale(scaleX, scaleY, pivotX, pivotY)
            }
        }
        paint.textSize = glyph.size
        paint.clearShadowLayer()
        paint.style = Paint.Style.FILL
        paint.color = if (glyph.sub) Color.WHITE else color
        paint.alpha = opacity
        canvas.drawText(glyph.text, glyph.x, glyph.baseline, paint)
        if (transformed) canvas.restore()
    }

    private fun drawBlock(canvas: Canvas, block: Block, age: Long, exitProgress: Float) {
        val perGlyphExit = exitProgress > 0f && LyricMotionEngine.isPerGlyphExit(block.exitStyle)
        val blockPose = if (exitProgress > 0f && !perGlyphExit) {
            if (block.exitStyle == ExitStyle.INSTANT) return
            LyricMotionEngine.sampleBlockExit(
                block.exitStyle, exitProgress, style.exitFlavor, block.seed, density
            ).also { if (it.alpha <= 0.002f) return }
        } else null

        val checkpoint = canvas.save()
        canvas.translate(block.box.left, block.box.top)
        canvas.concat(block.transform)
        if (blockPose != null) {
            val cx = block.width / 2f
            val cy = block.height / 2f
            if (blockPose.dx != 0f || blockPose.dy != 0f) canvas.translate(blockPose.dx, blockPose.dy)
            if (abs(blockPose.rotDeg) > 0.01f) canvas.rotate(blockPose.rotDeg, cx, cy)
            if (abs(blockPose.scale - 1f) > 0.001f) canvas.scale(blockPose.scale, blockPose.scale, cx, cy)
        }
        paint.typeface = face

        val blurActive = blockPose != null &&
            block.exitStyle == ExitStyle.BLUR_DECAY &&
            blockPose.scatterRadiusPx > 0.5f
        val blurMix = if (blurActive) {
            LyricMotionEngine.smoothstep((exitProgress / 0.45f).coerceIn(0f, 1f))
        } else 0f

        if (blurActive && blockPose != null) {
            val d = blockPose.scatterRadiusPx * 0.72f
            for (dir in 0 until 4) {
                val ox = if ((dir and 1) == 0) -d else d
                val oy = if (dir < 2) -d else d
                canvas.save()
                canvas.translate(ox, oy)
                for (glyph in block.glyphs) {
                    val elapsed = age - glyph.delayMs
                    if (elapsed <= 0L) continue
                    val enterPose = LyricMotionEngine.sampleEntrance(
                        block.enterStyle, elapsed, block.attackMs, density, glyph.sub, false
                    )
                    val scatterOpacity = (enterPose.alpha * blockPose.alpha * 0.22f * blurMix *
                        if (glyph.sub) 218f else 255f).roundToInt().coerceIn(0, 255)
                    drawSoftGlyph(
                        canvas, glyph, block.color, scatterOpacity,
                        enterPose.dx, enterPose.dy, enterPose.scale, enterPose.scale, 0f
                    )
                }
                canvas.restore()
            }
        }

        val leadingPrimaryIndex = if (block.enterStyle == EntranceStyle.TYPEWRITER && exitProgress <= 0f) {
            var lastIdx = -1
            for (g in block.glyphs) {
                if (!g.sub && age - g.delayMs > 0L) lastIdx = g.index
            }
            lastIdx
        } else -1

        val coreAlphaFactor = if (blurActive) (1f - 0.55f * blurMix) else 1f

        for (glyph in block.glyphs) {
            val elapsed = age - glyph.delayMs
            if (elapsed <= 0L) continue
            val enterPose = LyricMotionEngine.sampleEntrance(
                block.enterStyle, elapsed, block.attackMs, density,
                glyph.sub, glyph.index == leadingPrimaryIndex
            )
            val glyphExitPose = if (perGlyphExit) {
                LyricMotionEngine.sampleGlyphExit(
                    block.exitStyle, exitProgress, style.exitFlavor,
                    glyph.shuffleOrder, glyph.geomX, glyph.glyphSeed, density
                )
            } else null

            if (glyphExitPose != null && glyphExitPose.ghostAlpha > 0.01f) {
                val ghostOpacity = (enterPose.alpha * glyphExitPose.ghostAlpha *
                    if (glyph.sub) 218f else 255f).roundToInt().coerceIn(0, 255)
                drawSoftGlyph(
                    canvas, glyph, block.color, ghostOpacity,
                    enterPose.dx + glyphExitPose.dx + glyphExitPose.ghostDx,
                    enterPose.dy + glyphExitPose.dy + glyphExitPose.ghostDy,
                    enterPose.scale * glyphExitPose.ghostScaleX,
                    enterPose.scale * glyphExitPose.ghostScaleY,
                    glyphExitPose.ghostRotDeg
                )
            }

            val exitAlpha = glyphExitPose?.alpha ?: blockPose?.alpha ?: 1f
            val totalAlpha = enterPose.alpha * exitAlpha * coreAlphaFactor
            val opacity = (totalAlpha * if (glyph.sub) 218f else 255f).roundToInt().coerceIn(0, 255)
            if (opacity == 0) continue

            val dx = enterPose.dx + (glyphExitPose?.dx ?: 0f)
            val dy = enterPose.dy + (glyphExitPose?.dy ?: 0f)
            val scale = enterPose.scale * (glyphExitPose?.scale ?: 1f)
            val rotDeg = glyphExitPose?.rotDeg ?: 0f
            val pivotX = glyph.x + glyph.centerOffset
            val pivotY = glyph.baseline - glyph.size * 0.18f
            val transformed = abs(dx) > 0.05f || abs(dy) > 0.05f ||
                abs(scale - 1f) > 0.001f || abs(rotDeg) > 0.01f
            if (transformed) {
                canvas.save()
                if (dx != 0f || dy != 0f) canvas.translate(dx, dy)
                if (abs(rotDeg) > 0.01f) canvas.rotate(rotDeg, pivotX, pivotY)
                if (abs(scale - 1f) > 0.001f) canvas.scale(scale, scale, pivotX, pivotY)
            }
            paint.textSize = glyph.size
            paint.clearShadowLayer()
            if (style.glow) {
                paint.style = Paint.Style.FILL
                paint.color = Color.rgb(22, 13, 26)
                paint.alpha = (opacity * 0.55f).roundToInt()
                paint.setShadowLayer(3f * density, 0f, density, Color.argb(opacity * 2 / 3, 14, 7, 17))
                canvas.drawText(glyph.text, glyph.x, glyph.baseline + density, paint)
                paint.clearShadowLayer()
            }
            if (style.stroke) {
                paint.style = Paint.Style.STROKE
                paint.strokeWidth = min(1.5f * density, glyph.size * 0.035f)
                paint.color = Color.rgb(27, 19, 31)
                paint.alpha = (opacity * 0.65f).roundToInt()
                canvas.drawText(glyph.text, glyph.x, glyph.baseline, paint)
            }
            paint.style = Paint.Style.FILL
            paint.color = if (glyph.sub) Color.WHITE else block.color
            paint.alpha = opacity
            if (style.glow) {
                val halo = (paint.color and 0x00FFFFFF) or ((opacity / 3) shl 24)
                paint.setShadowLayer(5f * density, 0f, 0f, halo)
            }
            canvas.drawText(glyph.text, glyph.x, glyph.baseline, paint)
            if (enterPose.showCaret && exitProgress <= 0f) {
                val caretX = glyph.x + glyph.centerOffset + glyph.glyphWidth * 0.5f + 2f * density
                val caretTop = glyph.baseline - glyph.size * 0.82f
                val caretBottom = glyph.baseline + glyph.size * 0.10f
                val caretW = max(1.6f * density, glyph.size * 0.055f)
                paint.clearShadowLayer()
                paint.style = Paint.Style.FILL
                paint.color = block.color
                paint.alpha = opacity
                canvas.drawRoundRect(
                    caretX, caretTop, caretX + caretW, caretBottom,
                    caretW * 0.5f, caretW * 0.5f, paint
                )
            }
            if (transformed) canvas.restore()
        }
        canvas.restoreToCount(checkpoint)
    }

    private fun drawAreaGuide(canvas: Canvas, area: RectF, activeStyle: LyricStyle, guideAlpha: Float) {
        val alpha = guideAlpha.coerceIn(0f, 1f)
        if (alpha <= 0f) return
        val cornerR = min(18f * density, min(area.width(), area.height()) * 0.25f)

        // Subtle translucent rose tint inside the active display area; outside remains completely clean.
        guideFillPaint.color = Color.argb((26f * alpha).roundToInt().coerceIn(0, 255), 227, 167, 179)
        canvas.drawRoundRect(area, cornerR, cornerR, guideFillPaint)

        // Dashed rose-pink outline inset by half stroke width so it stays crisp inside the area.
        val dashInset = 0.9f * density
        guideInsetRect.set(
            area.left + dashInset,
            area.top + dashInset,
            area.right - dashInset,
            area.bottom - dashInset
        )
        if (!guideInsetRect.isEmpty) {
            guideDashPaint.color = Color.argb((215f * alpha).roundToInt().coerceIn(0, 255), 227, 167, 179)
            canvas.drawRoundRect(guideInsetRect, cornerR, cornerR, guideDashPaint)
        }

        // Crisp solid ivory L-corner brackets (18dp legs, 3dp stroke).
        val leg = min(18f * density, min(area.width(), area.height()) * 0.35f)
        val bracketInset = 1.5f * density
        val bl = area.left + bracketInset
        val bt = area.top + bracketInset
        val br = area.right - bracketInset
        val bb = area.bottom - bracketInset
        if (br > bl && bb > bt && leg > 0f) {
            guideCornerPaint.color = Color.argb((240f * alpha).roundToInt().coerceIn(0, 255), 239, 233, 230)
            guideCornerPath.reset()
            // Top-left
            guideCornerPath.moveTo(bl, bt + leg)
            guideCornerPath.lineTo(bl, bt)
            guideCornerPath.lineTo(bl + leg, bt)
            // Top-right
            guideCornerPath.moveTo(br - leg, bt)
            guideCornerPath.lineTo(br, bt)
            guideCornerPath.lineTo(br, bt + leg)
            // Bottom-left
            guideCornerPath.moveTo(bl, bb - leg)
            guideCornerPath.lineTo(bl, bb)
            guideCornerPath.lineTo(bl + leg, bb)
            // Bottom-right
            guideCornerPath.moveTo(br - leg, bb)
            guideCornerPath.lineTo(br, bb)
            guideCornerPath.lineTo(br, bb - leg)
            canvas.drawPath(guideCornerPath, guideCornerPaint)
        }

        // Centered dark pill label strictly clamped inside the display area.
        val innerMargin = 8f * density
        val maxPillW = (area.width() - innerMargin * 2f).coerceAtLeast(0f)
        val maxPillH = (area.height() - innerMargin * 2f).coerceAtLeast(0f)
        if (maxPillW < 36f * density || maxPillH < 18f * density) return

        val pillPadH = 12f * density
        val pillPadV = 6f * density
        val maxTextW = (maxPillW - pillPadH * 2f).coerceAtLeast(0f)
        val shortLabel = DisplayAreaMath.shortBadge(activeStyle)
        var label = "歌词显示区域 · $shortLabel"
        guideTextPaint.textSize = sp(12.5f)
        if (guideTextPaint.measureText(label) > maxTextW) {
            guideTextPaint.textSize = sp(11f)
        }
        if (guideTextPaint.measureText(label) > maxTextW) {
            label = shortLabel
        }
        if (guideTextPaint.measureText(label) > maxTextW && maxTextW > 0f) {
            var end = label.length
            while (end > 1 && guideTextPaint.measureText(label.substring(0, end) + "…") > maxTextW) {
                end--
            }
            label = if (end > 1) label.substring(0, end) + "…" else label.take(1)
        }

        val textW = guideTextPaint.measureText(label)
        val fm = guideTextPaint.fontMetrics
        val textH = (fm.descent - fm.ascent).coerceAtLeast(1f)
        val pillW = min(maxPillW, textW + pillPadH * 2f)
        val pillH = min(maxPillH, textH + pillPadV * 2f)
        val cx = area.centerX()
        val cy = area.centerY()
        guidePillRect.set(
            (cx - pillW * 0.5f).coerceAtLeast(area.left),
            (cy - pillH * 0.5f).coerceAtLeast(area.top),
            (cx + pillW * 0.5f).coerceAtMost(area.right),
            (cy + pillH * 0.5f).coerceAtMost(area.bottom)
        )
        val pillR = guidePillRect.height() * 0.5f
        guidePillPaint.color = Color.argb((214f * alpha).roundToInt().coerceIn(0, 255), 20, 17, 25)
        canvas.drawRoundRect(guidePillRect, pillR, pillR, guidePillPaint)
        guidePillStrokePaint.color = Color.argb((150f * alpha).roundToInt().coerceIn(0, 255), 227, 167, 179)
        canvas.drawRoundRect(guidePillRect, pillR, pillR, guidePillStrokePaint)

        guideTextPaint.color = Color.argb((248f * alpha).roundToInt().coerceIn(0, 255), 239, 233, 230)
        val baseline = guidePillRect.centerY() - (fm.ascent + fm.descent) * 0.5f
        canvas.drawText(label, guidePillRect.centerX(), baseline, guideTextPaint)
    }

    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        val now = SystemClock.elapsedRealtime()
        val guideRemaining = guideUntilMs - now
        val showGuide = guideRemaining > 0L
        if (!playing && !showGuide) return

        val activeStyle = if (playing) style else guideStyle
        val margin = density * if (activeStyle.edgeGuard) 16f else 0f
        val safeLeft = insets.left + margin
        val safeTop = insets.top + margin
        val safeRight = width - insets.right - margin
        val safeBottom = height - insets.bottom - margin
        val px = DisplayAreaMath.computePixelBounds(safeLeft, safeTop, safeRight, safeBottom, activeStyle)
        val area = RectF(px.left, px.top, px.right, px.bottom)
        if (area.isEmpty) return

        var animate = false
        var next = Long.MAX_VALUE

        if (playing) {
            val visibleFadeMs = if (style.exitStyle == ExitStyle.INSTANT) 0
                else maxOf(style.fadeMs, LyricMotionEngine.maxVisibleExitMs(style.exitStyle, style.fadeMs))
            val rows = controller.visible(now, visibleFadeMs)
            blocks.keys.retainAll(rows.map { it.index }.toSet())
            for (row in rows) {
                if (row.index !in lines.indices) continue
                val block = blocks.getOrPut(row.index) { layoutLine(row.index, area) }
                val age = (now - row.born).coerceAtLeast(0L)
                val fade = row.fadeAt
                val exitDuration = block.exitMs
                if (fade != null && now >= fade) {
                    if (block.exitStyle == ExitStyle.INSTANT || exitDuration <= 0L) continue
                    if (now >= fade + exitDuration) continue
                }
                if (age < block.entryMs || (fade != null && now >= fade && now < fade + exitDuration)) {
                    animate = true
                }
                if (fade != null && fade > now) next = min(next, fade)
                val exitProgress = if (fade != null && now >= fade && exitDuration > 0L) {
                    ((now - fade).toFloat() / exitDuration.toFloat()).coerceIn(0f, 1f)
                } else 0f
                drawBlock(canvas, block, age, exitProgress)
            }
        }

        if (showGuide) {
            val fadeWindowMs = 450L
            val guideAlpha = (guideRemaining.coerceAtMost(fadeWindowMs) / fadeWindowMs.toFloat()).coerceIn(0f, 1f)
            drawAreaGuide(canvas, area, activeStyle, guideAlpha)
            if (guideRemaining <= fadeWindowMs) {
                animate = true
            } else {
                next = min(next, guideUntilMs - fadeWindowMs)
            }
        }

        removeCallbacks(wake)
        if (animate) postInvalidateOnAnimation()
        else if (next != Long.MAX_VALUE) postDelayed(wake, (next - now).coerceAtLeast(1L))
    }
}
