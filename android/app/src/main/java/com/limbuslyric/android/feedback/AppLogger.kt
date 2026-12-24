package com.limbuslyric.android.feedback

import android.content.Context
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.FileOutputStream
import java.io.RandomAccessFile
import java.nio.file.Files
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.format.DateTimeFormatter
import java.util.Base64
import java.util.Locale
import java.util.zip.GZIPOutputStream

data class FeedbackLogBundle(
    val date: String,
    val hasLog: Boolean,
    val fileCount: Int,
    val previewText: String,
    val summary: String,
    val gzipBase64: String,
    val rawBytes: Int,
    val compressedBytes: Int
)

/**
 * Pure-JVM daily log redactor, noise folder, and bounded gzip+base64 bundler.
 * Uses only standard Java / Kotlin APIs (API 26+ and JVM 17 unit tests).
 */
object FeedbackLogBundler {
    const val INITIAL_RAW_BUDGET = 160 * 1024
    const val MAX_B64_TARGET = 180 * 1024
    const val HARD_B64_LIMIT = 190_000
    const val MAX_SUMMARY_CHARS = 160

    private const val MAX_HEAD_READ_BYTES = 64 * 1024
    private const val MAX_TAIL_READ_BYTES = 4 * 1024 * 1024
    private const val MIN_RAW_BUDGET = 4096
    private const val EMERGENCY_MIN_BUDGET = 512
    private const val EMPTY_SUMMARY = "今天还没有可附带的排障日志，可以直接提交反馈。"
    private const val LARGE_FILE_MARKER = "[... 大文件中段已省略 ...]"
    private const val LONG_LOG_MARKER = "[... 日志较长，中段已省略 ...]"

    private val COMPACT_DATE_REGEX = Regex("""^\d{8}$""")

    private val SECRET_KV_REGEX = Regex(
        """(?i)((?:authorization)["']?[ \t]*[:=][ \t]*["']?(?:(?:Bearer|Basic|Digest|Token)[ \t]+)?|(?:set-cookie|cookie|x-api-key|api[_-]?key|access[_-]?token|refresh[_-]?token|auth[_-]?token|token|password|passwd|secret)["']?[ \t]*[:=][ \t]*["']?)([^\s,;'"}\]]+)"""
    )
    private val BEARER_REGEX = Regex("""(?i)\b(Bearer[ \t]+)([A-Za-z0-9._~+/=-]+)""")
    private val SK_KEY_REGEX = Regex("""(?i)\bsk-[A-Za-z0-9_.-]{6,}""")
    private val ANDROID_STORAGE_USER_REGEX = Regex("""/storage/emulated/\d+""")
    private val ANDROID_DATA_USER_REGEX = Regex("""/data/user/\d+""")
    private val USERS_DIR_REGEX = Regex("""(?i)(?:[a-z]:)?[\\/]+Users[\\/]+[^\\/\r\n"':|,;<>]+""")

    private val IMPORTANT_REGEX = Regex(
        """\[[EW]]|(?i:exception|error|crash|fatal)|失败|异常|超时|拒绝|启动|停止|崩溃|更新|权限"""
    )
    private val LEADING_TIMESTAMP_REGEX = Regex(
        """^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:\.\d{1,3})?\s+"""
    )
    private val NUMBER_REGEX = Regex("""\d+""")

    fun redact(text: String): String {
        if (text.isEmpty()) return text
        var result = SECRET_KV_REGEX.replace(text, "$1<REDACTED>")
        result = BEARER_REGEX.replace(result, "$1<REDACTED>")
        result = SK_KEY_REGEX.replace(result) { "<REDACTED>" }
        result = ANDROID_STORAGE_USER_REGEX.replace(result) { "/storage/emulated/<USER>" }
        result = ANDROID_DATA_USER_REGEX.replace(result) { "/data/user/<USER>" }
        result = USERS_DIR_REGEX.replace(result) { "/Users/<USER>" }
        return result
    }

    fun isImportant(line: String): Boolean = IMPORTANT_REGEX.containsMatchIn(line)

    fun foldNoise(lines: List<String>): List<String> {
        if (lines.size < 4) return lines
        val out = ArrayList<String>(lines.size)
        val run = ArrayList<String>()
        var runTemplate: String? = null

        fun flushRun() {
            if (run.isEmpty()) return
            if (run.size >= 4) {
                out.add(run.first())
                out.add("[... 已折叠 ${run.size - 2} 条重复诊断日志 ...]")
                out.add(run.last())
            } else {
                out.addAll(run)
            }
            run.clear()
            runTemplate = null
        }

        for (line in lines) {
            if (line.isBlank() || isImportant(line)) {
                flushRun()
                out.add(line)
                continue
            }
            val template = normalizeTemplate(line)
            if (runTemplate == null || runTemplate == template) {
                runTemplate = template
                run.add(line)
            } else {
                flushRun()
                runTemplate = template
                run.add(line)
            }
        }
        flushRun()
        return out
    }

    fun buildTodayBundle(
        logDir: File,
        todayDate: String = LocalDate.now().toString()
    ): FeedbackLogBundle {
        val cleanDate = todayDate.trim()
        val compact = cleanDate.replace("-", "")
        if (!COMPACT_DATE_REGEX.matches(compact)) {
            return emptyBundle(cleanDate)
        }
        if (!logDir.exists() || !logDir.isDirectory || isSymlinkSafe(logDir)) {
            return emptyBundle(cleanDate)
        }

        val candidates = listOf(
            File(logDir, "LimbusLyric_Android_${compact}.log.1"),
            File(logDir, "LimbusLyric_Android_${compact}.log")
        )

        val sections = ArrayList<Pair<String, List<String>>>(2)
        for (file in candidates) {
            if (!file.exists() || !file.isFile || isSymlinkSafe(file) || file.length() <= 0L) {
                continue
            }
            val rawLines = readBoundedLines(file)
            if (rawLines.isEmpty()) continue
            val redactedLines = rawLines
                .map { redact(it) }
                .filter { it.isNotBlank() }
            if (redactedLines.isEmpty()) continue
            val folded = foldNoise(redactedLines)
            if (folded.isNotEmpty()) {
                sections.add(file.name to folded)
            }
        }

        if (sections.isEmpty()) {
            return emptyBundle(cleanDate)
        }

        var budget = INITIAL_RAW_BUDGET
        var rawBytes: ByteArray
        var gzBytes: ByteArray
        var b64: String
        while (true) {
            rawBytes = assembleAndTrim(sections, budget)
            gzBytes = gzipCompress(rawBytes)
            b64 = Base64.getEncoder().encodeToString(gzBytes)
            if (b64.length <= MAX_B64_TARGET || budget <= MIN_RAW_BUDGET) {
                break
            }
            budget = ((budget * 4) / 5).coerceAtLeast(MIN_RAW_BUDGET)
        }

        // Guarantee we NEVER exceed server's HARD_B64_LIMIT even on incompressible input.
        while (b64.length > HARD_B64_LIMIT && budget > EMERGENCY_MIN_BUDGET) {
            budget = (budget / 2).coerceAtLeast(EMERGENCY_MIN_BUDGET)
            rawBytes = assembleAndTrim(sections, budget)
            gzBytes = gzipCompress(rawBytes)
            b64 = Base64.getEncoder().encodeToString(gzBytes)
        }
        if (b64.length > HARD_B64_LIMIT) {
            return emptyBundle(cleanDate)
        }

        val fileCount = sections.size
        val summary = (
            "$cleanDate · $fileCount 个日志文件 · 精简后 ${formatKb(rawBytes.size)} · 压缩后 ${formatKb(gzBytes.size)}"
        ).take(MAX_SUMMARY_CHARS)

        return FeedbackLogBundle(
            date = cleanDate,
            hasLog = true,
            fileCount = fileCount,
            previewText = rawBytes.toString(Charsets.UTF_8),
            summary = summary,
            gzipBase64 = b64,
            rawBytes = rawBytes.size,
            compressedBytes = gzBytes.size
        )
    }

    private fun emptyBundle(date: String): FeedbackLogBundle = FeedbackLogBundle(
        date = date,
        hasLog = false,
        fileCount = 0,
        previewText = "",
        summary = EMPTY_SUMMARY,
        gzipBase64 = "",
        rawBytes = 0,
        compressedBytes = 0
    )

    private fun normalizeTemplate(line: String): String {
        val stripped = LEADING_TIMESTAMP_REGEX.replaceFirst(line.trim(), "")
        return NUMBER_REGEX.replace(stripped, "#")
    }

    private fun isSymlinkSafe(file: File): Boolean =
        runCatching { Files.isSymbolicLink(file.toPath()) }.getOrDefault(true)

    private fun readBoundedLines(file: File): List<String> = runCatching {
        RandomAccessFile(file, "r").use { raf ->
            val size = raf.length()
            if (size <= 0L) return emptyList()
            val combinedLimit = MAX_HEAD_READ_BYTES.toLong() + MAX_TAIL_READ_BYTES.toLong()
            if (size <= combinedLimit) {
                val bytes = readUpTo(raf, size.toInt())
                decodeLines(bytes, stripBom = true)
            } else {
                val headRaw = readUpTo(raf, MAX_HEAD_READ_BYTES)
                val headTrimmed = trimTrailingPartialLine(headRaw)
                val tailOffset = (size - MAX_TAIL_READ_BYTES.toLong()).coerceAtLeast(0L)
                raf.seek(tailOffset)
                val tailRaw = readUpTo(raf, MAX_TAIL_READ_BYTES)
                val tailTrimmed = trimLeadingPartialLine(tailRaw)

                val lines = ArrayList<String>()
                lines.addAll(decodeLines(headTrimmed, stripBom = true))
                lines.add(LARGE_FILE_MARKER)
                lines.addAll(decodeLines(tailTrimmed, stripBom = false))
                lines
            }
        }
    }.getOrDefault(emptyList())

    private fun readUpTo(raf: RandomAccessFile, count: Int): ByteArray {
        if (count <= 0) return ByteArray(0)
        val buffer = ByteArray(count)
        var offset = 0
        while (offset < count) {
            val n = raf.read(buffer, offset, count - offset)
            if (n <= 0) break
            offset += n
        }
        return if (offset == count) buffer else buffer.copyOf(offset)
    }

    private fun trimTrailingPartialLine(bytes: ByteArray): ByteArray {
        var lastNewline = -1
        for (i in bytes.lastIndex downTo 0) {
            if (bytes[i] == '\n'.code.toByte()) {
                lastNewline = i
                break
            }
        }
        return if (lastNewline > 0) bytes.copyOf(lastNewline) else bytes
    }

    private fun trimLeadingPartialLine(bytes: ByteArray): ByteArray {
        var firstNewline = -1
        for (i in bytes.indices) {
            if (bytes[i] == '\n'.code.toByte()) {
                firstNewline = i
                break
            }
        }
        return if (firstNewline >= 0 && firstNewline + 1 < bytes.size) {
            bytes.copyOfRange(firstNewline + 1, bytes.size)
        } else {
            bytes
        }
    }

    private fun decodeLines(bytes: ByteArray, stripBom: Boolean): List<String> {
        if (bytes.isEmpty()) return emptyList()
        var text = String(bytes, Charsets.UTF_8)
        if (stripBom && text.startsWith("\uFEFF")) {
            text = text.substring(1)
        }
        return text.replace("\r\n", "\n").replace('\r', '\n').split('\n')
    }

    private fun assembleAndTrim(
        sections: List<Pair<String, List<String>>>,
        budgetBytes: Int
    ): ByteArray {
        val fullText = sections.joinToString("\n\n") { (name, lines) ->
            "=== $name ===\n" + lines.joinToString("\n")
        }
        val fullBytes = fullText.toByteArray(Charsets.UTF_8)
        if (fullBytes.size <= budgetBytes) {
            return fullBytes
        }

        val allLines = ArrayList<String>()
        sections.forEachIndexed { idx, (name, lines) ->
            if (idx > 0) allLines.add("")
            allLines.add("=== $name ===")
            allLines.addAll(lines)
        }

        val lineByteSizes = IntArray(allLines.size) { idx ->
            allLines[idx].toByteArray(Charsets.UTF_8).size + 1
        }
        val markerCost = LONG_LOG_MARKER.toByteArray(Charsets.UTF_8).size + 1
        val avail = (budgetBytes - markerCost * 2).coerceAtLeast(128)
        val headBudget = (avail * 20) / 100
        val tailBudget = (avail * 65) / 100
        val midBudget = (avail - headBudget - tailBudget).coerceAtLeast(0)

        var headUsed = 0
        var headEnd = 0
        while (headEnd < allLines.size && headUsed + lineByteSizes[headEnd] <= headBudget) {
            headUsed += lineByteSizes[headEnd]
            headEnd++
        }

        var tailUsed = 0
        var tailStart = allLines.size
        while (tailStart > headEnd && tailUsed + lineByteSizes[tailStart - 1] <= tailBudget) {
            tailStart--
            tailUsed += lineByteSizes[tailStart]
        }

        val midImportant = ArrayList<Int>()
        var midUsed = 0
        if (headEnd < tailStart && midBudget > 0) {
            // Walk backward in the omitted middle so recent errors/warnings are preserved first.
            for (i in (tailStart - 1) downTo headEnd) {
                val line = allLines[i]
                if (!isImportant(line)) continue
                val cost = lineByteSizes[i]
                if (midUsed + cost <= midBudget) {
                    midImportant.add(i)
                    midUsed += cost
                }
            }
            midImportant.reverse()
        }

        val outLines = ArrayList<String>(headEnd + midImportant.size + (allLines.size - tailStart) + 3)
        for (i in 0 until headEnd) {
            outLines.add(allLines[i])
        }
        if (headEnd < tailStart) {
            if (midImportant.isEmpty()) {
                outLines.add(LONG_LOG_MARKER)
            } else {
                if (midImportant.first() > headEnd) {
                    outLines.add(LONG_LOG_MARKER)
                }
                for (i in midImportant) {
                    outLines.add(allLines[i])
                }
                if (midImportant.last() < tailStart - 1) {
                    outLines.add(LONG_LOG_MARKER)
                }
            }
        }
        if (tailStart == allLines.size && headEnd < allLines.size) {
            val lastSlice = truncateUtf8Tail(allLines.last(), tailBudget.coerceAtLeast(128))
            if (lastSlice.isNotEmpty()) {
                outLines.add(lastSlice)
            }
        } else {
            for (i in tailStart until allLines.size) {
                outLines.add(allLines[i])
            }
        }

        // Edge case: if single lines exceeded the head/tail budgets, fall back to UTF-8 safe byte slicing.
        if (headEnd == 0 && tailStart == allLines.size && midImportant.isEmpty()) {
            val markerBytes = "\n$LONG_LOG_MARKER\n".toByteArray(Charsets.UTF_8)
            val sliceAvail = (budgetBytes - markerBytes.size).coerceAtLeast(0)
            if (sliceAvail <= 0) {
                return truncateUtf8Head(fullText, budgetBytes).toByteArray(Charsets.UTF_8)
            }
            val headSlice = truncateUtf8Head(fullText, (sliceAvail * 25) / 100)
            val tailSlice = truncateUtf8Tail(fullText, sliceAvail - (sliceAvail * 25) / 100)
            val fallback = "$headSlice\n$LONG_LOG_MARKER\n$tailSlice"
            return truncateUtf8Head(fallback, budgetBytes).toByteArray(Charsets.UTF_8)
        }

        val assembled = outLines.joinToString("\n")
        val assembledBytes = assembled.toByteArray(Charsets.UTF_8)
        return if (assembledBytes.size <= budgetBytes) {
            assembledBytes
        } else {
            truncateUtf8Head(assembled, budgetBytes).toByteArray(Charsets.UTF_8)
        }
    }

    private fun truncateUtf8Head(text: String, maxBytes: Int): String {
        if (maxBytes <= 0) return ""
        val bytes = text.toByteArray(Charsets.UTF_8)
        if (bytes.size <= maxBytes) return text
        var end = maxBytes
        while (end > 0 && (bytes[end].toInt() and 0xC0) == 0x80) {
            end--
        }
        return String(bytes, 0, end, Charsets.UTF_8)
    }

    private fun truncateUtf8Tail(text: String, maxBytes: Int): String {
        if (maxBytes <= 0) return ""
        val bytes = text.toByteArray(Charsets.UTF_8)
        if (bytes.size <= maxBytes) return text
        var start = bytes.size - maxBytes
        while (start < bytes.size && (bytes[start].toInt() and 0xC0) == 0x80) {
            start++
        }
        return String(bytes, start, bytes.size - start, Charsets.UTF_8)
    }

    private fun gzipCompress(data: ByteArray): ByteArray {
        val baos = ByteArrayOutputStream()
        GZIPOutputStream(baos).use { gz ->
            gz.write(data)
        }
        return baos.toByteArray()
    }

    private fun formatKb(bytes: Int): String =
        String.format(Locale.US, "%.1f KB", bytes / 1024.0)
}

object AppLogger {
    private const val MAX_ACTIVE_LOG_BYTES = 1_500_000L
    private const val RETENTION_MS = 7L * 24L * 60L * 60L * 1000L
    private const val MAX_STACK_FRAMES = 40

    private val TIME_FORMATTER: DateTimeFormatter =
        DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss.SSS", Locale.US)
    private val COMPACT_DATE_FORMATTER: DateTimeFormatter =
        DateTimeFormatter.ofPattern("yyyyMMdd", Locale.US)
    private val SAFE_DATE_CHARS = Regex("""[^0-9-]""")

    private val lock = Any()
    @Volatile private var logDir: File? = null
    @Volatile private var initialized = false

    fun init(context: Context) {
        if (initialized) return
        synchronized(lock) {
            if (initialized) return
            val appCtx = context.applicationContext
            val dir = File(appCtx.filesDir, "logs").apply { mkdirs() }
            logDir = dir
            initialized = true
            pruneOldLogs(dir)
            installCrashHandler()
        }
    }

    fun i(tag: String, message: String) {
        appendLine("I", tag, message, null)
    }

    fun w(tag: String, message: String, throwable: Throwable? = null) {
        appendLine("W", tag, message, throwable)
    }

    fun e(tag: String, message: String, throwable: Throwable? = null) {
        appendLine("E", tag, message, throwable)
    }

    fun todayDateString(): String = LocalDate.now().toString()

    fun buildTodayBundle(todayDate: String = todayDateString()): FeedbackLogBundle {
        val dir = logDir ?: return FeedbackLogBundle(
            date = todayDate.trim(),
            hasLog = false,
            fileCount = 0,
            previewText = "",
            summary = "今天还没有可附带的排障日志，可以直接提交反馈。",
            gzipBase64 = "",
            rawBytes = 0,
            compressedBytes = 0
        )
        return FeedbackLogBundler.buildTodayBundle(dir, todayDate)
    }

    fun exportRedactedLogFile(context: Context, bundle: FeedbackLogBundle): File {
        val safeDate = SAFE_DATE_CHARS.replace(bundle.date, "").ifBlank { todayDateString() }
        val diagDir = File(context.cacheDir, "diagnostics").apply { mkdirs() }
        val outFile = File(diagDir, "LimbusLyric_Android_${safeDate}.log")
        val content = bundle.previewText.ifBlank { "今天还没有记录到运行日志。" }
        outFile.writeText(content, Charsets.UTF_8)
        return outFile
    }

    private fun pruneOldLogs(dir: File) {
        runCatching {
            val cutoff = System.currentTimeMillis() - RETENTION_MS
            dir.listFiles()?.forEach { file ->
                val name = file.name
                val isLogFile = name.endsWith(".log") || name.endsWith(".log.1")
                if (!isLogFile) return@forEach
                val isLink = runCatching { Files.isSymbolicLink(file.toPath()) }.getOrDefault(true)
                if (!isLink && file.isFile) {
                    val modified = file.lastModified()
                    if (modified > 0L && modified < cutoff) {
                        file.delete()
                    }
                }
            }
        }
    }

    private fun installCrashHandler() {
        val previous = Thread.getDefaultUncaughtExceptionHandler()
        Thread.setDefaultUncaughtExceptionHandler { thread, throwable ->
            runCatching {
                val header = "Uncaught exception on thread ${thread.name} (id=${thread.id})"
                appendLine("E", "Crash", header, throwable)
            }
            previous?.uncaughtException(thread, throwable)
        }
    }

    private fun appendLine(level: String, tag: String, message: String, throwable: Throwable?) {
        val dir = logDir ?: return
        runCatching {
            val now = LocalDateTime.now()
            val timestamp = TIME_FORMATTER.format(now)
            val compactDate = COMPACT_DATE_FORMATTER.format(now)
            val cleanTag = tag.replace('\r', ' ').replace('\n', ' ').trim().ifBlank { "App" }
            val cleanMsg = message.replace("\r\n", "\n").replace('\r', '\n')
            val sb = StringBuilder(cleanMsg.length + 64)
            sb.append(timestamp).append(" [").append(level).append("] [").append(cleanTag).append("] ")
            sb.append(cleanMsg).append('\n')
            if (throwable != null) {
                appendThrowable(sb, throwable, MAX_STACK_FRAMES)
            }
            val payload = sb.toString().toByteArray(Charsets.UTF_8)

            synchronized(lock) {
                if (!dir.exists()) dir.mkdirs()
                val active = File(dir, "LimbusLyric_Android_${compactDate}.log")
                if (active.isFile && active.length() >= MAX_ACTIVE_LOG_BYTES) {
                    val rotated = File(dir, "LimbusLyric_Android_${compactDate}.log.1")
                    if (rotated.exists()) rotated.delete()
                    if (!active.renameTo(rotated)) {
                        runCatching { FileOutputStream(active, false).close() }
                    }
                }
                FileOutputStream(active, true).use { stream ->
                    stream.write(payload)
                    stream.flush()
                }
            }
        }
    }

    private fun appendThrowable(sb: StringBuilder, root: Throwable, maxFrames: Int) {
        var remaining = maxFrames
        var current: Throwable? = root
        val visited = HashSet<Throwable>()
        var depth = 0
        while (current != null && visited.add(current) && depth < 5) {
            if (depth > 0) sb.append("Caused by: ")
            sb.append(current.javaClass.name)
            val msg = current.message
            if (!msg.isNullOrBlank()) {
                sb.append(": ").append(msg.replace("\r\n", " ").replace('\n', ' '))
            }
            sb.append('\n')
            val frames = current.stackTrace
            val count = minOf(frames.size, remaining)
            for (i in 0 until count) {
                sb.append("    at ").append(frames[i]).append('\n')
            }
            remaining -= count
            if (frames.size > count) {
                sb.append("    ... ").append(frames.size - count).append(" more\n")
            }
            if (remaining <= 0) break
            current = current.cause
            depth++
        }
    }
}
