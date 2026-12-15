package com.videodl.app

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.graphics.BitmapFactory
import android.media.MediaExtractor
import android.media.MediaFormat
import android.net.Uri
import android.provider.DocumentsContract
import android.provider.MediaStore
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.input.nestedscroll.nestedScroll
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject

/** 下载好的视频的「详细信息」：下载时记下来的（app/details.py）+ 从文件里读出来的 */
object VideoDetails {
    class Line(val name: String, val value: String, val kind: String)

    fun load(ctx: Context, h: HistoryRecord): List<Line> {
        val uri = Uri.parse(h.uri)
        val media = if (h.exists) runCatching { probe(ctx, uri) }.getOrDefault(JSONObject()) else JSONObject()
        val where = if (h.exists) runCatching { where(ctx, uri) }.getOrDefault("") else "文件已被删除"
        val got = PyBridge.historyDetails(h.id, media.toString(), where)
        return (0 until got.length()).map { i -> got.getJSONArray(i).let { Line(it.getString(0), it.getString(1), it.getString(2)) } }
    }

    /** 分辨率、帧率、编码、时长：details.rows 的 media（字段名和电脑版 ffprobe 读出来的一样） */
    private fun probe(ctx: Context, uri: Uri): JSONObject {
        val out = JSONObject()
        if (ctx.contentResolver.getType(uri)?.startsWith("image/") == true) {
            val o = BitmapFactory.Options().apply { inJustDecodeBounds = true }
            ctx.contentResolver.openInputStream(uri)?.use { BitmapFactory.decodeStream(it, null, o) }
            if (o.outWidth > 0) out.put("w", o.outWidth).put("h", o.outHeight)
            return out
        }
        val ex = MediaExtractor()
        try {
            ex.setDataSource(ctx, uri, null)
            var us = 0L
            out.put("ac", "")
            for (i in 0 until ex.trackCount) {
                val f = ex.getTrackFormat(i)
                val mime = f.getString(MediaFormat.KEY_MIME) ?: continue
                fun num(key: String) = if (f.containsKey(key)) runCatching { f.getInteger(key) }.recoverCatching { f.getFloat(key).toInt() }.getOrDefault(0) else 0
                if (f.containsKey(MediaFormat.KEY_DURATION)) us = maxOf(us, f.getLong(MediaFormat.KEY_DURATION))
                val codec = mime.substringAfter('/').substringAfterLast('.')          // video/x-vnd.on2.vp9 → vp9
                if (mime.startsWith("audio/") && out.optString("ac").isEmpty()) out.put("ac", codec)
                if (mime.startsWith("video/") && !out.has("vc")) {
                    val turned = num(MediaFormat.KEY_ROTATION) % 180 != 0
                    val (w, h) = num(MediaFormat.KEY_WIDTH) to num(MediaFormat.KEY_HEIGHT)
                    out.put("vc", codec).put("w", if (turned) h else w).put("h", if (turned) w else h).put("fps", num(MediaFormat.KEY_FRAME_RATE))
                    when {
                        mime == DolbyVision.MIME -> out.put("hdr", "DV")
                        num(MediaFormat.KEY_COLOR_TRANSFER) == MediaFormat.COLOR_TRANSFER_ST2084 -> out.put("hdr", "HDR10")
                        num(MediaFormat.KEY_COLOR_TRANSFER) == MediaFormat.COLOR_TRANSFER_HLG -> out.put("hdr", "HLG")
                    }
                }
            }
            out.put("dur", us / 1e6)
        } finally {
            ex.release()
        }
        return out
    }

    /** 文件在哪，给人看的：下载/链接解析下载器/xxx.mp4 */
    private fun where(ctx: Context, uri: Uri): String {
        val path = if (DocumentsContract.isDocumentUri(ctx, uri)) DocumentsContract.getDocumentId(uri).substringAfter(':')
        else ctx.contentResolver.query(uri, arrayOf(MediaStore.MediaColumns.RELATIVE_PATH, MediaStore.MediaColumns.DISPLAY_NAME), null, null, null)
            ?.use { if (it.moveToFirst()) (it.getString(0) ?: "") + (it.getString(1) ?: "") else "" } ?: ""
        return if (path.startsWith("Download/")) "下载/" + path.removePrefix("Download/") else path
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun DetailsSheet(h: HistoryRecord, vm: MainViewModel) {
    val ctx = LocalContext.current
    var lines by remember(h.id) { mutableStateOf<List<VideoDetails.Line>?>(null) }
    LaunchedEffect(h.id) { lines = withContext(Dispatchers.IO) { runCatching { VideoDetails.load(ctx, h) }.getOrDefault(emptyList()) } }
    ModalBottomSheet(onDismissRequest = { vm.detailsOf = null }, containerColor = P.bg,
        sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Column(Modifier.fillMaxHeight(0.88f).padding(start = 22.dp, end = 22.dp, bottom = 12.dp)) {
            val rows = lines
            Column(Modifier.weight(1f).nestedScroll(KeepUpwardScroll).verticalScroll(rememberScrollState())) {
                SelectionContainer { Text(h.title, fontSize = 18.sp, lineHeight = 25.sp, fontWeight = FontWeight.SemiBold, color = P.text) }
                Spacer(Modifier.height(14.dp))
                if (rows == null) Text("正在读取…", fontSize = 14.sp, color = P.text3)
                rows?.forEach { row ->
                    Row(Modifier.fillMaxWidth().padding(vertical = 6.dp), verticalAlignment = Alignment.Top) {
                        Text(row.name, fontSize = 13.sp, lineHeight = 21.sp, color = P.text3, modifier = Modifier.width(96.dp))
                        if (row.kind == "url") Text(row.value, fontSize = 15.sp, lineHeight = 21.sp, color = P.accent,
                            modifier = Modifier.weight(1f).clickable { openWeb(ctx, row.value) })
                        else SelectionContainer(Modifier.weight(1f)) {
                            Text(row.value, fontSize = if (row.kind == "long") 14.sp else 15.sp, lineHeight = 21.sp, color = if (row.kind == "long") P.text2 else P.text)
                        }
                    }
                }
                if (rows != null && rows.none { it.name in setOf("发布时间", "简介", "下载时的数据", "标签") })
                    Text("没有发布时间、简介这些：可能是旧版本下载的，也可能网站没有给。", fontSize = 13.sp, color = P.text3, modifier = Modifier.padding(top = 6.dp))
            }
            Row(Modifier.fillMaxWidth().padding(top = 6.dp), verticalAlignment = Alignment.CenterVertically) {
                TextButton(enabled = !rows.isNullOrEmpty(), onClick = {
                    val text = (listOf(h.title) + rows.orEmpty().map { if (it.kind == "long") "${it.name}：\n${it.value}" else "${it.name}：${it.value}" }).joinToString("\n")
                    (ctx.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager).setPrimaryClip(ClipData.newPlainText("details", text))
                    vm.toast("已复制")
                }) { Text("复制全部", color = P.text2) }
                Spacer(Modifier.weight(1f))
                TextButton(onClick = { vm.detailsOf = null }) { Text("关闭", color = P.accent) }
            }
        }
    }
}
