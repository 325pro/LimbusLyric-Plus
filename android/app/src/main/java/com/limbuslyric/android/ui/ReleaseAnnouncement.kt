package com.limbuslyric.android.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import com.limbuslyric.android.community.CommunityPluginState
import com.limbuslyric.android.update.ReleaseEntry
import java.util.Locale

internal data class AnnouncementHighlight(
    val tag: String,
    val title: String,
    val detail: String
)

internal data class VersionAnnouncement(
    val version: String,
    val badge: String,
    val title: String,
    val subtitle: String,
    val highlights: List<AnnouncementHighlight>
)

private val releaseAnnouncementRegistry: Map<String, VersionAnnouncement> = mapOf(
    "1.6.1" to VersionAnnouncement(
        version = "1.6.1",
        badge = "v1.6.1 重磅更新公告",
        title = "巴士乐友广场插件全新升级！",
        subtitle = "更轻巧的插件体验、更顺手的推歌与听歌闭环，以及与主界面一致的主题视觉。",
        highlights = listOf(
            AnnouncementHighlight(
                tag = "零打扰",
                title = "可选纯插件 · 零打扰",
                detail = "巴士乐友广场为完全可选的独立插件，未安装时不发起任何额外联网请求，不影响正常悬浮提词与日常听歌。"
            ),
            AnnouncementHighlight(
                tag = "推歌升级",
                title = "三大推荐源 + 自动读专辑封面",
                detail = "推荐源聚焦网易云音乐、QQ音乐、酷狗音乐；打开「发布推歌」时自动读取当前正在听的歌曲与专辑封面，仅未检测到时才需手动上传。"
            ),
            AnnouncementHighlight(
                tag = "丝滑互动",
                title = "卡片内联展开评论",
                detail = "点击推歌卡片下方的评论按钮即可在原地展开全部留言与回复，边刷歌单边交流更顺畅。"
            ),
            AnnouncementHighlight(
                tag = "一键直达",
                title = "当前活跃播放器原生一键收听",
                detail = "一键收听优先联动你当前正在使用的音乐 App，通过原生播放或精准搜索直达歌曲。"
            ),
            AnnouncementHighlight(
                tag = "视觉焕新",
                title = "主题色板深度一致与经典桌面歌词模式",
                detail = "乐友广场实时同步提词器主题配色，同时支持 3D 艺术提词与经典桌面歌词双形态自由切换。"
            )
        )
    )
)

internal fun resolveReleaseAnnouncement(
    version: String,
    changelog: List<ReleaseEntry>
): VersionAnnouncement {
    val cleanVersion = version.trim().removePrefix("v").ifBlank { "新版" }
    releaseAnnouncementRegistry[cleanVersion]?.let { return it }

    val matched = changelog.firstOrNull {
        it.version.trim().removePrefix("v") == cleanVersion
    } ?: changelog.firstOrNull()

    if (matched != null && matched.notes.isNotEmpty()) {
        val subtitle = if (matched.date.isNotBlank()) {
            "发布于 ${matched.date} · 感谢持续使用 LimbusLyric 巴士提词器"
        } else {
            "感谢更新至最新版本，以下是本次版本的核心改动"
        }
        return VersionAnnouncement(
            version = cleanVersion,
            badge = "v$cleanVersion 重磅更新公告",
            title = matched.title.ifBlank { "LimbusLyric v$cleanVersion 全新上线" },
            subtitle = subtitle,
            highlights = matched.notes.mapIndexed { index, note ->
                AnnouncementHighlight(
                    tag = String.format(Locale.US, "亮点 %02d", index + 1),
                    title = note,
                    detail = ""
                )
            }
        )
    }

    return VersionAnnouncement(
        version = cleanVersion,
        badge = "v$cleanVersion 重磅更新公告",
        title = "欢迎更新至 LimbusLyric v$cleanVersion",
        subtitle = "已为你带来体验优化与细节打磨，可随时前往「支持」页查看完整更新目录。",
        highlights = listOf(
            AnnouncementHighlight(
                tag = "插件可选",
                title = "巴士乐友广场随时可选体验",
                detail = "未安装时零额外网络开销；一键安装后即可体验推歌分享、周/月榜头衔与原生一键收听。"
            ),
            AnnouncementHighlight(
                tag = "持续进化",
                title = "更多细节请查看版本更新目录",
                detail = "联网后「支持」页将自动拉取官网最新更新日志与同签名覆盖更新通道。"
            )
        )
    )
}

@Composable
internal fun ReleaseAnnouncementDialog(
    version: String,
    changelog: List<ReleaseEntry>,
    community: CommunityPluginState,
    initialSuppressed: Boolean,
    onDismiss: (suppressFuture: Boolean) -> Unit,
    onOpenOrInstallCommunity: (suppressFuture: Boolean) -> Unit
) {
    val announcement = remember(version, changelog) {
        resolveReleaseAnnouncement(version, changelog)
    }
    var optOut by remember(version, initialSuppressed) {
        mutableStateOf(initialSuppressed)
    }
    val colors = MaterialTheme.colorScheme
    val shape = RoundedCornerShape(22.dp)

    Dialog(
        onDismissRequest = { onDismiss(optOut) },
        properties = DialogProperties(usePlatformDefaultWidth = false)
    ) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 20.dp, vertical = 24.dp)
                .widthIn(max = 460.dp)
                .clip(shape)
                .background(
                    Brush.verticalGradient(
                        listOf(
                            colors.primaryContainer.copy(alpha = 0.96f),
                            colors.surface.copy(alpha = 0.98f),
                            colors.background.copy(alpha = 0.99f)
                        )
                    )
                )
                .border(1.5.dp, Rose.copy(alpha = 0.55f), shape)
                .padding(horizontal = 18.dp, vertical = 18.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp)
        ) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.SpaceBetween
            ) {
                BadgeText(announcement.badge, Rose)
                Box(
                    modifier = Modifier
                        .size(32.dp)
                        .clip(CircleShape)
                        .background(Color(0x22FFFFFF))
                        .clickable { onDismiss(optOut) },
                    contentAlignment = Alignment.Center
                ) {
                    Icon(
                        Icons.Rounded.Close,
                        contentDescription = "关闭公告",
                        tint = Mist,
                        modifier = Modifier.size(18.dp)
                    )
                }
            }

            Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Text(
                    text = announcement.title,
                    color = Ivory,
                    fontSize = 20.sp,
                    fontWeight = FontWeight.Bold,
                    lineHeight = 27.sp
                )
                Caption(announcement.subtitle)
            }

            HorizontalDivider(color = Color(0x26FFFFFF))

            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .heightIn(max = 310.dp)
                    .verticalScroll(rememberScrollState()),
                verticalArrangement = Arrangement.spacedBy(9.dp)
            ) {
                announcement.highlights.forEach { item ->
                    val itemShape = RoundedCornerShape(14.dp)
                    Column(
                        modifier = Modifier
                            .fillMaxWidth()
                            .clip(itemShape)
                            .background(Color(0x520C0B10))
                            .border(1.dp, Color(0x19FFFFFF), itemShape)
                            .padding(horizontal = 13.dp, vertical = 11.dp),
                        verticalArrangement = Arrangement.spacedBy(4.dp)
                    ) {
                        Row(
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.spacedBy(8.dp)
                        ) {
                            Text(
                                text = item.tag,
                                color = Rose,
                                fontSize = 11.sp,
                                fontWeight = FontWeight.SemiBold,
                                modifier = Modifier
                                    .background(Rose.copy(alpha = 0.14f), CircleShape)
                                    .padding(horizontal = 8.dp, vertical = 2.dp)
                            )
                            Text(
                                text = item.title,
                                color = Ivory,
                                fontSize = 14.sp,
                                fontWeight = FontWeight.SemiBold,
                                lineHeight = 20.sp,
                                modifier = Modifier.weight(1f)
                            )
                        }
                        if (item.detail.isNotBlank()) {
                            Text(
                                text = item.detail,
                                color = Mist,
                                fontSize = 12.5.sp,
                                lineHeight = 19.sp
                            )
                        }
                    }
                }
            }

            Button(
                onClick = { onOpenOrInstallCommunity(optOut) },
                enabled = !community.busy,
                modifier = Modifier
                    .fillMaxWidth()
                    .heightIn(min = 48.dp),
                shape = RoundedCornerShape(14.dp),
                colors = ButtonDefaults.buttonColors(
                    containerColor = Rose,
                    contentColor = colors.onPrimary
                )
            ) {
                Text(
                    text = when {
                        community.busy -> "正在准备乐友广场…"
                        community.installed -> "✦ 立即进入巴士乐友广场"
                        else -> "✦ 一键安装并体验乐友广场"
                    },
                    fontSize = 14.5.sp,
                    fontWeight = FontWeight.Bold
                )
            }

            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .clip(RoundedCornerShape(12.dp))
                    .clickable { optOut = !optOut }
                    .padding(horizontal = 2.dp, vertical = 2.dp),
                verticalAlignment = Alignment.CenterVertically
            ) {
                Checkbox(
                    checked = optOut,
                    onCheckedChange = { optOut = it },
                    colors = CheckboxDefaults.colors(
                        checkedColor = Rose,
                        checkmarkColor = colors.onPrimary,
                        uncheckedColor = Mist
                    )
                )
                Text(
                    text = "以后不再接收版本更新公告",
                    color = Ivory,
                    fontSize = 13.5.sp
                )
            }

            FilledTonalButton(
                onClick = { onDismiss(optOut) },
                modifier = Modifier
                    .fillMaxWidth()
                    .heightIn(min = 46.dp),
                shape = RoundedCornerShape(14.dp)
            ) {
                Text("我知道了", fontSize = 14.5.sp, fontWeight = FontWeight.SemiBold)
            }
        }
    }
}
