package com.limbuslyric.android.service

import android.service.notification.NotificationListenerService
import com.limbuslyric.android.LimbusApp

/** The framework grant is used for media sessions only. Notification content is never read. */
class LyricNotificationListenerService : NotificationListenerService() {
    private val tracker get() = (application as LimbusApp).tracker

    override fun onListenerConnected() {
        super.onListenerConnected()
        tracker.connect()
    }

    override fun onListenerDisconnected() {
        tracker.disconnect()
        super.onListenerDisconnected()
    }

    override fun onDestroy() {
        tracker.disconnect()
        super.onDestroy()
    }
}
