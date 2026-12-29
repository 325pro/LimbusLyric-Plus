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
    val highlights: List<AnnouncementHighlight>,
    val popupEnabled: Boolean = false
)

private val releaseAnnouncementRegistry: Map<String, VersionAnnouncement> = mapOf(
    "1.7.2" to VersionAnnouncement(
        version = "1.7.2",
        badge = "v1.7.2 更新公告",
        title = "无限歌词 v1.7.2 · 热榜歌单与插件更新",
        subtitle = "乐友广场支持回看往期周榜和月榜，也可以在手机播放器里收听整张歌单。",
        highlights = listOf(
            AnnouncementHighlight("热榜归档", "回看往期歌单", "在周榜和月榜顶部选择期次，可查看当期歌曲与推荐者荣耀榜。"),
            AnnouncementHighlight("原生播放", "在音乐 App 中连播", "可向 QQ 音乐发送歌曲队列，或在网易云音乐中打开已同步的歌单。"),
            AnnouncementHighlight("静默更新", "已安装插件自动更新", "启动时检查已安装的乐友广场插件，浏览广场期间不会替换文件。")
        )
    ),
    "1.7.1" to VersionAnnouncement(
        version = "1.7.1",
        badge = "v1.7.1 稳定性修复公告",
        title = "无限歌词 v1.7.1 · 桌面歌词零抖动与手势隔离",
        subtitle = "近期版本迭代与修复较为频繁，给大家带来较多的更新提示敬请谅解。本次专项根治桌面歌词贴底跳动与双击解锁误拖动问题。",
        highlights = listOf(
            AnnouncementHighlight(
                tag = "贴底零抖动",
                title = "长短句切换与动画收尾彻底稳如磐石",
                detail = "按最大折行高度固定安全行程，长短句交替与动画结束不再上下回弹；统一静止与动效末帧整数像素对齐，消除收尾微闪。"
            ),
            AnnouncementHighlight(
                tag = "手势隔离",
                title = "锁定后双击解锁绝不误拖动",
                detail = "新增触摸状态隔离机制，双击解锁后的手指残留滑动不再误触拖动或覆盖原记忆位置。"
            ),
            AnnouncementHighlight(
                tag = "切屏与跳转",
                title = "横竖屏宽度重置与同曲 Seek 体验优化",
                detail = "旋转屏幕、换字体、开关双行或切换动效时及时重置触摸宽度；同曲拖动进度条清爽重置动效同时保留本曲宽度。"
            ),
            AnnouncementHighlight(
                tag = "更新致歉",
                title = "近期版本更新比较频繁，敬请谅解",
                detail = "近期连续推出品牌焕新、新形态与实机反馈修复，给大家带来较多的更新提醒还请包涵，感谢每一位反馈体验的朋友。"
            )
        )
    ),
    "1.7.0" to VersionAnnouncement(
        version = "1.7.0",
        badge = "v1.7.0 更新公告",
        title = "你好，无限歌词",
        subtitle = "巴士提词器更名为无限歌词（WuxianLyric）。熟悉的设置仍在，这次还多了一种看歌词的方式。",
        highlights = listOf(
            AnnouncementHighlight(
                tag = "灵动岛",
                title = "让歌词贴合屏幕挖孔",
                detail = "胶囊会自动对齐顶部挖孔，无挖孔时默认居中。轻触展开可看封面、译文与进度，直接暂停或切歌。锁定后可从通知栏解锁。"
            ),
            AnnouncementHighlight(
                tag = "三种形态",
                title = "随时切回熟悉的歌词样式",
                detail = "在首页「悬浮形态」切换 3D 艺术提词、经典桌面歌词和灵动岛歌词。灵动岛支持调节宽度、位置与强调色。"
            ),
            AnnouncementHighlight(
                tag = "暂停隐藏",
                title = "暂停即消失，或多留一会儿",
                detail = "三种形态都能设置 0–300 秒的暂停超时，默认 45 秒。选 0 秒可让歌词在暂停后立即隐藏，也可以关闭自动隐藏。恢复播放时会同步显示当前句。"
            )
        )
    ),
    "1.6.3" to VersionAnnouncement(
        version = "1.6.3",
        badge = "v1.6.3 体验升级公告",
        title = "弹幕式显示区域调节 + 一键带日志反馈上线！",
        subtitle = "听歌看视频再也不挡字幕；遇到问题一键直达官网，自动附带今日脱敏日志方便快速排障。",
        highlights = listOf(
            AnnouncementHighlight(
                tag = "显示区域",
                title = "3D 艺术提词：像弹幕一样自由限定歌词区域",
                detail = "支持 1/4 屏、半屏、3/4 屏、全屏快捷切换与 20%–100% 滑块，可选择顶部、居中、底部锚点或自定义上下左右范围，调节时同步在缩略图与真实屏幕上实时亮框预览。"
            ),
            AnnouncementHighlight(
                tag = "一键反馈",
                title = "应用内一键提交反馈到官网 · 自动附带今日脱敏日志",
                detail = "首页横幅右上角与「支持」页均有醒目入口，自动扫描设备型号、权限状态与当前播放器，默认附带已脱敏的今日运行日志，支持发送前查看、复制或导出分享。"
            ),
            AnnouncementHighlight(
                tag = "全套动效",
                title = "延续电脑端全套动效与无限乐友广场 v1.3.0",
                detail = "8 种入场、10 种退场、经典桌面歌词 6 种丝滑转场与可选乐友广场插件全部完整保留。"
            )
        )
    ),
    "1.6.2" to VersionAnnouncement(
        version = "1.6.2",
        badge = "v1.6.2 全套动效更新",
        title = "电脑端全套入场/退场动效登陆安卓！",
        subtitle = "3D 艺术提词完整移植 8 种入场与 10 种退场特效，经典桌面歌词同步重做 6 种丝滑转场风格。",
        highlights = listOf(
            AnnouncementHighlight(
                tag = "全套动效",
                title = "3D 艺术提词：电脑端 8 种入场 + 10 种退场完整移植",
                detail = "完整支持智能平滑、柔和淡入、打字机、轻轻上浮、侧滑淡入、轻弹入场、整句齐出与随机入场，以及整行淡出、逐字消失、从左到右、从右到左、快速收缩、轻跃下坠、柔和下沉、渐进失焦、直接消失与随机退场，并配备专属退场风味强度调节。"
            ),
            AnnouncementHighlight(
                tag = "丝滑转场",
                title = "经典桌面歌词重做转场引擎 · 6 种风格自由切换",
                detail = "彻底告别生硬跳切，内置丝滑上推接力、打字机、轻弹跃动、侧滑切换、柔光淡入与随机风格，采用独立合成层淡化，消除描边发灰与暂停闪跳。"
            ),
            AnnouncementHighlight(
                tag = "乐友广场",
                title = "延续无限乐友广场插件 v1.3.0 全部升级",
                detail = "首页大入口、三大推荐源、自动读封面、卡片内联评论、活跃播放器原生一键收听与主题同步全部保留。"
            )
        )
    ),
    "1.6.1" to VersionAnnouncement(
        version = "1.6.1",
        badge = "v1.6.1 重磅更新公告",
        title = "无限乐友广场插件全新升级！",
        subtitle = "更轻巧的插件体验、更顺手的推歌与听歌闭环，以及与主界面一致的主题视觉。",
        highlights = listOf(
            AnnouncementHighlight(
                tag = "零打扰",
                title = "可选纯插件 · 零打扰",
                detail = "无限乐友广场为完全可选的独立插件，未安装时不发起任何额外联网请求，不影响正常悬浮提词与日常听歌。"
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

internal fun shouldAutoShowReleaseAnnouncement(version: String): Boolean {
    val cleanVersion = version.trim().removePrefix("v")
    return releaseAnnouncementRegistry[cleanVersion]?.popupEnabled == true
}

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
            "发布于 ${matched.date} · 感谢持续使用 无限歌词"
        } else {
            "感谢更新至最新版本，以下是本次版本的核心改动"
        }
        return VersionAnnouncement(
            version = cleanVersion,
            badge = "v$cleanVersion 重磅更新公告",
            title = matched.title.ifBlank { "无限歌词 v$cleanVersion 全新上线" },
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
        title = "欢迎更新至 无限歌词 v$cleanVersion",
        subtitle = "已为你带来体验优化与细节打磨，可随时前往「支持」页查看完整更新目录。",
        highlights = listOf(
            AnnouncementHighlight(
                tag = "插件可选",
                title = "无限乐友广场随时可选体验",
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
                        community.installed -> "✦ 立即进入无限乐友广场"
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
