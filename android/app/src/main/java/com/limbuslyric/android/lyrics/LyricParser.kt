package com.limbuslyric.android.lyrics

import kotlin.math.abs

data class LyricLine(val timeMs: Long, val text: String, val translation: String = "")

object LyricParser {
    private val stamp = Regex("""\[(\d{1,5}):([0-5]?\d)(?:[.:](\d{1,3}))?]""")
    private val inlineTime = Regex("""<\d+:\d+(?:[.:]\d+)?>|[<(]\d+,\d+(?:,\d+)?[>)]""")
    private val offset = Regex("""(?i)\[offset:\s*([+-]?\d{1,9})]""")

    fun format(lines: List<LyricLine>): String = buildString {
        for (line in lines) {
            val ms = line.timeMs.coerceAtLeast(0L)
            // Keep the third digit only when centiseconds would lose precision.
            val fraction = (ms % 1000).toString().padStart(3, '0').removeSuffix("0")
            val tag = "[" + (ms / 60000).toString().padStart(2, '0') + ":" +
                (ms / 1000 % 60).toString().padStart(2, '0') + "." + fraction + "] "
            if (isNotEmpty()) append('\n')
            append(tag).append(line.text)
            if (line.translation.isNotBlank()) append('\n').append(tag).append(line.translation)
        }
    }

    private fun timed(lrc: String): List<LyricLine> {
        val shift = offset.find(lrc)?.groupValues?.get(1)?.toLongOrNull() ?: 0L
        val rows = sortedMapOf<Long, MutableList<String>>()
        for (line in lrc.lineSequence()) {
            val text = stamp.replace(line, "").replace(inlineTime, "").trim().trimStart('\uFEFF')
            if (text.isBlank()) continue
            // Repeated tags on one line are duplicates. Two separate lines may be
            // an original and a translation with identical text (names, refrains).
            val seen = mutableSetOf<Long>()
            for (match in stamp.findAll(line)) {
                val (m, s, fraction) = match.destructured
                val ms = (m.toLong() * 60 + s.toLong()) * 1000 + fraction.padEnd(3, '0').toLong()
                val time = (ms + shift).coerceAtLeast(0)
                if (seen.add(time)) rows.getOrPut(time) { mutableListOf() }.add(text)
            }
        }
        return rows.map { (ms, words) -> LyricLine(ms, words.first(), words.drop(1).joinToString(" / ")) }
    }

    fun parse(lrc: String, translation: String = ""): List<LyricLine> {
        val main = timed(lrc)
        if (translation.isBlank() || main.isEmpty()) return main
        val candidates = java.util.TreeMap<Long, LyricLine>()
        main.filter { it.translation.isEmpty() }.forEach { candidates[it.timeMs] = it }
        val matches = mutableMapOf<Long, String>()
        val translated = timed(translation)
        // Reserve exact pairs before allowing a nearby line to borrow a translation.
        for (exact in listOf(true, false)) {
            for (line in translated) {
                if (!exact && matches.containsKey(line.timeMs)) continue
                val closest = if (exact) candidates[line.timeMs] else
                    listOfNotNull(candidates.floorEntry(line.timeMs)?.value,
                        candidates.ceilingEntry(line.timeMs)?.value).minByOrNull { abs(it.timeMs - line.timeMs) }
                if (closest != null && abs(closest.timeMs - line.timeMs) <= 450) {
                    candidates.remove(closest.timeMs)
                    matches[closest.timeMs] = if (closest.text == line.text) "" else line.text
                }
            }
        }
        return main.map { it.copy(translation = matches[it.timeMs] ?: it.translation) }
    }
}
