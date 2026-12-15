package com.videodl.app

import android.app.Application
import android.content.Context
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.state.ToggleableState
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import androidx.lifecycle.viewModelScope
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.util.concurrent.atomic.AtomicLong

val PAN_PROVIDERS = linkedMapOf("baidu" to "百度网盘", "quark" to "夸克网盘", "pan123" to "123云盘", "mega" to "Mega",
    "pikpak" to "PikPak",            // 2.8.0：图片、音频、短视频不用登录，别的登录后先转存再下
    "torrent" to "BT 种子",          // 磁力链接 / 种子文件（2.7.0），也由网盘引擎下载
    "telegram" to "Telegram")       // Telegram 频道也由网盘引擎解析和下载（TgModel.kt）
val PAN_LOGIN_PROVIDERS = listOf("baidu", "quark", "pan123", "pikpak")
/** 在浏览器里授权登录的，别的都是扫码 */
val PAN_BROWSER_LOGIN = setOf("pikpak")
/** 下载前可能要先临时转存到自己网盘的（夸克；百度非会员的大文件；PikPak 不登录下不全的） */
val PAN_STAGE_PROVIDERS = listOf("baidu", "quark", "pikpak")
val PAN_LOGOS = mapOf("baidu" to "brand_baidupan", "quark" to "brand_quark", "pan123" to "brand_123pan", "mega" to "brand_mega",
    "pikpak" to "brand_pikpak", "torrent" to "magnet", "telegram" to "brand_telegram")

/** 网盘分享里的一个文件 / 文件夹（文件树的一行）。state：勾选状态，文件夹可能是「部分勾选」。 */
class PanNode(val entry: JSONObject, val depth: Int, val parent: PanNode?) {
    val id: String = entry.optString("id")
    val name: String = entry.optString("name")
    val lname = name.lowercase()            // 搜索用
    val isDir = entry.optBoolean("isDir")
    val size = entry.optLong("size", -1)
    var state by mutableStateOf(ToggleableState.On)
    /** 还没读出来的内容算不算勾选：最后一次整个勾上 / 取消这个文件夹时的状态（文件夹读到一半时用） */
    var restState = ToggleableState.On
    var expanded by mutableStateOf(false)
    var loading by mutableStateOf(false)
    /** 大文件夹读取中显示的进度，如「读取中 300/4236」 */
    var loadNote by mutableStateOf("")
    var loaded = false
    val children = mutableStateListOf<PanNode>()
    /** 名字一行放不下（被省略了）/ 点开显示了完整的名字 */
    var nameCut by mutableStateOf(false)
    var nameOpen by mutableStateOf(false)
}

/** 首页里的一个网盘分享。state：opening 打开中 / password 要提取码 / error 出错 / list 文件列表 */
class PanShare(val seq: Long, val link: JSONObject, override val batch: Int) : ResultCard {
    override val cardKey get() = "p$seq"
    val provider: String = link.optString("provider")
    val linkId: String = link.optString("id")
    var state by mutableStateOf("opening")
    var error by mutableStateOf("")
    var pwd by mutableStateOf(link.optString("pwd"))
    var pwdLabel by mutableStateOf("提取码")
    var pwdWrong by mutableStateOf(false)
    var title by mutableStateOf(link.optString("url"))
    var note by mutableStateOf("")
    /** 「会先临时转存到你的网盘、还剩多少空间」的提醒；stageWarn：有文件放不下；stageLogin：登录以后就能下（旁边放登录按钮） */
    var stage by mutableStateOf("")
    var stageWarn by mutableStateOf(false)
    var stageLogin by mutableStateOf(false)
    var stageSeq = 0
    /** 登录以后加一：提醒要重新问 */
    var stageAgain by mutableStateOf(0)
    var session = ""
    val roots = mutableStateListOf<PanNode>()
    var adding by mutableStateOf(false)
    var addNote by mutableStateOf("")
    val batchIds = mutableStateListOf<Long>()
    var req = 0L
    /** 搜索文件名（文件太多时）：搜索词；没点开过的文件夹第一次搜的时候一次读完（listTree） */
    var query by mutableStateOf("")
    var treeReq = 0L
    var treeLoading by mutableStateOf(false)
    var treeNote by mutableStateOf("")
    val treeAsked = HashSet<String>()
    val autoOpen = ArrayList<PanNode>()     // 搜索时自动展开的文件夹（清空搜索时收回去）
    val q get() = query.trim().lowercase()
    val name get() = PAN_PROVIDERS[provider] ?: link.optString("providerName", "网盘")
    val key get() = "$provider:$linkId"

    /** 分享链接（有提取码时带上 pwd=，以后重新解析不用再输入） */
    fun shareUrl(): String {
        val url = link.optString("url")
        return if (pwd.isNotEmpty() && provider != "mega" && "pwd=" !in url) url + (if ("?" in url) "&" else "?") + "pwd=$pwd" else url
    }
}

/** 一次「下载」= 一个批次（网盘引擎里的一批任务）。 */
class PanBatch(val id: Long, val provider: String, val title: String, val url: String, val saveDir: String,
               val taskIds: List<String>, val ts: Long, state: String) {
    var state by mutableStateOf(state)          // active / done
    val name get() = PAN_PROVIDERS[provider] ?: provider

    fun tasks() = taskIds.mapNotNull { PanEngine.tasks[it] }

    fun toJson(): JSONObject = JSONObject().put("id", id).put("provider", provider).put("title", title).put("url", url)
        .put("saveDir", saveDir).put("taskIds", JSONArray(taskIds)).put("ts", ts).put("state", state)

    companion object {
        fun from(o: JSONObject) = PanBatch(o.getLong("id"), o.optString("provider"), o.optString("title"), o.optString("url"),
            o.optString("saveDir"), o.optJSONArray("taskIds")?.let { a -> List(a.length()) { a.getString(it) } } ?: emptyList(),
            o.optLong("ts"), o.optString("state", "active"))
    }
}

/** total / done 数的是任务；files 数的是文件（BT 种子一个任务里有好几个文件） */
data class BatchStats(val total: Int, val done: Int, val failed: Int, val running: Int, val queued: Int, val paused: Int,
                      val size: Long, val downloaded: Long, val speed: Long, val verified: Int, val phase: String,
                      val files: Int = total, val heldByNet: Int = 0, val error: String = "", val needLogin: Boolean = false) {
    val active get() = running + queued
    val progress get() = if (size > 0) (downloaded.toFloat() / size).coerceIn(0f, 1f) else if (total > 0 && done == total) 1f else 0f
    val eta get() = if (speed > 0 && size > downloaded) (size - downloaded) / speed else 0L
}

/** loggedIn：本机存着登录信息；checked：这次运行里问过网盘；expired：网盘说登录已经失效；offline：刚去问过，没连上 */
data class PanAccount(val provider: String, val name: String, val loggedIn: Boolean, val nickname: String, val vip: String,
                      val note: String, val expiresAt: Long, val checked: Boolean = false, val expired: Boolean = false,
                      val offline: Boolean = false) {
    companion object {
        fun from(o: JSONObject) = PanAccount(o.optString("provider"), o.optString("providerName"), o.optBoolean("loggedIn"),
            o.optString("nickname"), o.optString("vip"), o.optString("note"), o.optLong("expiresAt"),
            o.optBoolean("checked"), o.optBoolean("expired"))
    }
}

/** 正在登录的网盘（界面据此显示登录窗口）：扫二维码，或者在浏览器里授权（web，PikPak） */
class PanLogin(val provider: String) {
    val web = provider in PAN_BROWSER_LOGIN
    /** 授权页的网址；授权完跳不回来时用的另一个网址（没有时为空） */
    var link by mutableStateOf("")
    var link2 by mutableStateOf("")
    var qrId by mutableStateOf("")
    var image by mutableStateOf<androidx.compose.ui.graphics.ImageBitmap?>(null)
    var png: ByteArray? = null
    var hint by mutableStateOf("")
    var status by mutableStateOf("正在获取二维码…")
    var expired by mutableStateOf(false)
    val name get() = PAN_PROVIDERS[provider] ?: provider
    /** 「登录百度网盘」「登录 PikPak」（英文名前面空一格） */
    val title get() = if (web) "登录 $name" else "登录$name"
}

/** 首页 / 下载页 / 设置里和网盘有关的状态与操作（MainViewModel 持有一份）。 */
class PanModel(private val vm: MainViewModel, private val app: Application) {
    val shares = mutableStateListOf<PanShare>()
    val batches = mutableStateListOf<PanBatch>()
    var accounts by mutableStateOf(listOf<PanAccount>())
        private set
    private var signing by mutableStateOf<PanLogin?>(null)
    var login: PanLogin?
        get() = signing
        set(v) { signing = v; if (v == null) CloudKeepAlive.signedIn() }
    var captcha by mutableStateOf<JSONObject?>(null)
    var captchaBusy by mutableStateOf(false)        // 正在换一张验证码
    private val seq = AtomicLong(1)
    private val prefs = app.getSharedPreferences("pan", Context.MODE_PRIVATE)
    private var started = false
    private val warned = HashMap<Long, Int>()

    companion object {
        private val PAN_URL = Regex("^(?:https?://(?:(?:pan|yun)\\.baidu\\.com/(?:s/|p/s/|share/|wap/)|pan\\.quark\\.cn/s/" +
            "|(?:www\\.)?(?:123pan\\.com|123pan\\.cn|123684\\.com|123865\\.com|123912\\.com|123592\\.com)/s/" +
            "|\\d+\\.share\\.123pan\\.cn/|mega\\.(?:nz|co\\.nz|io)/|(?:www\\.)?mypikpak\\.(?:com|net)/s/)" +
            "|magnet:\\?|https?://[^?#\\s]+\\.torrent(?:[?#]|$))", RegexOption.IGNORE_CASE)      // 磁力 / 种子网址交给 BT
        private val PAN_TEXT = Regex("(?:pan|yun)\\.baidu\\.com/|pan\\.quark\\.cn/s/|123pan\\.c(?:om|n)|123684\\.com|123865\\.com" +
            "|123912\\.com|123592\\.com|mega\\.(?:nz|co\\.nz|io)/|mypikpak\\.(?:com|net)/s/|magnet:\\?|\\.torrent\\b", RegexOption.IGNORE_CASE)

        /** 一个分享的编号（判断是不是已经在列表里） */
        fun linkKey(link: JSONObject) = "${link.optString("provider")}:${link.optString("id")}"

        fun isPanUrl(url: String) = PAN_URL.containsMatchIn(url)
        fun hasPanLink(text: String) = PAN_TEXT.containsMatchIn(text)
    }

    init {
        runCatching {
            val arr = JSONArray(prefs.getString("batches", "[]"))
            for (i in 0 until arr.length()) arr.getJSONObject(i).let {
                if (batches.any { b -> b.id == it.getLong("id") }) it.put("id", newBatchId())      // 旧版本存下的重复编号
                batches.add(PanBatch.from(it))
            }
        }
        PanEngine.onTasks = { checkBatches(); NetGuard.onPanTasks(); keepRunning() }
        PanEngine.onCaptcha = { fetchCaptcha() }
        PanEngine.onAddProgress = { p ->
            val sid = p.optString("sessionId")
            shares.firstOrNull { it.adding && it.session == sid }?.let {
                it.addNote = "正在读取文件夹：已读 ${p.optInt("folders")} 个，找到 ${p.optInt("files")} 个文件"
            }
            shares.firstOrNull { it.treeLoading && it.session == sid }?.let {      // 搜索时读取全部文件夹
                it.treeNote = "正在读取文件夹：已读 ${p.optInt("folders")} 个…"
            }
        }
        PanEngine.onListProgress = { onListProgress(it) }
        PanEngine.onTgScanProgress = { vm.tg.onScanProgress(it) }
        PanEngine.onReady = { onReady() }
        PanEngine.start(app)
    }

    /** 引擎自己接着下的（重新打开 App 时没下完的），和重新打开时还在等 Wi-Fi 的：也要有前台服务，
     *  没有的话切到后台、锁屏就被系统停住了。回到 App 时也调一次：App 不在前面时系统不让启动 */
    fun keepRunning() {
        if (!DownloadService.running && (PanEngine.activeCount > 0 || NetGuard.holding)) runCatching { DownloadService.start(app) }
    }

    private fun onReady() {
        refreshAccounts()
        vm.tg.onReady()
        if (!started) {
            started = true
            // 上次就已经全部下完的批次：和视频一样，重新打开 App 后不再列在「下载」页
            batches.filter { it.state == "done" }.forEach {
                PanEngine.call("removeMany", JSONObject().put("ids", JSONArray(it.taskIds)).put("deleteFile", false))
                batches.remove(it)
            }
            saveBatches()
        }
    }

    /** 新的一批的编号。不能直接用当前时间：「全部下载」时好几批会在同一毫秒加进来，编号一样，「下载」页一打开就闪退
     * （列表不允许重复的 key），而且编号存在手机里，重开 App 还是闪退（2.7.1 及以前，GitHub #28） */
    fun newBatchId() = maxOf(System.currentTimeMillis(), (batches.maxOfOrNull { it.id } ?: 0L) + 1)

    /** Telegram 的一批下载（TgModel.download）也放进这里，和网盘的批次一起显示进度 */
    fun addBatch(b: PanBatch) {
        batches.add(b)
        saveBatches()
    }

    private fun saveBatches() {
        prefs.edit().putString("batches", JSONArray(batches.map { it.toJson() }).toString()).apply()
    }

    // ---------------------------------------------------------------- 首页：分享卡片
    /** 加入识别到的分享（已经在列表里的不重复加，上次没打开的再打开一次），返回开始解析的个数 */
    fun addShares(links: List<JSONObject>, batch: Int): Int {
        var n = 0
        var again = 0
        for (link in links) {
            val old = shares.firstOrNull { it.key == linkKey(link) }
            if (old != null) {
                if (old.state in setOf("error", "password")) { open(old, link.optString("pwd").ifEmpty { old.pwd }); again++ }
                continue
            }
            val s = PanShare(seq.getAndIncrement(), link, batch)
            shares.add(n, s)
            open(s)
            n++
        }
        return n + again
    }

    fun open(s: PanShare, pwd: String = s.pwd) {
        s.pwd = pwd
        s.state = "opening"
        s.error = ""
        if (s.treeReq != 0L) PanEngine.cancel(s.treeReq)
        s.treeReq = 0
        s.treeLoading = false
        if (s.session.isNotEmpty()) PanEngine.call("closeShare", JSONObject().put("sessionId", s.session))
        s.session = ""
        s.req = PanEngine.call("openShare", JSONObject().put("link", s.link).put("pwd", pwd)) { r, e ->
            s.req = 0
            val res = r as? JSONObject
            when {
                e.isNotEmpty() || res == null -> { s.state = "error"; s.error = e.ifEmpty { "打开分享失败" } }
                res.optBoolean("needPassword") -> {
                    s.state = "password"
                    s.pwdLabel = res.optString("passwordLabel").ifEmpty { "提取码" }
                    s.pwdWrong = res.optBoolean("wrongPassword")
                }
                else -> {
                    s.session = res.optString("sessionId")
                    s.note = res.optString("downloadNote")
                    val entries = res.optJSONArray("entries") ?: JSONArray()
                    s.roots.clear()
                    for (i in 0 until entries.length()) s.roots.add(PanNode(entries.getJSONObject(i), 0, null))
                    s.query = ""
                    s.treeNote = ""
                    s.treeAsked.clear()
                    s.autoOpen.clear()
                    s.title = res.optString("title").ifEmpty { s.roots.firstOrNull()?.name ?: s.link.optString("url") }
                    s.state = "list"
                    recordParse(s)
                }
            }
        }
    }

    /** 分享打开成功：记一条解析记录（历史记录页 + 网盘分区，以后点一下就能重新解析） */
    private fun recordParse(s: PanShare) {
        val files = s.roots.filter { !it.isDir }
        val dirs = s.roots.size - files.size
        val size = files.sumOf { maxOf(0L, it.size) }
        val info = listOfNotNull(if (dirs > 0) "$dirs 个文件夹" else null, if (files.isNotEmpty()) "${files.size} 个文件" else null,
            if (size > 0) fmtSize(size) else null).joinToString(" · ")
        vm.viewModelScope.launch(Dispatchers.IO) {
            runCatching {
                PyBridge.parseAdd("pan", "pan:${s.provider}:${s.linkId}", s.title, s.name, "", s.shareUrl(), info, s.roots.size, size)
            }
            vm.afterParseRecorded()
        }
    }

    fun remove(s: PanShare) {
        if (s.req != 0L) PanEngine.cancel(s.req)
        if (s.treeReq != 0L) PanEngine.cancel(s.treeReq)
        if (s.session.isNotEmpty()) PanEngine.call("closeShare", JSONObject().put("sessionId", s.session))
        shares.remove(s)
    }

    fun clear() = shares.toList().forEach { remove(it) }

    // ---- 文件树
    fun expand(s: PanShare, n: PanNode) {
        if (!n.isDir) return
        n.expanded = !n.expanded
        if (!n.expanded || n.loaded || n.loading) return
        n.loading = true
        n.loadNote = ""
        PanEngine.call("listDir", JSONObject().put("sessionId", s.session).put("dirId", n.id)) { r, e ->
            n.loading = false
            n.loadNote = ""
            if (e.isNotEmpty()) {
                n.expanded = false
                n.children.clear()
                if (n.state == ToggleableState.Indeterminate) n.state = n.restState
                vm.toast("读取文件夹失败：$e")
                if ("过期" in e) open(s)
                return@call
            }
            n.loaded = true
            // 大文件夹先显示了第一页（见 onListProgress）：那些行原样留着（勾选、展开都不变），后面的接上
            val arr = r as? JSONArray ?: JSONArray()
            val old = n.children.associateBy { it.id }
            val all = List(arr.length()) { i ->
                val o = arr.getJSONObject(i)
                old[o.optString("id")] ?: child(n, o)
            }
            n.children.clear()
            n.children.addAll(all)
            if (old.isNotEmpty()) updateUp(n)
        }
    }

    private fun child(parent: PanNode, o: JSONObject) =
        PanNode(o, parent.depth + 1, parent).also { it.state = parent.restState; it.restState = parent.restState }

    /** 大文件夹（几千个文件）要分很多页读：第一页一到就先显示出来，之后在文件夹那一行显示读到了多少 */
    private fun onListProgress(p: JSONObject) {
        val sid = p.optString("sessionId")
        val s = shares.firstOrNull { it.session.isNotEmpty() && it.session == sid } ?: return
        val n = findNode(s.roots, p.optString("dirId")) ?: return
        if (!n.loading || n.loaded) return
        val loaded = p.optInt("loaded")
        val total = p.optInt("total")
        n.loadNote = if (total > 0) "读取中 $loaded/$total" else "读取中 $loaded 项"
        val arr = p.optJSONArray("entries") ?: return
        if (n.children.isNotEmpty()) return
        for (i in 0 until arr.length()) n.children.add(child(n, arr.getJSONObject(i)))
    }

    private fun findNode(list: List<PanNode>, id: String): PanNode? {
        for (n in list) {
            if (n.id == id) return n
            if (n.children.isNotEmpty()) findNode(n.children, id)?.let { return it }
        }
        return null
    }

    fun toggle(n: PanNode) {
        setDown(n, if (n.state == ToggleableState.On) ToggleableState.Off else ToggleableState.On)
        updateUp(n.parent)
    }

    private fun setDown(n: PanNode, st: ToggleableState) {
        n.state = st
        n.restState = st
        n.children.forEach { setDown(it, st) }
    }

    private fun updateUp(p: PanNode?) {
        if (p == null || p.children.isEmpty()) return
        p.state = when {
            p.children.all { it.state == ToggleableState.On } -> ToggleableState.On
            p.children.all { it.state == ToggleableState.Off } -> ToggleableState.Off
            else -> ToggleableState.Indeterminate
        }
        updateUp(p.parent)
    }

    /** 全选 / 全不选；搜索时只管搜到的那些 */
    fun setAll(s: PanShare, on: Boolean) {
        val st = if (on) ToggleableState.On else ToggleableState.Off
        if (s.q.isEmpty()) s.roots.forEach { setDown(it, st) }
        else matches(s).forEach { setDown(it, st); updateUp(it.parent) }
    }

    // ---- 搜索（网盘文件太多时按文件名找）
    fun search(s: PanShare, text: String) {
        s.query = text
        if (s.q.isEmpty()) {
            s.autoOpen.forEach { it.expanded = false }
            s.autoOpen.clear()
            return
        }
        // 还没读过的文件夹（每一层）一次读完，读完再搜一遍
        val need = unloadedDirs(s.roots, ArrayList()).filter { it !in s.treeAsked }
        if (need.isNotEmpty() && s.treeReq == 0L && s.session.isNotEmpty()) {
            s.treeAsked.addAll(need)
            s.treeLoading = true
            s.treeNote = "正在读取文件夹…"
            s.treeReq = PanEngine.call("listTree", JSONObject().put("sessionId", s.session).put("ids", JSONArray(need))) { r, e ->
                s.treeReq = 0
                s.treeLoading = false
                if (e.isNotEmpty()) {
                    s.treeNote = "有的文件夹没读出来：$e"
                    return@call
                }
                val res = r as? JSONObject ?: JSONObject()
                fill(s.roots, res.optJSONObject("dirs") ?: JSONObject())
                s.treeNote = when {
                    res.optBoolean("truncated") -> "文件太多，只搜了前 2 万个"
                    res.optInt("failed") > 0 -> "${res.optInt("failed")} 个文件夹没读出来"
                    else -> ""
                }
                if (s.q.isNotEmpty()) openHits(s)
            }
        }
        openHits(s)
    }

    private fun unloadedDirs(list: List<PanNode>, out: MutableList<String>): List<String> {
        for (n in list) if (n.isDir) {
            if (n.loaded || n.loading) unloadedDirs(n.children, out) else out.add(n.id)
        }
        return out
    }

    /** 把 listTree 读出来的内容（文件夹 ID → 里面的条目）填进还没读过的文件夹，一层层往下 */
    private fun fill(list: List<PanNode>, dirs: JSONObject) {
        for (n in list) {
            if (!n.isDir) continue
            if (!n.loaded && !n.loading) {
                val arr = dirs.optJSONArray(n.id) ?: continue
                n.loaded = true
                n.children.clear()
                for (i in 0 until arr.length()) n.children.add(child(n, arr.getJSONObject(i)))
            }
            fill(n.children, dirs)
        }
    }

    /** 里面有搜到东西的文件夹自动展开（文件夹本身名字搜到时不往里展开，和电脑版一样） */
    private fun openHits(s: PanShare) {
        val q = s.q
        fun walk(list: List<PanNode>, showAll: Boolean): Boolean {
            var any = false
            for (n in list) {
                val hit = q in n.lname
                val inner = n.children.isNotEmpty() && walk(n.children, showAll || hit)
                if (inner && !hit && !showAll && !n.expanded) {
                    n.expanded = true
                    s.autoOpen.add(n)
                }
                if (hit || inner) any = true
            }
            return any
        }
        walk(s.roots, false)
    }

    /** 搜到的条目（文件夹名字搜到时就是文件夹本身，不再往里找） */
    fun matches(s: PanShare): List<PanNode> {
        val q = s.q
        val out = ArrayList<PanNode>()
        fun walk(list: List<PanNode>) {
            for (n in list) if (q in n.lname) out.add(n) else if (n.isDir) walk(n.children)
        }
        if (q.isNotEmpty()) walk(s.roots)
        return out
    }

    /** 搜到几个（每一层都算，和电脑版一样） */
    fun hitCount(s: PanShare): Int {
        val q = s.q
        fun count(list: List<PanNode>): Int = list.sumOf { (if (q in it.lname) 1 else 0) + count(it.children) }
        return if (q.isEmpty()) 0 else count(s.roots)
    }

    /** 只勾搜到的，别的全部取消 */
    fun selectOnly(s: PanShare) {
        val hits = matches(s)
        s.roots.forEach { setDown(it, ToggleableState.Off) }
        hits.forEach { setDown(it, ToggleableState.On); updateUp(it.parent) }
    }

    /** 勾选的条目（整个勾上的文件夹只给文件夹本身，由引擎展开） */
    fun picked(s: PanShare): List<PanNode> {
        val out = ArrayList<PanNode>()
        fun walk(list: List<PanNode>) {
            for (n in list) when (n.state) {
                ToggleableState.On -> out.add(n)
                ToggleableState.Indeterminate -> walk(n.children)
                else -> {}
            }
        }
        walk(s.roots)
        return out
    }

    /** 文件树里现在能看到的行（展开的文件夹带上里面的内容）。
     *  搜索中：只有名字里有搜索词的和它们的上级文件夹；文件夹名字搜到时里面的照常显示（展开了才看得到） */
    fun visible(s: PanShare): List<PanNode> {
        val out = ArrayList<PanNode>()
        val q = s.q
        if (q.isNotEmpty()) {
            val below = HashSet<PanNode>()      // 里面（任意一层）有搜到的东西的文件夹
            fun mark(list: List<PanNode>): Boolean {
                var any = false
                for (n in list) {
                    val inner = n.children.isNotEmpty() && mark(n.children)
                    if (inner) below.add(n)
                    if (inner || q in n.lname) any = true
                }
                return any
            }
            mark(s.roots)
            fun walk(list: List<PanNode>, showAll: Boolean) {
                for (n in list) {
                    val hit = q in n.lname
                    if (!showAll && !hit && n !in below) continue
                    out.add(n)
                    if (n.expanded) walk(n.children, showAll || hit)
                }
            }
            walk(s.roots, false)
            return out
        }
        fun walk(list: List<PanNode>) {
            for (n in list) {
                out.add(n)
                if (n.expanded) walk(n.children)
            }
        }
        walk(s.roots)
        return out
    }

    /** 勾选的文件各有多大（点开过的文件夹连里面的一起算），以及几个文件夹没读过、不知道里面多大 */
    fun pickedSizes(s: PanShare): Pair<List<Long>, Int> {
        val sizes = ArrayList<Long>()
        var unknown = 0
        fun walk(list: List<PanNode>) {
            for (n in list) {
                if (n.state == ToggleableState.Off) continue
                if (!n.isDir) { sizes.add(maxOf(0L, n.size)); continue }
                if (!n.loaded) unknown++
                walk(n.children)
            }
        }
        walk(s.roots)
        return sizes to unknown
    }

    /** 问引擎：勾选的这些要不要先转存到自己网盘、空间够不够（文字由引擎写，电脑和手机用同一份） */
    fun askStage(s: PanShare, sizes: List<Long>, folders: Int) {
        val seq = ++s.stageSeq
        PanEngine.call("stageNote", JSONObject().put("sessionId", s.session).put("sizes", JSONArray(sizes)).put("folders", folders)) { r, _ ->
            if (seq != s.stageSeq) return@call
            val o = r as? JSONObject
            s.stage = o?.optString("text").orEmpty()
            s.stageWarn = o?.optBoolean("warn") == true
            s.stageLogin = o?.optBoolean("login") == true
        }
    }

    // ---- 下载
    /** BT 种子放在「下载/链接解析下载器/BT 种子」（和「网盘」「Telegram」并列），网盘的在「网盘/<网盘名>」 */
    fun saveDir(provider: String) = if (provider == "torrent") File(PanEngine.downloadRoot().parentFile, "BT 种子").path
        else File(PanEngine.downloadRoot(), PAN_PROVIDERS[provider] ?: provider).path

    fun download(s: PanShare) {
        if (s.adding || s.state != "list") return
        // 文件夹还没读完、又只勾了里面的一部分：要等读完才知道勾了哪些
        if (visible(s).any { it.loading && it.state == ToggleableState.Indeterminate }) {
            vm.toast("文件夹还在读取，读完再点下载"); return
        }
        val picked = picked(s)
        if (picked.isEmpty()) { vm.toast("还没有勾选要下载的文件"); return }
        if (s.note.isNotEmpty()) { vm.toast(s.note); return }
        val dir = File(saveDir(s.provider))
        if (!dir.isDirectory && !dir.mkdirs()) {
            vm.toast("没法写入「下载/${Storage.FOLDER}/网盘」：请在系统设置里允许本应用使用存储空间")
            return
        }
        s.adding = true
        s.addNote = "正在添加…"
        // BT：一个种子一个任务，标题就是种子名（下下来就是这个名字的文件夹）
        val title = if (s.provider == "torrent") s.title.ifEmpty { picked[0].name }
            else if (picked.size == 1) picked[0].name else "${s.title.ifEmpty { picked[0].name }} 等 ${picked.size} 项"
        val entries = JSONArray(picked.map { it.entry })
        s.req = PanEngine.call("addShareTasks", JSONObject().put("sessionId", s.session).put("entries", entries)
            .put("saveDir", dir.path)) { r, e ->
            s.req = 0
            s.adding = false
            s.addNote = ""
            if (e.isNotEmpty()) {
                if ("过期" in e) { vm.toast("解析结果过期了，已重新打开分享，请再点一次下载"); open(s) }
                else vm.toast("添加失败：$e")
                return@call
            }
            val res = r as? JSONObject ?: return@call
            val added = res.optJSONArray("added") ?: JSONArray()
            val errors = res.optJSONArray("errors")?.length() ?: 0
            if (added.length() == 0) { vm.toast("没有加入任何文件" + if (errors > 0) "：${res.getJSONArray("errors").getString(0)}" else ""); return@call }
            val ids = List(added.length()) { added.getJSONObject(it).optString("id") }
            for (i in 0 until added.length()) PanTask.from(added.getJSONObject(i)).let { PanEngine.tasks.putIfAbsent(it.id, it) }
            val b = PanBatch(newBatchId(), s.provider, title, s.shareUrl(), dir.path, ids, System.currentTimeMillis(), "active")
            if (vm.cloud.wanted) vm.cloud.flagBatch(b.id)        // 开着「同时上传」：下完传到谷歌云盘
            batches.add(b)
            s.batchIds.add(b.id)
            saveBatches()
            DownloadService.start(app)
            vm.toast(if (s.provider == "torrent") "✓ 已开始下载：$title，进度在通知栏"
                     else "✓ 已开始下载 ${ids.size} 个文件，进度在通知栏" + if (errors > 0) "（$errors 个没加进去）" else "")
        }
    }

    // ---------------------------------------------------------------- 批次（下载页）
    fun stats(b: PanBatch): BatchStats {
        val ts = b.tasks()
        var size = 0L; var dl = 0L; var speed = 0L
        for (t in ts) {
            if (t.size > 0) size += t.size
            dl += if (t.status == "completed" && t.size > 0) t.size else maxOf(0L, t.downloaded)
            if (t.status == "running") speed += t.speed
        }
        return BatchStats(ts.size, ts.count { it.status == "completed" }, ts.count { it.status == "failed" },
            ts.count { it.status == "running" }, ts.count { it.status == "queued" }, ts.count { it.status == "paused" },
            size, dl, speed, ts.count { it.verified.isNotEmpty() }, ts.firstOrNull { it.status == "running" && it.phase.isNotEmpty() }?.phase ?: "",
            ts.sumOf { if (it.files > 0) it.files else 1 }, ts.count { it.status == "paused" && NetGuard.isHeld(it.id) },
            failedReason(ts), b.provider in PAN_LOGIN_PROVIDERS && ts.any { it.status == "failed" && it.needLogin })
    }

    /** 失败的原因：大家都一样的只说一遍；不一样的写上是哪个文件，最多列 3 个（和电脑版 failed_reason 一样） */
    private fun failedReason(ts: List<PanTask>): String {
        val by = ts.filter { it.status == "failed" }.groupBy { it.error.ifEmpty { "下载失败" } }
        if (by.size < 2) return by.keys.firstOrNull().orEmpty()
        val lines = by.map { (e, l) -> "「${l[0].name}」" + (if (l.size > 1) "等 ${l.size} 个" else "") + "：$e" }
        return (lines.take(3) + if (lines.size > 3) listOf("……") else emptyList()).joinToString("\n")
    }

    private fun checkBatches() {
        if (!PanEngine.alive || !PanEngine.tasksLoaded) return
        vm.tg.onTasks()
        var changed = false
        for (b in batches.toList()) {
            if (b.state != "active") continue
            val st = stats(b)
            if (st.total == 0) { batches.remove(b); changed = true; continue }      // 任务都被删了
            if (st.active > 0 || st.paused > 0) continue
            if (st.done == st.total) {
                b.state = "done"
                changed = true
                val what = when (b.provider) { "telegram" -> "Telegram"; "torrent" -> "BT "; else -> "网盘" }
                vm.toast("✓ ${what}下载完成：${b.title}")
                Notifier.panDone(app, b.title, st.files, b.saveDir, what)
                vm.cloud.batchFinished(b)
            } else if (st.failed > 0 && warned[b.id] != st.failed) {
                warned[b.id] = st.failed
                vm.toast("${b.title}：" + (if (st.total > 1) "${st.failed} 个文件下载失败" else "下载失败") + "，可以在「下载」页重试")
            }
        }
        if (changed) saveBatches()
    }

    private fun ids(b: PanBatch, vararg statuses: String) = b.tasks().filter { it.status in statuses }.map { it.id }

    fun pause(b: PanBatch) {
        val list = ids(b, "running", "queued")
        NetGuard.userPausedPan(list)           // 用户自己暂停的：连回 Wi-Fi 时不替用户继续
        PanEngine.call("pauseMany", JSONObject().put("ids", JSONArray(list)))
    }

    fun resume(b: PanBatch) {
        val list = ids(b, "paused", "failed")
        NetGuard.userResumedPan(list)          // 用户自己点的继续：在移动数据下也照下
        PanEngine.call("resumeMany", JSONObject().put("ids", JSONArray(list)))
        DownloadService.start(app)
    }

    fun retryTask(t: PanTask) {
        NetGuard.userResumedPan(listOf(t.id))
        PanEngine.call("resume", JSONObject().put("id", t.id))
        DownloadService.start(app)
    }

    /** 删除这一批任务；deleteFiles：连同已下载的文件一起删 */
    fun delete(b: PanBatch, deleteFiles: Boolean) {
        val paths = if (deleteFiles) b.tasks().mapNotNull { it.filePath.takeIf { p -> p.isNotEmpty() } } else emptyList()
        PanEngine.call("removeMany", JSONObject().put("ids", JSONArray(b.taskIds)).put("deleteFile", deleteFiles)) { _, _ ->
            // 文件删掉了：让相册 / 音乐 App 里也去掉（扫描一个已经不存在的文件 = 从系统媒体库里删掉这一条）
            if (paths.isNotEmpty()) {
                runCatching { android.media.MediaScannerConnection.scanFile(app, paths.toTypedArray(), null, null) }
                vm.tg.onFilesDeleted(paths)
            }
        }
        batches.remove(b)
        shares.forEach { it.batchIds.remove(b.id) }
        saveBatches()
    }

    /** 「清除已结束」：全部下完的批次从列表移除（文件保留） */
    fun clearFinished() = batches.filter { it.state == "done" }.forEach { delete(it, false) }

    val anyActive get() = PanEngine.activeCount > 0

    // ---------------------------------------------------------------- 账号 / 扫码登录
    /** check：再去问每个登录过的网盘，登录还有没有效（打开设置页时）。以前只看本机存没存，早就失效了也写着「已登录」 */
    fun refreshAccounts(check: Boolean = false) {
        PanEngine.call("accounts") { r, _ ->
            val arr = r as? JSONArray ?: return@call
            accounts = List(arr.length()) { PanAccount.from(arr.getJSONObject(it)) }
            if (check) accounts.filter { it.loggedIn }.forEach { checkAccount(it.provider) }
        }
    }

    /** 10 分钟内问过的引擎不再问，直接给结果（上次说失效了的，隔半分钟就再问） */
    private fun checkAccount(provider: String) {
        PanEngine.call("refreshAccount", JSONObject().put("provider", provider)) { r, e ->
            val got = (r as? JSONObject)?.takeIf { e.isEmpty() }?.let { PanAccount.from(it) }
            val was = accounts.firstOrNull { it.provider == provider && it.loggedIn }
            // 问的时候退出了登录：不能又写成登录着
            accounts = accounts.map { if (it.provider != provider || !it.loggedIn) it else got ?: it.copy(offline = true) }
            if (got != null && was != null && was.expired != got.expired) recheckShares(provider)
        }
    }

    /** 登录状态变了：已经打开的分享重新看一下能不能下 */
    private fun recheckShares(provider: String) = shares.filter { it.provider == provider && it.state == "list" }.forEach { s ->
        s.stageAgain++
        PanEngine.call("downloadNote", JSONObject().put("sessionId", s.session)) { r, e ->
            if (e.isNotEmpty()) open(s) else s.note = (r as? String).orEmpty()
        }
    }

    fun startLogin(provider: String) {
        if (!PanEngine.alive) { vm.toast(PanEngine.error.ifEmpty { "网盘解析组件还没启动好，请稍后再试" }); return }
        val l = PanLogin(provider)
        login = l
        requestQr(l)
    }

    fun requestQr(l: PanLogin) {
        l.status = if (l.web) "正在连接 ${l.name}…" else "正在获取二维码…"
        l.expired = false
        l.image = null
        l.link = ""
        l.link2 = ""
        PanEngine.call("startQR", JSONObject().put("provider", l.provider)) { r, e ->
            val o = r as? JSONObject
            if (e.isNotEmpty() || o == null) { l.status = (if (l.web) "连不上：" else "获取二维码失败：") + e; l.expired = true; return@call }
            l.qrId = o.optString("id")
            l.hint = o.optString("hint")
            if (l.web) {
                l.link = o.optString("link")
                l.link2 = o.optString("link2")
                l.status = "等你在浏览器里授权…"
                return@call
            }
            val bytes = runCatching { android.util.Base64.decode(o.optString("image").substringAfter(","), android.util.Base64.DEFAULT) }.getOrNull()
            l.png = bytes
            l.image = bytes?.let { android.graphics.BitmapFactory.decodeByteArray(it, 0, it.size)?.asImageBitmap() }
            l.status = "等待扫码…"
        }
    }

    /** 打开 PikPak 的授权页。授权完浏览器会跳回本 App 在本机开的临时地址，所以这时候 App 不能被系统冻结（前台服务保持运行） */
    fun openLogin(l: PanLogin, url: String) {
        CloudKeepAlive.signingIn(l.name)
        DownloadService.start(app)
        if (openBrowser(app, url)) return
        CloudKeepAlive.signedIn()
        vm.toast("打不开浏览器：手机上没有装浏览器，或者被停用了")
    }

    /** 查一次扫码结果（登录窗口每 2 秒调一次） */
    fun pollQr(l: PanLogin) {
        if (l.qrId.isEmpty() || l.expired || login !== l) return
        PanEngine.call("pollQR", JSONObject().put("provider", l.provider).put("qrId", l.qrId)) { r, e ->
            if (login !== l) return@call
            val o = r as? JSONObject
            if (e.isNotEmpty() || o == null) { l.status = "查询失败：$e"; return@call }
            when (o.optString("state")) {
                "waiting" -> l.status = if (l.web) "等你在浏览器里授权…" else "等待扫码…"
                "scanned" -> l.status = "已扫码，请在手机上确认登录"
                "expired" -> { l.status = if (l.web) "等得太久，这次登录已经失效" else "二维码已过期"; l.expired = true }
                "rejected" -> {
                    l.status = o.optString("message").ifEmpty { if (l.web) "没有登录成功" else "已在手机上取消" }
                    l.expired = true
                }
                "confirmed" -> loggedIn(l.provider, o.optJSONObject("account"))
            }
            if (l.expired) CloudKeepAlive.signedIn()
        }
    }

    fun loginToken(provider: String, token: String) {
        PanEngine.call("loginToken", JSONObject().put("provider", provider).put("token", token.trim())) { r, e ->
            if (e.isNotEmpty()) vm.toast("登录失败：$e") else loggedIn(provider, r as? JSONObject)
        }
    }

    private fun loggedIn(provider: String, acc: JSONObject?) {
        login = null
        val who = acc?.optString("nickname").orEmpty()
        val vip = acc?.optString("vip").orEmpty()
        vm.toast("✓ 已${PanLogin(provider).title}" + (if (who.isNotEmpty()) "：$who" else "") + (if (vip.isNotEmpty()) "（$vip）" else ""))
        refreshAccounts()
        recheckShares(provider)
        // 之前因为没登录、登录失效而失败的：登录好了接着下，不用一个个点重试。不是用户自己点的继续：正在用流量的话，流量保护照样先拦下来问
        val again = PanEngine.tasks.values.filter { it.provider == provider && it.status == "failed" && it.needLogin }.map { it.id }
        if (again.isNotEmpty()) {
            PanEngine.call("resumeMany", JSONObject().put("ids", JSONArray(again)))
            runCatching { DownloadService.start(app) }      // 人还在网盘 App 里扫码时，安卓 12 起可能不让从后台启动
        }
    }

    fun logout(provider: String) {
        PanEngine.call("logout", JSONObject().put("provider", provider)) { _, _ -> refreshAccounts() }
    }

    // ---------------------------------------------------------------- 验证码
    private fun fetchCaptcha() {
        if (captcha != null && !captchaBusy) return
        PanEngine.call("pendingCaptchas") { r, _ ->
            val arr = r as? JSONArray ?: return@call
            if (arr.length() > 0 && (captcha == null || captchaBusy)) { captcha = arr.getJSONObject(0); captchaBusy = false }
        }
    }

    /** 看不清，换一张（不算答错）。新图来之前窗口留着 */
    fun refreshCaptcha() {
        val c = captcha ?: return
        if (captchaBusy) return
        captchaBusy = true
        PanEngine.call("refreshCaptcha", JSONObject().put("id", c.optString("id"))) { _, err ->
            if (err.isNotEmpty()) { captcha = null; captchaBusy = false; fetchCaptcha() }        // 等太久，这张已经作废
        }
    }

    fun answerCaptcha(code: String?) {
        val c = captcha ?: return
        captcha = null
        captchaBusy = false
        if (code.isNullOrBlank()) PanEngine.call("cancelCaptcha", JSONObject().put("id", c.optString("id")))
        else PanEngine.call("submitCaptcha", JSONObject().put("id", c.optString("id")).put("code", code.trim()))
        fetchCaptcha()      // 可能还有下一个
    }

    // ---------------------------------------------------------------- 网盘下载设置
    fun setting(key: String): Int = PanEngine.settings.optInt(key)

    fun changeSetting(key: String, value: Int) {
        val st = JSONObject(PanEngine.settings.toString()).put(key, value)
        PanEngine.call("saveSettings", JSONObject().put("settings", st)) { r, e ->
            if (e.isNotEmpty()) vm.toast("保存失败：$e")
            refreshSettings()
        }
    }

    var settingsVersion by mutableStateOf(0)
        private set

    private fun refreshSettings() {
        PanEngine.call("getSettings") { r, _ ->
            (r as? JSONObject)?.let { PanEngine.updateSettings(it); settingsVersion++ }
        }
    }
}
