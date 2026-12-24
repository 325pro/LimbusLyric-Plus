package com.limbuslyric.android.ui

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.expandVertically
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.shrinkVertically
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.CropFree
import androidx.compose.material.icons.rounded.RestartAlt
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.RangeSlider
import androidx.compose.material3.Slider
import androidx.compose.material3.SliderDefaults
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.limbuslyric.android.overlay.DisplayAreaAnchor
import com.limbuslyric.android.overlay.DisplayAreaMath
import com.limbuslyric.android.overlay.LyricStyle
import kotlin.math.abs
import kotlin.math.min
import kotlin.math.roundToInt

private const val DANMAKU_STEP = 5
private const val DANMAKU_SLIDER_STEPS = 15 // 20..100 in 5% increments (16 intervals -> 15 interior steps)
private const val MIN_VERTICAL_SPAN_PCT = 20f
private const val MIN_HORIZONTAL_SPAN_PCT = 30f

private fun clampRangePercent(
    currentStart: Float,
    currentEnd: Float,
    candidate: ClosedFloatingPointRange<Float>,
    minSpan: Float
): Pair<Int, Int> {
    var s = candidate.start.takeIf { it.isFinite() }?.coerceIn(0f, 100f) ?: currentStart
    var e = candidate.endInclusive.takeIf { it.isFinite() }?.coerceIn(0f, 100f) ?: currentEnd
    if (s > e) {
        val tmp = s
        s = e
        e = tmp
    }
    if (e - s < minSpan) {
        val movedStart = abs(s - currentStart) >= abs(e - currentEnd)
        if (movedStart) {
            s = (e - minSpan).coerceAtLeast(0f)
            if (e - s < minSpan) e = (s + minSpan).coerceAtMost(100f)
        } else {
            e = (s + minSpan).coerceAtMost(100f)
            if (e - s < minSpan) s = (e - minSpan).coerceAtLeast(0f)
        }
    }
    val si = s.roundToInt().coerceIn(0, 100)
    val ei = e.roundToInt().coerceIn(0, 100)
    return minOf(si, ei) to maxOf(si, ei)
}

@Composable
internal fun DisplayAreaMiniPreview(style: LyricStyle, modifier: Modifier = Modifier) {
    val norm = DisplayAreaMath.resolveNormalized(style)
    val rose = Rose
    val primaryContainer = MaterialTheme.colorScheme.primaryContainer

    Canvas(modifier = modifier.size(width = 104.dp, height = 186.dp)) {
        val w = size.width
        val h = size.height
        val outerR = 18.dp.toPx()

        // Outer dark-glass phone chassis
        drawRoundRect(
            brush = Brush.verticalGradient(
                listOf(
                    Color(0xFF1A1522),
                    Color(0xFF100C16)
                )
            ),
            topLeft = Offset.Zero,
            size = Size(w, h),
            cornerRadius = CornerRadius(outerR, outerR)
        )
        drawRoundRect(
            color = Color(0x40FFFFFF),
            topLeft = Offset(0.75.dp.toPx(), 0.75.dp.toPx()),
            size = Size(w - 1.5.dp.toPx(), h - 1.5.dp.toPx()),
            cornerRadius = CornerRadius(outerR, outerR),
            style = Stroke(width = 1.5.dp.toPx())
        )

        // Dimmed inner screen surface
        val bezelX = 6.dp.toPx()
        val bezelY = 7.dp.toPx()
        val screenW = (w - bezelX * 2f).coerceAtLeast(1f)
        val screenH = (h - bezelY * 2f).coerceAtLeast(1f)
        val screenR = 13.dp.toPx()
        drawRoundRect(
            color = Color(0xFF0A0810),
            topLeft = Offset(bezelX, bezelY),
            size = Size(screenW, screenH),
            cornerRadius = CornerRadius(screenR, screenR)
        )

        // Subtle dimmed underlying content lines so the phone feels live
        val ghostLeft = bezelX + 10.dp.toPx()
        val ghostW = (screenW - 20.dp.toPx()).coerceAtLeast(0f)
        for (idx in 0 until 4) {
            val gy = bezelY + screenH * (0.24f + idx * 0.17f)
            val gw = ghostW * if (idx % 2 == 0) 0.78f else 0.52f
            drawRoundRect(
                color = Color(0x10FFFFFF),
                topLeft = Offset(ghostLeft, gy),
                size = Size(gw, 3.dp.toPx()),
                cornerRadius = CornerRadius(1.5.dp.toPx(), 1.5.dp.toPx())
            )
        }

        // Top notch / speaker pill
        val notchW = 28.dp.toPx()
        val notchH = 4.dp.toPx()
        drawRoundRect(
            color = Color(0xFF231D2D),
            topLeft = Offset((w - notchW) * 0.5f, bezelY + 4.dp.toPx()),
            size = Size(notchW, notchH),
            cornerRadius = CornerRadius(notchH * 0.5f, notchH * 0.5f)
        )

        // Subtle home indicator bar at bottom
        val homeW = 30.dp.toPx()
        val homeH = 2.5.dp.toPx()
        drawRoundRect(
            color = Color(0x40FFFFFF),
            topLeft = Offset((w - homeW) * 0.5f, bezelY + screenH - 6.dp.toPx()),
            size = Size(homeW, homeH),
            cornerRadius = CornerRadius(homeH * 0.5f, homeH * 0.5f)
        )

        // Safe screen area inside notch & home indicator
        val safeLeft = bezelX + 4.dp.toPx()
        val safeTop = bezelY + 13.dp.toPx()
        val safeRight = bezelX + screenW - 4.dp.toPx()
        val safeBottom = bezelY + screenH - 11.dp.toPx()
        val safeW = (safeRight - safeLeft).coerceAtLeast(1f)
        val safeH = (safeBottom - safeTop).coerceAtLeast(1f)

        // Highlighted active display area sub-rect
        val hlLeft = safeLeft + norm.left * safeW
        val hlTop = safeTop + norm.top * safeH
        val hlW = ((norm.right - norm.left) * safeW).coerceAtLeast(4f)
        val hlH = ((norm.bottom - norm.top) * safeH).coerceAtLeast(4f)
        val hlRight = hlLeft + hlW
        val hlBottom = hlTop + hlH
        val hlR = min(8.dp.toPx(), min(hlW, hlH) * 0.28f)

        // Glowing rose translucent fill
        drawRoundRect(
            brush = Brush.verticalGradient(
                colors = listOf(
                    rose.copy(alpha = 0.28f),
                    primaryContainer.copy(alpha = 0.22f)
                ),
                startY = hlTop,
                endY = hlBottom
            ),
            topLeft = Offset(hlLeft, hlTop),
            size = Size(hlW, hlH),
            cornerRadius = CornerRadius(hlR, hlR)
        )

        // Rose dashed border
        drawRoundRect(
            color = rose.copy(alpha = 0.88f),
            topLeft = Offset(hlLeft, hlTop),
            size = Size(hlW, hlH),
            cornerRadius = CornerRadius(hlR, hlR),
            style = Stroke(
                width = 1.25.dp.toPx(),
                pathEffect = PathEffect.dashPathEffect(floatArrayOf(4.dp.toPx(), 3.dp.toPx()), 0f)
            )
        )

        // Bright ivory corner ticks
        val tick = min(6.dp.toPx(), min(hlW, hlH) * 0.30f)
        val tickStroke = 1.8.dp.toPx()
        val tickColor = Ivory.copy(alpha = 0.95f)
        // Top-left
        drawLine(tickColor, Offset(hlLeft, hlTop + tick), Offset(hlLeft, hlTop), tickStroke, StrokeCap.Round)
        drawLine(tickColor, Offset(hlLeft, hlTop), Offset(hlLeft + tick, hlTop), tickStroke, StrokeCap.Round)
        // Top-right
        drawLine(tickColor, Offset(hlRight - tick, hlTop), Offset(hlRight, hlTop), tickStroke, StrokeCap.Round)
        drawLine(tickColor, Offset(hlRight, hlTop), Offset(hlRight, hlTop + tick), tickStroke, StrokeCap.Round)
        // Bottom-left
        drawLine(tickColor, Offset(hlLeft, hlBottom - tick), Offset(hlLeft, hlBottom), tickStroke, StrokeCap.Round)
        drawLine(tickColor, Offset(hlLeft, hlBottom), Offset(hlLeft + tick, hlBottom), tickStroke, StrokeCap.Round)
        // Bottom-right
        drawLine(tickColor, Offset(hlRight - tick, hlBottom), Offset(hlRight, hlBottom), tickStroke, StrokeCap.Round)
        drawLine(tickColor, Offset(hlRight, hlBottom), Offset(hlRight, hlBottom - tick), tickStroke, StrokeCap.Round)

        // Sample lyric bar lines cleanly centered & scaled inside the highlighted rect
        val padH = min(6.dp.toPx(), hlW * 0.16f)
        val availW = (hlW - padH * 2f).coerceAtLeast(2f)
        val bar1W = (availW * 0.76f).coerceAtLeast(min(availW, 6.dp.toPx()))
        val bar2W = (bar1W * 0.62f).coerceAtLeast(min(availW, 4.dp.toPx()))
        val barH = (hlH * 0.13f).coerceIn(2.2.dp.toPx(), 4.2.dp.toPx())
        val gap = (barH * 0.95f).coerceAtLeast(2.dp.toPx())
        val cx = hlLeft + hlW * 0.5f
        val cy = hlTop + hlH * 0.5f

        if (hlH >= barH * 3.8f + gap) {
            val totalH = barH * 2f + gap
            val topY = cy - totalH * 0.5f
            drawRoundRect(
                color = Ivory.copy(alpha = 0.90f),
                topLeft = Offset(cx - bar1W * 0.5f, topY),
                size = Size(bar1W, barH),
                cornerRadius = CornerRadius(barH * 0.5f, barH * 0.5f)
            )
            drawRoundRect(
                color = rose.copy(alpha = 0.85f),
                topLeft = Offset(cx - bar2W * 0.5f, topY + barH + gap),
                size = Size(bar2W, barH * 0.82f),
                cornerRadius = CornerRadius(barH * 0.41f, barH * 0.41f)
            )
        } else if (hlH >= barH * 1.4f) {
            drawRoundRect(
                color = Ivory.copy(alpha = 0.90f),
                topLeft = Offset(cx - bar1W * 0.5f, cy - barH * 0.5f),
                size = Size(bar1W, barH),
                cornerRadius = CornerRadius(barH * 0.5f, barH * 0.5f)
            )
        }
    }
}

@Composable
private fun RangeInfoPill(label: String, value: String) {
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(10.dp))
            .background(Color(0x4D09080D))
            .border(1.dp, Color(0x1EFFFFFF), RoundedCornerShape(10.dp))
            .padding(horizontal = 10.dp, vertical = 6.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.SpaceBetween
    ) {
        Text(label, color = Mist, fontSize = 12.sp, maxLines = 1, softWrap = false)
        Text(value, color = Ivory, fontSize = 12.5.sp, fontWeight = FontWeight.SemiBold, maxLines = 1, softWrap = false)
    }
}

@Composable
private fun DisplayAreaPresetRow(
    style: LyricStyle,
    onSelectPreset: (Int) -> Unit
) {
    val isCustom = style.displayAreaAnchor == DisplayAreaAnchor.CUSTOM
    val clampedPct = style.displayAreaPercent.coerceIn(DisplayAreaMath.MIN_PERCENT, DisplayAreaMath.MAX_PERCENT)
    val rose = Rose
    val primaryContainer = MaterialTheme.colorScheme.primaryContainer

    Row(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement = Arrangement.spacedBy(8.dp)
    ) {
        DisplayAreaMath.PRESETS.forEach { preset ->
            val selected = !isCustom && clampedPct == preset.percent
            val shape = RoundedCornerShape(12.dp)
            Column(
                modifier = Modifier
                    .weight(1f)
                    .clip(shape)
                    .background(if (selected) primaryContainer.copy(alpha = 0.92f) else Color(0x440C0B10))
                    .border(1.dp, if (selected) rose.copy(alpha = 0.85f) else Color(0x1EFFFFFF), shape)
                    .selectable(selected = selected, role = Role.RadioButton) {
                        onSelectPreset(preset.percent)
                    }
                    .heightIn(min = 46.dp)
                    .padding(horizontal = 4.dp, vertical = 6.dp),
                horizontalAlignment = Alignment.CenterHorizontally,
                verticalArrangement = Arrangement.Center
            ) {
                Text(
                    text = preset.label,
                    color = if (selected) rose else Ivory,
                    fontSize = 12.5.sp,
                    fontWeight = if (selected) FontWeight.Bold else FontWeight.Medium,
                    maxLines = 1,
                    softWrap = false,
                    overflow = TextOverflow.Ellipsis
                )
                Text(
                    text = preset.shortLabel,
                    color = if (selected) rose.copy(alpha = 0.85f) else Mist,
                    fontSize = 10.5.sp,
                    maxLines = 1,
                    softWrap = false
                )
            }
        }
    }
}

@Composable
private fun DanmakuTickRow(activePercent: Int) {
    val rose = Rose
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .padding(horizontal = 6.dp),
        horizontalArrangement = Arrangement.SpaceBetween,
        verticalAlignment = Alignment.CenterVertically
    ) {
        DisplayAreaMath.PRESETS.forEachIndexed { index, preset ->
            val active = activePercent == preset.percent
            Text(
                text = preset.shortLabel,
                color = if (active) rose else Mist.copy(alpha = 0.78f),
                fontSize = 11.sp,
                fontWeight = if (active) FontWeight.Bold else FontWeight.Normal,
                maxLines = 1,
                softWrap = false
            )
            if (index < DisplayAreaMath.PRESETS.lastIndex) {
                Text(
                    text = "·",
                    color = Mist.copy(alpha = 0.45f),
                    fontSize = 11.sp
                )
            }
        }
    }
}

@Composable
internal fun DisplayAreaCard(
    style: LyricStyle,
    overlayRunning: Boolean,
    onChange: (LyricStyle) -> Unit,
    onPreviewGuide: () -> Unit
) {
    val latestStyle by rememberUpdatedState(style)
    val latestOnChange by rememberUpdatedState(onChange)
    val latestOnPreview by rememberUpdatedState(onPreviewGuide)

    val norm = DisplayAreaMath.resolveNormalized(style)
    val isCustom = style.displayAreaAnchor == DisplayAreaAnchor.CUSTOM
    val clampedPercent = style.displayAreaPercent.coerceIn(
        DisplayAreaMath.MIN_PERCENT,
        DisplayAreaMath.MAX_PERCENT
    )
    val topPct = (norm.top * 100f).roundToInt().coerceIn(0, 100)
    val bottomPct = (norm.bottom * 100f).roundToInt().coerceIn(0, 100)
    val leftPct = (norm.left * 100f).roundToInt().coerceIn(0, 100)
    val rightPct = (norm.right * 100f).roundToInt().coerceIn(0, 100)

    val modeTitle = when {
        isCustom -> "自定义范围"
        clampedPercent >= 100 -> "全屏显示 (100%)"
        else -> DisplayAreaMath.friendlyTitle(style)
    }

    val rose = Rose
    val colors = MaterialTheme.colorScheme

    Glass("显示区域", highlight = true) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.Top,
            horizontalArrangement = Arrangement.spacedBy(10.dp)
        ) {
            Box(Modifier.weight(1f)) {
                Caption("像弹幕一样自由调节 3D 艺术歌词的显示范围，避免遮挡视频字幕或底部操作区。")
            }
            BadgeText(DisplayAreaMath.shortBadge(style), rose)
        }

        // Mini Phone-Screen Live Preview + Live Metrics
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(vertical = 2.dp),
            horizontalArrangement = Arrangement.spacedBy(14.dp),
            verticalAlignment = Alignment.CenterVertically
        ) {
            DisplayAreaMiniPreview(style)
            Column(
                modifier = Modifier.weight(1f),
                verticalArrangement = Arrangement.spacedBy(8.dp)
            ) {
                Text(
                    text = modeTitle,
                    color = Ivory,
                    fontSize = 15.5.sp,
                    fontWeight = FontWeight.SemiBold,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis
                )
                RangeInfoPill("纵向", "${topPct}% – ${bottomPct}%")
                RangeInfoPill("横向", "${leftPct}% – ${rightPct}%")
                if (overlayRunning) {
                    FilledTonalButton(
                        onClick = { latestOnPreview() },
                        shape = RoundedCornerShape(12.dp),
                        contentPadding = PaddingValues(horizontal = 10.dp, vertical = 0.dp),
                        colors = ButtonDefaults.filledTonalButtonColors(
                            containerColor = colors.primaryContainer.copy(alpha = 0.88f),
                            contentColor = rose
                        ),
                        modifier = Modifier
                            .fillMaxWidth()
                            .heightIn(min = 38.dp)
                            .border(1.dp, rose.copy(alpha = 0.42f), RoundedCornerShape(12.dp))
                    ) {
                        Icon(
                            imageVector = Icons.Rounded.CropFree,
                            contentDescription = null,
                            tint = rose,
                            modifier = Modifier.size(16.dp)
                        )
                        Spacer(Modifier.width(6.dp))
                        Text(
                            text = "屏幕上亮框预览",
                            color = rose,
                            fontSize = 12.5.sp,
                            fontWeight = FontWeight.SemiBold,
                            maxLines = 1,
                            softWrap = false
                        )
                    }
                } else {
                    Text(
                        text = "启动悬浮提词后，拖动滑块会在屏幕上实时亮框预览",
                        color = Mist,
                        fontSize = 11.5.sp,
                        lineHeight = 16.sp
                    )
                }
            }
        }

        HorizontalDivider(color = Color(0x22FFFFFF))

        // Bilibili Danmaku-Style Display Area Slider (when not in CUSTOM mode)
        AnimatedVisibility(
            visible = !isCustom,
            enter = fadeIn() + expandVertically(),
            exit = fadeOut() + shrinkVertically()
        ) {
            Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Text(
                        text = "显示区域占比",
                        modifier = Modifier.weight(1f),
                        color = Ivory,
                        fontSize = 14.5.sp,
                        fontWeight = FontWeight.Medium
                    )
                    Text(
                        text = "${clampedPercent}%",
                        color = rose,
                        fontSize = 15.sp,
                        fontWeight = FontWeight.Bold
                    )
                }
                Slider(
                    value = clampedPercent.toFloat(),
                    onValueChange = { raw ->
                        val cur = latestStyle
                        val safeRaw = raw.takeIf { it.isFinite() } ?: cur.displayAreaPercent.toFloat()
                        val snapped = ((safeRaw / DANMAKU_STEP).roundToInt() * DANMAKU_STEP)
                            .coerceIn(DisplayAreaMath.MIN_PERCENT, DisplayAreaMath.MAX_PERCENT)
                        if (snapped != cur.displayAreaPercent) {
                            latestOnChange(cur.copy(displayAreaPercent = snapped))
                            latestOnPreview()
                        }
                    },
                    onValueChangeFinished = { latestOnPreview() },
                    valueRange = DisplayAreaMath.MIN_PERCENT.toFloat()..DisplayAreaMath.MAX_PERCENT.toFloat(),
                    steps = DANMAKU_SLIDER_STEPS,
                    colors = SliderDefaults.colors(
                        thumbColor = rose,
                        activeTrackColor = rose,
                        inactiveTrackColor = Color(0x38FFFFFF),
                        activeTickColor = Color(0x5517131E),
                        inactiveTickColor = Color(0x38FFFFFF)
                    )
                )
                DanmakuTickRow(clampedPercent)
            }
        }

        // 4 Quick Preset Pills (available in all modes; jumps back to TOP if in CUSTOM)
        DisplayAreaPresetRow(style) { presetPercent ->
            val cur = latestStyle
            val nextAnchor = if (cur.displayAreaAnchor == DisplayAreaAnchor.CUSTOM) {
                DisplayAreaAnchor.TOP
            } else {
                cur.displayAreaAnchor
            }
            latestOnChange(
                cur.copy(
                    displayAreaAnchor = nextAnchor,
                    displayAreaPercent = presetPercent
                )
            )
            latestOnPreview()
        }

        // Position Anchor Selector
        Text(
            text = "区域位置",
            color = Ivory,
            fontSize = 14.sp,
            fontWeight = FontWeight.Medium
        )
        Choices(
            labels = listOf("顶部", "居中", "底部", "自定义"),
            selected = style.displayAreaAnchor.ordinal
        ) { idx ->
            val cur = latestStyle
            val target = DisplayAreaAnchor.entries[idx]
            if (target == cur.displayAreaAnchor) {
                latestOnPreview()
            } else if (target == DisplayAreaAnchor.CUSTOM) {
                val resolved = DisplayAreaMath.resolveNormalized(cur)
                latestOnChange(
                    cur.copy(
                        displayAreaAnchor = DisplayAreaAnchor.CUSTOM,
                        displayAreaTop = resolved.top,
                        displayAreaBottom = resolved.bottom,
                        displayAreaLeft = resolved.left,
                        displayAreaRight = resolved.right
                    )
                )
                latestOnPreview()
            } else {
                latestOnChange(cur.copy(displayAreaAnchor = target))
                latestOnPreview()
            }
        }

        // Custom Range Sliders
        AnimatedVisibility(
            visible = isCustom,
            enter = fadeIn() + expandVertically(),
            exit = fadeOut() + shrinkVertically()
        ) {
            Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                HorizontalDivider(color = Color(0x22FFFFFF))

                Column {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Text(
                            text = "纵向范围（上–下）",
                            modifier = Modifier.weight(1f),
                            color = Ivory,
                            fontSize = 14.sp
                        )
                        BadgeText("${topPct}% – ${bottomPct}%", rose)
                    }
                    RangeSlider(
                        value = topPct.toFloat()..bottomPct.toFloat(),
                        onValueChange = { candidate ->
                            val cur = latestStyle
                            val curNorm = DisplayAreaMath.resolveNormalized(cur)
                            val (nextTopPct, nextBottomPct) = clampRangePercent(
                                currentStart = curNorm.top * 100f,
                                currentEnd = curNorm.bottom * 100f,
                                candidate = candidate,
                                minSpan = MIN_VERTICAL_SPAN_PCT
                            )
                            val sanitized = DisplayAreaMath.sanitizeCustom(
                                left = curNorm.left,
                                top = nextTopPct / 100f,
                                right = curNorm.right,
                                bottom = nextBottomPct / 100f
                            )
                            if (sanitized.top != cur.displayAreaTop || sanitized.bottom != cur.displayAreaBottom) {
                                latestOnChange(
                                    cur.copy(
                                        displayAreaAnchor = DisplayAreaAnchor.CUSTOM,
                                        displayAreaTop = sanitized.top,
                                        displayAreaBottom = sanitized.bottom,
                                        displayAreaLeft = sanitized.left,
                                        displayAreaRight = sanitized.right
                                    )
                                )
                                latestOnPreview()
                            }
                        },
                        onValueChangeFinished = { latestOnPreview() },
                        valueRange = 0f..100f,
                        colors = SliderDefaults.colors(
                            thumbColor = rose,
                            activeTrackColor = rose,
                            inactiveTrackColor = Color(0x38FFFFFF)
                        )
                    )
                }

                Column {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Text(
                            text = "横向范围（左–右）",
                            modifier = Modifier.weight(1f),
                            color = Ivory,
                            fontSize = 14.sp
                        )
                        BadgeText("${leftPct}% – ${rightPct}%", rose)
                    }
                    RangeSlider(
                        value = leftPct.toFloat()..rightPct.toFloat(),
                        onValueChange = { candidate ->
                            val cur = latestStyle
                            val curNorm = DisplayAreaMath.resolveNormalized(cur)
                            val (nextLeftPct, nextRightPct) = clampRangePercent(
                                currentStart = curNorm.left * 100f,
                                currentEnd = curNorm.right * 100f,
                                candidate = candidate,
                                minSpan = MIN_HORIZONTAL_SPAN_PCT
                            )
                            val sanitized = DisplayAreaMath.sanitizeCustom(
                                left = nextLeftPct / 100f,
                                top = curNorm.top,
                                right = nextRightPct / 100f,
                                bottom = curNorm.bottom
                            )
                            if (sanitized.left != cur.displayAreaLeft || sanitized.right != cur.displayAreaRight) {
                                latestOnChange(
                                    cur.copy(
                                        displayAreaAnchor = DisplayAreaAnchor.CUSTOM,
                                        displayAreaTop = sanitized.top,
                                        displayAreaBottom = sanitized.bottom,
                                        displayAreaLeft = sanitized.left,
                                        displayAreaRight = sanitized.right
                                    )
                                )
                                latestOnPreview()
                            }
                        },
                        onValueChangeFinished = { latestOnPreview() },
                        valueRange = 0f..100f,
                        colors = SliderDefaults.colors(
                            thumbColor = rose,
                            activeTrackColor = rose,
                            inactiveTrackColor = Color(0x38FFFFFF)
                        )
                    )
                }

                OutlinedButton(
                    onClick = {
                        latestOnChange(
                            latestStyle.copy(
                                displayAreaAnchor = DisplayAreaAnchor.TOP,
                                displayAreaPercent = 100,
                                displayAreaTop = 0f,
                                displayAreaBottom = 1f,
                                displayAreaLeft = 0f,
                                displayAreaRight = 1f
                            )
                        )
                        latestOnPreview()
                    },
                    shape = RoundedCornerShape(13.dp),
                    modifier = Modifier
                        .fillMaxWidth()
                        .heightIn(min = 44.dp)
                ) {
                    Icon(
                        imageVector = Icons.Rounded.RestartAlt,
                        contentDescription = null,
                        modifier = Modifier.size(17.dp)
                    )
                    Spacer(Modifier.width(6.dp))
                    Text("恢复全屏 (100%)", fontWeight = FontWeight.Medium)
                }
            }
        }
    }
}

@Composable
internal fun DisplayAreaQuickCard(
    style: LyricStyle,
    overlayRunning: Boolean,
    onChange: (LyricStyle) -> Unit,
    onPreviewGuide: () -> Unit,
    onOpenAdvanced: () -> Unit
) {
    val latestStyle by rememberUpdatedState(style)
    val latestOnChange by rememberUpdatedState(onChange)
    val latestOnPreview by rememberUpdatedState(onPreviewGuide)

    val norm = DisplayAreaMath.resolveNormalized(style)
    val isCustom = style.displayAreaAnchor == DisplayAreaAnchor.CUSTOM
    val sliderPercent = if (isCustom) {
        ((norm.bottom - norm.top) * 100f).roundToInt()
            .coerceIn(DisplayAreaMath.MIN_PERCENT, DisplayAreaMath.MAX_PERCENT)
    } else {
        style.displayAreaPercent.coerceIn(DisplayAreaMath.MIN_PERCENT, DisplayAreaMath.MAX_PERCENT)
    }

    val shape = RoundedCornerShape(21.dp)
    val colors = MaterialTheme.colorScheme
    val rose = Rose

    Column(
        modifier = Modifier
            .fillMaxWidth()
            .clip(shape)
            .background(
                Brush.linearGradient(
                    listOf(
                        colors.surface.copy(alpha = 0.83f),
                        colors.surface.copy(alpha = 0.90f)
                    )
                )
            )
            .border(1.dp, Color(0x19FFFFFF), shape)
            .padding(17.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp)
    ) {
        // Header row: title + badge + "位置与自定义"
        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(4.dp)
        ) {
            Row(
                modifier = Modifier.weight(1f),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(6.dp)
            ) {
                Text(
                    text = "歌词显示区域",
                    fontWeight = FontWeight.SemiBold,
                    color = Ivory,
                    fontSize = 15.5.sp,
                    maxLines = 1,
                    softWrap = false
                )
                BadgeText(DisplayAreaMath.shortBadge(style), rose)
            }
            TextButton(
                onClick = onOpenAdvanced,
                contentPadding = PaddingValues(horizontal = 4.dp, vertical = 0.dp),
                modifier = Modifier.heightIn(min = 32.dp)
            ) {
                Text(
                    text = "位置与自定义",
                    fontSize = 12.sp,
                    maxLines = 1,
                    softWrap = false
                )
            }
        }

        // One-tap 4-preset chip row
        DisplayAreaPresetRow(style) { presetPercent ->
            val cur = latestStyle
            val nextAnchor = if (cur.displayAreaAnchor == DisplayAreaAnchor.CUSTOM) {
                DisplayAreaAnchor.TOP
            } else {
                cur.displayAreaAnchor
            }
            latestOnChange(
                cur.copy(
                    displayAreaAnchor = nextAnchor,
                    displayAreaPercent = presetPercent
                )
            )
            latestOnPreview()
        }

        // Single danmaku slider (20%..100%, 5% steps)
        Slider(
            value = sliderPercent.toFloat(),
            onValueChange = { raw ->
                val cur = latestStyle
                val safeRaw = raw.takeIf { it.isFinite() } ?: sliderPercent.toFloat()
                val snapped = ((safeRaw / DANMAKU_STEP).roundToInt() * DANMAKU_STEP)
                    .coerceIn(DisplayAreaMath.MIN_PERCENT, DisplayAreaMath.MAX_PERCENT)
                val nextAnchor = if (cur.displayAreaAnchor == DisplayAreaAnchor.CUSTOM) {
                    DisplayAreaAnchor.TOP
                } else {
                    cur.displayAreaAnchor
                }
                if (nextAnchor != cur.displayAreaAnchor || snapped != cur.displayAreaPercent) {
                    latestOnChange(
                        cur.copy(
                            displayAreaAnchor = nextAnchor,
                            displayAreaPercent = snapped
                        )
                    )
                    latestOnPreview()
                }
            },
            onValueChangeFinished = { latestOnPreview() },
            valueRange = DisplayAreaMath.MIN_PERCENT.toFloat()..DisplayAreaMath.MAX_PERCENT.toFloat(),
            steps = DANMAKU_SLIDER_STEPS,
            colors = SliderDefaults.colors(
                thumbColor = rose,
                activeTrackColor = rose,
                inactiveTrackColor = Color(0x38FFFFFF),
                activeTickColor = Color(0x5517131E),
                inactiveTickColor = Color(0x38FFFFFF)
            )
        )

        val captionText = if (overlayRunning) {
            DisplayAreaMath.summary(style)
        } else {
            "${DisplayAreaMath.summary(style)} · 启动悬浮提词后可实时亮框预览"
        }
        Caption(captionText)
    }
}
