package com.limbuslyric.android.community

import android.app.Activity
import android.app.Application
import android.content.Context
import android.os.Bundle
import android.webkit.WebStorage
import com.limbuslyric.android.feedback.AppLogger
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import okhttp3.OkHttpClient
import okhttp3.Request
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.InputStream
import java.io.OutputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.nio.file.Files
import java.nio.file.StandardCopyOption
import java.security.MessageDigest
import java.util.UUID
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.zip.ZipInputStream

const val MANIFEST_URL = "https://aiwuxian.cc/app/plugins/community_manifest.json"
internal const val COMMUNITY_ORIGIN = "https://aiwuxian.cc"
private const val MAX_PACKAGE = 4 * 1024 * 1024
private const val MAX_CONTENT = 8 * 1024 * 1024
private const val MAX_METADATA = 65536

data class CommunityPluginState(
    val installed: Boolean = false,
    val version: String = "",
    val busy: Boolean = false,
    val message: String = ""
)

internal data class CommunityRelease(val version: String, val url: String, val sha256: String)

private fun InputStream.copyBounded(output: OutputStream, limit: Int): Int {
    var total = 0
    val chunk = ByteArray(16384)
    while (true) {
        val count = read(chunk)
        if (count < 0) break
        require(count <= limit - total) { "文件超出安全大小限制" }
        output.write(chunk, 0, count)
        total += count
    }
    return total
}

/** Pure JVM validation shared by the installer, local reader and WebView. */
internal object CommunityPackage {
    private val download = Regex("""https://aiwuxian\.cc/app/plugins/(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_-][A-Za-z0-9._-]*""")
    private val asset = Regex("""(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_-][A-Za-z0-9._-]*\.(html|js|css|json|svg)""")
    private val release = Regex("""[0-9]{1,6}(?:\.[0-9]{1,6}){2}""")

    fun safePath(path: String) = path.length in 1..240 && ".." !in path && asset.matches(path)

    fun resolve(root: File, path: String): File {
        require(safePath(path) && !Files.isSymbolicLink(root.toPath()))
        val dir = root.canonicalFile
        val file = File(dir, path)
        require(file.canonicalFile == file && file.path.startsWith(dir.path + File.separator))
        return file
    }

    fun manifest(json: String): CommunityRelease {
        val row = JSONObject(json).getJSONObject("android")
        val version = row.get("version") as String
        val url = row.get("url") as String
        val hash = row.get("sha256") as String
        require(release.matches(version) && download.matches(url) && ".." !in url)
        require(hash.matches(Regex("[0-9a-fA-F]{64}")))
        return CommunityRelease(version, url, hash.lowercase())
    }

    fun newer(candidate: String, current: String): Boolean {
        if (current.isEmpty()) return true
        for ((a, b) in candidate.split('.').zip(current.split('.'))) {
            if (a.toInt() != b.toInt()) return a.toInt() > b.toInt()
        }
        return false
    }

    fun localVersion(root: File): String {
        val metadata = resolve(root, "plugin.json")
        require(metadata.isFile && metadata.length() in 1L..MAX_METADATA.toLong())
        require(resolve(root, "index.html").let { it.isFile && it.length() > 0 })
        val info = JSONObject(metadata.readText())
        require(info.getString("id") == "community" && info.getString("entry") == "index.html")
        require(info.getInt("min_host") in 1..10) { "请先升级无限歌词" }
        return (info.get("version") as String).also { require(release.matches(it)) }
    }

    // ZipInputStream does not expose Unix file types. Inspect the central directory
    // before writing anything. Only bounded, single-disk ZIP32 packages are accepted.
    private fun directory(bytes: ByteArray): Map<String, Int> {
        val buf = ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN)
        fun short(at: Int) = buf.getShort(at).toInt() and 0xffff
        val end = (bytes.size - 22 downTo maxOf(0, bytes.size - 65557)).firstOrNull {
            buf.getInt(it) == 0x06054b50 && it + 22 + short(it + 20) == bytes.size
        } ?: error("无效的插件压缩包")
        val count = short(end + 10)
        require(buf.getInt(end + 4) == 0 && count in 1..96 && count == short(end + 8))
        var pos = buf.getInt(end + 16)
        require(pos in 0 until end && end - pos == buf.getInt(end + 12))
        val files = mutableMapOf<String, Int>()
        val names = mutableSetOf<String>()
        var total = 0
        repeat(count) {
            require(pos + 46 <= end && buf.getInt(pos) == 0x02014b50)
            val flags = short(pos + 8)
            val mode = short(pos + 40) and 0xf000
            require((mode == 0 || mode == 0x8000) && (short(pos + 38) and 0x410) == 0)
            require((flags and 1) == 0 && short(pos + 34) == 0)
            val size = buf.getInt(pos + 24)
            require(size in 0..(MAX_CONTENT - total))
            total += size
            val length = short(pos + 28)
            require(length in 1..240 && pos + 46 + length <= end)
            val name = String(bytes, pos + 46, length, Charsets.UTF_8)
            require(safePath(name) && names.add(name.lowercase()))
            files[name] = size
            pos += 46 + length + short(pos + 30) + short(pos + 32)
        }
        require(pos == end && files.keys.containsAll(listOf("plugin.json", "index.html")))
        return files
    }

    fun unpack(bytes: ByteArray, expected: CommunityRelease, stage: File) {
        require(bytes.size in 1..MAX_PACKAGE)
        val digest = MessageDigest.getInstance("SHA-256").digest(bytes)
            .joinToString("") { "%02x".format(it.toInt() and 255) }
        require(digest == expected.sha256) { "插件 SHA-256 校验失败" }
        val entries = directory(bytes).toMutableMap()
        require(stage.mkdir())
        ZipInputStream(bytes.inputStream()).use { zip ->
            while (true) {
                val entry = zip.nextEntry ?: break
                val size = requireNotNull(entries.remove(entry.name))
                require(!entry.isDirectory && entry.method in listOf(0, 8))
                val dest = resolve(stage, entry.name)
                dest.parentFile?.mkdirs()
                require(dest.createNewFile())
                dest.outputStream().use { require(zip.copyBounded(it, size) == size) }
                zip.closeEntry()
            }
        }
        require(entries.isEmpty() && localVersion(stage) == expected.version)
    }
}

class CommunityPluginManager(private val app: Context) {
    internal val root = File(app.filesDir, "plugins/community")
    private val staging = File(app.filesDir, "plugins/.community-new")
    private val backup = File(app.filesDir, "plugins/.community-backup")
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val client by lazy {
        OkHttpClient.Builder().followRedirects(false).followSslRedirects(false)
            .callTimeout(35, TimeUnit.SECONDS).build()
    }
    private val mutable = MutableStateFlow(local())
    val state = mutable.asStateFlow()
    private val autoChecked = AtomicBoolean(false)
    // Read and modified only on the main thread. Keep paused community windows
    // protected too (for example while a native music player is in front).
    private val communityWindows = mutableSetOf<Activity>()

    init {
        (app.applicationContext as? Application)?.registerActivityLifecycleCallbacks(
            object : Application.ActivityLifecycleCallbacks {
                override fun onActivityCreated(activity: Activity, savedInstanceState: Bundle?) {
                    if (activity is CommunityActivity) communityWindows.add(activity)
                }
                override fun onActivityStarted(activity: Activity) {
                    if (activity is CommunityActivity) communityWindows.add(activity)
                }
                override fun onActivityDestroyed(activity: Activity) {
                    communityWindows.remove(activity)
                }
                override fun onActivityResumed(activity: Activity) = Unit
                override fun onActivityPaused(activity: Activity) = Unit
                override fun onActivityStopped(activity: Activity) = Unit
                override fun onActivitySaveInstanceState(activity: Activity, outState: Bundle) = Unit
            }
        )
    }

    private fun local(): CommunityPluginState {
        if (!File(root, "plugin.json").isFile || !File(root, "index.html").isFile) return CommunityPluginState()
        return runCatching {
            CommunityPluginState(installed = true, version = CommunityPackage.localVersion(root))
        }.getOrDefault(CommunityPluginState())
    }

    private fun fetch(url: String, max: Int): ByteArray {
        client.newCall(Request.Builder().url(url).build()).execute().use { response ->
            check(response.code == 200)
            val body = checkNotNull(response.body)
            require(body.contentLength() <= max)
            val data = ByteArrayOutputStream()
            body.byteStream().copyBounded(data, max)
            return data.toByteArray()
        }
    }

    private fun operate(label: String, operation: suspend () -> String) {
        val before = mutable.value
        if (before.busy || !mutable.compareAndSet(before, before.copy(busy = true, message = label))) return
        scope.launch {
            AppLogger.i("CommunityPlugin", "开始插件操作：$label")
            val message = try {
                operation()
            } catch (e: Exception) {
                AppLogger.w("CommunityPlugin", "插件操作失败：$label", e)
                when (e) {
                    is java.io.IOException -> "操作失败，请检查网络和存储空间后重试。"
                    else -> "操作未完成，请检查插件包、版本和完整性后重试。"
                }
            }
            val updated = local()
            AppLogger.i("CommunityPlugin", "插件操作结束 · installed=${updated.installed} · version=${updated.version} · msg=$message")
            mutable.value = updated.copy(message = message)
        }
    }

    private fun move(from: File, to: File) {
        Files.move(from.toPath(), to.toPath(), StandardCopyOption.ATOMIC_MOVE)
    }

    private fun commitStage(stage: File) {
        if (root.exists()) move(root, backup)
        try {
            move(stage, root)
        } catch (failure: Exception) {
            if (backup.exists()) move(backup, root)
            throw failure
        }
    }

    fun checkAndAutoUpdateIfInstalled() {
        val before = state.value
        if (!before.installed || before.busy || !autoChecked.compareAndSet(false, true)) return
        scope.launch {
            // A private stage leaves manual operations and the WebView usable while downloading.
            val stage = File(root.parentFile, ".community-auto-" + UUID.randomUUID())
            try {
                if (state.value != before || local().version != before.version) return@launch
                if (withContext(Dispatchers.Main.immediate) { communityWindows.isNotEmpty() }) return@launch
                if (state.value != before) return@launch
                val release = CommunityPackage.manifest(fetch(MANIFEST_URL, MAX_METADATA).toString(Charsets.UTF_8))
                if (!CommunityPackage.newer(release.version, before.version) || state.value != before) return@launch
                CommunityPackage.unpack(fetch(release.url, MAX_PACKAGE), release, stage)
                val installed = withContext(Dispatchers.Main.immediate) {
                    // Serialize the final window check and the two directory renames with Activity creation.
                    if (communityWindows.isNotEmpty() || backup.exists() || !root.isDirectory ||
                        !mutable.compareAndSet(before, before.copy(busy = true))) return@withContext false
                    try {
                        commitStage(stage)
                        true
                    } catch (e: Exception) {
                        mutable.value = before
                        throw e
                    }
                }
                if (installed) {
                    try {
                        backup.deleteRecursively()
                    } finally {
                        mutable.value = before.copy(version = release.version, message = "")
                    }
                }
            } catch (_: Exception) {
                // A failed automatic check must not disturb the installed version.
            } finally {
                stage.deleteRecursively()
            }
        }
    }

    fun installOrUpdate() = operate("正在检查官网插件…") {
        if (backup.exists() && !root.exists()) move(backup, root)
        val release = CommunityPackage.manifest(fetch(MANIFEST_URL, MAX_METADATA).toString(Charsets.UTF_8))
        if (!CommunityPackage.newer(release.version, local().version)) return@operate "已是最新版本"
        mutable.value = mutable.value.copy(message = "正在下载并校验插件…")
        val bytes = fetch(release.url, MAX_PACKAGE)
        check(root.parentFile?.let { it.isDirectory || it.mkdirs() } == true)
        check(staging.deleteRecursively() && backup.deleteRecursively())
        try {
            CommunityPackage.unpack(bytes, release, staging)
            commitStage(staging)
            backup.deleteRecursively()
        } finally {
            staging.deleteRecursively()
        }
        "安装完成，已可打开乐友广场。"
    }

    fun uninstall() = operate("正在清理插件和登录信息…") {
        val prefs = app.getSharedPreferences("community", Context.MODE_PRIVATE)
        if (prefs.contains("install")) {
            check(prefs.edit().clear().commit())
            withContext(Dispatchers.Main) {
                // Uninstall must work even if the system WebView provider was removed.
                runCatching { WebStorage.getInstance().deleteOrigin(COMMUNITY_ORIGIN) }
            }
        }
        check(staging.deleteRecursively() && backup.deleteRecursively() && root.deleteRecursively())
        "已卸载"
    }
}
