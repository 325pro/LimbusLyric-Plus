package com.limbuslyric.android.ui

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Intent
import android.net.Uri
import android.widget.Toast
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.OpenInNew
import androidx.compose.material.icons.rounded.CheckCircle
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.ContentCopy
import androidx.compose.material.icons.rounded.Description
import androidx.compose.material.icons.rounded.Feedback
import androidx.compose.material.icons.rounded.Info
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.Share
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import androidx.core.content.FileProvider
import com.limbuslyric.android.Access
import com.limbuslyric.android.LimbusApp
import com.limbuslyric.android.feedback.AppLogger
import com.limbuslyric.android.feedback.FEEDBACK_CATEGORIES
import com.limbuslyric.android.feedback.FEEDBACK_WEB_URL
import com.limbuslyric.android.feedback.FeedbackDiagnostics
import com.limbuslyric.android.feedback.FeedbackDraft
import com.limbuslyric.android.feedback.FeedbackEnvironment
import com.limbuslyric.android.feedback.FeedbackLogBundle
import com.limbuslyric.android.feedback.FeedbackPayloadBuilder
import com.limbuslyric.android.feedback.FeedbackSubmitResult
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

private val FeedbackCoral = Color(0xFFD96B43)
private val FeedbackRose = Color(0xFFC84B6B)
private val FeedbackBorder = Color(0xFFF7C59F)
private val FeedbackMint = Color(0xFF9BE0BC)
private val FeedbackEmber = Color(0xFFFFC486)

private val FeedbackGradient = Brush.horizontalGradient(listOf(FeedbackCoral, FeedbackRose))
private val FeedbackDisabledGradient = Brush.horizontalGradient(
    listOf(FeedbackCoral.copy(alpha = 0.38f), FeedbackRose.copy(alpha = 0.38f))
)

@Composable
internal fun FeedbackEntryButton(onClick: () -> Unit, modifier: Modifier = Modifier) {
    val shape = RoundedCornerShape(14.dp)
    Row(
        modifier = modifier
            .clip(shape)
            .background(FeedbackGradient)
            .border(1.dp, FeedbackBorder.copy(alpha = 0.78f), shape)
            .clickable(role = Role.Button, onClick = onClick)
            .heightIn(min = 34.dp)
            .padding(horizontal = 11.dp, vertical = 6.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(5.dp, Alignment.CenterHorizontally)
    ) {
        Icon(
            imageVector = Icons.Rounded.Feedback,
            contentDescription = null,
            tint = Color.White,
            modifier = Modifier.size(15.dp)
        )
        Text(
            text = "一键反馈",
            color = Color.White,
            fontSize = 12.5.sp,
            fontWeight = FontWeight.Bold,
            maxLines = 1,
            softWrap = false
        )
    }
}

@Composable
internal fun FeedbackSupportCard(
    onOpenFeedback: () -> Unit,
    onOpenLogViewer: () -> Unit
) {
    Glass("一键反馈与排障日志", highlight = true) {
        Caption("遇到同步、词源、悬浮窗或显示问题？无需打开浏览器，应用内一键提交到官网，自动识别设备与播放器并默认附带今日脱敏日志。")
        FeedbackGradientButton(
            text = "提交反馈到官网（附带今日日志）",
            onClick = onOpenFeedback,
            enabled = true,
            busy = false,
            showIcon = true
        )
        OutlinedButton(
            onClick = onOpenLogViewer,
            modifier = Modifier
                .fillMaxWidth()
                .heightIn(min = 46.dp),
            shape = RoundedCornerShape(14.dp)
        ) {
            Icon(
                imageVector = Icons.Rounded.Description,
                contentDescription = null,
                modifier = Modifier.size(17.dp)
            )
            Spacer(Modifier.width(6.dp))
            Text("查看或分享今日排障日志", fontWeight = FontWeight.Medium)
        }
    }
}

@Composable
private fun FeedbackGradientButton(
    text: String,
    onClick: () -> Unit,
    enabled: Boolean,
    busy: Boolean,
    showIcon: Boolean,
    modifier: Modifier = Modifier
) {
    val shape = RoundedCornerShape(14.dp)
    Row(
        modifier = modifier
            .fillMaxWidth()
            .heightIn(min = 50.dp)
            .clip(shape)
            .background(if (enabled) FeedbackGradient else FeedbackDisabledGradient)
            .border(
                width = 1.dp,
                color = if (enabled) FeedbackBorder.copy(alpha = 0.80f) else FeedbackBorder.copy(alpha = 0.25f),
                shape = shape
            )
            .clickable(enabled = enabled && !busy, role = Role.Button, onClick = onClick)
            .padding(horizontal = 16.dp, vertical = 12.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(8.dp, Alignment.CenterHorizontally)
    ) {
        if (busy) {
            CircularProgressIndicator(
                modifier = Modifier.size(18.dp),
                strokeWidth = 2.dp,
                color = Color.White
            )
        } else if (showIcon) {
            Icon(
                imageVector = Icons.Rounded.Feedback,
                contentDescription = null,
                tint = Color.White,
                modifier = Modifier.size(18.dp)
            )
        }
        Text(
            text = text,
            color = if (enabled || busy) Color.White else Color.White.copy(alpha = 0.65f),
            fontSize = 14.5.sp,
            fontWeight = FontWeight.Bold,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis
        )
    }
}

@Composable
internal fun FeedbackModalDialog(
    app: LimbusApp,
    access: Access,
    onDismiss: () -> Unit
) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val client = app.feedbackClient
    val scrollState = rememberScrollState()

    var env by remember { mutableStateOf<FeedbackEnvironment?>(null) }
    var bundle by remember { mutableStateOf<FeedbackLogBundle?>(null) }
    var scanning by remember { mutableStateOf(true) }
    var submitting by remember { mutableStateOf(false) }
    var attachLog by remember { mutableStateOf(true) }
    var category by remember { mutableStateOf(FEEDBACK_CATEGORIES.first()) }
    var content by remember { mutableStateOf("") }
    var contact by remember { mutableStateOf("") }
    var result by remember { mutableStateOf<FeedbackSubmitResult?>(null) }
    var viewerOpen by remember { mutableStateOf(false) }
    var scanRevision by remember { mutableIntStateOf(0) }

    val controlsEnabled = !scanning && !submitting

    LaunchedEffect(scanRevision) {
        scanning = true
        val (collectedEnv, collectedBundle) = withContext(Dispatchers.IO) {
            FeedbackDiagnostics.collect(app, access) to AppLogger.buildTodayBundle()
        }
        env = collectedEnv
        bundle = collectedBundle
        scanning = false
    }

    LaunchedEffect(result) {
        if (result != null) {
            scrollState.animateScrollTo(scrollState.maxValue)
        }
    }

    val colors = MaterialTheme.colorScheme
    val dialogShape = RoundedCornerShape(22.dp)
    val fieldColors = OutlinedTextFieldDefaults.colors(
        focusedTextColor = Ivory,
        unfocusedTextColor = Ivory,
        disabledTextColor = Mist,
        focusedBorderColor = FeedbackBorder.copy(alpha = 0.85f),
        unfocusedBorderColor = Color(0x36FFFFFF),
        disabledBorderColor = Color(0x1EFFFFFF),
        cursorColor = FeedbackBorder,
        focusedContainerColor = Color(0x520C0B10),
        unfocusedContainerColor = Color(0x420C0B10),
        disabledContainerColor = Color(0x2E0C0B10)
    )

    Dialog(
        onDismissRequest = { if (!submitting) onDismiss() },
        properties = DialogProperties(usePlatformDefaultWidth = false)
    ) {
        Column(
            modifier = Modifier
                .imePadding()
                .fillMaxWidth()
                .padding(horizontal = 16.dp, vertical = 18.dp)
                .widthIn(max = 500.dp)
                .heightIn(max = 760.dp)
                .clip(dialogShape)
                .background(
                    Brush.verticalGradient(
                        listOf(
                            colors.primaryContainer.copy(alpha = 0.96f),
                            colors.surface.copy(alpha = 0.98f),
                            colors.background.copy(alpha = 0.99f)
                        )
                    )
                )
                .border(1.5.dp, FeedbackBorder.copy(alpha = 0.45f), dialogShape)
                .padding(horizontal = 17.dp, vertical = 16.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp)
        ) {
            // Fixed header with close button
            Row(
                modifier = Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.SpaceBetween
            ) {
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(8.dp)
                ) {
                    Text(
                        text = "一键反馈",
                        color = Ivory,
                        fontSize = 19.sp,
                        fontWeight = FontWeight.Bold
                    )
                    BadgeText("官网直达", FeedbackBorder)
                }
                Box(
                    modifier = Modifier
                        .size(32.dp)
                        .clip(CircleShape)
                        .background(Color(0x22FFFFFF))
                        .clickable(enabled = !submitting) { onDismiss() },
                    contentAlignment = Alignment.Center
                ) {
                    Icon(
                        imageVector = Icons.Rounded.Close,
                        contentDescription = "关闭反馈窗口",
                        tint = if (submitting) Mist.copy(alpha = 0.4f) else Mist,
                        modifier = Modifier.size(18.dp)
                    )
                }
            }

            HorizontalDivider(color = Color(0x24FFFFFF))

            // Scrollable body
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .weight(1f, fill = false)
                    .verticalScroll(scrollState),
                verticalArrangement = Arrangement.spacedBy(12.dp)
            ) {
                // 1. Privacy notice banner
                val noticeShape = RoundedCornerShape(14.dp)
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .clip(noticeShape)
                        .background(FeedbackCoral.copy(alpha = 0.13f))
                        .border(1.dp, FeedbackBorder.copy(alpha = 0.35f), noticeShape)
                        .padding(horizontal = 12.dp, vertical = 10.dp),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                    verticalAlignment = Alignment.Top
                ) {
                    Icon(
                        imageVector = Icons.Rounded.Info,
                        contentDescription = null,
                        tint = FeedbackBorder,
                        modifier = Modifier
                            .padding(top = 2.dp)
                            .size(16.dp)
                    )
                    Text(
                        text = "这里会自动识别设备和播放器，默认附带今日脱敏日志。日志已隐藏常见密钥与系统用户目录标识，仍可能包含操作记录。你可以先查看或取消勾选，仅点击「直接提交到官网」后才会发送。",
                        color = Ivory.copy(alpha = 0.92f),
                        fontSize = 12.sp,
                        lineHeight = 18.sp
                    )
                }

                // 2. Device & player diagnostic preview
                Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.SpaceBetween
                    ) {
                        Text(
                            text = "随反馈发送的设备信息",
                            color = Ivory,
                            fontSize = 14.sp,
                            fontWeight = FontWeight.SemiBold
                        )
                        TextButton(
                            onClick = {
                                if (result is FeedbackSubmitResult.Failure) result = null
                                scanRevision++
                            },
                            enabled = controlsEnabled,
                            contentPadding = PaddingValues(horizontal = 8.dp, vertical = 0.dp),
                            modifier = Modifier.height(32.dp)
                        ) {
                            Icon(
                                imageVector = Icons.Rounded.Refresh,
                                contentDescription = null,
                                modifier = Modifier.size(15.dp)
                            )
                            Spacer(Modifier.width(4.dp))
                            Text("重新扫描", fontSize = 12.5.sp)
                        }
                    }

                    val previewShape = RoundedCornerShape(13.dp)
                    Box(
                        modifier = Modifier
                            .fillMaxWidth()
                            .clip(previewShape)
                            .background(Color(0x560C0B10))
                            .border(1.dp, Color(0x20FFFFFF), previewShape)
                            .padding(horizontal = 12.dp, vertical = 10.dp)
                    ) {
                        Text(
                            text = when {
                                scanning && env == null -> "正在识别设备与播放器信息…"
                                else -> env?.detailText.orEmpty()
                            },
                            color = Mist,
                            fontSize = 12.sp,
                            lineHeight = 18.sp
                        )
                    }
                }

                // 3. Default-checked daily log attachment section
                val logCardShape = RoundedCornerShape(14.dp)
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .clip(logCardShape)
                        .background(Color(0x460C0B10))
                        .border(1.dp, Color(0x1EFFFFFF), logCardShape)
                        .padding(horizontal = 10.dp, vertical = 8.dp),
                    verticalArrangement = Arrangement.spacedBy(6.dp)
                ) {
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .clip(RoundedCornerShape(10.dp))
                            .clickable(enabled = controlsEnabled) { attachLog = !attachLog }
                            .padding(vertical = 2.dp),
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Checkbox(
                            checked = attachLog,
                            onCheckedChange = { attachLog = it },
                            enabled = controlsEnabled,
                            colors = CheckboxDefaults.colors(
                                checkedColor = FeedbackCoral,
                                checkmarkColor = Color.White,
                                uncheckedColor = Mist
                            )
                        )
                        Text(
                            text = "自动附带今日排障日志（已脱敏，方便定位问题）",
                            color = Ivory,
                            fontSize = 13.5.sp,
                            fontWeight = FontWeight.Medium,
                            lineHeight = 19.sp
                        )
                    }

                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(start = 12.dp, end = 4.dp, bottom = 2.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(8.dp)
                    ) {
                        Text(
                            text = when {
                                scanning -> "正在整理今日日志…"
                                else -> bundle?.summary ?: "今天还没有可附带的排障日志，可以直接提交反馈。"
                            },
                            color = Mist,
                            fontSize = 12.sp,
                            lineHeight = 17.sp,
                            modifier = Modifier.weight(1f)
                        )
                        OutlinedButton(
                            onClick = { viewerOpen = true },
                            enabled = controlsEnabled,
                            shape = CircleShape,
                            contentPadding = PaddingValues(horizontal = 12.dp, vertical = 4.dp),
                            modifier = Modifier.height(32.dp)
                        ) {
                            Text("查看今日日志", fontSize = 12.sp, maxLines = 1)
                        }
                    }
                }

                // 4. Category selector (2 wrapped rows)
                Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    Text(
                        text = "反馈类型",
                        color = Ivory,
                        fontSize = 14.sp,
                        fontWeight = FontWeight.SemiBold
                    )
                    val firstRow = FEEDBACK_CATEGORIES.take(3)
                    val secondRow = FEEDBACK_CATEGORIES.drop(3)
                    Column(verticalArrangement = Arrangement.spacedBy(7.dp)) {
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.spacedBy(7.dp)
                        ) {
                            firstRow.forEach { item ->
                                FeedbackCategoryChip(
                                    label = item,
                                    selected = category == item,
                                    enabled = controlsEnabled,
                                    modifier = Modifier.weight(1f)
                                ) { category = item }
                            }
                        }
                        if (secondRow.isNotEmpty()) {
                            Row(
                                modifier = Modifier.fillMaxWidth(),
                                horizontalArrangement = Arrangement.spacedBy(7.dp)
                            ) {
                                secondRow.forEach { item ->
                                    FeedbackCategoryChip(
                                        label = item,
                                        selected = category == item,
                                        enabled = controlsEnabled,
                                        modifier = Modifier.weight(1f)
                                    ) { category = item }
                                }
                            }
                        }
                    }
                }

                // 5. Problem description
                Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    Text(
                        text = "问题描述",
                        color = Ivory,
                        fontSize = 14.sp,
                        fontWeight = FontWeight.SemiBold
                    )
                    OutlinedTextField(
                        value = content,
                        onValueChange = { next ->
                            content = next.take(FeedbackPayloadBuilder.MAX_CONTENT_CHARS)
                            if (result is FeedbackSubmitResult.Failure) result = null
                        },
                        enabled = controlsEnabled,
                        modifier = Modifier.fillMaxWidth(),
                        minLines = 4,
                        maxLines = 8,
                        textStyle = TextStyle(color = Ivory, fontSize = 14.sp, lineHeight = 21.sp),
                        placeholder = {
                            Text(
                                text = "请描述遇到的问题现象、复现步骤或你的建议…",
                                color = Mist,
                                fontSize = 13.5.sp
                            )
                        },
                        shape = RoundedCornerShape(14.dp),
                        colors = fieldColors
                    )
                    Text(
                        text = "已输入 ${content.trim().length} / 2000 字（至少 4 个字，请勿填写密码或密钥）",
                        color = Mist,
                        fontSize = 12.sp
                    )
                }

                // 6. Optional contact
                Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    Text(
                        text = "联系方式（选填）",
                        color = Ivory,
                        fontSize = 14.sp,
                        fontWeight = FontWeight.SemiBold
                    )
                    OutlinedTextField(
                        value = contact,
                        onValueChange = { contact = it.take(80) },
                        enabled = controlsEnabled,
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth(),
                        textStyle = TextStyle(color = Ivory, fontSize = 14.sp),
                        placeholder = {
                            Text(
                                text = "选填，QQ 或邮箱",
                                color = Mist,
                                fontSize = 13.5.sp
                            )
                        },
                        shape = RoundedCornerShape(14.dp),
                        colors = fieldColors
                    )
                }

                // 7. Inline result banner
                result?.let { currentResult ->
                    val bannerShape = RoundedCornerShape(14.dp)
                    val isSuccess = currentResult is FeedbackSubmitResult.Success
                    val accent = if (isSuccess) FeedbackMint else FeedbackEmber
                    val bannerText = when (currentResult) {
                        is FeedbackSubmitResult.Success -> {
                            val logNote = if (currentResult.attachedLog) "已附带今日脱敏日志" else "未附带日志"
                            "谢谢你的反馈！已提交成功（$logNote），反馈编号 #${currentResult.id}。"
                        }
                        is FeedbackSubmitResult.Failure -> currentResult.message
                    }
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .clip(bannerShape)
                            .background(accent.copy(alpha = 0.14f))
                            .border(1.dp, accent.copy(alpha = 0.55f), bannerShape)
                            .padding(horizontal = 12.dp, vertical = 10.dp),
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Icon(
                            imageVector = if (isSuccess) Icons.Rounded.CheckCircle else Icons.Rounded.Info,
                            contentDescription = null,
                            tint = accent,
                            modifier = Modifier.size(18.dp)
                        )
                        Text(
                            text = bannerText,
                            color = accent,
                            fontSize = 13.sp,
                            fontWeight = FontWeight.Medium,
                            lineHeight = 19.sp
                        )
                    }
                }

                // 8. Action buttons
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    FeedbackGradientButton(
                        text = if (submitting) "正在提交到官网…" else "直接提交到官网",
                        enabled = controlsEnabled && env != null,
                        busy = submitting,
                        showIcon = !submitting,
                        onClick = {
                            val currentEnv = env ?: return@FeedbackGradientButton
                            if (content.trim().length < 4) {
                                result = FeedbackSubmitResult.Failure("请至少填写 4 个字的描述")
                                return@FeedbackGradientButton
                            }
                            submitting = true
                            result = null
                            scope.launch {
                                try {
                                    val draft = FeedbackDraft(
                                        category = category,
                                        content = content,
                                        contact = contact,
                                        attachLog = attachLog
                                    )
                                    val submitResult = client.submit(currentEnv, draft, bundle)
                                    result = submitResult
                                    if (submitResult is FeedbackSubmitResult.Success) {
                                        content = ""
                                    }
                                } catch (e: CancellationException) {
                                    throw e
                                } finally {
                                    submitting = false
                                }
                            }
                        }
                    )

                    OutlinedButton(
                        onClick = {
                            runCatching {
                                context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(FEEDBACK_WEB_URL)))
                            }.onFailure {
                                Toast.makeText(context, "无法打开浏览器，请访问官网反馈页", Toast.LENGTH_SHORT).show()
                            }
                        },
                        enabled = !submitting,
                        modifier = Modifier
                            .fillMaxWidth()
                            .heightIn(min = 46.dp),
                        shape = RoundedCornerShape(14.dp)
                    ) {
                        Icon(
                            imageVector = Icons.AutoMirrored.Rounded.OpenInNew,
                            contentDescription = null,
                            modifier = Modifier.size(16.dp)
                        )
                        Spacer(Modifier.width(6.dp))
                        Text("打开官网反馈页", fontWeight = FontWeight.Medium)
                    }
                }
            }
        }
    }

    if (viewerOpen) {
        DailyLogViewerDialog(
            bundle = bundle,
            onDismiss = { viewerOpen = false }
        )
    }
}

@Composable
private fun FeedbackCategoryChip(
    label: String,
    selected: Boolean,
    enabled: Boolean,
    modifier: Modifier = Modifier,
    onClick: () -> Unit
) {
    val shape = RoundedCornerShape(12.dp)
    val bg = if (selected) FeedbackCoral.copy(alpha = 0.25f) else Color(0x420C0B10)
    val stroke = if (selected) FeedbackBorder.copy(alpha = 0.85f) else Color(0x20FFFFFF)
    Box(
        modifier = modifier
            .clip(shape)
            .background(bg)
            .border(1.dp, stroke, shape)
            .selectable(selected = selected, enabled = enabled, role = Role.RadioButton, onClick = onClick)
            .heightIn(min = 38.dp)
            .padding(horizontal = 8.dp, vertical = 6.dp),
        contentAlignment = Alignment.Center
    ) {
        Text(
            text = label,
            color = if (selected) FeedbackBorder else Ivory.copy(alpha = if (enabled) 0.9f else 0.5f),
            fontSize = 12.5.sp,
            fontWeight = if (selected) FontWeight.Bold else FontWeight.Normal,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis
        )
    }
}

@Composable
internal fun DailyLogViewerDialog(
    bundle: FeedbackLogBundle?,
    onDismiss: () -> Unit
) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    var exporting by remember { mutableStateOf(false) }

    val displayText = bundle?.previewText?.ifBlank { "今天还没有记录到运行日志。" }
        ?: "今天还没有记录到运行日志。"
    val hasContent = bundle != null && bundle.hasLog && bundle.previewText.isNotBlank()
    val summaryText = bundle?.summary?.ifBlank { "今天还没有可附带的排障日志。" }
        ?: "今天还没有可附带的排障日志。"

    val colors = MaterialTheme.colorScheme
    val shape = RoundedCornerShape(22.dp)

    Dialog(
        onDismissRequest = onDismiss,
        properties = DialogProperties(usePlatformDefaultWidth = false)
    ) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 16.dp, vertical = 20.dp)
                .widthIn(max = 540.dp)
                .fillMaxHeight(0.84f)
                .clip(shape)
                .background(
                    Brush.verticalGradient(
                        listOf(
                            colors.primaryContainer.copy(alpha = 0.97f),
                            colors.surface.copy(alpha = 0.98f),
                            colors.background.copy(alpha = 0.99f)
                        )
                    )
                )
                .border(1.5.dp, Rose.copy(alpha = 0.45f), shape)
                .padding(horizontal = 16.dp, vertical = 16.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp)
        ) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.SpaceBetween
            ) {
                Column(modifier = Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                    Text(
                        text = "今日排障日志（已脱敏）",
                        color = Ivory,
                        fontSize = 18.sp,
                        fontWeight = FontWeight.Bold
                    )
                    Caption(summaryText)
                }
                Box(
                    modifier = Modifier
                        .size(32.dp)
                        .clip(CircleShape)
                        .background(Color(0x22FFFFFF))
                        .clickable { onDismiss() },
                    contentAlignment = Alignment.Center
                ) {
                    Icon(
                        imageVector = Icons.Rounded.Close,
                        contentDescription = "关闭日志查看器",
                        tint = Mist,
                        modifier = Modifier.size(18.dp)
                    )
                }
            }

            HorizontalDivider(color = Color(0x24FFFFFF))

            val viewerShape = RoundedCornerShape(14.dp)
            Box(
                modifier = Modifier
                    .fillMaxWidth()
                    .weight(1f)
                    .clip(viewerShape)
                    .background(Color(0x660A090E))
                    .border(1.dp, Color(0x20FFFFFF), viewerShape)
                    .verticalScroll(rememberScrollState())
                    .padding(12.dp)
            ) {
                SelectionContainer {
                    Text(
                        text = displayText,
                        color = Ivory.copy(alpha = 0.92f),
                        fontFamily = FontFamily.Monospace,
                        fontSize = 11.5.sp,
                        lineHeight = 17.sp
                    )
                }
            }

            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(8.dp)
            ) {
                OutlinedButton(
                    onClick = {
                        val activeBundle = bundle ?: return@OutlinedButton
                        val clipboard = context.getSystemService(ClipboardManager::class.java)
                        if (clipboard != null) {
                            clipboard.setPrimaryClip(
                                ClipData.newPlainText("LimbusLyric 排障日志", activeBundle.previewText)
                            )
                            Toast.makeText(context, "已复制今日脱敏日志", Toast.LENGTH_SHORT).show()
                        }
                    },
                    enabled = hasContent,
                    modifier = Modifier.weight(1f),
                    shape = RoundedCornerShape(13.dp),
                    contentPadding = PaddingValues(horizontal = 8.dp, vertical = 10.dp)
                ) {
                    Icon(
                        imageVector = Icons.Rounded.ContentCopy,
                        contentDescription = null,
                        modifier = Modifier.size(15.dp)
                    )
                    Spacer(Modifier.width(4.dp))
                    Text("复制日志", fontSize = 13.sp, maxLines = 1)
                }

                OutlinedButton(
                    onClick = {
                        val activeBundle = bundle ?: return@OutlinedButton
                        if (exporting) return@OutlinedButton
                        exporting = true
                        scope.launch {
                            try {
                                val exported = withContext(Dispatchers.IO) {
                                    AppLogger.exportRedactedLogFile(context, activeBundle)
                                }
                                val uri = FileProvider.getUriForFile(
                                    context,
                                    "${context.packageName}.fileprovider",
                                    exported
                                )
                                val shareIntent = Intent(Intent.ACTION_SEND).apply {
                                    type = "text/plain"
                                    putExtra(Intent.EXTRA_STREAM, uri)
                                    putExtra(Intent.EXTRA_SUBJECT, "LimbusLyric 排障日志 (${activeBundle.date})")
                                    clipData = ClipData.newRawUri("LimbusLyric 排障日志", uri)
                                    addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                                }
                                val chooser = Intent.createChooser(shareIntent, "分享今日排障日志").apply {
                                    addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                                }
                                context.startActivity(chooser)
                            } catch (e: CancellationException) {
                                throw e
                            } catch (_: Exception) {
                                Toast.makeText(context, "无法导出或分享日志文件", Toast.LENGTH_SHORT).show()
                            } finally {
                                exporting = false
                            }
                        }
                    },
                    enabled = hasContent && !exporting,
                    modifier = Modifier.weight(1f),
                    shape = RoundedCornerShape(13.dp),
                    contentPadding = PaddingValues(horizontal = 8.dp, vertical = 10.dp)
                ) {
                    Icon(
                        imageVector = Icons.Rounded.Share,
                        contentDescription = null,
                        modifier = Modifier.size(15.dp)
                    )
                    Spacer(Modifier.width(4.dp))
                    Text(if (exporting) "导出中…" else "分享文件", fontSize = 13.sp, maxLines = 1)
                }
            }

            FilledTonalButton(
                onClick = onDismiss,
                modifier = Modifier
                    .fillMaxWidth()
                    .heightIn(min = 44.dp),
                shape = RoundedCornerShape(13.dp)
            ) {
                Text("关闭", fontWeight = FontWeight.SemiBold)
            }
        }
    }
}
