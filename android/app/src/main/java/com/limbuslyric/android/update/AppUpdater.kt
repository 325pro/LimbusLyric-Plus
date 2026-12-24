package com.limbuslyric.android.update

import android.app.Activity
import android.app.Application
import android.content.Intent
import android.content.pm.PackageInfo
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.provider.Settings
import androidx.core.content.FileProvider
import androidx.core.content.pm.PackageInfoCompat
import com.limbuslyric.android.feedback.AppLogger
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import okhttp3.OkHttpClient
import okhttp3.Request
import java.io.File
import java.io.IOException
import java.lang.ref.WeakReference
import java.security.MessageDigest
import java.util.concurrent.TimeUnit

data class UpdateState(
    val currentVersion: String,
    val currentVersionCode: Long,
    val channelLabel: String,
    val checking: Boolean = false,
    val downloading: Boolean = false,
    val progress: Float = 0f,
    val manifest: UpdateManifest? = null,
    val selectedPackage: UpdatePackage? = null,
    val downloadedFile: File? = null,
    val needsInstallPermission: Boolean = false,
    val errorMessage: String? = null,
    val lastCheckedAt: Long = 0L
) {
    val availableUpdate get() = manifest?.isNewerThan(currentVersionCode) == true
}

private const val MAX_APK_BYTES = 200L * 1024 * 1024
private const val MAX_MANIFEST_BYTES = 1024L * 1024
private class UpdateFailure(message: String) : IOException(message)

@Suppress("DEPRECATION")
class AppUpdater(private val app: Application) {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private val client by lazy {
        OkHttpClient.Builder()
            .followRedirects(false).followSslRedirects(false)
            .connectTimeout(10, TimeUnit.SECONDS).readTimeout(30, TimeUnit.SECONDS)
            .callTimeout(5, TimeUnit.MINUTES).build()
    }
    private val flags = if (Build.VERSION.SDK_INT >= 28) PackageManager.GET_SIGNING_CERTIFICATES
        else PackageManager.GET_SIGNATURES
    private val installed = app.packageManager.getPackageInfo(app.packageName, flags)
    private val cert = signingDigest(installed)
    private val mutableState = MutableStateFlow(UpdateState(
        installed.versionName.orEmpty(), PackageInfoCompat.getLongVersionCode(installed),
        when (cert) {
            RELEASE_CERT_SHA256 -> "正式签名通道"
            LEGACY_CERT_SHA256 -> "旧版无缝更新通道"
            else -> "未识别的签名"
        }
    ))
    val state = mutableState.asStateFlow()
    private var foreground: WeakReference<Activity>? = null
    private var started = false
    private val directory get() = File(app.cacheDir, "updates")
    private val destination get() = File(directory, "LimbusLyric_update.apk")

    private val startupCleanup: Job

    init {
        startupCleanup = scope.launch(Dispatchers.IO) { cleanupObsoleteDownloads() }
    }

    private fun cleanupObsoleteDownloads() {
        val currentCode = state.value.currentVersionCode
        cleanupUpdateFiles(app) { file ->
            when {
                file.name.equals("downloading.apk", ignoreCase = true) ||
                    file.extension.equals("part", ignoreCase = true) ||
                    file.extension.equals("tmp", ignoreCase = true) -> true
                file.extension.equals("apk", ignoreCase = true) -> {
                    val archive = runCatching {
                        app.packageManager.getPackageArchiveInfo(file.absolutePath, flags)
                    }.getOrNull()
                    archive == null || archive.packageName != app.packageName ||
                        PackageInfoCompat.getLongVersionCode(archive) <= currentCode ||
                        signingDigest(archive) != cert
                }
                else -> false
            }
        }
    }

    fun onResume(activity: Activity) {
        foreground = WeakReference(activity)
        if (state.value.needsInstallPermission && canInstall()) dismissPermission()
    }

    fun onPause(activity: Activity) {
        if (foreground?.get() === activity) foreground = null
    }

    fun checkOnce() {
        if (started) return
        started = true
        checkForUpdates()
    }

    fun checkForUpdates() {
        val before = state.value
        if (before.checking || before.downloading) return
        mutableState.update { it.copy(checking = true, errorMessage = null) }
        scope.launch {
            try {
                val manifest = withContext(Dispatchers.IO) { fetchManifest() }
                val pkg = UpdateManifestParser.pickPackage(manifest, cert)
                // Finish the offline scan before publishing a pending APK or allowing a download.
                startupCleanup.join()
                val ready = withContext(Dispatchers.IO) {
                    if (!manifest.isNewerThan(before.currentVersionCode)) {
                        cleanupUpdateFiles(app)
                        return@withContext null
                    }
                    val file = destination
                    if (pkg?.signatureMatched == true &&
                        file.isFile && runCatching { verify(file, manifest, pkg) }.isSuccess) {
                        file
                    } else {
                        file.delete()
                        null
                    }
                }
                mutableState.update { it.copy(manifest = manifest, selectedPackage = pkg,
                    downloadedFile = ready, progress = if (ready == null) 0f else 1f,
                    lastCheckedAt = System.currentTimeMillis()) }
                AppLogger.i(
                    "Updater",
                    "更新检查完成 · current=${before.currentVersion}(${before.currentVersionCode}) · " +
                        "latest=${manifest.latestVersion}(${manifest.latestVersionCode}) · " +
                        "matched=${pkg?.signatureMatched == true}"
                )
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                AppLogger.w("Updater", "检查更新失败", e)
                // Startup checks never show a dialog or a toast.
                mutableState.update { it.copy(errorMessage = "暂时无法获取最新版本，请检查网络后重试。") }
            } finally {
                mutableState.update { it.copy(checking = false) }
            }
        }
    }

    private fun fetchManifest(): UpdateManifest {
        val request = Request.Builder().url(VERSION_JSON_URL)
            .header("Cache-Control", "no-cache").build()
        val call = client.newCall(request)
        call.timeout().timeout(20, TimeUnit.SECONDS)
        return call.execute().use { response ->
            if (response.code != 200) throw IOException()
            val body = response.body ?: throw IOException()
            if (body.source().request(MAX_MANIFEST_BYTES + 1)) throw IOException()
            val manifest = UpdateManifestParser.parseManifest(body.string())
            if (manifest.latestVersionCode <= 0 || manifest.latestVersion.isBlank()) throw IOException()
            manifest
        }
    }

    fun downloadAndInstall() {
        val current = state.value
        val manifest = current.manifest ?: return
        val pkg = current.selectedPackage ?: return
        if (current.checking || current.downloading || !current.availableUpdate ||
            !pkg.signatureMatched || !UpdateManifestParser.isAllowedUrl(pkg.url)) return

        mutableState.update { it.copy(downloading = true, errorMessage = null,
            progress = if (current.downloadedFile == null) 0f else 1f) }
        scope.launch {
            try {
                val file = withContext(Dispatchers.IO) {
                    val existing = current.downloadedFile
                    if (existing != null && existing.isFile) {
                        try {
                            verify(existing, manifest, pkg)
                        } catch (e: Exception) {
                            existing.delete()
                            throw e
                        }
                        existing
                    } else {
                        download(manifest, pkg)
                    }
                }
                mutableState.update { it.copy(downloadedFile = file, progress = 1f) }
                // Finishing in the background must not steal focus from another app.
                foreground?.get()?.let { launchInstaller(it, file) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                AppLogger.w("Updater", "下载或校验更新包失败", e)
                val message = if (e is UpdateFailure) e.message else "更新包下载失败，请检查网络和剩余空间后重试。"
                mutableState.update { it.copy(errorMessage = message, downloadedFile = null, progress = 0f) }
            } finally {
                mutableState.update { it.copy(downloading = false) }
            }
        }
    }

    private fun download(manifest: UpdateManifest, pkg: UpdatePackage): File {
        if (pkg.sizeBytes > MAX_APK_BYTES) throw UpdateFailure("更新包超出大小限制，请前往官网查看。")
        directory.mkdirs()
        val temp = File(directory, "downloading.apk")
        val target = destination
        try {
            val request = Request.Builder().url(pkg.url).build()
            client.newCall(request).execute().use { response ->
                if (response.code != 200) throw IOException()
                val body = response.body ?: throw IOException()
                val length = body.contentLength()
                val expected = if (pkg.sizeBytes > 0L) pkg.sizeBytes else length
                if (length > MAX_APK_BYTES || (length >= 0L && length != expected)) {
                    throw UpdateFailure("更新包大小与发布信息不符，请重新检查更新。")
                }
                body.byteStream().use { input ->
                    temp.outputStream().buffered().use { output ->
                        val buffer = ByteArray(64 * 1024)
                        var total = 0L
                        var lastPercent = -1
                        while (true) {
                            val count = input.read(buffer)
                            if (count < 0) break
                            total += count
                            if (total > MAX_APK_BYTES || (expected > 0 && total > expected)) throw IOException()
                            output.write(buffer, 0, count)
                            if (expected > 0) {
                                val percent = (100L * total / expected).toInt()
                                if (percent != lastPercent) {
                                    lastPercent = percent
                                    mutableState.update { it.copy(progress = percent / 100f) }
                                }
                            }
                        }
                        if (expected > 0 && total != expected) throw IOException()
                    }
                }
            }
            verify(temp, manifest, pkg)
            if (!temp.renameTo(target)) throw IOException()
            return target
        } finally {
            temp.delete()
        }
    }

    private fun signingDigest(info: PackageInfo): String {
        val signers = if (Build.VERSION.SDK_INT >= 28) info.signingInfo?.apkContentsSigners
            else info.signatures
        val bytes = signers?.singleOrNull()?.toByteArray() ?: return ""
        return MessageDigest.getInstance("SHA-256").digest(bytes).hex()
    }

    private fun ByteArray.hex() = joinToString("") { (it.toInt() and 255).toString(16).padStart(2, '0') }
        .uppercase()

    private fun verify(file: File, manifest: UpdateManifest, pkg: UpdatePackage) {
        val size = file.length()
        if (size !in 1L..MAX_APK_BYTES || (pkg.sizeBytes > 0 && size != pkg.sizeBytes)) {
            throw UpdateFailure("更新包不完整，请重新下载。")
        }
        if (pkg.sha256.isNotEmpty()) {
            val digest = MessageDigest.getInstance("SHA-256")
            file.inputStream().use { input ->
                val buffer = ByteArray(64 * 1024)
                while (true) {
                    val count = input.read(buffer)
                    if (count < 0) break
                    digest.update(buffer, 0, count)
                }
            }
            if (!digest.digest().hex().equals(pkg.sha256, ignoreCase = true)) {
                throw UpdateFailure("更新包 SHA-256 校验失败，已取消安装。请重新检查更新。")
            }
        }
        val archive = app.packageManager.getPackageArchiveInfo(file.absolutePath, flags)
        if (archive == null || archive.packageName != app.packageName ||
            PackageInfoCompat.getLongVersionCode(archive) != manifest.latestVersionCode.toLong() ||
            cert.isEmpty() || signingDigest(archive) != cert) {
            throw UpdateFailure("安装包的应用、版本或签名不匹配，已取消安装。")
        }
    }

    private fun canInstall() = Build.VERSION.SDK_INT < 26 ||
        runCatching { app.packageManager.canRequestPackageInstalls() }.getOrDefault(false)

    fun dismissPermission() {
        mutableState.update { it.copy(needsInstallPermission = false) }
    }

    fun openInstallSettings() {
        val activity = foreground?.get() ?: return
        dismissPermission()
        runCatching {
            activity.startActivity(Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                Uri.fromParts("package", app.packageName, null)))
        }.onFailure {
            mutableState.update { it.copy(errorMessage = "请在系统设置中允许 LimbusLyric 安装未知应用，再返回继续。") }
        }
    }

    private fun launchInstaller(activity: Activity, file: File) {
        if (!canInstall()) {
            mutableState.update { it.copy(needsInstallPermission = true) }
            return
        }
        runCatching {
            val uri = FileProvider.getUriForFile(app, app.packageName + ".fileprovider", file)
            activity.startActivity(Intent(Intent.ACTION_VIEW).apply {
                setDataAndType(uri, "application/vnd.android.package-archive")
                addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)
            })
        }.onFailure {
            mutableState.update { it.copy(errorMessage = "无法打开系统安装器，请稍后重试或前往官网。") }
        }
    }
}
