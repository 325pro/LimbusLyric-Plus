package com.limbuslyric.android.community

import android.annotation.SuppressLint
import android.content.Context
import android.content.Intent
import android.graphics.Color
import android.net.Uri
import android.os.Bundle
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
import androidx.core.view.ViewCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.lifecycle.lifecycleScope
import com.limbuslyric.android.LimbusApp
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import okhttp3.OkHttpClient
import okhttp3.Request
import org.json.JSONArray
import org.json.JSONObject
import java.util.UUID
import java.util.concurrent.TimeUnit

private const val MOUNT = "/app/community-plugin/"
private const val API = "/app/api/community/"
private val endpoints = Regex("""captcha|auth/(login|register|logout|password)|me(/(title|avatar))?|posts(/[0-9]+(/(like|comments))?)?|comments/[0-9]+|reports|leaderboard""")
private val avatarPath = Regex("""avatar/[1-9][0-9]{0,18}""")
private val coverPath = Regex("""cover/[1-9][0-9]{0,18}""")
private val allowedPlaySchemes = setOf("https", "orpheus", "qqmusic", "kugou", "spotify")
private const val MUSIC_USER_AGENT =
    "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Mobile Safari/537.36"

private data class PlayOption(val uri: String, val packageName: String? = null)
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
            "img-src data: $COMMUNITY_ORIGIN${API}avatar/ $COMMUNITY_ORIGIN${API}cover/; connect-src $COMMUNITY_ORIGIN$API; base-uri 'none'; form-action 'none'; " +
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

    private inner class Bridge {
        @JavascriptInterface
        fun playRecommendedSong(title: String, artist: String, platform: String) {
            try {
                val safeTitle = title.trim().take(80)
                val safeArtist = artist.trim().take(80)
                val query = "$safeTitle $safeArtist".trim()
                if (query.isEmpty()) return
                runOnUiThread {
                    runCatching {
                        lifecycleScope.launch(Dispatchers.IO) {
                            runCatching {
                                val options = withTimeoutOrNull(3500L) {
                                    resolvePlayOptions(safeTitle, safeArtist, platform.trim(), query)
                                }
                                if (!options.isNullOrEmpty()) {
                                    withContext(Dispatchers.Main.immediate) {
                                        openPlayOptions(options, safeTitle.ifEmpty { query })
                                    }
                                }
                            }
                        }
                    }
                }
            } catch (_: Throwable) {
                // Bridge calls must never crash the WebView host.
            }
        }

        @JavascriptInterface
        fun getCurrentTrackJson(): String {
            val song = app.tracker.playback.value
            val platform = when (song.packageName) {
                "com.netease.cloudmusic" -> "网易云音乐"
                "com.tencent.qqmusic" -> "QQ音乐"
                "com.kugou.android" -> "酷狗音乐"
                "com.spotify.music" -> "Spotify"
                "com.apple.android.music" -> "Apple Music"
                else -> song.playerName.takeIf { it in listOf("网易云音乐", "QQ音乐", "酷狗音乐",
                    "SPlayer-Next", "Spotify", "Apple Music") } ?: "其他"
            }
            return JSONObject().put("title", song.title).put("artist", song.artist)
                .put("album", song.album).put("platform", platform).toString()
        }

        @JavascriptInterface
        fun close() { runOnUiThread { finish() } }
    }

    private fun resolvePlayOptions(
        title: String, artist: String, platform: String, query: String
    ): List<PlayOption> {
        val target = when (platform) {
            "", "SPlayer-Next", "其他" -> detectDefaultPlatform()
            else -> platform
        }
        return when {
            target.contains("网易云") -> neteaseOptions(title, artist, query)
            target.contains("QQ", ignoreCase = true) -> qqOptions(title, artist, query)
            target.contains("酷狗") -> listOf(
                PlayOption("https://www.kugou.com/yy/html/search.html#searchType=song&searchKeyWord=${Uri.encode(query)}")
            )
            target.contains("Spotify", ignoreCase = true) -> spotifyOptions(query)
            target.contains("Apple", ignoreCase = true) -> listOf(
                PlayOption("https://music.apple.com/search?term=${Uri.encode(query)}")
            )
            else -> neteaseOptions(title, artist, query)
        }
    }

    private fun detectDefaultPlatform(): String {
        val candidates = listOf(
            "com.netease.cloudmusic" to "网易云音乐",
            "com.tencent.qqmusic" to "QQ音乐",
            "com.kugou.android" to "酷狗音乐",
            "com.spotify.music" to "Spotify"
        )
        return candidates.firstOrNull { (pkg, _) -> isPackageInstalled(pkg) }?.second ?: "网易云音乐"
    }

    private fun isPackageInstalled(pkg: String): Boolean = runCatching {
        packageManager.getPackageInfo(pkg, 0)
        true
    }.getOrDefault(false)

    private fun neteaseOptions(title: String, artist: String, query: String): List<PlayOption> {
        val songId = runCatching { searchNeteaseSongId(title, artist, query) }.getOrNull()
        val encoded = Uri.encode(query)
        val webUrl = if (songId != null) {
            "https://music.163.com/#/song?id=$songId"
        } else {
            "https://music.163.com/#/search/m/?s=$encoded"
        }
        if (songId == null) return listOf(PlayOption(webUrl))
        val deepLink = "orpheus://song/$songId"
        return listOf(
            PlayOption(deepLink, "com.netease.cloudmusic"),
            PlayOption(deepLink),
            PlayOption(webUrl)
        )
    }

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

    private fun qqOptions(title: String, artist: String, query: String): List<PlayOption> {
        val mid = runCatching { searchQqSongMid(title, artist, query) }.getOrNull()
        val encoded = Uri.encode(query)
        val webUrl = if (mid != null) {
            "https://y.qq.com/n/ryqq/songDetail/$mid"
        } else {
            "https://y.qq.com/n/ryqq/search?w=$encoded"
        }
        return listOf(PlayOption(webUrl))
    }

    private fun searchQqSongMid(title: String, artist: String, query: String): String? {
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

    private fun spotifyOptions(query: String): List<PlayOption> {
        val encoded = Uri.encode(query)
        return listOf(
            PlayOption("spotify:search:$encoded"),
            PlayOption("https://open.spotify.com/search/$encoded")
        )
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

    private fun openPlayOptions(options: List<PlayOption>, title: String) {
        if (isFinishing || isDestroyed) return
        var launched = false
        for (option in options) {
            if (launched) break
            val uri = runCatching { Uri.parse(option.uri) }.getOrNull() ?: continue
            val scheme = uri.scheme?.lowercase()
            if (scheme == null || scheme !in allowedPlaySchemes) continue
            val intent = Intent(Intent.ACTION_VIEW, uri).apply {
                addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                if (option.packageName != null) setPackage(option.packageName)
            }
            launched = runCatching {
                startActivity(intent)
                true
            }.getOrDefault(false)
        }
        if (launched) {
            val label = title.trim().let { if (it.length > 24) it.take(24) + "…" else it }
            runCatching {
                Toast.makeText(this@CommunityActivity, "正在打开《$label》…", Toast.LENGTH_SHORT).show()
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
        WindowCompat.setDecorFitsSystemWindows(window, false)
        WindowCompat.getInsetsController(window, window.decorView).isAppearanceLightStatusBars = false
        val frame = FrameLayout(this)
        frame.setBackgroundColor(Color.rgb(18, 15, 25))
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
