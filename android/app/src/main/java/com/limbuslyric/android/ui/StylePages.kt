package com.limbuslyric.android.ui

import android.widget.Toast
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.DeleteOutline
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.limbuslyric.android.AppAppearance
import com.limbuslyric.android.LimbusApp
import kotlin.math.roundToInt
import com.limbuslyric.android.overlay.*
import kotlinx.coroutines.launch

@Composable
internal fun FontPage(app: LimbusApp, style: LyricStyle) {
    val scope = rememberCoroutineScope()
    val song by app.tracker.playback.collectAsState()
    val demo by app.demo.collectAsState()
    val faces by app.fonts.collectAsState()
    val key = if (demo) "demo" else song.songKey
    val sample = "月光落在窗沿"
    val type = TypographyEngine.resolve(key, 0, sample.length, style)
    val family = remember(key, style.font, style.seed, style.randomFont, faces) {
        FontFamily(app.faceFor(key, style, faces))
    }
    val picker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri != null) scope.launch {
            runCatching { app.importFont(uri) }.onSuccess { name ->
                app.change(app.style.value.copy(font = name, randomFont = false))
            }.onFailure { Toast.makeText(app, "导入失败，请选择有效的 TTF / OTF 字体（最大 32 MB）", Toast.LENGTH_LONG).show() }
        }
    }
    Glass("字号预览", true) {
        Caption("① 基础字号   →   ② 行基准   →   ③ 逐字变化")
        Box(Modifier.fillMaxWidth().background(Color(0x550C0B10), RoundedCornerShape(15.dp))
            .horizontalScroll(rememberScrollState()).padding(14.dp)) {
            Text(buildAnnotatedString {
                sample.forEachIndexed { i, c ->
                    withStyle(SpanStyle(fontSize = type.sizes[i].sp, color = Color(type.color))) { append(c) }
                }
            }, fontFamily = family, letterSpacing = style.spacing.sp, softWrap = false)
        }
        Caption("本行 " + type.lineSp + " sp   ·   各字 " + type.sizes.joinToString(" / "))
        if (style.charRandomEnabled && style.charMode == SizeMode.ABSOLUTE) {
            Caption("每字使用独立绝对范围，覆盖基础与每行字号。")
        }
        TextButton(onClick = app::reroll) { Text("换一组") }
    }
    Glass("① 基础字号") {
        Adjust("默认字高", style.baseFontSizeSp, 16, 64, "sp") { app.change(style.copy(baseFontSizeSp = it)) }
        Adjust("字间距", style.spacing, -4, 24, "dp") { app.change(style.copy(spacing = it)) }
    }
    Glass("② 每行随机") {
        Toggle("按行抽取基准字号", style.lineRandomEnabled) { app.change(style.copy(lineRandomEnabled = it)) }
        if (style.lineRandomEnabled) {
            SizeOptions(style.lineMode, style.lineDelta, style.lineMin, style.lineMax, false,
                { app.change(style.copy(lineMode = it)) }, { app.change(style.copy(lineDelta = it)) },
                { a, b -> app.change(style.copy(lineMin = a, lineMax = b)) })
        }
    }
    Glass("③ 每字随机") {
        Toggle("让每个字独立变化", style.charRandomEnabled) { app.change(style.copy(charRandomEnabled = it)) }
        if (style.charRandomEnabled) {
            SizeOptions(style.charMode, style.charDelta, style.charMin, style.charMax, true,
                { app.change(style.copy(charMode = it)) }, { app.change(style.copy(charDelta = it)) },
                { a, b -> app.change(style.copy(charMin = a, charMax = b)) })
            Caption("字号图案")
            Choices(listOf("随机", "波浪", "中间大", "两端大"), style.pattern.ordinal) {
                app.change(style.copy(pattern = Pattern.entries[it]))
            }
        }
    }
    Glass("艺术字体") {
        Toggle("每首歌随机选择已导入字体", style.randomFont) { app.change(style.copy(randomFont = it)) }
        for (name in listOf("") + faces.keys.sorted()) {
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                val choose = { app.change(style.copy(font = name, randomFont = false)) }
                RadioButton(selected = !style.randomFont && name == style.font, onClick = choose)
                Text(name.ifEmpty { "系统默认" }, Modifier.weight(1f).clickable(onClick = choose),
                    color = Ivory, fontSize = 14.sp)
                if (name.isNotEmpty()) IconButton(onClick = {
                    scope.launch {
                        runCatching { app.deleteFont(name) }.onFailure {
                            Toast.makeText(app, "字体删除失败", Toast.LENGTH_SHORT).show()
                        }
                    }
                }) { Icon(Icons.Rounded.DeleteOutline, "删除导入的字体副本", tint = Mist) }
            }
        }
        OutlinedButton(onClick = { picker.launch(arrayOf("*/*")) }, modifier = Modifier.fillMaxWidth()) {
            Text("导入 TTF / OTF 字体")
        }
        Caption("字体保存在应用内。删除副本不会影响原文件。")
    }
    Glass("配色") {
        Choices(listOf("暖色系", "冷色系", "全部", "固定色"), style.palette.ordinal) {
            app.change(style.copy(palette = Palette.entries[it]))
        }
        if (style.palette == Palette.FIXED) {
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceEvenly) {
                for (color in listOf(0xFFFFEBDF, 0xFFFFB8CB, 0xFFFFDA87, 0xFF9EEDCB, 0xFFB7DDFF, 0xFFDCBFFF)) {
                    val value = color.toInt()
                    Box(Modifier.size(34.dp).border(2.dp, if (value == style.fixedColor) Color.White
                        else Color.Transparent, CircleShape).padding(5.dp).background(Color(value), CircleShape)
                        .clickable { app.change(style.copy(fixedColor = value)) })
                }
            }
        }
    }
}

@Composable
private fun SizeOptions(mode: SizeMode, delta: Int, low: Int, high: Int, char: Boolean,
                        modeChange: (SizeMode) -> Unit, deltaChange: (Int) -> Unit, rangeChange: (Int, Int) -> Unit) {
    Choices(listOf(if (char) "跟随行字号" else "跟随基础字号", "独立绝对范围"), mode.ordinal) {
        modeChange(SizeMode.entries[it])
    }
    if (mode == SizeMode.RELATIVE) {
        Adjust("相对起伏", delta, 5, 80, "%", change = deltaChange)
        Caption(if (char) "上浮设定幅度，下浮一半，保留行与行的大小变化。" else "以上下对称的幅度随机变化。")
    } else {
        Adjust("最小字号", low, 16, 64, "sp") { rangeChange(it, maxOf(it, high)) }
        Adjust("最大字号", high, 16, 64, "sp") { rangeChange(minOf(low, it), it) }
    }
}

@Composable
internal fun AppearanceCard(app: LimbusApp, appearance: AppAppearance, theme: AppTheme,
                            photo: ImageBitmap?, pickBackground: () -> Unit) {
    val busy by app.backgroundBusy.collectAsState()
    val saved by app.hasCustomBackground.collectAsState()
    val activePhoto = appearance.appBgImageEnabled && photo != null
    val showArt = !activePhoto && appearance.appBgShowDefaultArt
    val color = appearance.appBgCustomColor
    val hex = "#" + (color and 0xFFFFFF).toString(16).padStart(6, '0').uppercase()
    val preview = RoundedCornerShape(16.dp)
    Glass("软件外观与背景") {
        Box(Modifier.fillMaxWidth().heightIn(min = 96.dp).clip(preview)
            .border(1.dp, Rose.copy(alpha = 0.35f), preview)) {
            AppBackdrop(theme, appearance, photo, Modifier.matchParentSize())
            Column(Modifier.align(Alignment.BottomStart).padding(14.dp),
                verticalArrangement = Arrangement.spacedBy(5.dp)) {
                Text(if (theme.id == "custom") "自定义  $hex" else theme.title,
                    color = Ivory, fontSize = 19.sp, fontWeight = FontWeight.SemiBold)
                Text(when {
                    activePhoto -> "手机图片  ·  " + appearance.appBgImageAlpha + "%"
                    showArt -> "八芒星底图  ·  " + appearance.appBgImageAlpha + "%"
                    else -> "纯色渐变"
                }, color = Rose, fontSize = 13.sp)
            }
        }
        for (pair in appThemes.chunked(2)) {
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                for (preset in pair) {
                    ThemeChip(preset.title, preset.top, preset.accent, theme.id == preset.id,
                        Modifier.weight(1f)) {
                        app.changeAppearance(app.appearance.value.copy(appBgThemeId = preset.id))
                    }
                }
            }
        }
        ThemeChip("自定义  ·  $hex", Color(color), Color(color), theme.id == "custom",
            Modifier.fillMaxWidth()) {
            app.changeAppearance(app.appearance.value.copy(appBgThemeId = "custom"))
        }
        if (theme.id == "custom") {
            RgbSlider("R", Color(0xFFFFA4A4), color, 16, app)
            RgbSlider("G", Color(0xFF91DFAF), color, 8, app)
            RgbSlider("B", Color(0xFF97C7FF), color, 0, app)
            Caption("色块显示原色。界面会自动压暗亮色，方便阅读。")
        }
        HorizontalDivider(color = Color(0x22FFFFFF))
        Button(onClick = pickBackground, enabled = !busy, shape = RoundedCornerShape(15.dp),
            modifier = Modifier.fillMaxWidth().heightIn(min = 48.dp)) {
            Text(if (busy) "正在处理图片…" else "导入手机图片作为背景", fontWeight = FontWeight.SemiBold)
        }
        if (saved && !busy) {
            Toggle("使用已导入的图片", appearance.appBgImageEnabled) { enabled ->
                app.changeAppearance(app.appearance.value.copy(appBgImageEnabled = enabled))
            }
        }
        Toggle("显示默认星纹底图", showArt) { enabled ->
            app.changeAppearance(app.appearance.value.copy(appBgImageEnabled = false, appBgShowDefaultArt = enabled))
        }
        if (activePhoto || showArt) {
            Adjust("背景图片可见度", appearance.appBgImageAlpha, 10, 80, "%") { value ->
                app.changeAppearance(app.appearance.value.copy(appBgImageAlpha = value))
            }
        }
        OutlinedButton(onClick = app::clearBackground, enabled = !busy,
            modifier = Modifier.fillMaxWidth().heightIn(min = 46.dp)) {
            Text("恢复默认八芒星背景")
        }
        Caption("关闭图片和星纹即可只用渐变。恢复默认会删除应用内的图片副本，手机原图不受影响。")
    }
}

@Composable
private fun ThemeChip(label: String, start: Color, end: Color, selected: Boolean,
                      modifier: Modifier, choose: () -> Unit) {
    val shape = RoundedCornerShape(15.dp)
    val accent = MaterialTheme.colorScheme.primary
    Row(modifier.clip(shape).background(if (selected) accent.copy(alpha = 0.13f) else Color(0x33000000))
        .border(1.dp, if (selected) accent else Color(0x23FFFFFF), shape)
        .selectable(selected = selected, role = Role.RadioButton, onClick = choose)
        .heightIn(min = 48.dp).padding(horizontal = 10.dp, vertical = 7.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        Box(Modifier.size(24.dp).background(Brush.linearGradient(listOf(start, end)), CircleShape)
            .border(1.dp, Color(0x50FFFFFF), CircleShape))
        Text(label, Modifier.weight(1f), fontSize = 14.sp, lineHeight = 19.sp,
            color = if (selected) accent else Ivory, fontWeight = if (selected) FontWeight.Bold else FontWeight.Normal)
    }
}

@Composable
private fun RgbSlider(label: String, tint: Color, color: Int, shift: Int, app: LimbusApp) {
    val value = (color ushr shift) and 255
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        Text(label, color = tint, fontWeight = FontWeight.Bold)
        Slider(value = value.toFloat(), onValueChange = { raw ->
            val current = app.appearance.value
            val rgb = (current.appBgCustomColor and (255 shl shift).inv()) or
                (raw.roundToInt().coerceIn(0, 255) shl shift)
            app.changeAppearance(current.copy(appBgCustomColor = rgb))
        }, modifier = Modifier.weight(1f), valueRange = 0f..255f,
            colors = SliderDefaults.colors(thumbColor = tint, activeTrackColor = tint))
        Text(value.toString(), color = Ivory, fontSize = 14.sp, modifier = Modifier.widthIn(min = 30.dp))
    }
}

@Composable
internal fun MotionStyleChip(
    label: String,
    hint: String,
    selected: Boolean,
    modifier: Modifier = Modifier,
    onClick: () -> Unit
) {
    val shape = RoundedCornerShape(14.dp)
    val fill = if (selected) {
        MaterialTheme.colorScheme.primaryContainer.copy(alpha = 0.92f)
    } else {
        Color(0x440C0B10)
    }
    val stroke = if (selected) Rose.copy(alpha = 0.85f) else Color(0x19FFFFFF)
    Column(
        modifier = modifier
            .clip(shape)
            .background(fill)
            .border(1.dp, stroke, shape)
            .selectable(selected = selected, role = Role.RadioButton, onClick = onClick)
            .heightIn(min = 52.dp)
            .padding(horizontal = 12.dp, vertical = 8.dp),
        verticalArrangement = Arrangement.spacedBy(2.dp, Alignment.CenterVertically)
    ) {
        Text(
            text = label,
            color = if (selected) Rose else Ivory,
            fontSize = 13.5.sp,
            fontWeight = FontWeight.Bold,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis
        )
        Text(
            text = hint,
            color = Mist,
            fontSize = 11.sp,
            lineHeight = 15.sp,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis
        )
    }
}

@Composable
internal fun MotionPage(app: LimbusApp, style: LyricStyle) {
    val scope = rememberCoroutineScope()
    var confirm by remember { mutableStateOf(false) }
    Glass("入场与退场动效", true) {
        Text("入场风格", color = Ivory, fontSize = 14.5.sp, fontWeight = FontWeight.SemiBold)
        Caption("选择歌词每一句的出场动画，包含电脑端同款打字机、上浮、侧滑、轻弹与随机轮换。")
        Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
            for (pair in EntranceStyle.entries.chunked(2)) {
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    for (item in pair) {
                        MotionStyleChip(
                            label = item.label,
                            hint = item.hint,
                            selected = style.entranceStyle == item,
                            modifier = Modifier.weight(1f)
                        ) {
                            app.change(style.copy(entranceStyle = item))
                        }
                    }
                    if (pair.size == 1) Spacer(Modifier.weight(1f))
                }
            }
        }
        HorizontalDivider(color = Color(0x22FFFFFF))
        Text("退场风格", color = Ivory, fontSize = 14.5.sp, fontWeight = FontWeight.SemiBold)
        Caption("选择歌词停留结束后的消失方式，支持电脑端全部 9 种退场特效与随机退场。")
        Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
            for (pair in ExitStyle.entries.chunked(2)) {
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    for (item in pair) {
                        MotionStyleChip(
                            label = item.label,
                            hint = item.hint,
                            selected = style.exitStyle == item,
                            modifier = Modifier.weight(1f)
                        ) {
                            app.change(style.copy(exitStyle = item))
                        }
                    }
                    if (pair.size == 1) Spacer(Modifier.weight(1f))
                }
            }
        }
        if (style.exitStyle != ExitStyle.INSTANT) {
            val flavorTitle = if (style.exitStyle.flavorLabel.isNotBlank()) {
                "退场风味 · ${style.exitStyle.flavorLabel}"
            } else "退场风味"
            Adjust(flavorTitle, style.exitFlavor, 0, 100, "%") {
                app.change(style.copy(exitFlavor = it.coerceIn(0, 100)))
            }
        }
    }
    Glass("3D 倾角与出场") {
        Toggle("每句随机倾角", style.tiltEnabled) { app.change(style.copy(tiltEnabled = it)) }
        if (style.tiltEnabled) {
            Adjust("最大倾角", style.maxTiltDeg, 0, 35, "°") { app.change(style.copy(maxTiltDeg = it)) }
        }
        Toggle("3D 空间透视", style.perspectiveEnabled) { app.change(style.copy(perspectiveEnabled = it)) }
        if (style.perspectiveEnabled) {
            Adjust("透视强度", style.perspectiveStrength, 0, 55, "") {
                app.change(style.copy(perspectiveStrength = it))
            }
        }
        Adjust("逐字出场节奏", style.staggerMs, 0, 120, "ms") { app.change(style.copy(staggerMs = it)) }
        Caption("间隔越大，文字依次浮现得越慢。设为 0 时整句同时出现。")
    }
    Glass("出场与退场") {
        Adjust("每句最小停留", style.minStayMs, 0, 5000, "ms", 100) {
            app.change(style.copy(minStayMs = it))
        }
        Caption("连唱时新句准时出现，旧句保留到设定时间再退场。切歌和跳转进度会清除旧句。")
        Adjust("退场淡出", style.fadeMs, 0, 2500, "ms", 50) { app.change(style.copy(fadeMs = it)) }
        Toggle("随机位置，避让已显示的歌词", style.randomPosition) { app.change(style.copy(randomPosition = it)) }
        Toggle("边缘防裁切安全垫", style.edgeGuard) { app.change(style.copy(edgeGuard = it)) }
        Toggle("柔和细描边", style.stroke) { app.change(style.copy(stroke = it)) }
        Toggle("立体投影与柔光", style.glow) { app.change(style.copy(glow = it)) }
    }
    Glass("3D 艺术提词词显（独立于桌面歌词与灵动岛）") {
        Choices(listOf("双语", "仅原文", "仅译文"), style.display.ordinal) {
            app.change(style.copy(display = Display.entries[it]))
        }
        Caption("仅控制 3D 艺术提词的词显模式；译文使用主行约 74% 字号，没有译文时保留原文。")
    }
    Glass("歌词源与混合词源") {
        Toggle("混合词源（无词自动按顺序兜底）", style.mixedSource) {
            app.change(style.copy(mixedSource = it))
        }
        if (style.mixedSource) {
            Caption("优先从第 1 个词源查找，找不到再往下试。点箭头调整顺序。")
            val order = style.searchOrder
            fun move(from: Int, to: Int) {
                if (to !in order.indices) return
                val next = order.toMutableList()
                next.add(to, next.removeAt(from))
                app.change(style.copy(sourcePriority = next))
            }
            order.forEachIndexed { i, source ->
                Row(Modifier.fillMaxWidth().background(Color(0x22000000), RoundedCornerShape(14.dp))
                    .padding(start = 12.dp), verticalAlignment = Alignment.CenterVertically) {
                    Text((i + 1).toString(), color = Rose, fontSize = 15.sp)
                    Spacer(Modifier.width(13.dp))
                    Text(source.label, Modifier.weight(1f), color = Ivory, fontSize = 15.sp)
                    IconButton(onClick = { move(i, i - 1) }, enabled = i > 0) { Text("↑", fontSize = 21.sp) }
                    IconButton(onClick = { move(i, i + 1) }, enabled = i < order.lastIndex) { Text("↓", fontSize = 21.sp) }
                }
            }
        } else {
            Caption("只在选中的词源搜词。切换后自动重新匹配当前歌曲。")
            LyricSource.entries.forEach { source ->
                val choose = { app.change(style.copy(primarySource = source)) }
                Row(Modifier.fillMaxWidth().clickable(onClick = choose),
                    verticalAlignment = Alignment.CenterVertically) {
                    RadioButton(selected = source == style.primarySource, onClick = choose)
                    Text(source.label, color = Ivory)
                }
            }
        }
        HorizontalDivider(color = Color(0x22FFFFFF))
        Caption("优先使用本曲的手动版。在线匹配会向所选词源发送歌名和歌手。清空缓存不会删除你手动微调保存的歌词。")
        OutlinedButton(onClick = { confirm = true }) { Text("清空在线歌词缓存") }
    }
    if (confirm) AlertDialog(
        onDismissRequest = { confirm = false },
        title = { Text("清空在线歌词缓存？") },
        text = { Text("只移除自动下载的歌词，手动微调版和每首歌的时间偏移都会保留。") },
        dismissButton = { TextButton(onClick = { confirm = false }) { Text("取消") } },
        confirmButton = {
            TextButton(onClick = {
                confirm = false
                scope.launch {
                    val result = runCatching { app.repository.clear() }
                    Toast.makeText(app, if (result.isSuccess) "缓存已清空" else "部分缓存未清除", Toast.LENGTH_SHORT).show()
                }
            }) { Text("清空") }
        }
    )
}
