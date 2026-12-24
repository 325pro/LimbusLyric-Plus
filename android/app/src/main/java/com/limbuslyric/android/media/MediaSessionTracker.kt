package com.limbuslyric.android.media

import android.content.ComponentName
import android.content.Context
import android.graphics.Bitmap
import android.media.MediaMetadata
import android.media.session.MediaController
import android.media.session.MediaSession
import android.media.session.MediaSessionManager
import android.media.session.PlaybackState
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import com.limbuslyric.android.feedback.AppLogger
import com.limbuslyric.android.service.LyricNotificationListenerService
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlin.math.abs

data class PlaybackSnapshot(
    val packageName: String = "",
    val playerName: String = "",
    val title: String = "",
    val artist: String = "",
    val album: String = "",
    val durationMs: Long = 0,
    val isPlaying: Boolean = false,
    val positionMs: Long = 0,
    val updatedAtElapsedMs: Long = 0,
    val playbackSpeed: Float = 1f,
    val discontinuity: Long = 0
) {
    val songKey get() = listOf(title, artist, album, durationMs / 1000).joinToString("\u001f")
    fun currentPositionMs(now: Long = SystemClock.elapsedRealtime()): Long {
        val elapsed = if (isPlaying) (now - updatedAtElapsedMs).coerceAtLeast(0) else 0L
        val position = positionMs + (elapsed * playbackSpeed.toDouble()).toLong()
        return position.coerceIn(0L, durationMs.takeIf { it > 0 } ?: Long.MAX_VALUE)
    }
}

data class TrackCoverSource(val songKey: String, val bitmap: Bitmap?, val uri: String)

class MediaSessionTracker(context: Context) {
    private val app = context.applicationContext
    private val manager = app.getSystemService(MediaSessionManager::class.java)
    private val listener = ComponentName(app, LyricNotificationListenerService::class.java)
    private val handler = Handler(Looper.getMainLooper())
    private val mutable = MutableStateFlow(PlaybackSnapshot())
    val playback: StateFlow<PlaybackSnapshot> = mutable
    @Volatile
    var lastActivePackageName: String = ""
        private set
    @Volatile
    var lastActivePlayerName: String = ""
        private set
    val lastActivePlayer: Pair<String, String>
        get() = lastActivePackageName to lastActivePlayerName
    private val players = linkedMapOf(
        "com.netease.cloudmusic" to "网易云音乐",
        "com.tencent.qqmusic" to "QQ音乐",
        "com.kugou.android" to "酷狗音乐",
        "com.spotify.music" to "Spotify",
        "com.apple.android.music" to "Apple Music",
        "cn.kuwo.player" to "酷我音乐",
        "com.salt.music" to "椒盐音乐",
        "com.tencent.blackkey" to "汽水音乐"
    )
    private val controllers = linkedMapOf<MediaSession.Token, Pair<MediaController, MediaController.Callback>>()
    private val changed = MediaSessionManager.OnActiveSessionsChangedListener { list ->
        if (connected) replace(list.orEmpty())
    }
    private var connected = false
    @Volatile
    private var selected: MediaController? = null

    fun readCurrentCoverSource(): TrackCoverSource? {
        val controller = selected ?: return null
        return runCatching {
            val meta = controller.metadata ?: return null
            val title = (meta.getString(MediaMetadata.METADATA_KEY_TITLE)
                ?: meta.description.title?.toString()).orEmpty().trim()
            if (title.isBlank()) return null
            val artist = (meta.getString(MediaMetadata.METADATA_KEY_ARTIST)
                ?: meta.getString(MediaMetadata.METADATA_KEY_ALBUM_ARTIST)).orEmpty().trim()
            val album = meta.getString(MediaMetadata.METADATA_KEY_ALBUM).orEmpty()
            val durationMs = meta.getLong(MediaMetadata.METADATA_KEY_DURATION)
            val songKey = listOf(title, artist, album, durationMs / 1000).joinToString("\u001f")

            fun validBitmap(bmp: Bitmap?): Bitmap? =
                bmp?.takeIf { !it.isRecycled && it.width > 0 && it.height > 0 }
            val bitmap = validBitmap(runCatching { meta.getBitmap(MediaMetadata.METADATA_KEY_ALBUM_ART) }.getOrNull())
                ?: validBitmap(runCatching { meta.getBitmap(MediaMetadata.METADATA_KEY_ART) }.getOrNull())
                ?: validBitmap(runCatching { meta.getBitmap(MediaMetadata.METADATA_KEY_DISPLAY_ICON) }.getOrNull())
                ?: validBitmap(runCatching { meta.description.iconBitmap }.getOrNull())

            fun nonBlank(value: String?): String? = value?.trim()?.takeIf(String::isNotEmpty)
            val uri = nonBlank(runCatching { meta.getString(MediaMetadata.METADATA_KEY_ALBUM_ART_URI) }.getOrNull())
                ?: nonBlank(runCatching { meta.getString(MediaMetadata.METADATA_KEY_ART_URI) }.getOrNull())
                ?: nonBlank(runCatching { meta.getString(MediaMetadata.METADATA_KEY_DISPLAY_ICON_URI) }.getOrNull())
                ?: nonBlank(runCatching { meta.description.iconUri?.toString() }.getOrNull())
                ?: ""

            TrackCoverSource(songKey, bitmap, uri)
        }.getOrNull()
    }

    fun skipPrevious() { runCatching { selected?.transportControls?.skipToPrevious() } }
    fun skipNext() { runCatching { selected?.transportControls?.skipToNext() } }

    fun togglePlayPause() {
        val current = selected ?: return
        runCatching {
            if (current.playbackState?.state == PlaybackState.STATE_PLAYING) current.transportControls.pause()
            else current.transportControls.play()
        }
    }

    fun connect() {
        val sessions = manager ?: return
        try {
            if (!connected) {
                sessions.addOnActiveSessionsChangedListener(changed, listener, handler)
                connected = true
                AppLogger.i("MediaSession", "已连接媒体会话监听器")
            }
            replace(sessions.getActiveSessions(listener))
        } catch (e: SecurityException) {
            AppLogger.w("MediaSession", "连接媒体会话失败（缺少通知使用权）", e)
            disconnect()
        }
    }

    fun disconnect() {
        val wasConnected = connected
        connected = false
        runCatching { manager?.removeOnActiveSessionsChangedListener(changed) }
        replace(emptyList())
        if (wasConnected) AppLogger.i("MediaSession", "已断开媒体会话监听")
    }

    private fun replace(list: List<MediaController>) {
        val tokens = list.map { it.sessionToken }.toSet()
        for (token in controllers.keys.toList()) {
            if (token !in tokens) controllers.remove(token)?.let { (c, cb) -> runCatching { c.unregisterCallback(cb) } }
        }
        for (c in list) {
            val token = c.sessionToken
            if (token in controllers) continue
            val callback = object : MediaController.Callback() {
                override fun onPlaybackStateChanged(state: PlaybackState?) = publish()
                override fun onMetadataChanged(metadata: MediaMetadata?) = publish()
                override fun onSessionDestroyed() {
                    controllers.remove(token)?.let { (old, cb) -> runCatching { old.unregisterCallback(cb) } }
                    publish()
                }
            }
            if (runCatching { c.registerCallback(callback, handler) }.isSuccess) controllers[token] = c to callback
        }
        publish()
    }

    private fun read(c: MediaController, now: Long): PlaybackSnapshot? {
        val meta = c.metadata ?: return null
        val state = c.playbackState ?: return null
        val title = (meta.getString(MediaMetadata.METADATA_KEY_TITLE)
            ?: meta.description.title?.toString()).orEmpty().trim()
        if (title.isBlank() || state.state == PlaybackState.STATE_NONE || state.state == PlaybackState.STATE_STOPPED) return null
        val pkg = c.packageName
        val name = players[pkg] ?: runCatching {
            app.packageManager.getApplicationInfo(pkg, 0).loadLabel(app.packageManager).toString()
        }.getOrDefault(pkg)
        return PlaybackSnapshot(
            pkg, name, title,
            (meta.getString(MediaMetadata.METADATA_KEY_ARTIST)
                ?: meta.getString(MediaMetadata.METADATA_KEY_ALBUM_ARTIST)).orEmpty().trim(),
            meta.getString(MediaMetadata.METADATA_KEY_ALBUM).orEmpty(),
            meta.getLong(MediaMetadata.METADATA_KEY_DURATION),
            state.state == PlaybackState.STATE_PLAYING,
            state.position.coerceAtLeast(0L), state.lastPositionUpdateTime.takeIf { it in 1..now } ?: now,
            state.playbackSpeed.takeIf { it.isFinite() && it > 0f } ?: 1f
        )
    }

    private fun publish() {
        val now = SystemClock.elapsedRealtime()
        val old = mutable.value
        // Keep the exact session, including when one app owns multiple controllers.
        val priority = compareBy<PlaybackSnapshot> { it.isPlaying }
            .thenBy { it.packageName in players }.thenBy { it.updatedAtElapsedMs }
        val choice = controllers.values.mapNotNull { (controller, _) ->
            runCatching { read(controller, now) }.getOrNull()?.let { controller to it }
        }.maxWithOrNull { a, b -> priority.compare(a.second, b.second) }
        selected = choice?.first
        val best = choice?.second ?: PlaybackSnapshot()
        if (best.packageName.isNotBlank()) {
            lastActivePackageName = best.packageName
            lastActivePlayerName = best.playerName
        }
        if (best.packageName != old.packageName || best.isPlaying != old.isPlaying) {
            AppLogger.i(
                "MediaSession",
                "活跃会话变更 · pkg=${best.packageName.ifBlank { "none" }} · " +
                    "player=${best.playerName.ifBlank { "无" }} · playing=${best.isPlaying} · " +
                    "controllers=${controllers.size}"
            )
        }
        val jumped = best.songKey != old.songKey || best.packageName != old.packageName ||
            abs(best.currentPositionMs(now) - old.currentPositionMs(now)) > 700
        mutable.value = best.copy(discontinuity = old.discontinuity + if (jumped) 1L else 0L)
    }
}
