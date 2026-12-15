package com.limbuslyric.android.update

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import java.io.File
import java.nio.file.Files

class UpdateCleanupReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != Intent.ACTION_MY_PACKAGE_REPLACED) return
        val pending = goAsync()
        CoroutineScope(Dispatchers.IO).launch {
            try {
                cleanupUpdateFiles(context)
            } finally {
                pending.finish()
            }
        }
    }
}

// Never follow links out of the app's update cache. Delete directories only when empty.
internal fun cleanupUpdateFiles(context: Context, shouldDelete: (File) -> Boolean = { true }) {
    fun clean(file: File) {
        runCatching {
            when {
                Files.isSymbolicLink(file.toPath()) -> file.delete()
                file.isDirectory -> {
                    file.listFiles()?.forEach { clean(it) }
                    file.delete()
                }
                shouldDelete(file) -> file.delete()
                else -> Unit
            }
        }
    }
    runCatching { clean(File(context.cacheDir, "updates")) }
}
