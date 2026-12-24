package com.limbuslyric.android.service

import android.service.notification.NotificationListenerService
import com.limbuslyric.android.LimbusApp
import com.limbuslyric.android.feedback.AppLogger

/** The framework grant is used for media sessions only. Notification content is never read. */
class LyricNotificationListenerService : NotificationListenerService() {
    private val tracker get() = (application as LimbusApp).tracker

    override fun onListenerConnected() {
        super.onListenerConnected()
        AppLogger.i("NotificationListener", "通知监听服务已连接")
        tracker.connect()
    }

    override fun onListenerDisconnected() {
        AppLogger.w("NotificationListener", "通知监听服务已断开")
        tracker.disconnect()
        super.onListenerDisconnected()
    }

    override fun onDestroy() {
        tracker.disconnect()
        super.onDestroy()
    }
}
