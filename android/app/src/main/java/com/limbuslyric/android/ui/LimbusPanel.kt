package com.limbuslyric.android.ui

import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.limbuslyric.android.*
import com.limbuslyric.android.R
import com.limbuslyric.android.community.CommunityActivity
import com.limbuslyric.android.community.CommunityPluginState
import com.limbuslyric.android.feedback.AppLogger
import com.limbuslyric.android.feedback.FeedbackLogBundle
import com.limbuslyric.android.lyrics.LyricParser
import com.limbuslyric.android.overlay.DesktopBarMotionStyle
import com.limbuslyric.android.overlay.Display
import com.limbuslyric.android.overlay.DynamicIslandLayout
import com.limbuslyric.android.overlay.IslandMotionStyle
import com.limbuslyric.android.overlay.LyricSource
import com.limbuslyric.android.overlay.LyricStyle
import com.limbuslyric.android.overlay.OverlayMode
import kotlin.math.roundToInt
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

internal val Ivory = Color(0xFFEFE9E6)
internal val Rose: Color
    @Composable get() = MaterialTheme.colorScheme.primary
internal val Mist = Color(0xFFBDB5BC)
private val Mint = Color(0xFF9BE0BC)
private val Ember = Color(0xFFFFC486)


@Composable
fun LimbusPanel(app: LimbusApp, access: Access, grant: (Grant) -> Unit, toggle: () -> Unit,
                pickBackground: () -> Unit) {
    val appearance by app.appearance.collectAsState()
    val revision by app.backgroundRevision.collectAsState()
    val theme = remember(appearance.appBgThemeId, appearance.appBgCustomColor) { resolveTheme(appearance) }
    // One cached image for the whole panel and its preview. Tint/opacity changes never decode it again.
    val photo by produceState<ImageBitmap?>(null, revision, appearance.appBgImageEnabled) {
        value = if (appearance.appBgImageEnabled) app.backgroundImage.load()?.asImageBitmap() else null
    }
    var tab by rememberSaveable { mutableIntStateOf(0) }
    val style by app.style.collectAsState()
    val running by app.status.collectAsState()
    val scope = rememberCoroutineScope()
    val update by app.updater.state.collectAsState()
    val community by app.communityPlugin.state.collectAsState()
    val announcementPrefs by app.announcementPrefs.collectAsState()
    var manualAnnouncementOpen by rememberSaveable { mutableStateOf(false) }
    var pendingOpenCommunity by rememberSaveable { mutableStateOf(false) }
    var feedbackOpen by rememberSaveable { mutableStateOf(false) }
    var logViewerOpen by rememberSaveable { mutableStateOf(false) }
    var logViewerBundle by remember { mutableStateOf<FeedbackLogBundle?>(null) }
    LaunchedEffect(logViewerOpen) {
        if (logViewerOpen) {
            logViewerBundle = withContext(Dispatchers.IO) { AppLogger.buildTodayBundle() }
        }
    }
    val context = androidx.compose.ui.platform.LocalContext.current
    val openCommunity = { CommunityActivity.open(context) }
    val launchOrInstallCommunity: () -> Unit = {
        if (community.installed && !community.busy) {
            pendingOpenCommunity = false
            openCommunity()
        } else if (!community.busy) {
            pendingOpenCommunity = true
            app.communityPlugin.installOrUpdate()
        }
    }
    LaunchedEffect(community.installed, community.busy, pendingOpenCommunity) {
        if (pendingOpenCommunity && !community.busy) {
            pendingOpenCommunity = false
            if (community.installed) {
                openCommunity()
            }
        }
    }
    val labels = listOf("同步", "字号字体", "动效词源", "支持")
    val icons = listOf(Icons.Rounded.GraphicEq, Icons.Rounded.TextFields, Icons.Rounded.Tune,
        Icons.Rounded.SystemUpdateAlt)
    val scrolls = listOf(rememberScrollState(), rememberScrollState(), rememberScrollState(), rememberScrollState())
    MaterialTheme(colorScheme = theme.scheme) {
        if (update.needsInstallPermission) {
            AlertDialog(
                onDismissRequest = app.updater::dismissPermission,
                title = { Text("允许安装本次更新") },
                text = { Text("新版已下载并通过校验。请在系统设置里打开“允许来自此来源的应用”，然后返回「支持」页点“立即安装已下载的新版”。") },
                confirmButton = { Button(onClick = app.updater::openInstallSettings) { Text("前往设置") } },
                dismissButton = { TextButton(onClick = app.updater::dismissPermission) { Text("稍后安装") } }
            )
        }
        val shouldShowAutoAnnouncement = update.currentVersion.isNotBlank() &&
            shouldAutoShowReleaseAnnouncement(update.currentVersion) &&
            !announcementPrefs.suppressAnnouncements &&
            announcementPrefs.lastSeenVersion != update.currentVersion
        if (!update.needsInstallPermission && (manualAnnouncementOpen || shouldShowAutoAnnouncement)) {
            ReleaseAnnouncementDialog(
                version = update.currentVersion,
                changelog = update.manifest?.changelog.orEmpty(),
                community = community,
                initialSuppressed = announcementPrefs.suppressAnnouncements,
                onDismiss = { suppressFuture ->
                    manualAnnouncementOpen = false
                    app.markAnnouncementSeen(update.currentVersion, suppressFuture)
                },
                onOpenOrInstallCommunity = { suppressFuture ->
                    manualAnnouncementOpen = false
                    app.markAnnouncementSeen(update.currentVersion, suppressFuture)
                    launchOrInstallCommunity()
                }
            )
        }
        if (feedbackOpen) {
            FeedbackModalDialog(
                app = app,
                access = access,
                onDismiss = { feedbackOpen = false }
            )
        }
        if (logViewerOpen) {
            DailyLogViewerDialog(
                bundle = logViewerBundle,
                onDismiss = { logViewerOpen = false }
            )
        }
        Box(Modifier.fillMaxSize()) {
            AppBackdrop(theme, appearance, photo, Modifier.matchParentSize())
            Column(Modifier.fillMaxSize().windowInsetsPadding(WindowInsets.safeDrawing)) {
                Row(Modifier.fillMaxWidth().padding(horizontal = 14.dp, vertical = 14.dp),
                    verticalAlignment = Alignment.CenterVertically) {
                    Image(painter = painterResource(R.drawable.app_logo), contentDescription = "无限歌词",
                        contentScale = ContentScale.Crop, modifier = Modifier.size(36.dp)
                            .clip(RoundedCornerShape(12.dp))
                            .border(1.dp, Rose.copy(alpha = 0.45f), RoundedCornerShape(12.dp)))
                    Spacer(Modifier.width(8.dp))
                    Text("无限歌词", fontSize = 18.sp,
                        color = Ivory, fontWeight = FontWeight.SemiBold, modifier = Modifier.weight(1f),
                        overflow = TextOverflow.Ellipsis,
                        softWrap = false,
                        maxLines = 1)
                    Spacer(Modifier.width(6.dp))
                    FilledTonalButton(
                        onClick = launchOrInstallCommunity,
                        enabled = !community.busy,
                        shape = CircleShape,
                        contentPadding = PaddingValues(horizontal = 10.dp, vertical = 0.dp),
                        colors = ButtonDefaults.filledTonalButtonColors(
                            containerColor = theme.scheme.primaryContainer.copy(alpha = 0.85f),
                            contentColor = Rose
                        ),
                        modifier = Modifier.height(34.dp).border(1.dp, Rose.copy(alpha = 0.5f), CircleShape)
                    ) {
                        Icon(Icons.Rounded.LibraryMusic, contentDescription = null, tint = Rose,
                            modifier = Modifier.size(14.dp))
                        Spacer(Modifier.width(4.dp))
                        Text("乐友广场", color = Rose, fontSize = 12.5.sp, fontWeight = FontWeight.SemiBold,
                            maxLines = 1, softWrap = false)
                    }
                    Spacer(Modifier.width(6.dp))
                    BadgeText(if (running.running) "悬浮中" else "待机", if (running.running) Mint else Mist)
                }
                key(tab) {
                    Column(Modifier.weight(1f).fillMaxWidth().verticalScroll(scrolls[tab])
                        .padding(horizontal = 16.dp, vertical = 6.dp),
                        verticalArrangement = Arrangement.spacedBy(14.dp)) {
                        when (tab) {
                            0 -> {
                                if (update.availableUpdate) {
                                    UpdateBanner(update) {
                                        tab = 3
                                        scope.launch { scrolls[3].scrollTo(0) }
                                    }
                                }
                                SyncCoverBanner(running, style.overlayMode) { feedbackOpen = true }
                                CommunityEntryHeroCard(community, launchOrInstallCommunity)
                                SyncPage(
                                    app = app,
                                    access = access,
                                    grant = grant,
                                    toggle = toggle,
                                    onOpenDisplayAreaAdvanced = {
                                        tab = 2
                                        scope.launch { scrolls[2].scrollTo(0) }
                                    }
                                )
                            }
                            1 -> FontPage(app, style)
                            2 -> {
                                DisplayAreaCard(
                                    style = style,
                                    overlayRunning = running.running && style.overlayMode == OverlayMode.TELEPROMPTER,
                                    onChange = app::change,
                                    onPreviewGuide = app::flashDisplayAreaGuide
                                )
                                MotionPage(app, style)
                                AppearanceCard(app, appearance, theme, photo, pickBackground)
                            }
                            3 -> SupportPage(
                                updater = app.updater,
                                state = update,
                                plugins = app.communityPlugin,
                                community = community,
                                announcementPrefs = announcementPrefs,
                                onSetSuppressAnnouncements = app::setSuppressAnnouncements,
                                onOpenAnnouncement = { manualAnnouncementOpen = true },
                                onLaunchOrInstallCommunity = launchOrInstallCommunity,
                                onOpenFeedback = { feedbackOpen = true },
                                onOpenLogViewer = { logViewerOpen = true }
                            )
                        }
                        Spacer(Modifier.height(12.dp))
                    }
                }
                NavigationBar(containerColor = theme.scheme.surface.copy(alpha = 0.96f), windowInsets = WindowInsets(0, 0, 0, 0)) {
                    labels.forEachIndexed { i, label ->
                        NavigationBarItem(selected = tab == i, onClick = { tab = i },
                            icon = { Icon(icons[i], null) }, label = { Text(label) })
                    }
                }
            }
        }
    }
}

@Composable
private fun CommunityEntryHeroCard(community: CommunityPluginState, onLaunchOrInstall: () -> Unit) {
    val colors = MaterialTheme.colorScheme
    val shape = RoundedCornerShape(22.dp)
    Column(
        modifier = Modifier
            .fillMaxWidth()
            .clip(shape)
            .background(
                Brush.linearGradient(
                    listOf(
                        colors.primaryContainer.copy(alpha = 0.94f),
                        colors.surfaceVariant.copy(alpha = 0.90f),
                        colors.surface.copy(alpha = 0.92f)
                    )
                )
            )
            .border(1.5.dp, Rose.copy(alpha = 0.55f), shape)
            .padding(17.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp)
    ) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(12.dp)
        ) {
            Box(
                modifier = Modifier
                    .size(46.dp)
                    .clip(RoundedCornerShape(14.dp))
                    .background(Rose.copy(alpha = 0.16f))
                    .border(1.dp, Rose.copy(alpha = 0.42f), RoundedCornerShape(14.dp)),
                contentAlignment = Alignment.Center
            ) {
                Icon(
                    Icons.Rounded.LibraryMusic,
                    contentDescription = null,
                    tint = Rose,
                    modifier = Modifier.size(24.dp)
                )
            }
            Column(
                modifier = Modifier.weight(1f),
                verticalArrangement = Arrangement.spacedBy(3.dp)
            ) {
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(8.dp)
                ) {
                    Text("无限乐友广场", color = Ivory, fontSize = 17.sp, fontWeight = FontWeight.Bold)
                    BadgeText(if (community.installed) "v${community.version}" else "可选插件", Rose)
                }
                Text(
                    "推歌分享 · 自动读封面 · 周/月榜头衔 · 原生一键收听",
                    color = Mist,
                    fontSize = 12.5.sp,
                    lineHeight = 18.sp
                )
            }
        }
        if (community.busy) {
            LinearProgressIndicator(
                modifier = Modifier.fillMaxWidth().clip(CircleShape),
                color = Rose,
                trackColor = Rose.copy(alpha = 0.22f)
            )
        }
        if (community.message.isNotBlank()) {
            Caption(community.message)
        }
        Button(
            onClick = onLaunchOrInstall,
            enabled = !community.busy,
            modifier = Modifier.fillMaxWidth().heightIn(min = 50.dp),
            shape = RoundedCornerShape(15.dp),
            colors = ButtonDefaults.buttonColors(
                containerColor = Rose,
                contentColor = colors.onPrimary
            )
        ) {
            Text(
                text = when {
                    community.busy -> "正在准备乐友广场…"
                    community.installed -> "✦ 立即进入无限乐友广场"
                    else -> "✦ 免费安装并进入乐友广场"
                },
                fontSize = 15.sp,
                fontWeight = FontWeight.Bold
            )
        }
    }
}

@Composable
private fun SyncCoverBanner(status: OverlayStatus, mode: OverlayMode, onOpenFeedback: () -> Unit) {
    val shape = RoundedCornerShape(20.dp)
    Box(Modifier.fillMaxWidth().heightIn(min = 132.dp).clip(shape)
        .border(1.dp, Rose.copy(alpha = 0.32f), shape)) {
        Image(painter = painterResource(R.drawable.app_cover_banner), contentDescription = null,
            contentScale = ContentScale.Crop, modifier = Modifier.matchParentSize())
        Box(Modifier.matchParentSize().background(Brush.verticalGradient(
            listOf(Color.Transparent, Color(0x40121116), Color(0xF7121016)))))
        FeedbackEntryButton(
            onClick = onOpenFeedback,
            modifier = Modifier.align(Alignment.TopEnd).padding(12.dp)
        )
        Column(Modifier.align(Alignment.BottomStart).padding(horizontal = 17.dp, vertical = 14.dp),
            verticalArrangement = Arrangement.spacedBy(4.dp)) {
            Text(when (mode) {
                OverlayMode.TELEPROMPTER -> "无限歌词 · 全屏悬浮艺术字"
                OverlayMode.DESKTOP_BAR -> "无限歌词 · 经典桌面歌词"
                OverlayMode.DYNAMIC_ISLAND -> "无限歌词 · 灵动岛歌词"
            },
                color = Ivory, fontSize = 18.sp,
                fontWeight = FontWeight.SemiBold)
            Text(when {
                !status.running -> "待机 · 启动悬浮提词，或开启屏幕演示"
                status.source.isBlank() -> "悬浮已开启 · 等待歌词"
                else -> "悬浮已开启 · " + status.source
            }, color = Rose, fontSize = 13.sp, lineHeight = 18.sp)
        }
    }
}

@Composable
internal fun Glass(title: String, highlight: Boolean = false, content: @Composable ColumnScope.() -> Unit) {
    val shape = RoundedCornerShape(21.dp)
    val colors = MaterialTheme.colorScheme
    val tint = if (highlight) colors.primaryContainer.copy(alpha = 0.88f) else colors.surface.copy(alpha = 0.83f)
    Column(Modifier.fillMaxWidth().clip(shape).background(Brush.linearGradient(
        listOf(tint, colors.surface.copy(alpha = 0.90f)))).border(1.dp, if (highlight) Rose.copy(alpha = 0.32f)
        else Color(0x19FFFFFF), shape).padding(17.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp)) {
        Text(title, fontWeight = FontWeight.SemiBold, color = if (highlight) Rose else Ivory, fontSize = 17.sp)
        content()
    }
}

@Composable
internal fun Caption(text: String) {
    Text(text, color = Mist, fontSize = 13.sp, lineHeight = 20.sp)
}

@Composable
internal fun BadgeText(text: String, tint: Color) {
    Text(text, color = tint, fontSize = 12.sp, fontWeight = FontWeight.Medium,
        modifier = Modifier.background(tint.copy(alpha = 0.1f), CircleShape).padding(horizontal = 11.dp, vertical = 5.dp))
}

@Composable
internal fun Toggle(text: String, value: Boolean, change: (Boolean) -> Unit) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Text(text, Modifier.weight(1f), color = Ivory, fontSize = 15.sp)
        Switch(checked = value, onCheckedChange = change)
    }
}

@Composable
internal fun Adjust(label: String, value: Int, low: Int, high: Int, unit: String, step: Int = 1, change: (Int) -> Unit) {
    Column {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(label, Modifier.weight(1f), color = Ivory, fontSize = 14.sp)
            BadgeText("$value $unit", Rose)
        }
        Slider(value = value.toFloat(), onValueChange = {
            change(((it / step).roundToInt() * step).coerceIn(low, high))
        }, valueRange = low.toFloat()..high.toFloat())
    }
}

@Composable
internal fun Choices(labels: List<String>, selected: Int, change: (Int) -> Unit) {
    Row(Modifier.fillMaxWidth().background(Color(0x5509080D), RoundedCornerShape(14.dp)).padding(4.dp)) {
        labels.forEachIndexed { i, label ->
            val active = selected == i
            Box(Modifier.weight(1f).clip(RoundedCornerShape(11.dp))
                .background(if (active) MaterialTheme.colorScheme.secondaryContainer else Color.Transparent)
                .clickable { change(i) }.heightIn(min = 40.dp).padding(3.dp), contentAlignment = Alignment.Center) {
                Text(label, fontSize = 13.sp, color = if (active) Color.White else Mist)
            }
        }
    }
}

@Composable
private fun SyncPage(
    app: LimbusApp,
    access: Access,
    grant: (Grant) -> Unit,
    toggle: () -> Unit,
    onOpenDisplayAreaAdvanced: () -> Unit
) {
    val status by app.status.collectAsState()
    val song by app.tracker.playback.collectAsState()
    val demo by app.demo.collectAsState()
    val style by app.style.collectAsState()
    Glass("播放控制", true) {
        Caption("悬浮形态")
        Choices(listOf("3D 艺术提词", "经典桌面歌词", "灵动岛歌词"), style.overlayMode.ordinal) {
            app.change(app.style.value.copy(overlayMode = OverlayMode.entries[it]))
        }
        Caption(when {
            demo -> "屏幕演示 · 四句双语循环"
            song.playerName.isBlank() -> "等待音乐 App 播放"
            else -> song.playerName + if (song.isPlaying) "  ·  播放中" else "  ·  已暂停"
        })
        Text(if (demo) "月光练习曲" else song.title.ifBlank { "让歌词浮现在屏幕上" },
            color = Ivory, fontSize = 21.sp, fontWeight = FontWeight.Bold)
        if (!demo && song.artist.isNotBlank()) Caption(song.artist)
        HorizontalDivider(color = Color(0x22FFFFFF))
        Caption("歌词源  ·  " + status.source.ifBlank { "启动后自动匹配" })
        Text(status.line.ifBlank { if (demo) "启动后即可预览，无需播放音乐" else "歌词将跟随播放进度显示" },
            fontSize = 15.sp, color = Rose, lineHeight = 23.sp)
        Toggle("屏幕演示", demo) { app.demo.value = it }
        Button(onClick = toggle, modifier = Modifier.fillMaxWidth().heightIn(min = 52.dp),
            colors = ButtonDefaults.buttonColors(containerColor = Rose, contentColor = MaterialTheme.colorScheme.onPrimary),
            shape = RoundedCornerShape(15.dp)) {
            Icon(if (status.running) Icons.Rounded.Stop else Icons.Rounded.PlayArrow, null)
            Spacer(Modifier.width(7.dp))
            Text(if (status.running) "停止悬浮提词" else "启动悬浮提词", fontWeight = FontWeight.Bold)
        }
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
            TextButton(onClick = { app.retry.value++ }, enabled = status.running && !demo && song.title.isNotBlank()) {
                Text("重新搜词")
            }
            if (style.overlayMode == OverlayMode.TELEPROMPTER) {
                TextButton(onClick = app::reroll) { Text("换一组配色字体") }
            }
        }
    }
    when (style.overlayMode) {
        OverlayMode.DESKTOP_BAR -> DesktopBarSettings(app, style)
        OverlayMode.DYNAMIC_ISLAND -> DynamicIslandSettings(app, style)
        OverlayMode.TELEPROMPTER -> {
            Glass("3D 艺术提词词显") {
                Choices(listOf("双语", "仅原文", "仅译文"), style.display.ordinal) {
                    app.change(app.style.value.copy(display = Display.entries[it]))
                }
                Caption("独立控制 3D 艺术提词的词显模式，不影响桌面歌词与灵动岛。")
            }
            DisplayAreaQuickCard(
                style = style,
                overlayRunning = status.running,
                onChange = app::change,
                onPreviewGuide = app::flashDisplayAreaGuide,
                onOpenAdvanced = onOpenDisplayAreaAdvanced
            )
        }
    }
    PauseHideSettings(app, style)
    LyricTuning(app, song.songKey, song.title, status.running && !demo && song.title.isNotBlank())
    Glass("权限与后台体检") {
        Caption("屏幕演示只需悬浮窗。同步音乐还需要通知使用权，仅用于获取媒体会话，不读取通知正文。")
        PermissionRow("悬浮窗权限", access.overlay) { grant(Grant.OVERLAY) }
        PermissionRow("通知使用权", access.sessions) { grant(Grant.SESSIONS) }
        PermissionRow("忽略电池优化", access.battery) { grant(Grant.BATTERY) }
        PermissionRow("允许显示通知", access.notifications) { grant(Grant.NOTIFICATIONS) }
        Caption("后两项可选。持续播放时，可在系统设置中允许后台运行。开启通知后可从通知栏一键停止。")
    }
}

@Composable
private fun DesktopBarSettings(app: LimbusApp, style: LyricStyle) {
    Glass("经典桌面歌词") {
        Toggle("锁定桌面歌词", style.desktopBarLocked) {
            app.change(app.style.value.copy(desktopBarLocked = it))
        }
        Caption(when {
            style.desktopBarLocked && style.desktopBarDoubleTapUnlock ->
                "已锁定无边框防误拖，双击歌词条即可直接解锁，也可在通知栏或此处解锁。"
            style.desktopBarLocked ->
                "已开启硬件点击穿透。可在这里或通知栏解锁，暂停后的显示时长在下方设置。"
            else ->
                "按住歌词条背景上下拖动即可调整位置。锁定后只保留歌词，方便操作下方应用。"
        })
        Toggle("双击歌词解除锁定", style.desktopBarDoubleTapUnlock) {
            app.change(app.style.value.copy(desktopBarDoubleTapUnlock = it))
        }
        Caption("锁定后保持无边框防误拖，双击歌词条即可直接解锁；玩全屏游戏需要歌词区彻底穿透点击时可关闭此项，改为通知栏解锁。")
        Toggle("双行显示", style.desktopBarDualLine) {
            app.change(app.style.value.copy(desktopBarDualLine = it))
        }
        Text("桌面歌词词显", color = Ivory, fontSize = 14.sp)
        Choices(listOf("双语", "仅原文", "仅译文"), style.desktopBarDisplay.ordinal) {
            app.change(app.style.value.copy(desktopBarDisplay = Display.entries[it]))
        }
        Caption("独立于 3D 艺术提词与灵动岛。双语无译文时自动预览下一句。")
        Adjust("桌面歌词字号", style.desktopBarFontSp, 14, 34, "sp") {
            app.change(app.style.value.copy(desktopBarFontSp = it))
        }
        Text("切句转场风格", color = Ivory, fontSize = 14.sp)
        Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
            for (pair in DesktopBarMotionStyle.entries.chunked(2)) {
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    for (item in pair) {
                        MotionStyleChip(
                            label = item.label,
                            hint = item.hint,
                            selected = style.desktopBarMotion == item,
                            modifier = Modifier.weight(1f)
                        ) {
                            app.change(app.style.value.copy(desktopBarMotion = item))
                        }
                    }
                    if (pair.size == 1) Spacer(Modifier.weight(1f))
                }
            }
        }
        Text("当前句高亮色", color = Ivory, fontSize = 14.sp)
        OverlayColorChoices(style.desktopBarHighlightColor) {
            app.change(app.style.value.copy(desktopBarHighlightColor = it))
        }
    }
}

@Composable
private fun DynamicIslandSettings(app: LimbusApp, style: LyricStyle) {
    Glass("灵动岛歌词") {
        Toggle("贴顶刘海样式", style.islandNotchStyle) {
            app.change(app.style.value.copy(islandNotchStyle = it))
        }
        Caption("关闭后使用悬浮胶囊。短句保持设定宽度，长句自动平滑延展。")
        Toggle("锁定穿透", style.islandLocked) {
            app.change(app.style.value.copy(islandLocked = it))
        }
        Caption(if (style.islandLocked) "已锁定，点击可以穿透灵动岛。可在这里或通知栏解锁。"
            else "轻触灵动岛即可展开播放控制。点按其他区域或等待 4.5 秒会自动收起。")
        Text("灵动岛词显", color = Ivory, fontSize = 14.sp)
        Choices(listOf("双语", "仅原文", "仅译文"), style.islandDisplay.ordinal) {
            val next = Display.entries[it]
            app.change(app.style.value.copy(islandDisplay = next, islandDualLine = next == Display.BOTH))
        }
        Caption("独立于 3D 艺术提词与桌面歌词。仅译文模式无译文时保留原文。")
        Adjust("灵动岛宽度", style.islandWidthDp.coerceIn(180, 420), 180, 420, "dp") {
            app.change(app.style.value.copy(islandWidthDp = it))
        }
        val autoMain = DynamicIslandLayout.mainFontSp(style.islandFontSp)
        val autoSub = DynamicIslandLayout.subFontSp(style.islandFontSp)
        val autoSingleHeightDp = DynamicIslandLayout.compactHeightDp(autoMain, autoSub, false, 0)
            .roundToInt().coerceIn(DynamicIslandLayout.MIN_HEIGHT_DP, DynamicIslandLayout.MAX_HEIGHT_DP)
        val autoDualHeightDp = DynamicIslandLayout.compactHeightDp(autoMain, autoSub, true, 0)
            .roundToInt().coerceIn(DynamicIslandLayout.MIN_HEIGHT_DP, DynamicIslandLayout.MAX_HEIGHT_DP)
        val defaultAutoHeightDp = ((if (style.islandDisplay == Display.BOTH) autoDualHeightDp else autoSingleHeightDp) / 2 * 2)
            .coerceIn(DynamicIslandLayout.MIN_HEIGHT_DP, DynamicIslandLayout.MAX_HEIGHT_DP)
        Toggle("自定义灵动岛高度", style.islandHeightDp > 0) { enabled ->
            val nextHeight = if (enabled) defaultAutoHeightDp else 0
            app.change(app.style.value.copy(islandHeightDp = nextHeight))
        }
        if (style.islandHeightDp > 0) {
            var draftHeight by remember(style.islandHeightDp) {
                mutableFloatStateOf(style.islandHeightDp.coerceIn(32, 110).toFloat())
            }
            val snappedDraft = ((draftHeight / 2f).roundToInt() * 2).coerceIn(32, 110)
            Column {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text("灵动岛高度", Modifier.weight(1f), color = Ivory, fontSize = 14.sp)
                    BadgeText("$snappedDraft dp", Rose)
                }
                Slider(
                    value = draftHeight,
                    onValueChange = { raw ->
                        draftHeight = ((raw / 2f).roundToInt() * 2).coerceIn(32, 110).toFloat()
                    },
                    onValueChangeFinished = {
                        val target = ((draftHeight / 2f).roundToInt() * 2).coerceIn(32, 110)
                        if (target != app.style.value.islandHeightDp) {
                            app.change(app.style.value.copy(islandHeightDp = target))
                        }
                    },
                    valueRange = 32f..110f
                )
            }
        } else {
            Caption("当前自动高度：单行约 $autoSingleHeightDp dp / 双行约 $autoDualHeightDp dp；开启自定义后从当前实际高度起步。")
        }
        Adjust("灵动岛字号", style.islandFontSp.coerceIn(12, 22), 12, 22, "sp") {
            app.change(app.style.value.copy(islandFontSp = it))
        }
        Text("切句转场风格", color = Ivory, fontSize = 14.sp)
        Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
            for (pair in IslandMotionStyle.entries.chunked(2)) {
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    for (item in pair) {
                        MotionStyleChip(
                            label = item.label,
                            hint = item.hint,
                            selected = style.islandMotion == item,
                            modifier = Modifier.weight(1f)
                        ) {
                            app.change(app.style.value.copy(islandMotion = item))
                        }
                    }
                    if (pair.size == 1) Spacer(Modifier.weight(1f))
                }
            }
        }
        Adjust("水平偏移", style.islandOffsetXDp, -120, 120, "dp") {
            app.change(app.style.value.copy(islandOffsetXDp = it))
        }
        Adjust("顶部边距", style.islandOffsetYDp, 0, 96, "dp") {
            app.change(app.style.value.copy(islandOffsetYDp = it))
        }
        TextButton(onClick = {
            app.change(app.style.value.copy(islandOffsetXDp = 0, islandOffsetYDp = 0))
        }) { Text("居中复位") }
        Text("灵动岛强调色", color = Ivory, fontSize = 14.sp)
        OverlayColorChoices(style.islandAccentColor, island = true) {
            app.change(app.style.value.copy(islandAccentColor = it))
        }
    }
}

@Composable
private fun OverlayColorChoices(selected: Int, island: Boolean = false, onSelect: (Int) -> Unit) {
    val colors = remember(island) {
        listOf("珊瑚红" to 0xFFEF6B6B, "玫瑰粉" to 0xFFE3A7B3,
            if (island) "亮蓝" to 0xFF29A8F5 else "晴空蓝" to 0xFF7CC8FF,
            "琥珀金" to 0xFFFFC486, "纯白" to 0xFFFFFFFF)
    }
    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceEvenly) {
        colors.forEach { (name, argb) ->
            val active = selected == argb.toInt()
            Box(Modifier.size(44.dp).clip(CircleShape)
                .semantics { contentDescription = name }
                .selectable(active, role = Role.RadioButton) { onSelect(argb.toInt()) }
                .padding(3.dp).border(2.dp, if (active) Color.White else Color.Transparent, CircleShape)
                .padding(5.dp).background(Color(argb), CircleShape), contentAlignment = Alignment.Center) {
                if (active) Icon(Icons.Rounded.Check, null, tint = Color(0xFF21181E), modifier = Modifier.size(19.dp))
            }
        }
    }
}

@Composable
private fun PauseHideSettings(app: LimbusApp, style: LyricStyle) {
    Glass("暂停自动隐藏") {
        Toggle("暂停超时自动隐藏悬浮窗", style.pauseHideEnabled) {
            app.change(app.style.value.copy(pauseHideEnabled = it))
        }
        if (style.pauseHideEnabled) {
            val presets = remember { listOf(0, 5, 15, 30, 45) }
            val seconds = style.pauseHideTimeoutSec
            Adjust("暂停后等待", seconds, 0, 300, if (seconds == 0) "秒（暂停即消失）" else "秒") {
                app.change(app.style.value.copy(pauseHideTimeoutSec = it))
            }
            Choices(presets.map { "${it}秒" }, presets.indexOf(seconds)) {
                app.change(app.style.value.copy(pauseHideTimeoutSec = presets[it]))
            }
            Caption("三种形态共用此设置。恢复播放时，歌词会自动重新显示。")
        } else {
            Caption("暂停时保留当前画面，恢复播放后继续同步。")
        }
    }
}

@Composable
private fun LyricTuning(app: LimbusApp, songKey: String, title: String, enabled: Boolean) {
    val offsets by app.offsets.collectAsState()
    val style by app.style.collectAsState()
    val current by app.activeLyrics.collectAsState()
    val revision by app.customChanged.collectAsState()
    val lyric = current.second.takeIf { enabled && current.first == songKey }
    val busy = lyric == null || lyric.loading
    var editor by remember { mutableStateOf<EditSession?>(null) }
    var choose by remember(songKey) { mutableStateOf(false) }
    var custom by remember(songKey) { mutableStateOf<Boolean?>(null) }
    LaunchedEffect(songKey, enabled, revision) {
        custom = if (enabled) app.repository.hasCustom(songKey) else null
    }
    val ms = if (enabled) offsets[songKey] ?: 0 else 0
    val value = (if (ms > 0) "+" else "") + ms + " ms"
    Glass("歌词微调") {
        BadgeText(when {
            !enabled -> "等待歌曲"
            ms == 0 -> "标准同步"
            else -> "时间偏移：$value"
        }, if (ms == 0) Mint else Rose)
        Caption(if (!enabled) "启动悬浮提词并播放歌曲后可微调。演示歌词不会被修改。"
            else "歌词慢了点「+」，快了点「−」。每首歌单独记住，单位为毫秒。")
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(5.dp)) {
            for (delta in listOf(-500, -100, 0, 100, 500)) {
                val caption = when {
                    delta > 0 -> "+$delta"
                    delta == 0 -> "归零"
                    else -> delta.toString()
                }
                val available = when {
                    delta < 0 -> ms > -10000
                    delta > 0 -> ms < 10000
                    else -> ms != 0
                }
                Button(
                    onClick = {
                        if (delta == 0) app.resetOffset(songKey) else app.adjustOffset(songKey, delta)
                    },
                    enabled = enabled && available, modifier = Modifier.weight(1f),
                    shape = RoundedCornerShape(11.dp), contentPadding = PaddingValues(horizontal = 1.dp),
                    colors = ButtonDefaults.buttonColors(
                        containerColor = if (delta == 0) Color(0xFF514450) else Color(0xFF65414F),
                        contentColor = Ivory)
                ) { Text(caption, fontSize = 13.sp, maxLines = 1) }
            }
        }
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedButton(onClick = {
                editor = EditSession(songKey, title, LyricParser.format(lyric?.lines.orEmpty()), custom == true)
            }, enabled = !busy && custom != null, modifier = Modifier.weight(1f),
                contentPadding = PaddingValues(horizontal = 6.dp)) { Text("编辑当前歌词") }
            OutlinedButton(onClick = {
                if (style.mixedSource) app.skipNextSource.value++ else choose = true
            }, enabled = !busy, modifier = Modifier.weight(1f),
                contentPadding = PaddingValues(horizontal = 6.dp)) { Text("换个词源") }
        }
        if (enabled && custom == true) {
            Caption("换源只临时查看在线版。下次播放仍使用手动版，可在编辑窗口恢复在线搜词。")
        }
    }
    if (choose && enabled) {
        AlertDialog(
            onDismissRequest = { choose = false },
            title = { Text("换个词源") },
            text = {
                Column {
                    Caption("当前为单源模式。选中后仅从该词源搜索，其他歌曲也会使用这个选择。")
                    LyricSource.entries.forEach { source ->
                        TextButton(
                            enabled = source != style.primarySource,
                            modifier = Modifier.fillMaxWidth(),
                            onClick = {
                                choose = false
                                app.change(app.style.value.copy(primarySource = source))
                                app.skipNextSource.value++
                            }
                        ) { Text(source.label + if (source == style.primarySource) " · 当前" else "") }
                    }
                }
            },
            confirmButton = { TextButton(onClick = { choose = false }) { Text("取消") } }
        )
    }
    editor?.let { session ->
        LyricEditor(app, session) { editor = null }
    }
}

@Composable
private fun PermissionRow(label: String, ok: Boolean, open: () -> Unit) {
    Row(Modifier.fillMaxWidth().clickable(onClick = open).heightIn(min = 44.dp),
        verticalAlignment = Alignment.CenterVertically) {
        Box(Modifier.size(8.dp).background(if (ok) Mint else Ember, CircleShape))
        Spacer(Modifier.width(11.dp))
        Text(label, Modifier.weight(1f), fontSize = 15.sp, color = Ivory)
        Text(if (ok) "已开启" else "去设置", color = if (ok) Mint else Ember, fontSize = 13.sp)
        Icon(Icons.Rounded.ChevronRight, null, tint = Mist, modifier = Modifier.size(19.dp))
    }
}
