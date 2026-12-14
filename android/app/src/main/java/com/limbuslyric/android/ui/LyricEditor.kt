package com.limbuslyric.android.ui

import android.widget.Toast
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import com.limbuslyric.android.LimbusApp
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.launch

internal data class EditSession(val key: String, val title: String, val lrc: String, val hasCustom: Boolean)

@Composable
internal fun LyricEditor(app: LimbusApp, session: EditSession, close: () -> Unit) {
    val scope = rememberCoroutineScope()
    var text by remember(session) { mutableStateOf(session.lrc) }
    var error by remember { mutableStateOf("") }
    var saving by remember { mutableStateOf(false) }
    var confirmRestore by remember { mutableStateOf(false) }

    fun commit(restore: Boolean) {
        if (saving) return
        saving = true
        error = ""
        scope.launch {
            try {
                if (restore) app.repository.clearCustom(session.key)
                else app.repository.saveCustom(session.key, text)
                // A track change must never redirect an edit to the next song.
                if (app.tracker.playback.value.songKey == session.key) app.customChanged.value++
                Toast.makeText(app, if (restore) "已恢复在线搜词" else "已保存本曲歌词", Toast.LENGTH_SHORT).show()
                close()
            } catch (e: CancellationException) {
                throw e
            } catch (e: IllegalArgumentException) {
                error = e.message ?: "请检查歌词时间戳"
            } catch (_: Exception) {
                error = "无法写入，请检查手机剩余空间后重试"
            } finally {
                saving = false
            }
        }
    }

    Dialog(onDismissRequest = { if (!saving) close() },
        properties = DialogProperties(usePlatformDefaultWidth = false)) {
        BoxWithConstraints(Modifier.imePadding().padding(12.dp).widthIn(max = 600.dp).fillMaxWidth()) {
            val compact = maxHeight < 420.dp
            val shape = RoundedCornerShape(22.dp)
            Column(Modifier.fillMaxWidth().fillMaxHeight(if (compact) 1f else 0.92f).clip(shape)
                .background(Brush.verticalGradient(listOf(Color(0xFF392731), Color(0xFF191820))))
                .border(1.dp, Color(0x668F616F), shape).padding(if (compact) 8.dp else 16.dp),
                verticalArrangement = Arrangement.spacedBy(if (compact) 3.dp else 9.dp)) {
                if (!compact) {
                    Text("编辑当前歌词", color = Ivory, fontWeight = FontWeight.Bold, fontSize = 19.sp)
                    Text(session.title, color = Rose, maxLines = 1)
                    Caption("每行以 [分:秒.百分秒] 开头。译文写在下一行，时间戳相同。也可以粘贴整段 LRC。")
                }
                OutlinedTextField(
                    value = text, onValueChange = { text = it; error = "" },
                    enabled = !saving, modifier = Modifier.fillMaxWidth().weight(1f),
                    textStyle = TextStyle(fontFamily = FontFamily.Monospace, color = Ivory,
                        fontSize = 14.sp, lineHeight = 22.sp),
                    placeholder = { Text("[00:12.30] Moonlight\n[00:12.30] 月光", color = Mist) },
                    shape = RoundedCornerShape(14.dp), isError = error.isNotEmpty()
                )
                if (error.isNotEmpty()) Text(error, color = Color(0xFFFFC486), fontSize = 13.sp)
                if (session.hasCustom && !compact) {
                    TextButton(onClick = { confirmRestore = true }, enabled = !saving) { Text("恢复在线搜词") }
                }
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
                    if (session.hasCustom && compact) {
                        TextButton(onClick = { confirmRestore = true }, enabled = !saving) { Text("恢复在线搜词") }
                        Spacer(Modifier.weight(1f))
                    }
                    TextButton(onClick = close, enabled = !saving) { Text("取消") }
                    Spacer(Modifier.width(6.dp))
                    Button(onClick = { commit(false) }, enabled = !saving && text.isNotBlank(),
                        colors = ButtonDefaults.buttonColors(containerColor = Color(0xFF9D6873), contentColor = Color.White)) {
                        Text(if (saving) "处理中…" else "保存并生效")
                    }
                }
            }
        }
    }
    if (confirmRestore) AlertDialog(
        onDismissRequest = { confirmRestore = false },
        title = { Text("恢复在线搜词？") },
        text = { Text("将删除《" + session.title + "》的手动歌词副本。时间偏移和其他歌曲不受影响。") },
        dismissButton = { TextButton(onClick = { confirmRestore = false }) { Text("取消") } },
        confirmButton = {
            TextButton(onClick = { confirmRestore = false; commit(true) }) { Text("恢复在线搜词") }
        }
    )
}
