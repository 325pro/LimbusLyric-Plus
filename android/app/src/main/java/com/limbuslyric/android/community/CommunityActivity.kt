package com.limbuslyric.android.community

import android.annotation.SuppressLint
import android.app.SearchManager
import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Rect
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.MediaStore
import android.util.Base64
import android.webkit.JavascriptInterface
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.FrameLayout
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.OnBackPressedCallback
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.ui.graphics.toArgb
import androidx.core.view.ViewCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.lifecycle.lifecycleScope
import com.limbuslyric.android.LimbusApp
import com.limbuslyric.android.ui.resolveTheme
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import okhttp3.Call
import okhttp3.Callback
import okhttp3.Dns
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.io.IOException
import java.net.InetAddress
import java.net.UnknownHostException
import java.util.Locale
import java.util.UUID
import java.util.concurrent.TimeUnit
import kotlin.coroutines.resume

private const val MOUNT = "/app/community-plugin/"
private const val API = "/app/api/community/"
private val endpoints = Regex("""captcha|auth/(login|register|logout|password)|me(/(title|avatar))?|posts(/[0-9]+(/(like|comments))?)?|comments/[0-9]+|reports|leaderboard""")
private val avatarPath = Regex("""avatar/[1-9][0-9]{0,18}""")
private val coverPath = Regex("""cover/[1-9][0-9]{0,18}""")
private val allowedPlaySchemes = setOf("https", "orpheus", "qqmusic", "kugou", "spotify")
private const val MUSIC_USER_AGENT =
    "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Mobile Safari/537.36"
private const val COVER_PIXELS = 240
private const val COVER_MAX_DATA_URL_BYTES = 140 * 1024
private const val COVER_MAX_DOWNLOAD_BYTES = 4 * 1024 * 1024
private const val COVER_MAX_DECODE_DIM = 8192

private val neteaseIdPattern = Regex("[0-9]{1,20}")
private val qqMidPattern = Regex("[A-Za-z0-9]{1,64}")

private data class RecommendedTrack(
    val title: String,
    val artist: String,
    val platform: String,
    val neteaseId: String?,
    val qqMid: String?
) {
    val query get() = "$title $artist".trim()
}

private fun recommendedTrack(
    title: String, artist: String, platform: String, neteaseId: String, qqMid: String
) = RecommendedTrack(
    title.trim().take(80), artist.trim().take(80), platform.trim().take(32),
    neteaseId.takeIf(neteaseIdPattern::matches), qqMid.takeIf(qqMidPattern::matches)
)

private sealed class PlayOption {
    abstract val playerLabel: String?

    data class ViewUri(
        val uri: String,
        val packageName: String? = null,
        override val playerLabel: String? = null
    ) : PlayOption()

    data class PlayFromSearch(
        val packageName: String,
        val query: String,
        val title: String,
        val artist: String,
        override val playerLabel: String? = null
    ) : PlayOption()
}

private fun androidx.compose.ui.graphics.Color.toHexRgb(): String =
    String.format(Locale.US, "#%06X", toArgb() and 0xFFFFFF)
private val types = mapOf("html" to "text/html", "css" to "text/css", "js" to "application/javascript",
    "svg" to "image/svg+xml", "json" to "application/json")

private fun Uri.official() = scheme == "https" && encodedAuthority == "aiwuxian.cc"
private fun Uri.asset(): String? {
    val path = encodedPath ?: return null
    if (!official() || !path.startsWith(MOUNT)) return null
    return path.removePrefix(MOUNT).takeIf(CommunityPackage::safePath)
}

private class LocalClient(private val plugin: CommunityPluginManager) : WebViewClient() {
    private val headers = mapOf(
        "Content-Security-Policy" to ("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; " +
            "img-src data: $COMMUNITY_ORIGIN${API}avatar/ $COMMUNITY_ORIGIN${API}cover/; connect-src $COMMUNITY_ORIGIN$API; " +
            "media-src $COMMUNITY_ORIGIN${API}posts/; base-uri 'none'; form-action 'none'; " +
            "frame-src 'none'; frame-ancestors 'none'; worker-src 'none'; object-src 'none'"),
        "X-Content-Type-Options" to "nosniff",
        "Referrer-Policy" to "no-referrer",
        "Cache-Control" to "no-store"
    )

    override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean =
        !request.isForMainFrame || request.url.asset()?.endsWith(".html") != true

    private fun denied() = WebResourceResponse("text/plain", "UTF-8", 403, "Forbidden",
        headers, ByteArray(0).inputStream())

    override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest): WebResourceResponse? {
        val state = plugin.state.value
        if (!state.installed || state.busy) return denied()
        val uri = request.url
        val path = uri.encodedPath.orEmpty()
        // Only community API calls and avatar images go to the network. A missing
        // local page must never fall through to a remote page with the JS bridge.
        if (!request.isForMainFrame && uri.official() && path.startsWith(API)) {
            val route = path.removePrefix(API)
            if (request.method == "GET" && (avatarPath.matches(route) || coverPath.matches(route))) return null
            if (endpoints.matches(route) && request.method in setOf("GET", "POST", "DELETE")) return null
        }
        val name = uri.asset() ?: return denied()
        if (request.method != "GET" || (request.isForMainFrame && !name.endsWith(".html"))) return denied()
        return runCatching {
            val file = CommunityPackage.resolve(plugin.root, name)
            require(file.isFile)
            WebResourceResponse(types.getValue(file.extension), "UTF-8", 200, "OK", headers, file.inputStream())
        }.getOrElse { denied() }
    }
}

class CommunityActivity : ComponentActivity() {
    companion object {
        fun open(context: Context) {
            context.startActivity(Intent(context, CommunityActivity::class.java))
        }
    }

    private var browser: WebView? = null
    @Volatile
    private var cachedCover: Pair<String, String>? = null
    private var chooser: ValueCallback<Array<Uri>>? = null
    private fun finishChoice(uri: Uri?) {
        val pending = chooser
        chooser = null
        pending?.onReceiveValue(uri?.let { arrayOf(it) })
    }

    private val chooseImage = registerForActivityResult(ActivityResultContracts.GetContent()) { uri ->
        finishChoice(uri?.takeIf { it.scheme == "content" && !it.authority.isNullOrEmpty() &&
            it.authority != "$packageName.fileprovider" })
    }
    private val app get() = application as LimbusApp

    private val musicClient: OkHttpClient by lazy {
        OkHttpClient.Builder()
            .connectTimeout(3, TimeUnit.SECONDS)
            .readTimeout(3, TimeUnit.SECONDS)
            .writeTimeout(3, TimeUnit.SECONDS)
            .callTimeout(3, TimeUnit.SECONDS)
            .followRedirects(false)
            .followSslRedirects(false)
            .build()
    }

    private val coverClient: OkHttpClient by lazy {
        musicClient.newBuilder()
            .dns(object : Dns {
                override fun lookup(hostname: String): List<InetAddress> {
                    val resolved = InetAddress.getAllByName(hostname).toList()
                    if (resolved.isEmpty() || resolved.any { !isPublicAddress(it) }) {
                        throw UnknownHostException("Blocked non-public cover address")
                    }
                    return resolved
                }
            })
            .build()
    }

    private inner class Bridge {
        @JavascriptInterface
        fun getThemeJson(): String {
            return runCatching {
                val theme = resolveTheme(app.appearance.value)
                val scheme = theme.scheme
                JSONObject()
                    .put("id", theme.id)
                    .put("top", theme.top.toHexRgb())
                    .put("base", theme.base.toHexRgb())
                    .put("bottom", theme.bottom.toHexRgb())
                    .put("accent", theme.accent.toHexRgb())
                    .put("onAccent", scheme.onPrimary.toHexRgb())
                    .put("surface", scheme.surface.toHexRgb())
                    .put("surfaceVariant", scheme.surfaceVariant.toHexRgb())
                    .put("primaryContainer", scheme.primaryContainer.toHexRgb())
                    .put("outline", scheme.outline.toHexRgb())
                    .put("text", "#EFE9E6")
                    .put("muted", "#BDB5BC")
                    .put("mint", "#9BE0BC")
                    .put("ember", "#FFC486")
                    .toString()
            }.getOrDefault("{}")
        }

        @JavascriptInterface
        fun getActivePlayerName(): String = runCatching {
            activePlayerPackageAndName().second
        }.getOrDefault("")

        @JavascriptInterface
        fun playRecommendedSong(title: String, artist: String, platform: String) {
            playRecommendedSongWithIds(title, artist, platform, "", "")
        }

        @JavascriptInterface
        fun playRecommendedSongWithIds(
            title: String, artist: String, platform: String, neteaseSongId: String, qqSongMid: String
        ) {
            val track = recommendedTrack(title, artist, platform, neteaseSongId, qqSongMid)
            if (track.query.isEmpty()) return
            launchPlayback {
                val options = songOptions(track, buildPrioritizedPackages(track.platform))
                withContext(Dispatchers.Main.immediate) { openPlayOptions(options, track.title.ifEmpty { track.query }) }
            }
        }

        @JavascriptInterface
        fun playPlaylist(payloadJson: String) {
            if (payloadJson.length !in 1..32768) return
            launchPlayback {
                val payload = JSONObject(payloadJson)
                val array = payload.optJSONArray("tracks") ?: return@launchPlayback
                val tracks = (0 until minOf(array.length(), 20)).mapNotNull { index ->
                    val song = array.optJSONObject(index) ?: return@mapNotNull null
                    recommendedTrack(
                        song.opt("song_title") as? String ?: "", song.opt("artist") as? String ?: "",
                        song.opt("platform") as? String ?: "", song.optString("netease_song_id"),
                        song.opt("qq_songmid") as? String ?: ""
                    ).takeIf { it.title.isNotBlank() }
                }
                if (tracks.isEmpty()) return@launchPlayback
                val start = payload.optInt("start_index", 0).takeIf { it in tracks.indices } ?: 0
                val ordered = tracks.drop(start) + tracks.take(start)
                val pid = payload.optString("netease_playlist_id").takeIf(neteaseIdPattern::matches)
                val period = if (payload.optString("period") == "month") "月榜" else "周榜"
                val title = payload.optString("title").trim().take(100).ifEmpty { period + "热榜歌单" }
                launchPlaylist(title, pid, ordered)
            }
        }

        @JavascriptInterface
        fun getCurrentTrackJson(): String = runCatching {
            val song = app.tracker.playback.value
            val platform = mapRecommendationPlatform(song.packageName, song.playerName)
            val songKey = song.songKey
            var coverDataUrl = cachedCover?.takeIf { it.first == songKey && it.second.isNotEmpty() }?.second.orEmpty()
            if (coverDataUrl.isEmpty() && song.title.isNotBlank()) {
                val source = app.tracker.readCurrentCoverSource()?.takeIf { it.songKey == songKey }
                if (source != null) {
                    val encoded = when {
                        source.bitmap != null -> encodeSquareCoverDataUrl(source.bitmap)
                        source.uri.startsWith("content://", ignoreCase = true) -> {
                            val decoded = decodeContentUriBitmap(Uri.parse(source.uri))
                            try {
                                decoded?.let(::encodeSquareCoverDataUrl)
                            } finally {
                                decoded?.recycle()
                            }
                        }
                        else -> null
                    }
                    if (!encoded.isNullOrEmpty()) {
                        coverDataUrl = encoded
                        cachedCover = songKey to encoded
                    }
                }
            }
            val coverPending = coverDataUrl.isEmpty() && song.title.isNotBlank()
            JSONObject()
                .put("title", song.title)
                .put("artist", song.artist)
                .put("album", song.album)
                .put("platform", platform)
                .put("song_key", songKey)
                .put("cover_data_url", coverDataUrl)
                .put("cover_pending", coverPending)
                .toString()
        }.getOrDefault("{}")

        @JavascriptInterface
        fun fetchCurrentCoverAsync(requestId: String) {
            try {
                val safeReqId = requestId.trim().take(64).filter { it.isLetterOrDigit() || it == '_' || it == '-' }
                if (safeReqId.isEmpty()) return
                val song = app.tracker.playback.value
                val songKey = song.songKey
                val title = song.title.trim().take(80)
                val artist = song.artist.trim().take(80)
                val platform = mapRecommendationPlatform(song.packageName, song.playerName)
                runOnUiThread {
                    runCatching {
                        lifecycleScope.launch(Dispatchers.IO) {
                            val dataUrl = runCatching {
                                if (title.isBlank()) {
                                    ""
                                } else {
                                    cachedCover?.takeIf { it.first == songKey && it.second.isNotEmpty() }?.second
                                        ?: withTimeoutOrNull(3500L) {
                                            resolveAsyncCoverDataUrl(songKey, title, artist, platform)
                                        }.orEmpty()
                                }
                            }.getOrDefault("")
                            withContext(Dispatchers.Main.immediate) {
                                if (isFinishing || isDestroyed) return@withContext
                                browser?.evaluateJavascript(
                                    "window.__limbusOnCoverResult && window.__limbusOnCoverResult(${JSONObject.quote(safeReqId)}, ${JSONObject.quote(dataUrl)})",
                                    null
                                )
                            }
                        }
                    }
                }
            } catch (_: Throwable) {
                // Bridge calls must never crash the WebView host.
            }
        }

        @JavascriptInterface
        fun close() { runOnUiThread { finish() } }
    }

    private fun mapRecommendationPlatform(packageName: String, playerName: String): String = when {
        packageName == "com.netease.cloudmusic" -> "网易云音乐"
        packageName == "com.tencent.qqmusic" -> "QQ音乐"
        packageName == "com.kugou.android" -> "酷狗音乐"
        playerName.contains("网易云") -> "网易云音乐"
        playerName.contains("QQ", ignoreCase = true) -> "QQ音乐"
        playerName.contains("酷狗") -> "酷狗音乐"
        else -> "网易云音乐"
    }

    private fun encodeSquareCoverDataUrl(bitmap: Bitmap): String? = runCatching {
        if (bitmap.isRecycled || bitmap.width <= 0 || bitmap.height <= 0) return null
        val source = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O && bitmap.config == Bitmap.Config.HARDWARE) {
            bitmap.copy(Bitmap.Config.ARGB_8888, false) ?: return null
        } else {
            bitmap
        }
        val target = Bitmap.createBitmap(COVER_PIXELS, COVER_PIXELS, Bitmap.Config.ARGB_8888)
        try {
            val canvas = Canvas(target)
            canvas.drawColor(Color.rgb(0x12, 0x11, 0x16))
            val side = minOf(source.width, source.height)
            val left = (source.width - side) / 2
            val top = (source.height - side) / 2
            val src = Rect(left, top, left + side, top + side)
            val dst = Rect(0, 0, COVER_PIXELS, COVER_PIXELS)
            val paint = Paint(Paint.ANTI_ALIAS_FLAG or Paint.FILTER_BITMAP_FLAG)
            canvas.drawBitmap(source, src, dst, paint)
            val out = ByteArrayOutputStream()
            for (quality in intArrayOf(86, 72, 58, 44, 32)) {
                out.reset()
                if (!target.compress(Bitmap.CompressFormat.JPEG, quality, out)) continue
                val jpegBytes = out.toByteArray()
                val dataUrl = "data:image/jpeg;base64," + Base64.encodeToString(jpegBytes, Base64.NO_WRAP)
                if (dataUrl.length <= COVER_MAX_DATA_URL_BYTES) return dataUrl
            }
            null
        } finally {
            target.recycle()
            if (source !== bitmap) source.recycle()
        }
    }.getOrNull()

    private fun calculateInSampleSize(width: Int, height: Int, targetSize: Int): Int {
        var sample = 1
        val halfW = width / 2
        val halfH = height / 2
        while (halfW / sample >= targetSize && halfH / sample >= targetSize) {
            sample *= 2
        }
        return sample.coerceAtLeast(1)
    }

    private fun decodeContentUriBitmap(uri: Uri): Bitmap? = runCatching {
        if (uri.scheme != "content") return null
        val authority = uri.authority
        if (authority.isNullOrEmpty() || authority == "$packageName.fileprovider") return null
        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        contentResolver.openInputStream(uri)?.use { stream ->
            BitmapFactory.decodeStream(stream, null, bounds)
        } ?: return null
        if (bounds.outWidth <= 0 || bounds.outHeight <= 0 ||
            bounds.outWidth > COVER_MAX_DECODE_DIM || bounds.outHeight > COVER_MAX_DECODE_DIM) {
            return null
        }
        val opts = BitmapFactory.Options().apply {
            inSampleSize = calculateInSampleSize(bounds.outWidth, bounds.outHeight, COVER_PIXELS * 2)
            inPreferredConfig = Bitmap.Config.ARGB_8888
        }
        contentResolver.openInputStream(uri)?.use { stream ->
            BitmapFactory.decodeStream(stream, null, opts)
        }
    }.getOrNull()

    private fun isKnownMusicCdnHost(host: String): Boolean {
        val h = host.lowercase(Locale.ROOT)
        return h == "music.126.net" || h.endsWith(".music.126.net") ||
            h == "gtimg.cn" || h.endsWith(".gtimg.cn") ||
            h == "kugou.com" || h.endsWith(".kugou.com") ||
            h == "qq.com" || h.endsWith(".qq.com")
    }

    private fun normalizeRemoteCoverUrl(rawUrl: String): HttpUrl? {
        val trimmed = rawUrl.trim()
        if (trimmed.isEmpty() || trimmed.length > 2048) return null
        val parsed = trimmed.toHttpUrlOrNull() ?: return null
        if (parsed.username.isNotEmpty() || parsed.password.isNotEmpty()) return null
        val host = parsed.host.lowercase(Locale.ROOT).trimEnd('.')
        if (host.isEmpty()) return null
        return when (parsed.scheme) {
            "https" -> if (parsed.port == 443) parsed else null
            "http" -> {
                if (!isKnownMusicCdnHost(host) || parsed.port != 80) return null
                parsed.newBuilder().scheme("https").port(443).build()
            }
            else -> null
        }
    }

    private fun isPublicAddress(addr: InetAddress): Boolean {
        if (addr.isAnyLocalAddress || addr.isLoopbackAddress ||
            addr.isLinkLocalAddress || addr.isSiteLocalAddress || addr.isMulticastAddress) {
            return false
        }
        val bytes = addr.address
        if (bytes.size == 4) {
            val b0 = bytes[0].toInt() and 0xFF
            val b1 = bytes[1].toInt() and 0xFF
            if (b0 == 0 || b0 == 10 || b0 == 127) return false
            if (b0 == 100 && (b1 and 0xC0) == 64) return false
            if (b0 == 169 && b1 == 254) return false
            if (b0 == 172 && b1 in 16..31) return false
            if (b0 == 192 && b1 == 168) return false
            if (b0 >= 224) return false
        } else if (bytes.size == 16) {
            val b0 = bytes[0].toInt() and 0xFF
            if ((b0 and 0xFE) == 0xFC) return false
        }
        return true
    }

    private fun fetchRemoteCoverBitmap(rawUrl: String): Bitmap? = runCatching {
        val url = normalizeRemoteCoverUrl(rawUrl) ?: return null
        val addresses = InetAddress.getAllByName(url.host)
        if (addresses.isEmpty() || addresses.any { !isPublicAddress(it) }) return null
        val reqBuilder = Request.Builder().url(url).header("User-Agent", MUSIC_USER_AGENT)
        val host = url.host.lowercase(Locale.ROOT)
        if (host == "music.126.net" || host.endsWith(".music.126.net")) {
            reqBuilder.header("Referer", "https://music.163.com/")
        } else if (host == "gtimg.cn" || host.endsWith(".gtimg.cn") ||
            host == "qq.com" || host.endsWith(".qq.com")) {
            reqBuilder.header("Referer", "https://y.qq.com/")
        }
        val bytes = coverClient.newCall(reqBuilder.build()).execute().use { response ->
            if (!response.isSuccessful) return@use null
            val body = response.body ?: return@use null
            if (body.contentLength() > COVER_MAX_DOWNLOAD_BYTES) return@use null
            val out = ByteArrayOutputStream()
            val buf = ByteArray(16384)
            var total = 0
            body.byteStream().use { input ->
                while (true) {
                    val count = input.read(buf)
                    if (count < 0) break
                    total += count
                    if (total > COVER_MAX_DOWNLOAD_BYTES) return@use null
                    out.write(buf, 0, count)
                }
            }
            if (total == 0) null else out.toByteArray()
        } ?: return null
        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeByteArray(bytes, 0, bytes.size, bounds)
        if (bounds.outWidth <= 0 || bounds.outHeight <= 0 ||
            bounds.outWidth > COVER_MAX_DECODE_DIM || bounds.outHeight > COVER_MAX_DECODE_DIM) {
            return null
        }
        val opts = BitmapFactory.Options().apply {
            inSampleSize = calculateInSampleSize(bounds.outWidth, bounds.outHeight, COVER_PIXELS * 2)
            inPreferredConfig = Bitmap.Config.ARGB_8888
        }
        BitmapFactory.decodeByteArray(bytes, 0, bytes.size, opts)
    }.getOrNull()

    private fun lookupOnlineCoverUrl(title: String, artist: String, platform: String): String? {
        val query = "$title $artist".trim()
        if (query.isEmpty()) return null
        return if (platform.contains("QQ", ignoreCase = true)) {
            searchQqCoverUrl(title, artist, query) ?: searchNeteaseCoverUrl(title, artist, query)
        } else {
            searchNeteaseCoverUrl(title, artist, query) ?: searchQqCoverUrl(title, artist, query)
        }
    }

    private fun searchNeteaseCoverUrl(title: String, artist: String, query: String): String? {
        val url = "https://music.163.com/api/search/get/web?s=${Uri.encode(query)}&type=1&offset=0&limit=6"
        val request = Request.Builder().url(url)
            .header("Referer", "https://music.163.com/")
            .header("User-Agent", MUSIC_USER_AGENT)
            .build()
        val body = runCatching {
            musicClient.newCall(request).execute().use { response ->
                if (!response.isSuccessful) return@use null
                response.body?.string()
            }
        }.getOrNull() ?: return null
        val songs = runCatching {
            JSONObject(body).optJSONObject("result")?.optJSONArray("songs")
        }.getOrNull() ?: return null
        var bestPicUrl: String? = null
        var bestId: String? = null
        var bestScore = 0
        for (index in 0 until songs.length()) {
            val song = songs.optJSONObject(index) ?: continue
            val name = song.optString("name")
            val artists = jsonNames(song.optJSONArray("artists"))
            val score = matchScore(name, artists, title, artist)
            if (score > bestScore) {
                bestScore = score
                bestPicUrl = song.optJSONObject("album")?.optString("picUrl")?.trim()
                    ?.takeIf { it.isNotEmpty() && !it.endsWith("/5639395138885805.jpg") }
                bestId = song.opt("id")?.toString()?.trim()?.takeIf { Regex("""[0-9]{1,20}""").matches(it) }
            }
        }
        if (bestScore < 5) return null
        if (!bestPicUrl.isNullOrEmpty()) return bestPicUrl
        val songId = bestId ?: return null
        val detailReq = Request.Builder()
            .url("https://music.163.com/api/song/detail/?ids=%5B$songId%5D")
            .header("Referer", "https://music.163.com/")
            .header("User-Agent", MUSIC_USER_AGENT)
            .build()
        val detailBody = runCatching {
            musicClient.newCall(detailReq).execute().use { response ->
                if (!response.isSuccessful) return@use null
                response.body?.string()
            }
        }.getOrNull() ?: return null
        return runCatching {
            JSONObject(detailBody).optJSONArray("songs")?.optJSONObject(0)
                ?.optJSONObject("album")?.optString("picUrl")?.trim()
                ?.takeIf { it.isNotEmpty() && !it.endsWith("/5639395138885805.jpg") }
        }.getOrNull()
    }

    private fun searchQqCoverUrl(title: String, artist: String, query: String): String? {
        val url = "https://c.y.qq.com/soso/fcgi-bin/client_search_cp?w=${Uri.encode(query)}&format=json&n=6&p=1"
        val request = Request.Builder().url(url)
            .header("Referer", "https://y.qq.com/")
            .header("User-Agent", MUSIC_USER_AGENT)
            .build()
        val body = runCatching {
            musicClient.newCall(request).execute().use { response ->
                if (!response.isSuccessful) return@use null
                response.body?.string()
            }
        }.getOrNull() ?: return null
        val list = runCatching {
            JSONObject(body).optJSONObject("data")
                ?.optJSONObject("song")?.optJSONArray("list")
        }.getOrNull() ?: return null
        var bestAlbumMid: String? = null
        var bestScore = 0
        for (index in 0 until list.length()) {
            val song = list.optJSONObject(index) ?: continue
            val albumMid = song.optString("albummid").trim()
                .ifEmpty { song.optJSONObject("album")?.optString("mid")?.trim().orEmpty() }
            if (!Regex("""[A-Za-z0-9]{6,40}""").matches(albumMid)) continue
            val name = song.optString("songname").ifEmpty { song.optString("title") }
            val singers = song.optJSONArray("singer") ?: song.optJSONArray("artists")
            val score = matchScore(name, jsonNames(singers), title, artist)
            if (score > bestScore) {
                bestScore = score
                bestAlbumMid = albumMid
            }
        }
        return bestAlbumMid?.takeIf { bestScore >= 5 }
            ?.let { "https://y.gtimg.cn/music/photo_new/T002R500x500M000${it}.jpg" }
    }

    private fun resolveAsyncCoverDataUrl(
        songKey: String, title: String, artist: String, platform: String
    ): String? {
        val source = app.tracker.readCurrentCoverSource()?.takeIf { it.songKey == songKey }
        val fromMetadata = if (source != null) {
            when {
                source.bitmap != null -> encodeSquareCoverDataUrl(source.bitmap)
                source.uri.startsWith("content://", ignoreCase = true) -> {
                    val decoded = decodeContentUriBitmap(Uri.parse(source.uri))
                    try {
                        decoded?.let(::encodeSquareCoverDataUrl)
                    } finally {
                        decoded?.recycle()
                    }
                }
                source.uri.isNotEmpty() -> {
                    val decoded = fetchRemoteCoverBitmap(source.uri)
                    try {
                        decoded?.let(::encodeSquareCoverDataUrl)
                    } finally {
                        decoded?.recycle()
                    }
                }
                else -> null
            }
        } else null
        val encoded = fromMetadata ?: run {
            val onlineUrl = lookupOnlineCoverUrl(title, artist, platform) ?: return@run null
            val decoded = fetchRemoteCoverBitmap(onlineUrl)
            try {
                decoded?.let(::encodeSquareCoverDataUrl)
            } finally {
                decoded?.recycle()
            }
        }
        if (!encoded.isNullOrEmpty()) {
            cachedCover = songKey to encoded
        }
        return encoded
    }

    private val knownPlayerPackages = listOf(
        "com.netease.cloudmusic",
        "com.tencent.qqmusic",
        "com.kugou.android",
        "com.spotify.music",
        "com.apple.android.music",
        "cn.kuwo.player",
        "com.salt.music",
        "com.tencent.blackkey"
    )

    private fun activePlayerPackageAndName(): Pair<String, String> {
        val current = app.tracker.playback.value
        val (rawPkg, rawName) = if (current.packageName.isNotBlank()) {
            current.packageName to current.playerName
        } else {
            app.tracker.lastActivePlayer
        }
        val pkg = rawPkg.trim()
        if (pkg.isBlank()) return "" to ""
        val name = rawName.trim().ifBlank { playerDisplayName(pkg) }
        return pkg to name
    }

    private fun playerDisplayName(pkg: String): String = when (pkg) {
        "com.netease.cloudmusic" -> "网易云音乐"
        "com.tencent.qqmusic" -> "QQ音乐"
        "com.kugou.android" -> "酷狗音乐"
        "com.spotify.music" -> "Spotify"
        "com.apple.android.music" -> "Apple Music"
        "cn.kuwo.player" -> "酷我音乐"
        "com.salt.music" -> "椒盐音乐"
        "com.tencent.blackkey" -> "汽水音乐"
        else -> runCatching {
            packageManager.getApplicationInfo(pkg, 0).loadLabel(packageManager).toString()
        }.getOrDefault(pkg)
    }

    private fun packageForPlatform(platform: String): String? = when {
        platform.contains("网易云") -> "com.netease.cloudmusic"
        platform.contains("QQ", ignoreCase = true) -> "com.tencent.qqmusic"
        platform.contains("酷狗") -> "com.kugou.android"
        platform.contains("Spotify", ignoreCase = true) -> "com.spotify.music"
        platform.contains("Apple", ignoreCase = true) -> "com.apple.android.music"
        platform.contains("酷我") -> "cn.kuwo.player"
        else -> null
    }

    private fun detectDefaultPackage(): String? =
        knownPlayerPackages.firstOrNull { isPackageInstalled(it) }

    private fun buildPrioritizedPackages(platform: String): List<Pair<String, String>> {
        val result = ArrayList<Pair<String, String>>(3)
        val seen = HashSet<String>()
        // Priority 1: User's currently active (or last active) media player
        val (activePkg, activeName) = activePlayerPackageAndName()
        if (activePkg.isNotBlank() && seen.add(activePkg)) {
            result.add(activePkg to activeName)
        }
        // Priority 2: Post's platform, ONLY if installed on this device
        val postPkg = packageForPlatform(platform)
        if (postPkg != null && isPackageInstalled(postPkg) && seen.add(postPkg)) {
            result.add(postPkg to playerDisplayName(postPkg))
        }
        // Priority 3: Installed player fallback
        val fallbackPkg = detectDefaultPackage()
        if (fallbackPkg != null && seen.add(fallbackPkg)) {
            result.add(fallbackPkg to playerDisplayName(fallbackPkg))
        }
        return result
    }

    private fun webFallbackOption(
        primaryPkg: String?, platform: String, query: String,
        neteaseSongId: String? = null, qqSongMid: String? = null
    ): PlayOption.ViewUri {
        val encoded = Uri.encode(query)
        val url = when {
            primaryPkg == "com.netease.cloudmusic" -> if (neteaseSongId != null) {
                "https://music.163.com/#/song?id=$neteaseSongId"
            } else {
                "https://music.163.com/#/search/m/?s=$encoded"
            }
            primaryPkg == "com.tencent.qqmusic" -> if (qqSongMid != null) {
                "https://y.qq.com/n/ryqq/songDetail/$qqSongMid"
            } else {
                "https://y.qq.com/n/ryqq/search?w=$encoded"
            }
            primaryPkg == "com.kugou.android" ->
                "https://www.kugou.com/yy/html/search.html#searchType=song&searchKeyWord=$encoded"
            primaryPkg == "com.spotify.music" ->
                "https://open.spotify.com/search/$encoded"
            primaryPkg == "com.apple.android.music" ->
                "https://music.apple.com/search?term=$encoded"
            platform.contains("网易云") ->
                "https://music.163.com/#/search/m/?s=$encoded"
            platform.contains("QQ", ignoreCase = true) ->
                "https://y.qq.com/n/ryqq/search?w=$encoded"
            platform.contains("酷狗") ->
                "https://www.kugou.com/yy/html/search.html#searchType=song&searchKeyWord=$encoded"
            platform.contains("Spotify", ignoreCase = true) ->
                "https://open.spotify.com/search/$encoded"
            platform.contains("Apple", ignoreCase = true) ->
                "https://music.apple.com/search?term=$encoded"
            else -> "https://music.163.com/#/search/m/?s=$encoded"
        }
        return PlayOption.ViewUri(url)
    }

    private var playbackJob: Job? = null

    private fun launchPlayback(block: suspend () -> Unit) {
        runOnUiThread {
            if (isFinishing || isDestroyed) return@runOnUiThread
            playbackJob?.cancel()
            playbackJob = lifecycleScope.launch(Dispatchers.IO) {
                try {
                    block()
                } catch (e: CancellationException) {
                    throw e
                } catch (_: Exception) {
                    withContext(Dispatchers.Main.immediate) {
                        if (!isFinishing && !isDestroyed) {
                            Toast.makeText(this@CommunityActivity, "暂时无法打开歌曲，请稍后重试", Toast.LENGTH_SHORT).show()
                        }
                    }
                }
            }
        }
    }

    private fun qqPlayUri(mids: List<String>): String {
        val songs = JSONArray()
        mids.forEach { mid -> songs.put(JSONObject().put("type", "0").put("songmid", mid)) }
        val payload = JSONObject().put("song", songs).put("action", "play").toString()
        return "qqmusic://qq.com/media/playSonglist?p=${Uri.encode(payload)}"
    }

    private suspend fun qqPlaylistMids(tracks: List<RecommendedTrack>): List<String> {
        val mids = tracks.map { it.qqMid }.toTypedArray()
        // Each child owns one slot. On timeout keep completed matches in playback order.
        withTimeoutOrNull(4000L) {
            mids.indices.filter { mids[it] == null }.take(6).forEach { index ->
                launch {
                    val song = tracks[index]
                    mids[index] = searchQqSongMid(song.title, song.artist, song.query)
                }
            }
        }
        return mids.filterNotNull()
    }

    private suspend fun launchPlaylist(title: String, pid: String?, tracks: List<RecommendedTrack>) {
        val first = tracks.first()
        val targets = buildPrioritizedPackages(first.platform)
        val primary = targets.firstOrNull() ?: ("" to "")
        val web = pid?.let { PlayOption.ViewUri("https://music.163.com/#/playlist?id=$it") }
        val options = mutableListOf<PlayOption>()
        var notice: String? = null
        when (primary.first) {
            "com.tencent.qqmusic" -> {
                val mids = qqPlaylistMids(tracks)
                if (mids.isNotEmpty()) {
                    options.add(PlayOption.ViewUri(qqPlayUri(mids), primary.first, primary.second))
                }
                if (web != null) options.add(web)
                // Never repeat the QQ search after the shared four-second deadline.
                options.addAll(resolvePlayOptions(first, targets, allowNetwork = false))
            }
            "com.netease.cloudmusic" -> {
                if (pid != null && web != null) {
                    options.add(PlayOption.ViewUri("orpheus://playlist/$pid/?autoplay=1", primary.first, primary.second))
                    options.add(PlayOption.ViewUri("orpheus://playlist/$pid", primary.first, primary.second))
                    options.add(web)
                } else {
                    options.addAll(songOptions(first, targets))
                    notice = "该期网易云歌单暂未同步，已打开首曲，可点复制歌单文字导入"
                }
            }
            else -> {
                if (web != null) options.add(web) else options.addAll(songOptions(first, targets))
            }
        }
        withContext(Dispatchers.Main.immediate) {
            openPlayOptions(options, if (pid == null) first.title else title, notice)
        }
    }

    private suspend fun songOptions(track: RecommendedTrack, targets: List<Pair<String, String>>): List<PlayOption> =
        withTimeoutOrNull(3500L) { resolvePlayOptions(track, targets, allowNetwork = true) }
            ?: resolvePlayOptions(track, targets, allowNetwork = false)

    private suspend fun resolvePlayOptions(
        track: RecommendedTrack, targets: List<Pair<String, String>>, allowNetwork: Boolean
    ): List<PlayOption> {
        val options = ArrayList<PlayOption>()
        var neteaseId = track.neteaseId
        var qqMid = track.qqMid
        val primary = targets.firstOrNull()?.first
        if (allowNetwork) {
            when (primary) {
                "com.netease.cloudmusic" -> if (neteaseId == null) {
                    neteaseId = searchNeteaseSongId(track.title, track.artist, track.query)
                }
                "com.tencent.qqmusic" -> if (qqMid == null) {
                    qqMid = searchQqSongMid(track.title, track.artist, track.query)
                }
            }
        }
        for ((pkg, label) in targets) {
            val search = PlayOption.PlayFromSearch(pkg, track.query, track.title, track.artist, label)
            when (pkg) {
                "com.netease.cloudmusic" -> if (neteaseId != null) {
                    options.add(PlayOption.ViewUri("orpheus://song/$neteaseId/?autoplay=1", pkg, label))
                    options.add(PlayOption.ViewUri("orpheus://song/$neteaseId", pkg, label))
                }
                "com.tencent.qqmusic" -> if (qqMid != null) {
                    options.add(PlayOption.ViewUri(qqPlayUri(listOf(qqMid)), pkg, label))
                }
            }
            options.add(search)
            if (pkg == "com.spotify.music") {
                val uri = "spotify:search:${Uri.encode(track.query)}"
                options.add(PlayOption.ViewUri(uri, pkg, label))
                options.add(PlayOption.ViewUri(uri, null, label))
            }
        }
        options.add(webFallbackOption(primary ?: packageForPlatform(track.platform), track.platform,
            track.query, neteaseId, qqMid))
        return options
    }

    private fun isPackageInstalled(pkg: String): Boolean = runCatching {
        packageManager.getPackageInfo(pkg, 0)
        true
    }.getOrDefault(false)

    private fun searchNeteaseSongId(title: String, artist: String, query: String): String? {
        val url = "https://music.163.com/api/search/get/web?s=${Uri.encode(query)}&type=1&offset=0&limit=6"
        val request = Request.Builder().url(url)
            .header("Referer", "https://music.163.com/")
            .header("User-Agent", MUSIC_USER_AGENT)
            .build()
        val body = runCatching {
            musicClient.newCall(request).execute().use { response ->
                if (!response.isSuccessful) return@use null
                response.body?.string()
            }
        }.getOrNull() ?: return null
        val songs = runCatching {
            JSONObject(body).optJSONObject("result")?.optJSONArray("songs")
        }.getOrNull() ?: return null
        var bestId: String? = null
        var bestScore = 0
        for (index in 0 until songs.length()) {
            val song = songs.optJSONObject(index) ?: continue
            val id = song.opt("id")?.toString()?.trim().orEmpty()
            if (!Regex("""[0-9]{1,20}""").matches(id)) continue
            val name = song.optString("name")
            val artists = jsonNames(song.optJSONArray("artists"))
            val score = matchScore(name, artists, title, artist)
            if (score > bestScore) {
                bestScore = score
                bestId = id
            }
        }
        return bestId.takeIf { bestScore >= 5 }
    }

    private suspend fun searchQqSongMid(title: String, artist: String, query: String): String? {
        val url = "https://c.y.qq.com/soso/fcgi-bin/client_search_cp?w=${Uri.encode(query)}&format=json&n=6&p=1"
        val request = Request.Builder().url(url)
            .header("Referer", "https://y.qq.com/")
            .header("User-Agent", MUSIC_USER_AGENT)
            .build()
        val body = suspendCancellableCoroutine<String?> { pending ->
            val call = musicClient.newCall(request)
            pending.invokeOnCancellation { call.cancel() }
            call.enqueue(object : Callback {
                override fun onFailure(call: Call, e: IOException) {
                    pending.resume(null)
                }

                override fun onResponse(call: Call, response: Response) {
                    val text = runCatching {
                        response.use { if (it.isSuccessful) it.body?.string() else null }
                    }.getOrNull()
                    pending.resume(text)
                }
            })
        } ?: return null
        val list = runCatching {
            JSONObject(body).optJSONObject("data")
                ?.optJSONObject("song")?.optJSONArray("list")
        }.getOrNull() ?: return null
        var bestMid: String? = null
        var bestScore = 0
        for (index in 0 until list.length()) {
            val song = list.optJSONObject(index) ?: continue
            val mid = song.optString("songmid").trim().ifEmpty { song.optString("mid").trim() }
            if (!Regex("""[A-Za-z0-9]{6,40}""").matches(mid)) continue
            val name = song.optString("songname").ifEmpty { song.optString("title") }
            val singers = song.optJSONArray("singer") ?: song.optJSONArray("artists")
            val score = matchScore(name, jsonNames(singers), title, artist)
            if (score > bestScore) {
                bestScore = score
                bestMid = mid
            }
        }
        return bestMid.takeIf { bestScore >= 5 }
    }

    private fun jsonNames(array: JSONArray?): String {
        if (array == null) return ""
        val names = ArrayList<String>()
        for (index in 0 until array.length()) {
            val item = array.optJSONObject(index) ?: continue
            val name = item.optString("name").trim()
            if (name.isNotEmpty()) names.add(name)
        }
        return names.joinToString(" ")
    }

    private fun compact(value: String): String =
        value.filter { it.isLetterOrDigit() }.lowercase()

    private fun matchScore(
        candidateTitle: String, candidateArtist: String, title: String, artist: String
    ): Int {
        val ct = compact(candidateTitle)
        val qt = compact(title)
        if (ct.isEmpty() || qt.isEmpty()) return 0
        val titleScore = when {
            ct == qt -> 5
            ct.contains(qt) || qt.contains(ct) -> 2
            else -> return 0
        }
        val ca = compact(candidateArtist)
        val qa = compact(artist)
        if (qa.isEmpty() || ca.isEmpty()) return if (titleScore == 5) 5 else 0
        val artistScore = when {
            ca == qa -> 4
            ca.contains(qa) || qa.contains(ca) -> 3
            else -> return 0
        }
        return titleScore + artistScore
    }

    private fun openPlayOptions(options: List<PlayOption>, title: String, notice: String? = null) {
        if (isFinishing || isDestroyed) return
        var launchedOption: PlayOption? = null
        for (option in options) {
            if (launchedOption != null) break
            val intent = when (option) {
                is PlayOption.ViewUri -> {
                    val uri = runCatching { Uri.parse(option.uri) }.getOrNull() ?: continue
                    val scheme = uri.scheme?.lowercase()
                    if (scheme == null || scheme !in allowedPlaySchemes) continue
                    Intent(Intent.ACTION_VIEW, uri).apply {
                        addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                        if (!option.packageName.isNullOrBlank()) setPackage(option.packageName)
                    }
                }
                is PlayOption.PlayFromSearch -> {
                    if (option.packageName.isBlank()) continue
                    Intent(MediaStore.INTENT_ACTION_MEDIA_PLAY_FROM_SEARCH).apply {
                        setPackage(option.packageName)
                        putExtra(SearchManager.QUERY, option.query)
                        if (option.title.isNotBlank()) putExtra(MediaStore.EXTRA_MEDIA_TITLE, option.title)
                        if (option.artist.isNotBlank()) putExtra(MediaStore.EXTRA_MEDIA_ARTIST, option.artist)
                        putExtra(MediaStore.EXTRA_MEDIA_FOCUS, MediaStore.Audio.Media.ENTRY_CONTENT_TYPE)
                        addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                    }
                }
            }
            val ok = try {
                startActivity(intent)
                true
            } catch (_: ActivityNotFoundException) {
                false
            } catch (_: SecurityException) {
                false
            } catch (_: Throwable) {
                false
            }
            if (ok) launchedOption = option
        }
        if (launchedOption != null) {
            val player = launchedOption.playerLabel?.trim().orEmpty()
            val toastText = notice ?: if (player.isNotEmpty()) {
                "已在${player}打开播放"
            } else {
                val label = title.trim().let { if (it.length > 24) it.take(24) + "…" else it }
                "正在打开《$label》…"
            }
            runCatching {
                Toast.makeText(this@CommunityActivity, toastText, Toast.LENGTH_SHORT).show()
            }
        }
    }

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val plugin = app.communityPlugin
        if (!plugin.state.value.installed || plugin.state.value.busy) {
            finish()
            return
        }
        val theme = resolveTheme(app.appearance.value)
        val baseArgb = theme.base.toArgb()
        val topArgb = theme.top.toArgb()
        val bottomArgb = theme.bottom.toArgb()
        WindowCompat.setDecorFitsSystemWindows(window, false)
        WindowCompat.getInsetsController(window, window.decorView).apply {
            isAppearanceLightStatusBars = false
            isAppearanceLightNavigationBars = false
        }
        @Suppress("DEPRECATION")
        run {
            window.statusBarColor = topArgb
            window.navigationBarColor = bottomArgb
        }
        val frame = FrameLayout(this)
        frame.setBackgroundColor(baseArgb)
        ViewCompat.setOnApplyWindowInsetsListener(frame) { view, insets ->
            val pad = insets.getInsets(WindowInsetsCompat.Type.systemBars() or
                WindowInsetsCompat.Type.displayCutout() or WindowInsetsCompat.Type.ime())
            view.setPadding(pad.left, pad.top, pad.right, pad.bottom)
            insets
        }
        val web = runCatching { WebView(this) }.getOrElse {
            Toast.makeText(this, "无法打开广场，请检查系统 WebView 组件。", Toast.LENGTH_LONG).show()
            finish()
            return
        }
        browser = web
        web.setBackgroundColor(Color.TRANSPARENT)
        frame.addView(web)
        setContentView(frame)
        web.settings.apply {
            javaScriptEnabled = true
            domStorageEnabled = true
            mediaPlaybackRequiresUserGesture = false
            allowFileAccess = false
            allowContentAccess = false
            mixedContentMode = WebSettings.MIXED_CONTENT_NEVER_ALLOW
            javaScriptCanOpenWindowsAutomatically = false
            setSupportMultipleWindows(false)
            cacheMode = WebSettings.LOAD_NO_CACHE
        }
        web.webViewClient = LocalClient(plugin)
        web.webChromeClient = object : WebChromeClient() {
            override fun onShowFileChooser(
                webView: WebView, callback: ValueCallback<Array<Uri>>, params: FileChooserParams
            ): Boolean {
                val local = webView.url?.let { Uri.parse(it).asset() }
                if (chooser != null || local != "index.html" || params.mode != FileChooserParams.MODE_OPEN ||
                    !params.acceptTypes.any { it.startsWith("image/") }) {
                    callback.onReceiveValue(null)
                    return true
                }
                chooser = callback
                runCatching { chooseImage.launch("image/*") }.onFailure {
                    finishChoice(null)
                    Toast.makeText(this@CommunityActivity, "无法打开相册，请检查系统图片选择器。", Toast.LENGTH_SHORT).show()
                }
                return true
            }
        }
        web.addJavascriptInterface(Bridge(), "LimbusNative")
        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() {
                if (web.canGoBack()) web.goBack() else finish()
            }
        })
        lifecycleScope.launch {
            plugin.state.collect { if (!it.installed || it.busy) finish() }
        }
        // Rotate the storage namespace after uninstall even on providers that defer origin deletion.
        val prefs = getSharedPreferences("community", MODE_PRIVATE)
        val install = prefs.getString("install", null) ?: UUID.randomUUID().toString().also {
            prefs.edit().putString("install", it).apply()
        }
        web.loadUrl("$COMMUNITY_ORIGIN${MOUNT}index.html?install=$install")
    }

    override fun onDestroy() {
        finishChoice(null)
        browser?.apply {
            stopLoading()
            removeJavascriptInterface("LimbusNative")
            (parent as? FrameLayout)?.removeView(this)
            destroy()
        }
        browser = null
        super.onDestroy()
    }
}
