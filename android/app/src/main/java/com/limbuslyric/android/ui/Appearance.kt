package com.limbuslyric.android.ui

import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.res.painterResource
import com.limbuslyric.android.AppAppearance
import com.limbuslyric.android.R

internal data class AppTheme(
    val id: String, val title: String, val top: Color, val base: Color, val accent: Color
) {
    val bottom = if (id == "rose_night") Color(0xFF14161F) else base
    val scheme = darkColorScheme(
        primary = accent, onPrimary = Color(0xFF101014),
        primaryContainer = base.mix(accent, 0.24f), onPrimaryContainer = Ivory,
        secondary = accent, onSecondary = Color(0xFF101014),
        secondaryContainer = base.mix(accent, 0.24f), onSecondaryContainer = Ivory,
        background = base, onBackground = Ivory,
        surface = base.mix(accent, 0.09f), onSurface = Ivory,
        surfaceVariant = base.mix(accent, 0.17f), onSurfaceVariant = Mist,
        outline = base.mix(accent, 0.60f)
    )
}

private fun Color.mix(other: Color, amount: Float) = Color(
    red + (other.red - red) * amount,
    green + (other.green - green) * amount,
    blue + (other.blue - blue) * amount
)

internal val appThemes = listOf(
    AppTheme("rose_night", "暗夜玫瑰", Color(0xFF392731), Color(0xFF121116), Color(0xFFE3A7B3)),
    AppTheme("ocean_indigo", "深海靛蓝", Color(0xFF182B49), Color(0xFF0D1320), Color(0xFF8BC4FF)),
    AppTheme("emerald_forest", "森林翡翠", Color(0xFF17362D), Color(0xFF0D1614), Color(0xFF8FE0B8)),
    AppTheme("sunset_amber", "落日琥珀", Color(0xFF42291C), Color(0xFF16110E), Color(0xFFF5C087)),
    AppTheme("sakura_violet", "樱雾紫罗兰", Color(0xFF312147), Color(0xFF120F1B), Color(0xFFCFA8FF)),
    AppTheme("pure_oled", "纯黑极简", Color(0xFF0A0A0D), Color.Black, Color(0xFFE3A7B3))
)

internal fun resolveTheme(appearance: AppAppearance): AppTheme {
    if (appearance.appBgThemeId != "custom") {
        return appThemes.firstOrNull { it.id == appearance.appBgThemeId } ?: appThemes.first()
    }
    // Preserve the selected hue, limiting only its brightness behind text.
    val rgb = Color(appearance.appBgCustomColor)
    val peak = maxOf(rgb.red, rgb.green, rgb.blue)
    val top = if (peak > 0.30f) Color.Black.mix(rgb, 0.30f / peak) else rgb
    return AppTheme("custom", "自定义", top, Color.Black.mix(top, 0.34f), rgb.mix(Ivory, 0.74f))
}

@Composable
internal fun AppBackdrop(theme: AppTheme, appearance: AppAppearance, photo: ImageBitmap?, modifier: Modifier) {
    val alpha = appearance.appBgImageAlpha.coerceIn(10, 80) / 100f
    val custom = photo.takeIf { appearance.appBgImageEnabled }
    Box(modifier.background(Brush.verticalGradient(listOf(theme.top, theme.base, theme.bottom)))) {
        if (custom != null) {
            Image(bitmap = custom, contentDescription = null, modifier = Modifier.fillMaxSize(),
                contentScale = ContentScale.Crop, alpha = alpha)
        } else if (appearance.appBgShowDefaultArt) {
            Image(painter = painterResource(R.drawable.app_cover_art), contentDescription = null,
                contentScale = ContentScale.Crop, alpha = alpha, modifier = Modifier.fillMaxSize())
        }
        if (custom != null || appearance.appBgShowDefaultArt) {
            Box(Modifier.fillMaxSize().background(Brush.verticalGradient(listOf(
                theme.top.copy(alpha = 0.67f), theme.base.copy(alpha = 0.71f),
                theme.bottom.copy(alpha = 0.79f)))))
        }
    }
}
