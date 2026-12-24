package com.limbuslyric.android.feedback

import android.os.Build
import com.limbuslyric.android.Access
import com.limbuslyric.android.LimbusApp
import com.limbuslyric.android.overlay.DisplayAreaMath
import com.limbuslyric.android.overlay.OverlayMode
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.ResponseBody
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.io.IOException
import java.util.concurrent.TimeUnit

const val FEEDBACK_API_URL = "https://aiwuxian.cc/app/api/feedback"
const val FEEDBACK_WEB_URL = "https://aiwuxian.cc/app/#/feedback"
const val FEEDBACK_PLATFORM = "Android 手机版（内置反馈）"
val FEEDBACK_CATEGORIES = listOf("问题反馈", "歌词与同步", "显示与悬浮窗", "功能建议", "社区广场")

data class FeedbackEnvironment(
    val versionName: String,
    val versionCode: Long,
    val envSummary: String,
    val detailText: String
)

data class FeedbackDraft(
    val category: String,
    val content: String,
    val contact: String,
    val attachLog: Boolean
)

sealed class FeedbackSubmitResult {
    data class Success(val id: Int, val attachedLog: Boolean) : FeedbackSubmitResult()
    data class Failure(val message: String) : FeedbackSubmitResult()
}

/**
 * Pure-JVM feedback JSON payload builder & server response parser.
 * Zero Android dependencies so it runs directly in local JVM unit tests.
 */
object FeedbackPayloadBuilder {
    const val MAX_CONTENT_CHARS = 2000
    const val MAX_PLAIN_BODY_BYTES = 8192
    const val MAX_ATTACHED_BODY_BYTES = 240 * 1024

    private const val MAX_PLATFORM_CHARS = 60
    private const val MAX_CATEGORY_CHARS = 40
    private const val MAX_VERSION_CHARS = 32
    private const val MAX_ENV_CHARS = 80
    private const val MAX_CONTACT_CHARS = 80
    private const val MAX_LOG_SUMMARY_CHARS = 160

    data class BuiltPayload(
        val json: String,
        val attachedLog: Boolean,
        val userTextTooLong: Boolean = false
    )

    fun build(
        env: FeedbackEnvironment,
        draft: FeedbackDraft,
        logBundle: FeedbackLogBundle?
    ): BuiltPayload {
        val userText = draft.content.trim()
        val detail = env.detailText.trim()

        if (userText.length > MAX_CONTENT_CHARS) {
            return BuiltPayload(json = "", attachedLog = false, userTextTooLong = true)
        }

        val platform = FEEDBACK_PLATFORM.take(MAX_PLATFORM_CHARS)
        val category = draft.category.trim().ifBlank { "问题反馈" }.take(MAX_CATEGORY_CHARS)
        val cleanVersion = env.versionName.trim().removePrefix("v").removePrefix("V").ifBlank { "0" }
        val version = "v$cleanVersion".take(MAX_VERSION_CHARS)
        val envField = env.envSummary.trim().take(MAX_ENV_CHARS)
        val contact = draft.contact.trim().take(MAX_CONTACT_CHARS)

        fun makeJson(
            contentValue: String,
            includeLog: Boolean,
            logB64: String,
            logSummary: String
        ): String {
            val obj = JSONObject()
            obj.put("platform", platform)
            obj.put("category", category)
            obj.put("version", version)
            obj.put("env", envField)
            obj.put("contact", contact)
            obj.put("content", contentValue)
            if (includeLog) {
                obj.put("log_gzip_b64", logB64)
                obj.put("log_summary", logSummary)
            }
            return obj.toString()
        }

        // First verify the user's own description alone fits inside the non-log body limit.
        val userOnlyJson = makeJson(userText, false, "", "")
        if (userOnlyJson.toByteArray(Charsets.UTF_8).size > MAX_PLAIN_BODY_BYTES) {
            return BuiltPayload(json = "", attachedLog = false, userTextTooLong = true)
        }

        // Append diagnostic details while NEVER truncating userText and keeping plain JSON <= 8192 bytes.
        var finalContent = userText
        if (detail.isNotEmpty() && userText.length + 2 < MAX_CONTENT_CHARS) {
            val maxDetailChars = MAX_CONTENT_CHARS - userText.length - 2
            val clippedDetail = safePrefix(detail, maxDetailChars)
            val fullCombined = "$userText\n\n$clippedDetail".trimEnd()
            val fullPlainBytes = makeJson(fullCombined, false, "", "").toByteArray(Charsets.UTF_8).size
            if (fullPlainBytes <= MAX_PLAIN_BODY_BYTES) {
                finalContent = fullCombined
            } else {
                var lo = 0
                var hi = clippedDetail.length
                while (lo < hi) {
                    val mid = (lo + hi + 1) / 2
                    val prefix = safePrefix(clippedDetail, mid)
                    val candidate = if (prefix.isEmpty()) userText else "$userText\n\n$prefix".trimEnd()
                    val candidateBytes = makeJson(candidate, false, "", "").toByteArray(Charsets.UTF_8).size
                    if (candidateBytes <= MAX_PLAIN_BODY_BYTES) {
                        lo = mid
                    } else {
                        hi = mid - 1
                    }
                }
                val bestPrefix = safePrefix(clippedDetail, lo)
                finalContent = if (bestPrefix.isEmpty()) userText else "$userText\n\n$bestPrefix".trimEnd()
            }
        }

        val canAttach = draft.attachLog &&
            logBundle != null &&
            logBundle.hasLog &&
            logBundle.gzipBase64.isNotEmpty() &&
            logBundle.gzipBase64.length <= FeedbackLogBundler.HARD_B64_LIMIT

        if (canAttach) {
            val logB64 = logBundle!!.gzipBase64
            val logSummary = logBundle.summary.trim().take(MAX_LOG_SUMMARY_CHARS)
            val attachedJson = makeJson(finalContent, true, logB64, logSummary)
            if (attachedJson.toByteArray(Charsets.UTF_8).size <= MAX_ATTACHED_BODY_BYTES) {
                return BuiltPayload(json = attachedJson, attachedLog = true, userTextTooLong = false)
            }
            val attachedUserOnly = makeJson(userText, true, logB64, logSummary)
            if (attachedUserOnly.toByteArray(Charsets.UTF_8).size <= MAX_ATTACHED_BODY_BYTES) {
                return BuiltPayload(json = attachedUserOnly, attachedLog = true, userTextTooLong = false)
            }
        }

        val plainJson = makeJson(finalContent, false, "", "")
        return BuiltPayload(json = plainJson, attachedLog = false, userTextTooLong = false)
    }

    fun parseServerResponse(
        statusCode: Int,
        body: String,
        attachedLog: Boolean
    ): FeedbackSubmitResult {
        val obj = runCatching { JSONObject(body) }.getOrNull()
        if (obj != null) {
            val ok = obj.opt("ok") == true
            val rawId = if (obj.has("id")) obj.opt("id") else null
            val validId = when (rawId) {
                is Int -> rawId
                is Long -> if (rawId in Int.MIN_VALUE..Int.MAX_VALUE) rawId.toInt() else null
                else -> null
            }
            if (statusCode == 200 && ok && validId != null) {
                return FeedbackSubmitResult.Success(validId, attachedLog)
            }
            val serverError = (obj.opt("error") as? String)?.trim().orEmpty()
            if (serverError.isNotEmpty()) {
                return FeedbackSubmitResult.Failure(serverError.take(300))
            }
        }
        return FeedbackSubmitResult.Failure("暂时无法确认提交结果，请稍后再试。")
    }

    private fun safePrefix(text: String, maxChars: Int): String {
        if (maxChars <= 0) return ""
        if (text.length <= maxChars) return text
        var end = maxChars
        if (end > 0 && Character.isHighSurrogate(text[end - 1])) {
            end--
        }
        return text.substring(0, end)
    }
}

object FeedbackDiagnostics {
    fun collect(app: LimbusApp, access: Access): FeedbackEnvironment {
        val update = app.updater.state.value
        val style = app.style.value
        val status = app.status.value
        val playback = app.tracker.playback.value
        val community = app.communityPlugin.state.value

        val dm = app.resources.displayMetrics
        val width = dm.widthPixels
        val height = dm.heightPixels
        val dpi = dm.densityDpi

        val androidRelease = Build.VERSION.RELEASE.orEmpty().ifBlank { "?" }
        val sdkInt = Build.VERSION.SDK_INT
        val abi = Build.SUPPORTED_ABIS?.firstOrNull().orEmpty().ifBlank { "unknown" }
        val manufacturer = Build.MANUFACTURER.orEmpty().trim()
        val model = Build.MODEL.orEmpty().trim()
        val deviceName = when {
            manufacturer.isBlank() && model.isBlank() -> "Unknown"
            manufacturer.isBlank() -> model
            model.isBlank() -> manufacturer
            model.startsWith(manufacturer, ignoreCase = true) -> model
            else -> "$manufacturer $model"
        }
        val deviceShort = deviceName.take(24)

        val cleanVersion = update.currentVersion.trim().removePrefix("v").ifBlank { "0" }
        val modeLabel = if (style.overlayMode == OverlayMode.DESKTOP_BAR) "经典桌面歌词" else "3D艺术提词"
        val modeShort = if (style.overlayMode == OverlayMode.DESKTOP_BAR) "桌面歌词" else "3D提词"
        val runningLabel = if (status.running) "运行中" else "待机"
        val displayAreaBadge = DisplayAreaMath.shortBadge(style)

        // Privacy rule: NEVER include song title, artist, album, or raw lyric text.
        val playerLine: String
        val playerShort: String
        if (playback.packageName.isNotBlank()) {
            val label = playback.playerName.ifBlank { playback.packageName }
            val stateText = if (playback.isPlaying) "播放中" else "已暂停"
            playerLine = "$label (${playback.packageName}) · $stateText"
            playerShort = label.take(16)
        } else {
            val (lastPkg, lastName) = app.tracker.lastActivePlayer
            if (lastPkg.isNotBlank()) {
                val label = lastName.ifBlank { lastPkg }
                playerLine = "$label ($lastPkg) · 待机"
                playerShort = label.take(16)
            } else {
                playerLine = "未检测到活跃播放器"
                playerShort = "无活跃播放器"
            }
        }

        val sourceLine = if (style.mixedSource) {
            val preferred = style.searchOrder.firstOrNull()?.label ?: style.primarySource.label
            "混合词源 开启 · 首选 $preferred"
        } else {
            "单源模式 · 首选 ${style.primarySource.label}"
        }
        val communityLine = if (community.installed) {
            val pluginVer = community.version.trim().removePrefix("v")
            if (pluginVer.isNotBlank()) "已安装 v$pluginVer" else "已安装"
        } else {
            "未安装"
        }

        val overlayPerm = if (access.overlay) "已开" else "未开"
        val sessionPerm = if (access.sessions) "已开" else "未开"
        val batteryPerm = if (access.battery) "已忽略" else "未忽略"
        val notifyPerm = if (access.notifications) "已开" else "未开"

        val envSummary = "Android $androidRelease (API $sdkInt) | $deviceShort | ${width}x${height} | $modeShort | $playerShort"
            .take(80)

        val detailText = buildString {
            appendLine("【设备与播放器信息】")
            appendLine("系统：Android $androidRelease (API $sdkInt) · $abi")
            appendLine("设备：$deviceName · ${width}x${height} @${dpi}dpi")
            appendLine("提词器：v$cleanVersion (Build ${update.currentVersionCode}) · ${update.channelLabel}")
            appendLine("模式：$modeLabel（$runningLabel） · 显示区域：$displayAreaBadge")
            appendLine("权限：悬浮窗 $overlayPerm · 通知监听 $sessionPerm · 电池优化 $batteryPerm · 通知 $notifyPerm")
            appendLine("播放器：$playerLine")
            append("词源：$sourceLine · 乐友广场 $communityLine")
        }

        return FeedbackEnvironment(
            versionName = cleanVersion,
            versionCode = update.currentVersionCode,
            envSummary = envSummary,
            detailText = detailText
        )
    }
}

class FeedbackClient {
    private val client: OkHttpClient = OkHttpClient.Builder()
        .connectTimeout(5, TimeUnit.SECONDS)
        .readTimeout(18, TimeUnit.SECONDS)
        .writeTimeout(18, TimeUnit.SECONDS)
        .followRedirects(false)
        .followSslRedirects(false)
        .build()

    suspend fun submit(
        env: FeedbackEnvironment,
        draft: FeedbackDraft,
        logBundle: FeedbackLogBundle?
    ): FeedbackSubmitResult = withContext(Dispatchers.IO) {
        if (draft.content.trim().length < MIN_CONTENT_CHARS) {
            return@withContext FeedbackSubmitResult.Failure("请至少填写 4 个字的描述")
        }

        if (draft.attachLog &&
            logBundle != null &&
            logBundle.hasLog &&
            logBundle.date != AppLogger.todayDateString()
        ) {
            return@withContext FeedbackSubmitResult.Failure(
                "日期已变化，请点「重新扫描」查看今天的日志，或取消勾选后提交。"
            )
        }

        val built = FeedbackPayloadBuilder.build(env, draft, logBundle)
        if (built.userTextTooLong) {
            return@withContext FeedbackSubmitResult.Failure("问题描述过长，请精简后再提交（最多 2000 字）。")
        }

        val uaVersion = env.versionName.trim().removePrefix("v")
            .replace(NON_ASCII_UA_REGEX, "")
            .ifBlank { "0" }
            .take(32)
        val bodyBytes = built.json.toByteArray(Charsets.UTF_8)
        val request = Request.Builder()
            .url(FEEDBACK_API_URL)
            .header("User-Agent", "LimbusLyric-Android-$uaVersion")
            .post(bodyBytes.toRequestBody(JSON_MEDIA_TYPE))
            .build()

        try {
            client.newCall(request).execute().use { response ->
                val rawBody = readBoundedResponse(response.body, MAX_RESPONSE_BYTES)
                val parsed = FeedbackPayloadBuilder.parseServerResponse(
                    statusCode = response.code,
                    body = rawBody,
                    attachedLog = built.attachedLog
                )
                when (parsed) {
                    is FeedbackSubmitResult.Success ->
                        AppLogger.i("Feedback", "Submitted feedback #${parsed.id} (attachedLog=${parsed.attachedLog})")
                    is FeedbackSubmitResult.Failure ->
                        AppLogger.w("Feedback", "Feedback submit returned http=${response.code}")
                }
                parsed
            }
        } catch (e: CancellationException) {
            throw e
        } catch (e: IOException) {
            AppLogger.w("Feedback", "Network error submitting feedback: ${e.javaClass.simpleName}")
            FeedbackSubmitResult.Failure("暂时无法连接官网，内容已保留。可以稍后再试，或打开官网反馈页。")
        } catch (e: Exception) {
            AppLogger.w("Feedback", "Unexpected error submitting feedback: ${e.javaClass.simpleName}")
            FeedbackSubmitResult.Failure("暂时无法连接官网，内容已保留。可以稍后再试，或打开官网反馈页。")
        }
    }

    private fun readBoundedResponse(body: ResponseBody?, maxBytes: Int): String {
        if (body == null) return ""
        val out = ByteArrayOutputStream()
        val buf = ByteArray(4096)
        body.byteStream().use { input ->
            var total = 0
            while (total < maxBytes) {
                val toRead = minOf(buf.size, maxBytes - total)
                val n = input.read(buf, 0, toRead)
                if (n <= 0) break
                out.write(buf, 0, n)
                total += n
            }
        }
        return out.toByteArray().toString(Charsets.UTF_8)
    }

    companion object {
        private const val MIN_CONTENT_CHARS = 4
        private const val MAX_RESPONSE_BYTES = 64 * 1024
        private val JSON_MEDIA_TYPE = "application/json; charset=utf-8".toMediaType()
        private val NON_ASCII_UA_REGEX = Regex("""[^A-Za-z0-9._-]""")
    }
}
