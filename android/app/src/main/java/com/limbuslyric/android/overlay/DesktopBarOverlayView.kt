package com.limbuslyric.android.overlay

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
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.TextView
import com.limbuslyric.android.lyrics.LyricLine
import kotlin.math.abs
import kotlin.math.ceil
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

    fun render(
        song: String, singer: String, playing: Boolean, lines: List<LyricLine>, index: Int,
        style: LyricStyle, face: Typeface
    ) {
        if (locked != style.desktopBarLocked) {
            locked = style.desktopBarLocked
            dragging = false
            background = if (locked) null else glass
            controls.visibility = if (locked) GONE else VISIBLE
        }
        if (locked && (!playing || index !in lines.indices)) {
            visibility = INVISIBLE
            lyrics.clear()
            return
        }
        visibility = VISIBLE
        val name = song.ifBlank { "等待音乐播放" }
        if (!locked) {
            if (title.text.toString() != name) title.text = name
            if (artist.text.toString() != singer) artist.text = singer
            play.showPlayback(playing)
        }
        val (main, secondary) = desktopBarLines(lines, index, style, name, singer)
        lyrics.bind(main, secondary, face, style)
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

    private class Lyrics(context: Context) : View(context) {
        private val density = resources.displayMetrics.density
        private val upper = TextPaint(Paint.ANTI_ALIAS_FLAG or Paint.SUBPIXEL_TEXT_FLAG)
        private val lower = TextPaint(Paint.ANTI_ALIAS_FLAG or Paint.SUBPIXEL_TEXT_FLAG)
        private var main = ""
        private var secondary = ""
        private var sizeSp = 0
        private var face: Typeface? = null
        private var upperY = 0f
        private var lowerY = 0f
        private var fittedMain = ""
        private var fittedSecond = ""

        fun clear() {
            main = ""; secondary = ""; fittedMain = ""; fittedSecond = ""
            contentDescription = null
            invalidate()
        }

        fun bind(first: String, second: String, font: Typeface, style: LyricStyle) {
            val size = style.desktopBarFontSp.coerceIn(14, 34)
            if (main == first && secondary == second && face == font && sizeSp == size &&
                upper.color == style.desktopBarHighlightColor) return
            main = first
            secondary = second
            face = font
            sizeSp = size
            contentDescription = if (second.isEmpty()) first else first + "\n" + second
            upper.typeface = Typeface.create(font, Typeface.BOLD)
            lower.typeface = font
            upper.color = style.desktopBarHighlightColor
            lower.color = 0xFFF5F5F7.toInt()
            requestLayout()
            invalidate()
        }

        private fun fit(value: String, paint: TextPaint, sp: Float, available: Float): String {
            paint.textSize = TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_SP, sp, resources.displayMetrics)
            paint.textAlign = Paint.Align.CENTER
            paint.textScaleX = 1f
            val width = paint.measureText(value)
            if (width <= available) return value
            paint.textScaleX = (available / width).coerceAtLeast(0.78f)
            return TextUtils.ellipsize(value, paint, available, TextUtils.TruncateAt.END).toString()
        }

        override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
            val width = MeasureSpec.getSize(widthMeasureSpec)
            val available = (width - 24 * density).coerceAtLeast(1f)
            fittedMain = fit(main, upper, sizeSp.toFloat(), available)
            val first = upper.fontMetrics
            upperY = 8 * density - first.ascent
            var bottom = upperY + first.descent
            if (secondary.isNotBlank()) {
                fittedSecond = fit(secondary, lower, maxOf(12f, sizeSp * 0.74f), available)
                val second = lower.fontMetrics
                lowerY = bottom + 4 * density - second.ascent
                bottom = lowerY + second.descent
            } else fittedSecond = ""
            setMeasuredDimension(width, resolveSize(ceil(bottom + 10 * density).toInt(), heightMeasureSpec))
        }

        override fun onDraw(canvas: Canvas) {
            fun line(text: String, paint: TextPaint, y: Float) {
                if (text.isEmpty()) return
                val color = paint.color
                paint.style = Paint.Style.STROKE
                paint.strokeJoin = Paint.Join.ROUND
                paint.strokeWidth = maxOf(2.4f * density, paint.textSize * 0.12f)
                paint.color = 0xEC101015.toInt()
                paint.setShadowLayer(3f * density, 0f, 1.5f * density, 0xCA000000.toInt())
                canvas.drawText(text, width / 2f, y, paint)
                paint.clearShadowLayer()
                paint.style = Paint.Style.FILL
                paint.color = color
                canvas.drawText(text, width / 2f, y, paint)
            }
            line(fittedMain, upper, upperY)
            line(fittedSecond, lower, lowerY)
        }
    }
}
