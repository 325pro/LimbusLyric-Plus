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
        val centerOffset: Float, val sub: Boolean, val delayMs: Long
    )
    private data class Block(
        val box: RectF, val transform: Matrix, val color: Int,
        val glyphs: List<Glyph>, val entryMs: Long
    )
    private val paint = Paint(Paint.ANTI_ALIAS_FLAG or Paint.SUBPIXEL_TEXT_FLAG).apply { strokeJoin = Paint.Join.ROUND }
    private val density = resources.displayMetrics.density
    private val insets = Rect()
    private val blocks = mutableMapOf<Int, Block>()
    private val controller = MinStayController()
    private var style = LyricStyle()
    private var song = ""
    private var lines: List<LyricLine> = emptyList()
    private var face = Typeface.DEFAULT_BOLD
    private var playing = false
    private val wake = Runnable { if (playing) invalidate() }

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

    fun clearAll() {
        removeCallbacks(wake)
        val hadContent = playing || blocks.isNotEmpty() || lines.isNotEmpty()
        playing = false
        controller.clear()
        blocks.clear()
        lines = emptyList()
        song = ""
        if (hadContent) invalidate()
    }

    override fun onDetachedFromWindow() {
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
        val stagger = style.staggerMs.coerceIn(0, 120).toLong()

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
            val translationDelay = minOf(200L, (order - 1).coerceAtLeast(0) * stagger / 2)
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
                    val delay = if (secondary) translationDelay else (order++).toLong() * stagger
                    output.add(Glyph(m.text, m.size, m.start - origin - m.left, y + top,
                        m.left + m.width / 2f, secondary, delay))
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
        val duration = (output.maxOfOrNull { it.delayMs } ?: 0L) + ENTRY_MS
        return Block(box, matrix, type.color, output, duration)
    }

    private fun drawBlock(canvas: Canvas, block: Block, age: Long, exitAlpha: Float) {
        val checkpoint = canvas.save()
        canvas.translate(block.box.left, block.box.top)
        canvas.concat(block.transform)
        paint.typeface = face
        for (glyph in block.glyphs) {
            val elapsed = age - glyph.delayMs
            if (elapsed <= 0L) continue
            val remaining = 1f - (elapsed.toFloat() / ENTRY_MS).coerceAtMost(1f)
            val ease = 1f - remaining * remaining * remaining
            val opacity = (ease * exitAlpha * if (glyph.sub) 218f else 255f).roundToInt().coerceIn(0, 255)
            if (opacity == 0) continue
            val animated = !glyph.sub && elapsed < ENTRY_MS
            if (animated) {
                canvas.save()
                canvas.translate(0f, (1f - ease) * 6f * density)
                val zoom = 0.80f + 0.20f * ease
                canvas.scale(zoom, zoom, glyph.x + glyph.centerOffset, glyph.baseline)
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
            if (animated) canvas.restore()
        }
        canvas.restoreToCount(checkpoint)
    }

    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        if (!playing) return
        val margin = density * if (style.edgeGuard) 16f else 0f
        val area = RectF(insets.left + margin, insets.top + margin,
            width - insets.right - margin, height - insets.bottom - margin)
        if (area.isEmpty) return
        val now = SystemClock.elapsedRealtime()
        val rows = controller.visible(now, style.fadeMs)
        blocks.keys.retainAll(rows.map { it.index }.toSet())
        var animate = false
        var next = Long.MAX_VALUE
        for (row in rows) {
            if (row.index !in lines.indices) continue
            val block = blocks.getOrPut(row.index) { layoutLine(row.index, area) }
            val age = (now - row.born).coerceAtLeast(0L)
            val fade = row.fadeAt
            if (age < block.entryMs || (fade != null && now >= fade)) animate = true
            if (fade != null && fade > now) next = min(next, fade)
            val alpha = if (fade == null || now <= fade) 1f else {
                val t = ((now - fade).toFloat() / style.fadeMs.coerceAtLeast(1)).coerceIn(0f, 1f)
                1f - t * t * (3f - 2f * t)
            }
            drawBlock(canvas, block, age, alpha)
        }
        removeCallbacks(wake)
        if (animate) postInvalidateOnAnimation()
        else if (next != Long.MAX_VALUE) postDelayed(wake, (next - now).coerceAtLeast(1))
    }

    private companion object {
        const val ENTRY_MS = 220L
    }
}
