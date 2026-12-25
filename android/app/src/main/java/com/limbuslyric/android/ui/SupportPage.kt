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
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.ChevronRight
import androidx.compose.material.icons.rounded.SystemUpdateAlt
import androidx.compose.material3.*
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.limbuslyric.android.AnnouncementPrefs
import com.limbuslyric.android.community.CommunityPluginManager
import com.limbuslyric.android.community.CommunityPluginState
import com.limbuslyric.android.update.AppUpdater
import com.limbuslyric.android.update.RELEASE_PAGE_URL
import com.limbuslyric.android.update.ReleaseEntry
import com.limbuslyric.android.update.UpdateState
import kotlin.math.roundToInt

private val builtInLog = listOf(
    ReleaseEntry("1.7.0", "2026-12-25", "无限歌词 · 灵动岛与三种形态的暂停设置", listOf(
        "巴士提词器更名为无限歌词（WuxianLyric），原有设置与更新通道保留。",
        "新增灵动岛歌词，自动对齐屏幕挖孔。轻触展开可看封面、歌词与进度，也能暂停或切歌。支持锁定穿透、译文、宽度、位置与强调色调整。",
        "3D 艺术提词、经典桌面歌词和灵动岛共用暂停自动隐藏设置。默认 45 秒，可选 0–300 秒，0 秒暂停即消失，也可关闭自动隐藏。")),
    ReleaseEntry("1.6.3", "2026-12-24", "弹幕式歌词显示区域调节与一键带日志反馈", listOf(
        "3D 艺术提词新增弹幕式「显示区域」调节：支持 1/4 屏、半屏、3/4 屏、全屏快捷切换与 20%–100% 滑块，支持顶部/居中/底部锚点与自定义上下左右范围，拖动时在手机缩略图和悬浮屏幕上同步实时亮框预览。",
        "新增应用内一键反馈至官网功能：自动扫描设备型号、悬浮窗与权限体检及活跃播放器状态，默认附带今日脱敏排障日志（支持发送前预览、复制与文件分享），免开浏览器一键直达开发者反馈箱。")),
    ReleaseEntry("1.6.2", "2026-12-24", "全套入场/退场动效移植与经典桌面歌词丝滑转场", listOf(
        "3D 艺术提词完整移植电脑端 8 种入场（智能平滑、柔和淡入、打字机、轻轻上浮、侧滑淡入、轻弹入场、整句齐出、随机入场）与 10 种退场（整行淡出、逐字消失、从左到右、从右到左、快速收缩、轻跃下坠、柔和下沉、渐进失焦、直接消失、随机退场），并支持专属退场风味强度调节。",
        "重做经典桌面歌词转场引擎，告别硬切，新增丝滑上推接力、打字机、轻弹跃动、侧滑切换、柔光淡入与随机风格 6 种转场，消除描边发灰与暂停闪跳。",
        "延续无限乐友广场插件 v1.3.0 全部升级体验。")),
    ReleaseEntry("1.6.1", "2026-12-24", "无限乐友广场全新升级与版本公告", listOf(
        "发布推歌聚焦网易云、QQ 音乐、酷狗三大推荐源，并自动读取当前正在播放的歌曲与专辑封面。",
        "首页新增醒目「无限乐友广场」入口卡片，未安装时零联网打扰，一键安装后自动直达广场。",
        "新增每版本更新公告弹窗与退订开关，随时可在支持页重新回顾版本亮点。")),
    ReleaseEntry("1.6.0", "2026-12-22", "主题色板深度一致、内联评论与原生一键收听", listOf(
        "乐友广场实时同步提词器主题配色，推歌卡片支持原地内联展开与发表评论。",
        "一键收听优先联动当前活跃音乐播放器原生播放或搜索，并支持歌曲封面裁切上传。")),
    ReleaseEntry("1.5.0", "2026-12-19", "经典桌面歌词模式与自定义背景", listOf(
        "新增经典桌面歌词悬浮形态，支持双行显示、点击穿透锁定与上下拖动定位。",
        "新增多套内置主题、自定义背景图与可选无限乐友广场扩展插件。")),
    ReleaseEntry("1.3.0", "2026-12-15", "在线更新与支持中心", listOf(
        "启动时自动检查新版，按本机签名选择对应的覆盖更新包。",
        "新增支持页，可查看历史更新、打开官网或分享下载链接。")),
    ReleaseEntry("1.2.0", "", "混合词源与歌词微调", listOf(
        "网易云、QQ 音乐、酷狗和 LRCLIB 可自由排序，也可固定单一词源。",
        "支持按歌调整时间、编辑双语 LRC 和切换词源。")),
    ReleaseEntry("1.1.0", "", "立体透视与逐字出场", listOf(
        "新增随机倾角、空间透视和逐字出场节奏，优化长句换行。",
        "暂停或停止时清空歌词，真实音乐播放时退出演示。")),
    ReleaseEntry("1.0.0", "", "全屏悬浮提词", listOf(
        "跟随播放器显示双语歌词，点击穿透，不打断其他应用。",
        "提供三层字号、自定义字体、随机配色和屏幕演示。"))
)

@Composable
internal fun UpdateBanner(state: UpdateState, onClick: () -> Unit) {
    val shape = RoundedCornerShape(16.dp)
    Row(Modifier.fillMaxWidth().clip(shape).background(Brush.horizontalGradient(
        listOf(Color(0xD16A3F4B), Color(0xB72B202C)))).border(1.dp, Rose.copy(alpha = 0.36f), shape)
        .clickable(onClick = onClick).padding(horizontal = 15.dp, vertical = 13.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
        Icon(Icons.Rounded.SystemUpdateAlt, null, tint = Rose)
        Column(Modifier.weight(1f)) {
            Text("发现新版本 v" + state.manifest?.latestVersion.orEmpty(), color = Ivory,
                fontWeight = FontWeight.SemiBold)
            Caption(when {
                state.downloading -> "正在获取新版 · " + (state.progress * 100).roundToInt() + "%"
                state.downloadedFile != null -> "更新包已就绪，前往安装"
                else -> "查看更新内容与安装方式"
            })
        }
        Icon(Icons.Rounded.ChevronRight, "前往支持页", tint = Rose)
    }
}

@Composable
internal fun SupportPage(
    updater: AppUpdater,
    state: UpdateState,
    plugins: CommunityPluginManager,
    community: CommunityPluginState,
    announcementPrefs: AnnouncementPrefs,
    onSetSuppressAnnouncements: (Boolean) -> Unit,
    onOpenAnnouncement: () -> Unit,
    onLaunchOrInstallCommunity: () -> Unit,
    onOpenFeedback: () -> Unit,
    onOpenLogViewer: () -> Unit
) {
    val context = LocalContext.current
    val openPage: () -> Unit = {
        runCatching { context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(RELEASE_PAGE_URL))) }
            .onFailure { Toast.makeText(context, "无法打开浏览器，请复制链接后访问", Toast.LENGTH_SHORT).show() }
    }
    val entries = state.manifest?.changelog.orEmpty()
    VersionCard(
        updater = updater,
        state = state,
        openPage = openPage,
        announcementPrefs = announcementPrefs,
        onSetSuppressAnnouncements = onSetSuppressAnnouncements,
        onOpenAnnouncement = onOpenAnnouncement
    )
    FeedbackSupportCard(
        onOpenFeedback = onOpenFeedback,
        onOpenLogViewer = onOpenLogViewer
    )
    Glass("扩展插件 · 无限乐友广场（可选）", highlight = true) {
        if (community.installed) {
            BadgeText("已安装 v" + community.version, Rose)
            Caption("推歌分享 · 自动读封面 · 周/月榜头衔 · 原生一键收听")
            Button(
                onClick = onLaunchOrInstallCommunity,
                enabled = !community.busy,
                modifier = Modifier.fillMaxWidth().heightIn(min = 50.dp),
                shape = RoundedCornerShape(15.dp),
                colors = ButtonDefaults.buttonColors(
                    containerColor = Rose,
                    contentColor = MaterialTheme.colorScheme.onPrimary
                )
            ) {
                Text(
                    if (community.busy) "正在准备乐友广场…" else "✦ 立即进入无限乐友广场",
                    fontSize = 15.sp,
                    fontWeight = FontWeight.Bold
                )
            }
            Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                OutlinedButton(onClick = plugins::installOrUpdate, enabled = !community.busy,
                    modifier = Modifier.weight(1f)) { Text("检查更新") }
                OutlinedButton(onClick = plugins::uninstall, enabled = !community.busy,
                    modifier = Modifier.weight(1f)) { Text("卸载插件") }
            }
            Caption("卸载会清除本机的广场登录状态，保留账号和已发布的内容。")
        } else {
            Caption("未安装 · 零联网打扰，不影响正常听歌与悬浮提词")
            Caption("与乐友分享歌曲、自动读取当前歌曲封面、参与内联评论和周/月榜单。")
            Button(
                onClick = onLaunchOrInstallCommunity,
                enabled = !community.busy,
                modifier = Modifier.fillMaxWidth().heightIn(min = 50.dp),
                shape = RoundedCornerShape(15.dp),
                colors = ButtonDefaults.buttonColors(
                    containerColor = Rose,
                    contentColor = MaterialTheme.colorScheme.onPrimary
                )
            ) {
                Text(
                    if (community.busy) "正在安装乐友广场…" else "✦ 免费安装并进入乐友广场",
                    fontSize = 15.sp,
                    fontWeight = FontWeight.Bold
                )
            }
        }
        if (community.busy) LinearProgressIndicator(modifier = Modifier.fillMaxWidth(), color = Rose)
        if (community.message.isNotBlank()) Caption(community.message)
    }
    Glass("官网发布页与分享") {
        Text(RELEASE_PAGE_URL, color = Rose, fontWeight = FontWeight.Medium)
        Caption("分享网页链接，让朋友在浏览器里直接下载，避免聊天软件把文件名改成 .apk.1。")
        FilledTonalButton(onClick = openPage, modifier = Modifier.fillMaxWidth().heightIn(min = 48.dp)) {
            Text("浏览器打开官网发布页")
        }
        OutlinedButton(onClick = {
            val clipboard = context.getSystemService(ClipboardManager::class.java)
            if (clipboard != null) {
                clipboard.setPrimaryClip(ClipData.newPlainText("无限歌词官网", RELEASE_PAGE_URL))
                Toast.makeText(context, "下载页链接已复制", Toast.LENGTH_SHORT).show()
            }
        }, modifier = Modifier.fillMaxWidth().heightIn(min = 48.dp)) { Text("复制下载页链接") }
    }
    Glass("版本更新目录") {
        if (entries.isEmpty()) Caption("内置版本记录 · 联网后自动获取最新目录")
        val log = entries.ifEmpty { builtInLog }
        log.forEachIndexed { index, entry ->
            ReleaseCard(entry, index == 0)
        }
    }
    Glass("使用小贴士") {
        Tip("01   权限体检", "开启悬浮窗和通知使用权，再允许显示通知，方便从通知栏一键停止提词。")
        Tip("02   锁屏后保持同步", "在最近任务中锁定无限歌词，并在系统电池管理中允许后台运行。")
        Tip("03   更新保留原有权限", "选择应用内同签名覆盖更新，无需卸载旧版，通常也无需重新授权悬浮窗和通知使用权。")
    }
}

@Composable
private fun VersionCard(
    updater: AppUpdater,
    state: UpdateState,
    openPage: () -> Unit,
    announcementPrefs: AnnouncementPrefs,
    onSetSuppressAnnouncements: (Boolean) -> Unit,
    onOpenAnnouncement: () -> Unit
) {
    val manifest = state.manifest
    val selected = state.selectedPackage
    Glass("版本与在线更新", highlight = true) {
        Text("v" + state.currentVersion + "  (Build " + state.currentVersionCode + ")",
            fontSize = 23.sp, fontWeight = FontWeight.Bold, color = Ivory)
        BadgeText(state.channelLabel, Rose)
        Caption("安装完成后会自动删除更新包，释放手机存储空间。")
        HorizontalDivider(color = Color(0x28FFFFFF))
        if (state.availableUpdate && manifest != null) {
            Text("新版 v" + manifest.latestVersion, color = Rose, fontSize = 19.sp,
                fontWeight = FontWeight.SemiBold)
            val entry = manifest.changelog.firstOrNull { it.version == manifest.latestVersion }
            val date = manifest.releasedAt.ifBlank { entry?.date.orEmpty() }
            if (date.isNotBlank()) Caption("发布于 $date")
            if (entry != null) {
                if (entry.title.isNotBlank()) Text(entry.title, color = Ivory, fontWeight = FontWeight.Medium)
                entry.notes.forEach { Caption("·  $it") }
            }
            when {
                selected?.signatureMatched != true -> {
                    Caption(if (selected == null) "暂未提供有效安装包，请到官网查看。"
                        else "没有与本机签名匹配的更新包。请前往官网核对版本，先不要卸载当前应用。")
                    Button(onClick = openPage, modifier = Modifier.fillMaxWidth()) { Text("前往官网查看") }
                }
                state.downloading -> {
                    if (state.progress >= 1f) {
                        Caption("下载完成 · 100%　正在校验安装包")
                        LinearProgressIndicator(modifier = Modifier.fillMaxWidth(), color = Rose)
                    } else if (state.progress == 0f && selected.sizeBytes == 0L) {
                        Caption("正在下载更新包…")
                        LinearProgressIndicator(modifier = Modifier.fillMaxWidth(), color = Rose)
                    } else {
                        Caption("正在下载 · " + (state.progress * 100).roundToInt() + "%")
                        LinearProgressIndicator(progress = { state.progress }, modifier = Modifier.fillMaxWidth(),
                            color = Rose, trackColor = Color(0x40E3A7B3))
                    }
                }
                else -> {
                    if (state.downloadedFile != null) Caption("安装包已就绪，可继续系统安装。")
                    Button(onClick = updater::downloadAndInstall, enabled = !state.checking,
                        modifier = Modifier.fillMaxWidth().heightIn(min = 52.dp), shape = RoundedCornerShape(15.dp),
                        colors = ButtonDefaults.buttonColors(containerColor = Rose, contentColor = Color(0xFF301C23))) {
                        Text(if (state.downloadedFile != null) "立即安装已下载的新版"
                            else "立即下载并安装 v" + manifest.latestVersion, fontWeight = FontWeight.Bold)
                    }
                }
            }
        } else if (!state.checking && state.errorMessage == null) {
            Caption(if (state.lastCheckedAt > 0L) "当前已是最新版本" else "联网后即可检查新版本")
        }
        state.errorMessage?.let { Text(it, color = Color(0xFFFFC486), fontSize = 14.sp) }
        if (state.checking) {
            Caption("正在检查新版本…")
            LinearProgressIndicator(modifier = Modifier.fillMaxWidth(), color = Rose)
        } else if (!state.downloading) {
            OutlinedButton(onClick = updater::checkForUpdates, modifier = Modifier.fillMaxWidth()) {
                Text("立即检查更新")
            }
        }
        HorizontalDivider(color = Color(0x22FFFFFF))
        Toggle("每次更新后弹出版本公告", !announcementPrefs.suppressAnnouncements) {
            onSetSuppressAnnouncements(!it)
        }
        OutlinedButton(onClick = onOpenAnnouncement, modifier = Modifier.fillMaxWidth()) {
            Text("查看 v${state.currentVersion} 更新公告")
        }
    }
}

@Composable
private fun ReleaseCard(entry: ReleaseEntry, latest: Boolean) {
    val tint = if (latest) Rose else Mist
    Column(Modifier.fillMaxWidth().background(Color(0x480C0B10), RoundedCornerShape(14.dp)).padding(13.dp),
        verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Box(Modifier.size(7.dp).background(tint, CircleShape))
            Text("v" + entry.version, Modifier.weight(1f), color = tint, fontWeight = FontWeight.SemiBold)
            if (entry.date.isNotBlank()) Caption(entry.date)
        }
        if (entry.title.isNotBlank()) Text(entry.title, color = Ivory, fontWeight = FontWeight.Medium)
        entry.notes.forEach { Caption("·  $it") }
    }
}

@Composable
private fun Tip(title: String, text: String) {
    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Text(title, color = Rose, fontWeight = FontWeight.Medium)
        Caption(text)
    }
}
