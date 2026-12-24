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
import kotlinx.coroutines.launch
import org.json.JSONObject
import java.util.UUID

private const val MOUNT = "/app/community-plugin/"
private const val API = "/app/api/community/"
private val endpoints = Regex("""captcha|auth/(login|register|logout|password)|me(/(title|avatar))?|posts(/[0-9]+(/(like|comments))?)?|comments/[0-9]+|reports|leaderboard""")
private val avatarPath = Regex("""avatar/[1-9][0-9]{0,18}""")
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
            "img-src data: $COMMUNITY_ORIGIN${API}avatar/; connect-src $COMMUNITY_ORIGIN$API; base-uri 'none'; form-action 'none'; " +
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
            if (request.method == "GET" && avatarPath.matches(route)) return null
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

    private inner class Bridge {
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
