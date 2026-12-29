package com.limbuslyric.android

import android.Manifest
import android.content.ComponentName
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.PowerManager
import android.provider.Settings
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import com.limbuslyric.android.feedback.AppLogger
import com.limbuslyric.android.service.LyricNotificationListenerService
import com.limbuslyric.android.service.LyricOverlayService
import com.limbuslyric.android.ui.LimbusPanel

data class Access(val overlay: Boolean = false, val sessions: Boolean = false,
                  val battery: Boolean = false, val notifications: Boolean = false)
enum class Grant { OVERLAY, SESSIONS, BATTERY, NOTIFICATIONS }

class MainActivity : ComponentActivity() {
    private val app get() = application as LimbusApp
    private var access by mutableStateOf(Access())
    private val appUri get() = Uri.fromParts("package", packageName, null)
    private val backgroundPicker = registerForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri != null) app.importBackground(uri)
    }
    private val requestPost = registerForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        refreshAccess()
        if (!granted) notice("可在应用设置中允许通知，以便随时停止提词")
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        app.updater.checkOnce()
        app.communityPlugin.checkAndAutoUpdateIfInstalled()
        setContent {
            LimbusPanel(app, access, ::grant, ::toggleOverlay) {
                runCatching { backgroundPicker.launch(arrayOf("image/*")) }
                    .onFailure { notice("无法打开系统图片选择器") }
            }
        }
    }

    override fun onResume() {
        super.onResume()
        app.updater.onResume(this)
        refreshAccess()
        if (access.sessions) app.tracker.connect() else app.tracker.disconnect()
        if (!access.overlay && app.status.value.running) stopService(Intent(this, LyricOverlayService::class.java))
    }

    override fun onPause() {
        app.updater.onPause(this)
        super.onPause()
    }

    private fun refreshAccess() {
        val sessions = if (Build.VERSION.SDK_INT >= 27) {
            getSystemService(android.app.NotificationManager::class.java)
                ?.isNotificationListenerAccessGranted(ComponentName(this, LyricNotificationListenerService::class.java)) == true
        } else packageName in NotificationManagerCompat.getEnabledListenerPackages(this)
        val nextAccess = Access(Settings.canDrawOverlays(this), sessions,
            getSystemService(PowerManager::class.java)?.isIgnoringBatteryOptimizations(packageName) == true,
            NotificationManagerCompat.from(this).areNotificationsEnabled())
        if (nextAccess != access) {
            AppLogger.i(
                "Permission",
                "权限状态更新 · overlay=${nextAccess.overlay}, sessions=${nextAccess.sessions}, " +
                    "battery=${nextAccess.battery}, notifications=${nextAccess.notifications}"
            )
        }
        access = nextAccess
    }

    private fun notice(text: String) = Toast.makeText(this, text, Toast.LENGTH_SHORT).show()

    private fun grant(which: Grant) {
        val intent = when (which) {
            Grant.OVERLAY -> Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, appUri)
            Grant.SESSIONS -> Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS)
            Grant.BATTERY -> if (access.battery) Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS)
                else Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, appUri)
            Grant.NOTIFICATIONS -> {
                if (Build.VERSION.SDK_INT >= 33 &&
                    ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED &&
                    !getPreferences(MODE_PRIVATE).getBoolean("askedPost", false)) {
                    getPreferences(MODE_PRIVATE).edit().putBoolean("askedPost", true).apply()
                    requestPost.launch(Manifest.permission.POST_NOTIFICATIONS)
                    return
                }
                Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS).putExtra(Settings.EXTRA_APP_PACKAGE, packageName)
            }
        }
        runCatching { startActivity(intent) }.onFailure {
            runCatching { startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, appUri)) }
                .onFailure { notice("请在系统设置中手动开启") }
        }
    }

    private fun toggleOverlay() {
        val service = Intent(this, LyricOverlayService::class.java)
        when {
            app.status.value.running -> runCatching {
                startService(service.setAction(LyricOverlayService.STOP))
            }.onFailure { stopService(service) }
            !Settings.canDrawOverlays(this) -> grant(Grant.OVERLAY)
            !app.demo.value && !access.sessions -> grant(Grant.SESSIONS)
            else -> runCatching {
                AppLogger.i("MainActivity", "用户点击启动悬浮提词 · demo=${app.demo.value}")
                ContextCompat.startForegroundService(this, service)
            }.onFailure {
                AppLogger.e("MainActivity", "启动悬浮提词前台服务失败", it)
                notice("无法启动前台服务，请检查系统权限")
            }
        }
    }
}
