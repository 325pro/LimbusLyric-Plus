package com.limbuslyric.android

import android.app.Application
import android.graphics.Typeface
import android.net.Uri
import android.os.Build
import android.provider.OpenableColumns
import android.util.AtomicFile
import android.widget.Toast
import com.limbuslyric.android.community.CommunityPluginManager
import com.limbuslyric.android.feedback.AppLogger
import com.limbuslyric.android.feedback.FeedbackClient
import com.limbuslyric.android.lyrics.LyricRepository
import com.limbuslyric.android.lyrics.LyricResult
import com.limbuslyric.android.media.MediaSessionTracker
import com.limbuslyric.android.update.AppUpdater
import com.limbuslyric.android.overlay.*
import kotlinx.coroutines.*
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.update
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.IOException
import kotlin.random.Random

internal fun migrateIslandDisplay(legacyDisplay: Display, legacyDualLine: Boolean): Display = when {
    legacyDisplay == Display.TRANSLATION -> Display.TRANSLATION
    legacyDualLine -> Display.BOTH
    else -> Display.ORIGINAL
}

data class OverlayStatus(val running: Boolean = false, val source: String = "", val line: String = "")

data class AnnouncementPrefs(
    val lastSeenVersion: String = "",
    val suppressAnnouncements: Boolean = false
)

class LimbusApp : Application() {
    val updater by lazy { AppUpdater(this) }
    val communityPlugin by lazy { CommunityPluginManager(this) }
    val feedbackClient by lazy { FeedbackClient() }
    val tracker by lazy { MediaSessionTracker(this) }
    val repository by lazy { LyricRepository(filesDir) }
    val style = MutableStateFlow(LyricStyle())
    val displayAreaGuidePulse = MutableStateFlow(0L)
    val fonts = MutableStateFlow<Map<String, Typeface>>(emptyMap())
    val demo = MutableStateFlow(false)
    val status = MutableStateFlow(OverlayStatus())
    val retry = MutableStateFlow(0)
    val skipNextSource = MutableStateFlow(0)
    val customChanged = MutableStateFlow(0)
    val activeLyrics = MutableStateFlow<Pair<String, LyricResult>>("" to LyricResult(""))
    val offsets = MutableStateFlow<Map<String, Int>>(emptyMap())
    private val offsetFile by lazy { AtomicFile(File(filesDir, "lyric_offsets.json")) }
    private val offsetWrites = Channel<Map<String, Int>>(Channel.CONFLATED)
    private val io = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    val appearance = MutableStateFlow(AppAppearance())
    val announcementPrefs = MutableStateFlow(AnnouncementPrefs())
    internal val backgroundImage by lazy { AppBackground(this) }
    val backgroundRevision = MutableStateFlow(0L)
    val hasCustomBackground = MutableStateFlow(false)
    val backgroundBusy = MutableStateFlow(false)
    private val saves = Channel<Unit>(Channel.CONFLATED)
    private val settings by lazy { AtomicFile(File(filesDir, "settings.json")) }
    private val fontDir by lazy { File(filesDir, "fonts").apply { mkdirs() } }

    override fun onCreate() {
        super.onCreate()
        AppLogger.init(this)
        AppLogger.i(
            "App",
            "LimbusLyric Android 启动 · SDK=${Build.VERSION.SDK_INT} (${Build.VERSION.RELEASE}) · " +
                "device=${Build.MANUFACTURER} ${Build.MODEL}"
        )
        offsets.value = runCatching {
            val json = JSONObject(offsetFile.readFully().toString(Charsets.UTF_8))
            buildMap<String, Int> {
                for (key in json.keys()) {
                    val ms = json.optLong(key, 0L).coerceIn(-10000L, 10000L).toInt()
                    if (ms != 0) put(key, ms)
                }
            }
        }.getOrDefault(emptyMap())
        io.launch {
            for (snapshot in offsetWrites) runCatching {
                val bytes = JSONObject(snapshot).toString().toByteArray()
                val stream = offsetFile.startWrite()
                try {
                    stream.write(bytes)
                    offsetFile.finishWrite(stream)
                } catch (e: IOException) {
                    offsetFile.failWrite(stream)
                }
            }
        }
        val saved = runCatching { JSONObject(settings.readFully().toString(Charsets.UTF_8)) }
            .onFailure {
                if (File(filesDir, "settings.json").exists()) {
                    AppLogger.w("App", "读取 settings.json 失败，使用默认设置", it)
                }
            }
            .getOrDefault(JSONObject())
        style.value = runCatching { decode(saved) }
            .onFailure { AppLogger.w("App", "解析悬浮样式配置失败，已回退默认配置", it) }
            .getOrDefault(LyricStyle())
        val defaults = AppAppearance()
        appearance.value = AppAppearance(
            appBgThemeId = saved.optString("appBgThemeId", defaults.appBgThemeId).takeIf {
                it in setOf("rose_night", "ocean_indigo", "emerald_forest", "sunset_amber",
                    "sakura_violet", "pure_oled", "custom")
            } ?: defaults.appBgThemeId,
            appBgCustomColor = saved.optInt("appBgCustomColor", defaults.appBgCustomColor) or 0xFF000000.toInt(),
            appBgImageEnabled = saved.optBoolean("appBgImageEnabled", defaults.appBgImageEnabled),
            appBgShowDefaultArt = saved.optBoolean("appBgShowDefaultArt", defaults.appBgShowDefaultArt),
            appBgImageAlpha = saved.optInt("appBgImageAlpha", defaults.appBgImageAlpha).coerceIn(10, 80)
        )
        announcementPrefs.value = AnnouncementPrefs(
            lastSeenVersion = saved.optString("announcementLastSeenVersion", "").trim(),
            suppressAnnouncements = saved.optBoolean("announcementSuppressed", false)
        )
        io.launch { hasCustomBackground.value = backgroundImage.exists() }
        io.launch {
            for (signal in saves) runCatching {
                val out = settings.startWrite()
                try {
                    out.write(encode(style.value).toString().toByteArray())
                    settings.finishWrite(out)
                } catch (e: IOException) {
                    settings.failWrite(out)
                }
            }
        }
        io.launch {
            fontDir.listFiles()?.filter { it.extension.lowercase() in listOf("ttf", "otf") }?.forEach { file ->
                runCatching { Typeface.createFromFile(file) }.getOrNull()?.let { face ->
                    fonts.update { it + (file.name to face) }
                }
            }
        }
    }

    fun change(s: LyricStyle) {
        style.value = s
        saves.trySend(Unit)
    }

    fun flashDisplayAreaGuide() {
        displayAreaGuidePulse.value = System.nanoTime()
    }

    fun changeAppearance(next: AppAppearance) {
        appearance.value = next
        saves.trySend(Unit)
    }

    fun markAnnouncementSeen(version: String, suppress: Boolean? = null) {
        val clean = version.trim()
        announcementPrefs.update { current ->
            current.copy(
                lastSeenVersion = clean.ifBlank { current.lastSeenVersion },
                suppressAnnouncements = suppress ?: current.suppressAnnouncements
            )
        }
        saves.trySend(Unit)
    }

    fun setSuppressAnnouncements(suppress: Boolean) {
        announcementPrefs.update { it.copy(suppressAnnouncements = suppress) }
        saves.trySend(Unit)
    }

    fun importBackground(uri: Uri) = updateBackground(uri)

    fun clearBackground() = updateBackground(null)

    private fun updateBackground(uri: Uri?) {
        if (!backgroundBusy.compareAndSet(false, true)) return
        io.launch {
            val result = runCatching {
                if (uri == null) backgroundImage.clear() else backgroundImage.importImage(uri)
            }
            withContext(Dispatchers.Main.immediate) {
                if (result.isSuccess) {
                    hasCustomBackground.value = uri != null
                    backgroundRevision.value++
                    val current = appearance.value
                    changeAppearance(if (uri == null) current.copy(
                        appBgImageEnabled = false, appBgShowDefaultArt = true
                    ) else current.copy(appBgImageEnabled = true))
                } else {
                    val message = if (uri == null) "无法清除背景图片，请重试" else "无法导入图片，请换一张图片重试"
                    Toast.makeText(this@LimbusApp, message, Toast.LENGTH_SHORT).show()
                }
                backgroundBusy.value = false
            }
        }
    }

    fun offsetFor(key: String): Int = offsets.value[key] ?: 0

    @Synchronized
    fun adjustOffset(key: String, deltaMs: Int) {
        if (key.isBlank()) return
        val current = offsetFor(key)
        val ms = adjustedOffset(current, deltaMs)
        if (ms == current) return
        val next = if (ms == 0) offsets.value - key else offsets.value + (key to ms)
        offsets.value = next
        offsetWrites.trySend(next)
    }

    @Synchronized
    fun resetOffset(key: String) = adjustOffset(key, -offsetFor(key))

    fun reroll() = change(style.value.copy(seed = Random.nextInt()))

    fun faceFor(song: String, s: LyricStyle, available: Map<String, Typeface>): Typeface {
        val chosen = if (s.randomFont) available.keys.sorted().randomOrNull(Random(TypographyEngine.songSeed(song, s)))
            else s.font
        return chosen?.let { available[it] } ?: Typeface.DEFAULT_BOLD
    }

    suspend fun importFont(uri: Uri): String = withContext(Dispatchers.IO) {
        val raw = contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use {
            if (it.moveToFirst()) it.getString(0) else null
        } ?: throw IOException("无法读取文件名")
        val ext = raw.substringAfterLast('.', "").lowercase()
        require(ext == "ttf" || ext == "otf") { "请选择 TTF 或 OTF 字体" }
        val base = raw.substringBeforeLast('.').replace(Regex("""[^\p{L}\p{N} _.-]"""), "_").take(48).ifBlank { "字体" }
        val temp = File.createTempFile("import", ".tmp", fontDir)
        try {
            val input = contentResolver.openInputStream(uri) ?: throw IOException("无法打开字体")
            input.use { src ->
                temp.outputStream().use { dst ->
                    val buf = ByteArray(32768)
                    var total = 0L
                    while (true) {
                        val n = src.read(buf)
                        if (n < 0) break
                        total += n
                        require(total <= 32L * 1024 * 1024) { "字体不能超过 32 MB" }
                        dst.write(buf, 0, n)
                    }
                }
            }
            val face = Typeface.createFromFile(temp)
            var file = File(fontDir, "$base.$ext")
            var i = 1
            while (file.exists()) file = File(fontDir, base + "-" + (i++).toString() + "." + ext)
            if (!temp.renameTo(file)) throw IOException("字体保存失败")
            fonts.update { it + (file.name to face) }
            file.name
        } finally { temp.delete() }
    }

    suspend fun deleteFont(name: String) {
        if (name !in fonts.value) return
        withContext(Dispatchers.IO) {
            val file = File(fontDir, name)
            if (file.exists() && !file.delete()) throw IOException("删除失败")
        }
        fonts.update { it - name }
        if (style.value.font == name) change(style.value.copy(font = ""))
    }

    private fun encode(s: LyricStyle) = JSONObject().apply {
        val bg = appearance.value
        val announcement = announcementPrefs.value
        put("appBgThemeId", bg.appBgThemeId)
        put("appBgCustomColor", bg.appBgCustomColor)
        put("appBgImageEnabled", bg.appBgImageEnabled)
        put("appBgShowDefaultArt", bg.appBgShowDefaultArt)
        put("appBgImageAlpha", bg.appBgImageAlpha)
        put("announcementLastSeenVersion", announcement.lastSeenVersion)
        put("announcementSuppressed", announcement.suppressAnnouncements)
        put("base", s.baseFontSizeSp)
        put("lineRandom", s.lineRandomEnabled); put("lineMode", s.lineMode.name)
        put("lineDelta", s.lineDelta); put("lineMin", s.lineMin); put("lineMax", s.lineMax)
        put("charRandom", s.charRandomEnabled); put("charMode", s.charMode.name)
        put("charDelta", s.charDelta); put("charMin", s.charMin); put("charMax", s.charMax)
        put("pattern", s.pattern.name); put("palette", s.palette.name); put("color", s.fixedColor)
        put("seed", s.seed); put("font", s.font); put("randomFont", s.randomFont)
        put("spacing", s.spacing); put("minStay", s.minStayMs); put("fade", s.fadeMs)
        put("randomPosition", s.randomPosition); put("guard", s.edgeGuard)
        put("tiltEnabled", s.tiltEnabled); put("maxTiltDeg", s.maxTiltDeg)
        put("perspectiveEnabled", s.perspectiveEnabled); put("perspectiveStrength", s.perspectiveStrength)
        put("staggerMs", s.staggerMs)
        put("entranceStyle", s.entranceStyle.name)
        put("exitStyle", s.exitStyle.name)
        put("exitFlavor", s.exitFlavor.coerceIn(0, 100))
        put("mixedSource", s.mixedSource)
        put("primarySource", s.primarySource.name)
        put("sourcePriority", JSONArray(LyricSource.normalize(s.sourcePriority).map { it.name }))
        put("stroke", s.stroke); put("glow", s.glow); put("display", s.display.name)
        put("overlayMode", s.overlayMode.name)
        put("desktopBarLocked", s.desktopBarLocked)
        put("desktopBarDoubleTapUnlock", s.desktopBarDoubleTapUnlock)
        put("desktopBarYFraction", s.desktopBarYFraction.coerceIn(0.04f, 0.88f).toDouble())
        put("desktopBarFontSp", s.desktopBarFontSp.coerceIn(14, 34))
        put("desktopBarHighlightColor", s.desktopBarHighlightColor)
        put("desktopBarDualLine", s.desktopBarDualLine)
        put("desktopBarDisplay", s.desktopBarDisplay.name)
        put("desktopBarMotion", s.desktopBarMotion.name)
        put("pauseHideEnabled", s.pauseHideEnabled)
        put("pauseHideTimeoutSec", s.pauseHideTimeoutSec.coerceIn(0, 300))
        put("islandLocked", s.islandLocked)
        put("islandNotchStyle", s.islandNotchStyle)
        put("islandDualLine", s.islandDisplay == Display.BOTH)
        put("islandDisplay", s.islandDisplay.name)
        put("islandWidthDp", s.islandWidthDp.coerceIn(180, 420))
        put("islandHeightDp", if (s.islandHeightDp <= 0) 0 else s.islandHeightDp.coerceIn(32, 110))
        put("islandFontSp", s.islandFontSp.coerceIn(12, 22))
        put("islandMotion", s.islandMotion.name)
        put("islandOffsetXDp", s.islandOffsetXDp.coerceIn(-120, 120))
        put("islandOffsetYDp", s.islandOffsetYDp.coerceIn(0, 96))
        put("islandAccentColor", s.islandAccentColor or 0xFF000000.toInt())
        val customArea = DisplayAreaMath.sanitizeCustom(
            s.displayAreaLeft, s.displayAreaTop, s.displayAreaRight, s.displayAreaBottom
        )
        put("displayAreaAnchor", s.displayAreaAnchor.name)
        put("displayAreaPercent", s.displayAreaPercent.coerceIn(DisplayAreaMath.MIN_PERCENT, DisplayAreaMath.MAX_PERCENT))
        put("displayAreaTop", customArea.top.toDouble())
        put("displayAreaBottom", customArea.bottom.toDouble())
        put("displayAreaLeft", customArea.left.toDouble())
        put("displayAreaRight", customArea.right.toDouble())
    }

    private inline fun <reified T : Enum<T>> JSONObject.choice(key: String, fallback: T): T =
        enumValues<T>().firstOrNull { it.name == optString(key) } ?: fallback

    private fun decode(j: JSONObject) = with(j) {
        val d = LyricStyle()
        val priority = optJSONArray("sourcePriority") ?: JSONArray()
        val sources = (0 until priority.length()).mapNotNull { index ->
            LyricSource.entries.firstOrNull { it.name == priority.optString(index) }
        }
        val customArea = DisplayAreaMath.sanitizeCustom(
            optDouble("displayAreaLeft", d.displayAreaLeft.toDouble()).toFloat(),
            optDouble("displayAreaTop", d.displayAreaTop.toDouble()).toFloat(),
            optDouble("displayAreaRight", d.displayAreaRight.toDouble()).toFloat(),
            optDouble("displayAreaBottom", d.displayAreaBottom.toDouble()).toFloat()
        )
        val legacyDisplay = choice("display", d.display)
        val decodedDesktopBarDisplay = choice("desktopBarDisplay", legacyDisplay)
        val legacyIslandDual = optBoolean("islandDualLine", d.islandDualLine)
        val migratedIsland = migrateIslandDisplay(legacyDisplay, legacyIslandDual)
        val decodedIslandDisplay = if (has("islandDisplay")) {
            choice("islandDisplay", migratedIsland)
        } else {
            migratedIsland
        }
        LyricStyle(
            overlayMode = choice("overlayMode", d.overlayMode),
            desktopBarLocked = optBoolean("desktopBarLocked", d.desktopBarLocked),
            desktopBarDoubleTapUnlock = optBoolean("desktopBarDoubleTapUnlock", d.desktopBarDoubleTapUnlock),
            desktopBarYFraction = optDouble("desktopBarYFraction", d.desktopBarYFraction.toDouble())
                .toFloat().takeIf { it.isFinite() }?.coerceIn(0.04f, 0.88f) ?: d.desktopBarYFraction,
            desktopBarFontSp = optInt("desktopBarFontSp", d.desktopBarFontSp).coerceIn(14, 34),
            desktopBarHighlightColor = optInt("desktopBarHighlightColor", d.desktopBarHighlightColor) or 0xFF000000.toInt(),
            desktopBarDualLine = optBoolean("desktopBarDualLine", d.desktopBarDualLine),
            desktopBarDisplay = decodedDesktopBarDisplay,
            desktopBarMotion = choice("desktopBarMotion", d.desktopBarMotion),
            pauseHideEnabled = optBoolean("pauseHideEnabled", d.pauseHideEnabled),
            pauseHideTimeoutSec = optInt("pauseHideTimeoutSec", d.pauseHideTimeoutSec).coerceIn(0, 300),
            islandLocked = optBoolean("islandLocked", d.islandLocked),
            islandNotchStyle = optBoolean("islandNotchStyle", d.islandNotchStyle),
            islandDualLine = decodedIslandDisplay == Display.BOTH,
            islandDisplay = decodedIslandDisplay,
            islandWidthDp = optInt("islandWidthDp", d.islandWidthDp).coerceIn(180, 420),
            islandHeightDp = optInt("islandHeightDp", d.islandHeightDp).let { if (it <= 0) 0 else it.coerceIn(32, 110) },
            islandFontSp = optInt("islandFontSp", d.islandFontSp).coerceIn(12, 22),
            islandMotion = choice("islandMotion", d.islandMotion),
            islandOffsetXDp = optInt("islandOffsetXDp", d.islandOffsetXDp).coerceIn(-120, 120),
            islandOffsetYDp = optInt("islandOffsetYDp", d.islandOffsetYDp).coerceIn(0, 96),
            islandAccentColor = optInt("islandAccentColor", d.islandAccentColor) or 0xFF000000.toInt(),
            displayAreaAnchor = choice("displayAreaAnchor", d.displayAreaAnchor),
            displayAreaPercent = optInt("displayAreaPercent", d.displayAreaPercent)
                .coerceIn(DisplayAreaMath.MIN_PERCENT, DisplayAreaMath.MAX_PERCENT),
            displayAreaTop = customArea.top,
            displayAreaBottom = customArea.bottom,
            displayAreaLeft = customArea.left,
            displayAreaRight = customArea.right,
            mixedSource = optBoolean("mixedSource", d.mixedSource),
            primarySource = choice("primarySource", d.primarySource),
            sourcePriority = LyricSource.normalize(sources),
            baseFontSizeSp = optInt("base", 30).coerceIn(16, 64),
            lineRandomEnabled = optBoolean("lineRandom", false), lineMode = choice("lineMode", d.lineMode),
            lineDelta = optInt("lineDelta", 20).coerceIn(5, 80),
            lineMin = optInt("lineMin", 24).coerceIn(16, 64), lineMax = optInt("lineMax", 40).coerceIn(16, 64),
            charRandomEnabled = optBoolean("charRandom", true), charMode = choice("charMode", d.charMode),
            charDelta = optInt("charDelta", 25).coerceIn(5, 80),
            charMin = optInt("charMin", 22).coerceIn(16, 64), charMax = optInt("charMax", 40).coerceIn(16, 64),
            pattern = choice("pattern", d.pattern), palette = choice("palette", d.palette),
            fixedColor = optInt("color", d.fixedColor), seed = optInt("seed"),
            font = optString("font", ""), randomFont = optBoolean("randomFont"),
            spacing = optInt("spacing", d.spacing).coerceIn(-4, 24),
            minStayMs = optInt("minStay", 1200).coerceIn(0, 5000), fadeMs = optInt("fade", 520).coerceIn(0, 2500),
            randomPosition = optBoolean("randomPosition", true), edgeGuard = optBoolean("guard", true),
            tiltEnabled = optBoolean("tiltEnabled", d.tiltEnabled),
            maxTiltDeg = optInt("maxTiltDeg", d.maxTiltDeg).coerceIn(0, 35),
            perspectiveEnabled = optBoolean("perspectiveEnabled", d.perspectiveEnabled),
            perspectiveStrength = optInt("perspectiveStrength", d.perspectiveStrength).coerceIn(0, 55),
            staggerMs = optInt("staggerMs", d.staggerMs).coerceIn(0, 120),
            entranceStyle = choice("entranceStyle", d.entranceStyle),
            exitStyle = choice("exitStyle", d.exitStyle),
            exitFlavor = optInt("exitFlavor", d.exitFlavor).coerceIn(0, 100),
            stroke = optBoolean("stroke", d.stroke), glow = optBoolean("glow", true), display = choice("display", d.display)
        )
    }
}
