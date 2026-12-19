package com.videodl.app

import android.app.Application
import android.content.ClipData
import android.content.ClipboardManager
import android.content.ContentValues
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.SystemClock
import android.provider.MediaStore
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import kotlinx.coroutines.SupervisorJob
import com.chaquo.python.Python
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.io.File

/**
 * 谷歌云盘备份（手机版）：登录、上传队列都在 Python 端（cloud_bridge.py → 电脑版的 app/gdrive.py）。
 * 上传组：task:<上传组编号> / rec:<下载记录ID> / batch:<网盘批次ID>，每秒刷新一次进度。
 */
object CloudKeepAlive {
    /** 登录中或还有没传完的：前台服务不要停（切到浏览器授权、锁屏时 App 不会被系统冻结） */
    @Volatile var busy = false
    @Volatile var pending = 0
    /** 正在浏览器里授权登录的网盘（PikPak）。最多等 10 分钟（引擎也只等这么久），免得界面被划掉以后前台服务停不下来 */
    @Volatile var signIn = ""
        private set
    @Volatile private var signInEnd = 0L
    fun signingIn(name: String) { signIn = name; signInEnd = SystemClock.elapsedRealtime() + 10 * 60_000 }
    fun signedIn() { signInEnd = 0 }
    val waitingSignIn get() = SystemClock.elapsedRealtime() < signInEnd
    private val py by lazy {
        check(PyBridge.initialized) { AppInit.ERROR }
        Python.getInstance().getModule("cloud_bridge")
    }
    // Python 会在后台线程恢复旧队列、分段发送文件。等系统第一次确认网络后才放行。
    private val paused = MutableStateFlow(true)
    var waitingForCopy = 0
        private set
    @Volatile var initialized = false
    fun blocked() = paused.value
    val held get() = (pending > 0 && blocked()) || waitingForCopy > 0
    val active get() = busy || (pending > 0 && !blocked()) || waitingSignIn

    /** 没有真实路径的自选文件夹可能要联网才能读，复制到缓存也要等用户允许。 */
    suspend fun beforeRead() {
        if (!blocked()) return
        try {
            withContext(NonCancellable + Dispatchers.Main) {
                waitingForCopy++
                NetGuard.cloudPending(pending)
            }
            paused.first { !it }
        } finally {
            withContext(NonCancellable + Dispatchers.Main) {
                waitingForCopy--
                NetGuard.cloudPending(pending)
            }
        }
    }

    fun setBlocked(stop: Boolean) {
        if (paused.value == stop) return
        paused.value = stop
        if (!stop && initialized) CoroutineScope(Dispatchers.IO).launch {
            runCatching { py.callAttr("wake") }
        }
    }

    // 通知栏显示的上传进度（正在传、等待传的部分）
    @Volatile var done = 0L
    @Volatile var total = 0L
    @Volatile var speed = 0L
    @Volatile var titles: List<String> = emptyList()
}

data class CloudGroup(val state: String, val done: Long, val total: Long, val ndone: Int, val n: Int, val error: String,
                      val title: String = "")

internal fun CloudGroup.partialText() = "云盘只上传了 $ndone/$n 个文件，请核对原文件"

/** 给 Python 用：打开浏览器授权页 */
class CloudOpener(private val ctx: Context) {
    fun open(url: String) {
        ctx.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
    }
}

/** 给 Python 用：上传完不保留本地文件时，移到系统回收站（安卓 11 起；做不到就保留文件） */
class CloudTrash(private val ctx: Context) {
    fun trash(path: String): Boolean {
        // 自选目录的缓存是单独生成的副本。永远不把原 URI 交给回收站。
        if (Storage.dropUpload(ctx.cacheDir, File(path))) return true
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.R) return false
        return runCatching {
            val files = MediaStore.Files.getContentUri("external")
            val id = ctx.contentResolver.query(files, arrayOf(MediaStore.MediaColumns._ID),
                "${MediaStore.MediaColumns.DATA}=?", arrayOf(path), null)?.use { if (it.moveToFirst()) it.getLong(0) else null }
                ?: return false
            val uri = android.content.ContentUris.withAppendedId(files, id)
            ctx.contentResolver.update(uri, ContentValues().apply { put(MediaStore.MediaColumns.IS_TRASHED, 1) }, null, null) > 0
        }.getOrDefault(false)
    }
}

internal class PendingBackups(private val owners: MutableMap<Long, String>, private val save: () -> Unit) {
    // 只在主线程变更。一次启动只自动尝试一次，磁盘满时不能每次进度刷新都重试。
    private val attempted = mutableSetOf<Long>()

    fun send(id: Long, submit: (String, (Boolean) -> Unit) -> Unit) {
        val owner = owners[id] ?: return
        if (!attempted.add(id)) return
        submit(owner) { confirmed ->
            if (confirmed && owners[id] == owner) {
                owners.remove(id)
                save()
            }
        }
    }
}

class CloudModel(private val app: Application) {
    // 上传队列归进程。页面关闭只断开提示，仍要等最后一个文件结束才能归还唤醒锁。
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    var onMessage: ((String) -> Unit)? = null
    private var started = false
    private val py by lazy {
        check(PyBridge.initialized) { AppInit.ERROR }
        Python.getInstance().getModule("cloud_bridge")
    }
    private val prefs = app.getSharedPreferences("settings", Context.MODE_PRIVATE)

    var hasKey by mutableStateOf(false)
        private set
    var loggedIn by mutableStateOf(false)
        private set
    var email by mutableStateOf("")
        private set
    var busy by mutableStateOf(false)
        private set
    var uploadOnDownload by mutableStateOf(prefs.getBoolean("cloud_upload", false))
        private set
    var keepLocal by mutableStateOf(prefs.getBoolean("cloud_keep_local", true))
        private set
    var showGuide by mutableStateOf(false)
    val groups = mutableStateMapOf<String, CloudGroup>()
    private val announced = mutableSetOf<String>()
    // 旧 cloud_batches 只有批次编号，无法确认归属，不能按当前登录自动上传。
    private val flagged = prefs.getStringSet("cloud_batch_owners", emptySet()).orEmpty().mapNotNull { row ->
        val id = row.substringBefore(':').toLongOrNull()
        val owner = row.substringAfter(':', "")
        if (id != null && owner.isNotBlank()) id to owner else null
    }.toMap().toMutableMap()
    private val ready = CompletableDeferred<Unit>()
    private var account by mutableStateOf("")
    private var poller: Job? = null
    private var lastDone = 0L
    private var lastAt = 0L

    /** 现在开始的下载要不要同时上传 */
    val wantedAccount get() = if (loggedIn && uploadOnDownload) account else ""

    @Synchronized
    fun start() {
        if (started) return
        started = true
        scope.launch {
            runCatching {
                CloudKeepAlive.initialized = true
                py.callAttr("setup", CloudTrash(app), CloudKeepAlive)
            }
            ready.complete(Unit)
            refreshState()
        }
    }

    private suspend fun refreshState() {
        val o = runCatching { JSONObject(py.callAttr("state").toString()) }.getOrNull() ?: return
        withContext(Dispatchers.Main) {
            hasKey = o.optBoolean("has_key")
            loggedIn = o.optBoolean("logged_in")
            email = o.optString("email")
            val owner = o.optString("account")
            if (owner != account) {
                poller?.cancel()
                groups.clear()
                announced.clear()
                lastAt = 0
                account = owner
                NetGuard.cloudPending(0)
            }
            DownloadRepo.cloudAccount = wantedAccount
            poll()
        }
    }

    // ------------------------------------------------------------ 设置
    fun chooseUploadOnDownload(on: Boolean) {
        uploadOnDownload = on
        prefs.edit().putBoolean("cloud_upload", on).apply()
        DownloadRepo.cloudAccount = wantedAccount
    }

    fun chooseKeepLocal(on: Boolean) {
        keepLocal = on
        prefs.edit().putBoolean("cloud_keep_local", on).apply()
    }

    fun importKey(uri: Uri) {
        scope.launch {
            val tmp = File(app.cacheDir, "client_secret.json")
            val err = runCatching {
                app.contentResolver.openInputStream(uri)!!.use { input -> tmp.outputStream().use { input.copyTo(it) } }
                JSONObject(py.callAttr("import_key", tmp.path).toString()).optString("error")
            }.getOrElse { "读取文件失败：${it.message}" }
            tmp.delete()
            refreshState()
            withContext(Dispatchers.Main) {
                onMessage?.invoke(if (err.isEmpty()) "已导入密钥文件，接下来点「连接」登录谷歌账号" else err)
            }
        }
    }

    fun login() {
        if (busy) return
        busy = true
        CloudKeepAlive.busy = true
        DownloadService.start(app)          // 切到浏览器授权时，App 不能被系统冻结（要接收谷歌跳回来的授权码）
        scope.launch {
            val r = runCatching { JSONObject(py.callAttr("login", CloudOpener(app)).toString()) }
                .getOrElse { JSONObject().put("error", it.message ?: "未知错误") }
            CloudKeepAlive.busy = false
            refreshState()
            withContext(Dispatchers.Main) {
                busy = false
                onMessage?.invoke(if (r.has("error")) "没有连接成功：${r.optString("error")}" else "已连接谷歌云盘：${r.optString("email")}")
            }
        }
    }

    fun logout() {
        scope.launch {
            runCatching { py.callAttr("logout") }
            refreshState()
            withContext(Dispatchers.Main) { onMessage?.invoke("已断开谷歌账号") }
        }
    }

    // ------------------------------------------------------------ 上传
    private fun enqueue(group: String, title: String, manual: Boolean, owner: String,
                        acknowledge: ((Boolean) -> Unit)? = null, add: suspend () -> JSONObject) {
        if (owner.isEmpty()) {
            if (manual) onMessage?.invoke("请先在 设置 → 谷歌云盘 里连接谷歌账号")
            return
        }
        scope.launch {
            ready.await()
            val result = runCatching { add() }.getOrNull()
            val n = result?.optInt("added") ?: 0
            withContext(Dispatchers.Main) {
                val confirmed = result?.optBoolean("confirmed") == true
                acknowledge?.invoke(confirmed)
                if (owner != account) return@withContext
                if (result != null && !confirmed) {
                    onMessage?.invoke("云盘队列未能保存，请检查剩余空间和备份进度")
                }
                if (n > 0) {
                    announced.remove(group)
                    NetGuard.cloudPending(CloudKeepAlive.pending + n)
                    if (manual) onMessage?.invoke("开始上传到谷歌云盘：$title")
                } else if (manual || result == null || result.optInt("skipped") > 0) {
                    val text = result?.optString("message") ?: "未上传，请检查云盘连接和本地文件"
                    onMessage?.invoke(text) ?: Notifier.cloudDone(app, CloudGroup(TaskStatus.FAILED, 0, 0, 0, 0, text, title))
                }
                poll()
            }
        }
    }

    private suspend fun addOutputs(outputs: List<SavedOutput>, platform: String, ts: Double, title: String, group: String, owner: String): JSONObject {
        val paths = JSONArray()
        for (output in outputs) {
            if (output.identity.isEmpty()) continue
            val uri = Uri.parse(output.uri)
            val cache = output.identity.startsWith("sha256:")
            val path = if (cache) cachePath(uri, title) else Storage.pathOf(app, uri)
            if (path == null) continue
            val identity = if (cache) {
                val copy = File(path)
                if (runCatching { copy.inputStream().use { Storage.digest(it) } }.getOrNull() != output.identity) {
                    Storage.dropUpload(app.cacheDir, copy)
                    continue
                }
                PyBridge.outputIdentity(path)
            } else output.identity
            if (identity.isNotEmpty()) paths.put(JSONObject().put("path", path).put("cache", cache).put("identity", identity))
        }
        return JSONObject(py.callAttr("add_video", paths.toString(), platform, ts, title, group, keepLocal, owner,
            outputs.size.coerceAtLeast(1)).toString())
    }

    /** 视频下载完（开着「同时上传」时） */
    fun uploadTask(task: DownloadTask) {
        val group = task.cloudGroup
        val owner = task.cloudAccount
        enqueue(group, task.title, false, owner) {
            addOutputs(task.outputs, task.platform, System.currentTimeMillis() / 1000.0, task.title, group, owner)
        }
    }

    /** 已下载的视频（侧边栏、历史记录里长按） */
    fun uploadRecord(h: HistoryRecord) {
        val group = "rec:${h.id}"
        val owner = account
        enqueue(group, h.title, true, owner) {
            // 旧记录的本机文件现在就核对，不能等 Wi-Fi 恢复后才把替换件认成原件。
            val outputs = PyBridge.historyOutputs(h.id) ?: listOf(SavedOutput.capture(app, Uri.parse(h.uri), "main", ""))
            addOutputs(outputs, h.platform, h.ts, h.title, group, owner)
        }
    }

    /** 上传用的本地路径和「传完留不留」。自选文件夹里的文件读不到路径：复制一份到缓存再传，传完删掉缓存（原文件留着） */
    private suspend fun cachePath(uri: Uri, title: String): String? {
        CloudKeepAlive.beforeRead()
        val name = runCatching {
            app.contentResolver.query(uri, arrayOf(android.provider.OpenableColumns.DISPLAY_NAME), null, null, null)
                ?.use { if (it.moveToFirst()) it.getString(0) else null }
        }.getOrNull() ?: "$title.mp4"
        return Storage.cacheCopy(app, uri, name, CloudKeepAlive::beforeRead)
    }

    fun uploadBatch(b: PanBatch, manual: Boolean = true, owner: String = account, acknowledge: ((Boolean) -> Unit)? = null) {
        val tasks = b.tasks().filter { it.status == TaskStatus.COMPLETED }
        enqueue("batch:${b.id}", b.title, manual, owner, acknowledge) {
            val paths = JSONArray(tasks.map { t ->
                JSONObject().put("status", t.status).put("filePath", t.filePath).apply {
                    t.outputs?.let { put("outputs", JSONArray(it)) }
                }
            })
            JSONObject(py.callAttr("add_files", paths.toString(), b.name, b.ts / 1000.0, b.saveDir, b.title,
                "batch:${b.id}", keepLocal, owner, true).toString())
        }
    }

    /** 开着「同时上传」时开始的网盘批次：下完再传 */
    fun flagBatch(id: Long, owner: String) {
        if (owner.isEmpty()) return
        flagged[id] = owner
        saveOwners()
    }

    private fun saveOwners() {
        prefs.edit().putStringSet("cloud_batch_owners", flagged.map { "${it.key}:${it.value}" }.toSet()).apply()
    }

    private val backups = PendingBackups(flagged, ::saveOwners)

    fun batchFinished(b: PanBatch) {
        backups.send(b.id) { owner, ack -> uploadBatch(b, manual = false, owner = owner, acknowledge = ack) }
    }

    fun needsBackup(id: Long) = id in flagged

    fun forgetBatch(id: Long) {
        if (flagged.remove(id) != null) saveOwners()
    }

    fun isFlagged(id: Long) = account.isNotEmpty() && flagged[id] == account

    fun uploadedId(uri: String): String = runCatching {
        Storage.pathOf(app, Uri.parse(uri))?.let { py.callAttr("uploaded", it).toString() } ?: ""
    }.getOrDefault("")

    fun retry(group: String) {
        val owner = account
        scope.launch {
            runCatching { py.callAttr("retry", group, owner) }
            withContext(Dispatchers.Main) { if (owner == account) poll() }
        }
    }

    /** 新的一批唤醒进度刷新。只在主线程交接，免得上一轮刚要退出时漏掉。 */
    private fun poll() {
        poller?.cancel()
        poller = scope.launch {
            while (true) {
                val o = runCatching { JSONObject(py.callAttr("summary").toString()) }.getOrNull()
                if (o == null) {
                    if (CloudKeepAlive.pending == 0) break
                    delay(3000L)
                    continue
                }
                if (o.optString("account") != account) break
                val gs = o.getJSONObject("groups")
                val map = gs.keys().asSequence().associateWith { k ->
                    val g = gs.getJSONObject(k)
                    CloudGroup(g.optString("state"), g.optLong("done"), g.optLong("total"), g.optInt("ndone"), g.optInt("n"),
                        g.optString("error"), g.optString("title"))
                }
                val pending = o.optInt("pending")
                val busy = map.values.filter { it.state == TaskStatus.RUNNING || it.state == TaskStatus.QUEUED }
                val doneNow = busy.sumOf { it.done }
                val now = System.currentTimeMillis()
                withContext(Dispatchers.Main) {
                    if (o.optString("account") != account) return@withContext
                    if (lastAt > 0 && now > lastAt && doneNow >= lastDone)
                        CloudKeepAlive.speed = (CloudKeepAlive.speed + (doneNow - lastDone) * 1000 / (now - lastAt)) / 2
                    lastDone = doneNow; lastAt = now
                    CloudKeepAlive.done = doneNow
                    CloudKeepAlive.total = busy.sumOf { it.total }
                    CloudKeepAlive.titles = busy.map { it.title }
                    NetGuard.cloudPending(pending)
                    if (groups == map) return@withContext
                    groups.clear(); groups.putAll(map)
                    for ((k, g) in map) {
                        if (g.state !in setOf(TaskStatus.DONE, TaskStatus.FAILED, "partial") || k in announced) continue
                        announced += k
                        Notifier.cloudDone(app, g)
                        onMessage?.invoke(if (g.state == TaskStatus.DONE) "✓ 已上传到谷歌云盘" + if (g.n > 1) "（${g.n} 个文件）" else ""
                                 else if (g.state == "partial") g.partialText()
                                 else "上传到谷歌云盘失败：${g.error}")
                    }
                }
                if (pending == 0) break
                delay(if (busy.any { it.state == TaskStatus.RUNNING }) 1000L else 3000L)
            }
        }
    }

    /** 任务 / 记录 / 批次上显示的一小段文字和颜色 */
    @Composable
    fun status(group: String): Pair<String, Color>? {
        val g = groups[group] ?: return null
        val many = if (g.n > 1) " ${g.ndone}/${g.n}" else ""
        return when (g.state) {
            "partial" -> g.partialText() to P.err
            TaskStatus.DONE -> "已传到云盘" to P.ok
            TaskStatus.FAILED -> "云盘上传失败$many" to P.err
            TaskStatus.QUEUED -> if (g.done == 0L) "等待上传云盘$many" to P.text3 else "云盘 ${pct(g)}%$many" to P.accent
            else -> "云盘 ${pct(g)}%$many" to P.accent
        }
    }

    private fun pct(g: CloudGroup) = if (g.total > 0) (g.done * 100 / g.total).toInt() else 0

    fun guide(): JSONObject? = runCatching { JSONObject(py.callAttr("guide").toString()) }.getOrNull()
}

// ================================================================ 界面

/** 设置 → 谷歌云盘 */
@Composable
fun CloudRows(vm: MainViewModel) {
    val c = vm.cloud
    var confirmLogout by remember { mutableStateOf(false) }
    val pick = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri -> if (uri != null) c.importKey(uri) }
    SettingsRow(LineIcons.CloudUp, if (c.hasKey) "密钥文件：已导入" else "密钥文件：未导入",
        if (c.hasKey) "想换一个 Google Cloud 项目的密钥，可以重新导入（需要重新连接）"
        else "先看下面的「使用教程」，在 Google Cloud 创建「桌面应用」密钥，下载 JSON 后在这里导入",
        onClick = { pick.launch(arrayOf("application/json", "application/octet-stream", "text/plain", "*/*")) }) {
        Text(if (c.hasKey) "重新导入" else "导入", fontSize = 13.sp, color = P.accent)
    }
    SettingsRow(null, if (c.loggedIn) "已连接：${c.email.ifEmpty { "谷歌账号" }}" else "谷歌账号：未连接",
        when {
            c.busy -> "已在浏览器里打开授权页：登录谷歌账号并允许访问，完成后回到这里"
            c.loggedIn -> "软件只能看到、管理它自己上传的文件，碰不到你云盘里的其它内容"
            c.hasKey -> "点「连接」会打开浏览器，登录谷歌账号并允许访问即可"
            else -> "导入密钥文件后才能连接"
        },
        onClick = if (!c.hasKey || c.busy) null else ({ if (c.loggedIn) confirmLogout = true else c.login() })) {
        if (c.busy) CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp, color = P.text3)
        else Text(if (c.loggedIn) "断开" else "连接", fontSize = 13.sp, color = if (c.hasKey) P.accent else P.text3)
    }
    if (c.loggedIn) {
        SettingsRow(null, "下载后自动上传", "也能在「下载选项」里开关。已经下好的视频，长按它选「上传到谷歌云盘」") {
            Switch(c.uploadOnDownload, { c.chooseUploadOnDownload(it) })
        }
        SettingsRow(null, "上传后保留手机上的文件", if (c.keepLocal) "开：上传后手机里的文件还在" else "关：上传成功后，手机里的文件移到回收站（还能恢复）") {
            Switch(c.keepLocal, { c.chooseKeepLocal(it) })
        }
    }
    SettingsRow(LineIcons.Help, "使用教程与常见问题", "第一次用要先在 Google Cloud 创建一个自己的密钥（免费，约 10 分钟，只需做一次）",
        divider = false, onClick = { c.showGuide = true }) {
        LIcon(LineIcons.ChevronRight, P.text3, 18.dp)
    }
    if (confirmLogout) AlertDialog(onDismissRequest = { confirmLogout = false }, containerColor = P.surface,
        shape = RoundedCornerShape(22.dp),
        title = { Text("断开谷歌账号？", color = P.text, fontSize = 18.sp) },
        text = { Text("已经上传的文件不受影响；没传完的会暂停，重新连接后继续。", color = P.text2, fontSize = 14.sp) },
        confirmButton = { TextButton(onClick = { confirmLogout = false; c.logout() }) { Text("断开", color = P.err) } },
        dismissButton = { TextButton(onClick = { confirmLogout = false }) { Text("取消", color = P.text2) } })
    if (c.showGuide) CloudGuideDialog(vm)
}

/** 使用教程：每一步的链接可以复制、打开 */
@Composable
fun CloudGuideDialog(vm: MainViewModel) {
    val ctx = LocalContext.current
    val g = remember { vm.cloud.guide() }
    Dialog(onDismissRequest = { vm.cloud.showGuide = false }, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        Surface(Modifier.fillMaxWidth(0.94f).fillMaxHeight(0.88f), shape = RoundedCornerShape(22.dp), color = P.surface) {
            Column {
                Column(Modifier.weight(1f).verticalScroll(rememberScrollState()).padding(20.dp)) {
                    Text("谷歌云盘 · 使用教程", fontSize = 20.sp, fontWeight = FontWeight.SemiBold, color = P.text)
                    Spacer(Modifier.height(8.dp))
                    Text(g?.optString("intro") ?: "", fontSize = 14.sp, color = P.text2, lineHeight = 21.sp)
                    val steps = g?.optJSONArray("steps") ?: JSONArray()
                    for (i in 0 until steps.length()) {
                        val s = steps.getJSONArray(i)
                        Spacer(Modifier.height(18.dp))
                        Text("第 ${i + 1} 步  ${s.getString(0)}", fontSize = 16.sp, fontWeight = FontWeight.SemiBold, color = P.text)
                        Spacer(Modifier.height(4.dp))
                        Text(s.getString(1), fontSize = 14.sp, color = P.text2, lineHeight = 21.sp)
                        val url = s.getString(2)
                        if (url.isNotEmpty()) {
                            Spacer(Modifier.height(6.dp))
                            Text(url, fontSize = 12.sp, color = P.text3)
                            Row(Modifier.padding(top = 4.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                OutlineButton("复制") {
                                    (ctx.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager)
                                        .setPrimaryClip(ClipData.newPlainText("link", url))
                                    vm.toast("已复制链接")
                                }
                                OutlineButton("打开") { openWeb(ctx, url) }
                            }
                        }
                    }
                    Spacer(Modifier.height(26.dp))
                    Text("常见问题", fontSize = 18.sp, fontWeight = FontWeight.SemiBold, color = P.text)
                    val faq = g?.optJSONArray("faq") ?: JSONArray()
                    for (i in 0 until faq.length()) {
                        val q = faq.getJSONArray(i)
                        Spacer(Modifier.height(14.dp))
                        Text(q.getString(0), fontSize = 15.sp, fontWeight = FontWeight.SemiBold, color = P.text)
                        Spacer(Modifier.height(4.dp))
                        Text(q.getString(1), fontSize = 14.sp, color = P.text2, lineHeight = 21.sp)
                    }
                }
                Row(Modifier.fillMaxWidth().padding(8.dp), horizontalArrangement = Arrangement.End) {
                    TextButton(onClick = { vm.cloud.showGuide = false }) { Text("知道了", color = P.accent) }
                }
            }
        }
    }
}
