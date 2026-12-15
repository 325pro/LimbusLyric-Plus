package com.limbuslyric.android

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Matrix
import android.media.ExifInterface
import android.net.Uri
import android.util.AtomicFile
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.io.File
import java.io.IOException
import java.io.InputStream

// Kept separate from LyricStyle so dragging an RGB slider never relays out the overlay.
data class AppAppearance(
    val appBgThemeId: String = "rose_night",
    val appBgCustomColor: Int = 0xFF2B2238.toInt(),
    val appBgImageEnabled: Boolean = false,
    val appBgShowDefaultArt: Boolean = true,
    val appBgImageAlpha: Int = 32
)

internal class AppBackground(private val context: Context) {
    private val file = AtomicFile(File(context.filesDir, "custom_app_bg.jpg"))

    // AtomicFile.openRead can roll back an unfinished write. Serialize all file access.
    @Synchronized
    fun exists(): Boolean = runCatching { file.openRead().use { true } }.getOrDefault(false)

    @Synchronized
    fun clear() {
        file.delete()
        if (file.baseFile.exists()) throw IOException("删除背景图片失败")
    }

    suspend fun load(): Bitmap? = withContext(Dispatchers.IO) {
        synchronized(this@AppBackground) {
            runCatching { decode { file.openRead() } }.getOrNull()
        }
    }

    fun importImage(uri: Uri) {
        fun open() = context.contentResolver.openInputStream(uri) ?: throw IOException("无法读取图片")
        val image = decode(::open)
        try {
            val orientation = runCatching {
                open().use { ExifInterface(it).getAttributeInt(ExifInterface.TAG_ORIENTATION, 1) }
            }.getOrDefault(1)
            val transform = Matrix()
            when (orientation) {
                ExifInterface.ORIENTATION_FLIP_HORIZONTAL -> transform.setScale(-1f, 1f)
                ExifInterface.ORIENTATION_ROTATE_180 -> transform.setRotate(180f)
                ExifInterface.ORIENTATION_FLIP_VERTICAL -> transform.setScale(1f, -1f)
                ExifInterface.ORIENTATION_TRANSPOSE -> {
                    transform.setRotate(90f)
                    transform.postScale(-1f, 1f)
                }
                ExifInterface.ORIENTATION_ROTATE_90 -> transform.setRotate(90f)
                ExifInterface.ORIENTATION_TRANSVERSE -> {
                    transform.setRotate(-90f)
                    transform.postScale(-1f, 1f)
                }
                ExifInterface.ORIENTATION_ROTATE_270 -> transform.setRotate(-90f)
            }
            val upright = if (transform.isIdentity) image else
                Bitmap.createBitmap(image, 0, 0, image.width, image.height, transform, true)
            try {
                save(upright)
            } finally {
                if (upright !== image) upright.recycle()
            }
        } finally {
            image.recycle()
        }
    }

    @Synchronized
    private fun save(bitmap: Bitmap) {
        val output = file.startWrite()
        try {
            if (!bitmap.compress(Bitmap.CompressFormat.JPEG, 90, output)) throw IOException("图片转码失败")
            file.finishWrite(output)
        } catch (error: Throwable) {
            file.failWrite(output)
            throw error
        }
    }

    private fun decode(open: () -> InputStream): Bitmap {
        val options = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        open().use { BitmapFactory.decodeStream(it, null, options) }
        require(options.outWidth > 0 && options.outHeight > 0)
        val longest = maxOf(options.outWidth, options.outHeight)
        var sample = 1
        while (longest > 1600L * sample) sample *= 2
        options.inJustDecodeBounds = false
        options.inSampleSize = sample
        options.inScaled = false
        options.inPreferredConfig = Bitmap.Config.ARGB_8888
        val bitmap = open().use { BitmapFactory.decodeStream(it, null, options) }
            ?: throw IOException("无法解码图片")
        val side = maxOf(bitmap.width, bitmap.height)
        if (side <= 1600) return bitmap
        // Some decoders only approximate inSampleSize.
        return try {
            Bitmap.createScaledBitmap(bitmap, maxOf(1, (bitmap.width * 1600L / side).toInt()),
                maxOf(1, (bitmap.height * 1600L / side).toInt()), true)
        } finally {
            bitmap.recycle()
        }
    }
}
