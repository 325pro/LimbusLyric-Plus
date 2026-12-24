package com.limbuslyric.android.lyrics

import android.util.AtomicFile
import android.util.Base64
import com.limbuslyric.android.feedback.AppLogger
import com.limbuslyric.android.media.PlaybackSnapshot
import com.limbuslyric.android.overlay.LyricSource
import com.limbuslyric.android.overlay.LyricStyle
import kotlinx.coroutines.*
import okhttp3.*
import okhttp3.HttpUrl.Companion.toHttpUrl
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.security.MessageDigest
import java.util.concurrent.TimeUnit
import kotlin.coroutines.resume
import kotlin.coroutines.resumeWithException
import kotlin.math.abs

data class LyricResult(
    val source: String,
    val lines: List<LyricLine> = emptyList(),
    val provider: LyricSource? = null,
    val loading: Boolean = false
)

class LyricRepository(filesDir: File) {
    private val dir = File(filesDir, "lyric_cache")
    private val customDir = File(filesDir, "custom_lyrics")
    private val diskLock = Any()
    private var generation = 0L
    private val client = OkHttpClient.Builder()
        .connectTimeout(4, TimeUnit.SECONDS).readTimeout(6, TimeUnit.SECONDS)
        .callTimeout(9, TimeUnit.SECONDS).followSslRedirects(false).build()
    private val punctuation = Regex("""[\s\p{P}\p{S}]+""")
    private fun norm(s: String) = s.lowercase().replace(punctuation, "")
    private fun JSONArray?.objects(): List<JSONObject> {
        val array = this ?: return emptyList()
        return (0 until array.length()).mapNotNull { array.optJSONObject(it) }
    }

    private fun cacheFile(key: String, folder: File = dir): File {
        val hash = MessageDigest.getInstance("SHA-256").digest(key.toByteArray())
        return File(folder, hash.joinToString("") { "%02x".format(it.toInt() and 255) } + ".json")
    }

    suspend fun clear() = withContext(Dispatchers.IO) {
        synchronized(diskLock) {
            generation++
            dir.listFiles()?.forEach { if (it.isFile && !it.delete()) throw IOException("缓存删除失败") }
        }
    }

    private fun readFile(file: File, routeKey: String? = null): LyricResult? {
        return runCatching {
            val json = JSONObject(AtomicFile(file).readFully().toString(Charsets.UTF_8))
            if (routeKey != null && json.optString("routeKey") != routeKey) return null
            val lines = json.getJSONArray("lines").objects().map {
                LyricLine(it.getLong("ms"), it.getString("text"), it.optString("translation"))
            }
            if (lines.isEmpty()) return null
            if (routeKey == null) return LyricResult("手动微调", lines)
            val provider = LyricSource.entries.firstOrNull { it.name == json.optString("provider") }
                ?: return null
            LyricResult(provider.label + " · 本地缓存", lines, provider)
        }.getOrNull()
    }

    private fun writeFile(file: File, result: LyricResult, routeKey: String? = null) {
        val rows = JSONArray()
        result.lines.forEach {
            rows.put(JSONObject().put("ms", it.timeMs).put("text", it.text).put("translation", it.translation))
        }
        val json = JSONObject().put("source", result.source).put("lines", rows)
        if (routeKey != null) {
            json.put("routeKey", routeKey)
            json.put("provider", requireNotNull(result.provider).name)
        }
        file.parentFile?.mkdirs()
        val target = AtomicFile(file)
        val stream = target.startWrite()
        try {
            stream.write(json.toString().toByteArray())
            target.finishWrite(stream)
        } catch (e: Exception) {
            target.failWrite(stream)
            throw e
        }
    }

    suspend fun saveCustom(songKey: String, rawLrc: String): LyricResult = withContext(Dispatchers.IO) {
        require(songKey.isNotBlank()) { "请先选择歌曲" }
        val lines = LyricParser.parse(rawLrc)
        require(lines.isNotEmpty()) { "没有识别到歌词，请在每行开头加上 [00:12.30] 这样的时间戳" }
        val result = LyricResult("手动微调", lines)
        synchronized(diskLock) { writeFile(cacheFile(songKey, customDir), result) }
        result
    }

    suspend fun hasCustom(songKey: String): Boolean = withContext(Dispatchers.IO) {
        synchronized(diskLock) {
            val file = cacheFile(songKey, customDir)
            file.isFile || File(file.path + ".bak").isFile
        }
    }

    suspend fun clearCustom(songKey: String): Unit = withContext(Dispatchers.IO) {
        synchronized(diskLock) {
            val file = cacheFile(songKey, customDir)
            AtomicFile(file).delete()
            if (file.exists() || File(file.path + ".bak").exists()) throw IOException("微调副本删除失败")
        }
    }

    suspend fun find(
        song: PlaybackSnapshot,
        style: LyricStyle,
        force: Boolean = false,
        skipSources: Set<LyricSource> = emptySet(),
        ignoreCustom: Boolean = false
    ): LyricResult = withContext(Dispatchers.IO) {
        val file = cacheFile(song.songKey)
        val route = style.routeKey
        val version = synchronized(diskLock) {
            if (!ignoreCustom) {
                readFile(cacheFile(song.songKey, customDir))?.let { return@withContext it }
            }
            if (!force && skipSources.isEmpty()) {
                readFile(file, route)?.let { return@withContext it }
            }
            generation
        }
        val order = style.searchOrder
        for (source in order.filterNot { it in skipSources }.ifEmpty { order }) {
            currentCoroutineContext().ensureActive()
            val hit = attempt(source) {
                when (source) {
                    LyricSource.NETEASE -> netease(song)
                    LyricSource.QQ -> qq(song)
                    LyricSource.KUGOU -> kugou(song)
                    LyricSource.LRCLIB -> lrclib(song)
                }
            } ?: continue
            val result = hit.copy(provider = source)
            val context = currentCoroutineContext()
            synchronized(diskLock) {
                context.ensureActive()
                if (version == generation) runCatching { writeFile(file, result, route) }
            }
            return@withContext result
        }
        AppLogger.i("LyricRepo", "全部词源均未命中 · order=${order.joinToString(",") { it.name }}")
        LyricResult("未找到同步歌词，可重新搜词")
    }

    private suspend fun attempt(source: LyricSource, block: suspend () -> LyricResult?): LyricResult? = try {
        val out = withTimeoutOrNull(14000) { block() }
        if (out == null) {
            AppLogger.i("LyricRepo", "词源无结果或超时 · source=${source.name}")
        }
        out
    } catch (e: CancellationException) {
        throw e
    } catch (e: Exception) {
        AppLogger.w("LyricRepo", "词源请求失败 · source=${source.name}", e)
        null
    }

    private suspend fun get(url: String, vararg params: Pair<String, String>): String {
        val address = url.toHttpUrl().newBuilder().apply {
            params.forEach { (k, v) -> addQueryParameter(k, v) }
        }.build()
        val request = Request.Builder().url(address)
            .header("User-Agent", "LimbusLyric/1.2 (Android; com.limbuslyric.android)")
            .header("Accept", "application/json")
            .apply {
                if (address.host == "music.163.com") header("Referer", "https://music.163.com/")
                if (address.host == "c.y.qq.com") header("Referer", "https://y.qq.com/")
            }
            .build()
        return suspendCancellableCoroutine { cont ->
            val call = client.newCall(request)
            cont.invokeOnCancellation { call.cancel() }
            call.enqueue(object : Callback {
                override fun onFailure(call: Call, e: IOException) { cont.resumeWithException(e) }
                override fun onResponse(call: Call, response: Response) {
                    val data = try {
                        response.use {
                            if (!it.isSuccessful) throw IOException("HTTP " + it.code)
                            val source = it.body?.source() ?: throw IOException("空响应")
                            if (source.request(2_097_153L)) throw IOException("歌词响应过大")
                            source.readUtf8()
                        }
                    } catch (e: Exception) {
                        cont.resumeWithException(e)
                        return
                    }
                    cont.resume(data)
                }
            })
        }
    }

    private data class Candidate(val data: JSONObject, val title: String, val artist: String, val ms: Long)
    private fun ranked(song: PlaybackSnapshot, candidates: List<Candidate>): List<Candidate> {
        val title = norm(song.title)
        val artist = norm(song.artist)
        return candidates.mapNotNull { c ->
            val name = norm(c.title)
            if (name.isEmpty() || title.isEmpty()) return@mapNotNull null
            var score = when {
                name == title -> 70
                name.contains(title) || title.contains(name) -> 45
                else -> return@mapNotNull null
            }
            val singer = norm(c.artist)
            if (artist.isNotBlank() && singer.isNotBlank()) {
                score += if (artist.contains(singer) || singer.contains(artist)) 30 else -22
            }
            if (song.durationMs > 0 && c.ms > 0) {
                score += when (abs(song.durationMs - c.ms)) {
                    in 0L..2000L -> 20
                    in 2001L..6000L -> 8
                    else -> -25
                }
            }
            if (score < 55) null else c to score
        }.sortedByDescending { it.second }.map { it.first }
    }

    private fun query(song: PlaybackSnapshot) = (song.title + " " + song.artist).trim()
    private fun result(provider: String, lrc: String, trans: String = "") =
        LyricParser.parse(lrc, trans).takeIf { it.isNotEmpty() }?.let { LyricResult(provider, it) }

    private suspend fun netease(song: PlaybackSnapshot): LyricResult? {
        val json = JSONObject(get("https://music.163.com/api/search/get/web",
            "s" to query(song), "type" to "1", "offset" to "0", "limit" to "10"))
        val songs = json.optJSONObject("result")?.optJSONArray("songs").objects().map {
            Candidate(it, it.optString("name"),
                it.optJSONArray("artists").objects().joinToString(" ") { a -> a.optString("name") },
                it.optLong("duration"))
        }
        for (item in ranked(song, songs).take(2)) {
            val lyric = JSONObject(get("https://music.163.com/api/song/lyric", "os" to "pc",
                "id" to item.data.getString("id"), "lv" to "-1", "tv" to "-1"))
            result("网易云音乐", lyric.optJSONObject("lrc")?.optString("lyric").orEmpty(),
                lyric.optJSONObject("tlyric")?.optString("lyric").orEmpty())?.let { return it }
        }
        return null
    }

    private suspend fun qq(song: PlaybackSnapshot): LyricResult? {
        val json = JSONObject(get("https://c.y.qq.com/soso/fcgi-bin/client_search_cp",
            "w" to query(song), "format" to "json", "n" to "10", "p" to "1"))
        val songs = json.optJSONObject("data")?.optJSONObject("song")?.optJSONArray("list").objects().map {
            Candidate(it, it.optString("songname"),
                it.optJSONArray("singer").objects().joinToString(" ") { singer -> singer.optString("name") },
                it.optLong("interval") * 1000L)
        }
        fun decode(text: String): String {
            if (text.isBlank() || text == "null") return ""
            return runCatching { Base64.decode(text, Base64.DEFAULT).toString(Charsets.UTF_8) }.getOrDefault("")
        }
        for (item in ranked(song, songs).take(2)) {
            val mid = item.data.optString("songmid")
            if (mid.isBlank()) continue
            val data = JSONObject(get("https://c.y.qq.com/lyric/fcgi-bin/fcg_query_lyric_new.fcg",
                "songmid" to mid, "format" to "json", "nobase64" to "0"))
            val lrc = decode(data.optString("lyric"))
            val trans = decode(data.optString("trans"))
            result("QQ音乐", lrc, trans)?.let { return it }
        }
        return null
    }

    private suspend fun kugou(song: PlaybackSnapshot): LyricResult? {
        val json = JSONObject(get("https://mobilecdn.kugou.com/api/v3/search/song",
            "keyword" to query(song), "page" to "1", "pagesize" to "10", "format" to "json"))
        val songs = json.optJSONObject("data")?.optJSONArray("info").objects().map {
            val title = it.optString("songname").ifBlank { it.optString("filename").substringAfter(" - ") }
            Candidate(it, title, it.optString("singername"), it.optLong("duration") * 1000)
        }
        for (item in ranked(song, songs).take(2)) {
            val found = JSONObject(get("https://krcs.kugou.com/search", "ver" to "1", "man" to "yes",
                "client" to "pc", "keyword" to query(song), "duration" to item.ms.toString(),
                "hash" to item.data.optString("hash")))
            val candidate = found.optJSONArray("candidates")?.optJSONObject(0) ?: continue
            val data = JSONObject(get("https://krcs.kugou.com/download", "ver" to "1",
                "client" to "pc", "id" to candidate.getString("id"), "accesskey" to candidate.getString("accesskey"),
                "fmt" to "lrc", "charset" to "utf8"))
            val lrc = Base64.decode(data.optString("content"), Base64.DEFAULT).toString(Charsets.UTF_8)
            result("酷狗音乐", lrc)?.let { return it }
        }
        return null
    }

    private suspend fun lrclib(song: PlaybackSnapshot): LyricResult? {
        val list = JSONArray(get("https://lrclib.net/api/search", "q" to query(song))).objects().map {
            Candidate(it, it.optString("trackName"), it.optString("artistName"), (it.optDouble("duration", 0.0) * 1000).toLong())
        }
        for (item in ranked(song, list)) {
            result("LRCLIB", item.data.optString("syncedLyrics"))?.let { return it }
        }
        return null
    }
}
