package com.limbuslyric.android.overlay

/** Times are monotonic milliseconds on the overlay's pause-aware visual clock. */
class MinStayController {
    data class Row(val index: Int, val born: Long, val fadeAt: Long? = null) {
        fun opacity(now: Long, fadeMs: Int): Float {
            val incoming = ((now - born) / 150f).coerceIn(0f, 1f)
            val outgoing = fadeAt?.let {
                if (now < it) 1f else if (fadeMs <= 0) 0f
                else (1f - (now - it).toFloat() / fadeMs).coerceIn(0f, 1f)
            } ?: 1f
            return incoming * outgoing
        }
    }

    private val rows = mutableListOf<Row>()
    val current: Int get() = rows.lastOrNull { it.fadeAt == null }?.index ?: -1

    fun clear() = rows.clear()

    fun change(index: Int, now: Long, minStayMs: Int, discontinuity: Boolean = false) {
        if (discontinuity || (current >= 0 && index != current && index != current + 1)) clear()
        if (index == current) return
        val last = rows.lastOrNull()
        if (last != null && last.fadeAt == null) {
            rows[rows.lastIndex] = last.copy(fadeAt = maxOf(now, last.born + minStayMs.coerceIn(0, 5000)))
        }
        if (index >= 0) rows.add(Row(index, now))
        while (rows.size > 8) rows.removeAt(0)
    }

    fun visible(now: Long, fadeMs: Int): List<Row> {
        rows.removeAll { it.fadeAt != null && now >= it.fadeAt + fadeMs.coerceAtLeast(0) }
        return rows.toList()
    }
}
