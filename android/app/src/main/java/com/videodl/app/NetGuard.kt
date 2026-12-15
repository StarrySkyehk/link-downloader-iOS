package com.videodl.app

import android.content.Context
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.util.Log
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import org.json.JSONArray
import org.json.JSONObject

/**
 * 流量保护：盯着系统的默认网络。从 Wi-Fi 换到移动数据（或连上「按流量计费」的热点）时，按设置「用移动数据时」
 * 暂停正在下的任务（视频、网盘、BT、Telegram、软件自己的新版安装包），连回 Wi-Fi 自动继续。在移动数据下新加的下载也一样先暂停着。
 *  - ask（默认）：暂停并问【继续用流量下载】【等连上 Wi-Fi】；选了继续，这段用移动数据的时间里不再问
 *    （连上 Wi-Fi 满 1 分钟后忘掉，下次换到移动数据再问；Wi-Fi 信号边缘来回切换时不反复问）
 *  - continue：照常下载
 *  - wifi：只用 Wi-Fi 下载，换到移动数据就暂停，不弹窗（通知里仍可以让暂停的这些继续）
 * 只恢复「流量保护暂停的」任务，用户自己暂停的不动；用户在移动数据下自己点了「继续」的任务不再拦。
 * 状态只在主线程改。
 */
object NetGuard {
    private const val TAG = "net-guard"

    /** 当前默认网络是不是计费网络（移动数据、按流量计费的热点）。断网时保持上一次的值 */
    var metered by mutableStateOf(false)
        private set
    /** 设置「用移动数据时」：ask / continue / wifi */
    var mode by mutableStateOf("ask")
        private set
    /** 这段用移动数据的时间里选过「继续用流量下载」 */
    var allowMetered by mutableStateOf(false)
        private set
    /** 界面上要弹「正在用移动数据」的对话框 */
    var asking by mutableStateOf(false)
        private set
    var onMessage: ((String) -> Unit)? = null

    /**
     * 流量保护暂停的网盘引擎任务（网盘、BT、Telegram）。连回 Wi-Fi 时还没停下来的（例如 BT 正在核对数据，
     * 要等一会儿才真正停）留在这里，停下来后马上接着下（[onPanTasks]）
     */
    private val heldPan = mutableSetOf<String>()
    private var restored = false        // 上次关掉 App 时还在等 Wi-Fi 的，已经接上了
    private val exemptPan = mutableSetOf<String>()    // 用户在移动数据下自己点了继续的网盘任务
    private val main = Handler(Looper.getMainLooper())
    private var appCtx: Context? = null
    private var told = false            // 提醒过「下载已暂停」，还没收掉

    /** 在不计费的网络上待满 1 分钟：忘掉「继续用流量」的选择和用户自己点过继续的任务，下次换到移动数据重新拦 */
    private val forgetConsent = Runnable {
        allowMetered = false
        exemptPan.clear()
        DownloadRepo.tasks.forEach { it.exemptNet = false }
        AppUpdate.forgetConsent()
    }

    /** 现在不该用流量下载 */
    val blocked get() = metered && when (mode) { "continue" -> false; "wifi" -> true; else -> !allowMetered }

    /** 有流量保护暂停着的任务（前台服务据此保持运行：连回 Wi-Fi 时才能自动继续） */
    val holding get() = DownloadRepo.tasks.any { it.status == "paused" && it.heldByNet } ||
        heldPan.any { PanEngine.tasks[it]?.status == "paused" } || AppUpdate.held

    fun attach(ctx: Context) {
        if (appCtx != null) return
        appCtx = ctx.applicationContext
        val cm = ctx.getSystemService(ConnectivityManager::class.java) ?: return
        runCatching {
            cm.registerDefaultNetworkCallback(object : ConnectivityManager.NetworkCallback() {
                override fun onCapabilitiesChanged(network: Network, caps: NetworkCapabilities) = onMetered(!free(caps))
            }, main)
        }.onFailure { Log.w(TAG, "监听网络失败", it) }
    }

    /** 这个网络不计费（Wi-Fi、网线） */
    private fun free(caps: NetworkCapabilities): Boolean {
        if (caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_NOT_METERED)) return true
        if (Build.VERSION.SDK_INT >= 30 && caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_TEMPORARILY_NOT_METERED)) return true
        // 开着 VPN（翻墙）时，默认网络是 VPN。多数 VPN App 没声明「不计费」，系统就把 VPN 一律算成计费网络，
        // 在家连着 Wi-Fi 也是。VPN 的网络信息里带着它底下实际走的网络类型，按这个判断：只有走移动数据才算计费
        if (caps.hasTransport(NetworkCapabilities.TRANSPORT_VPN))
            return caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) ||
                caps.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET) ||
                !caps.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR)
        return false
    }

    fun changeMode(m: String) {
        val old = blocked
        mode = m
        if (old && !blocked) release() else if (!old && blocked) check()
    }

    private fun onMetered(m: Boolean) {
        if (m == metered) return
        metered = m
        main.removeCallbacks(forgetConsent)
        if (!m) {
            main.postDelayed(forgetConsent, 60_000)
            release()
        } else check()
    }

    /**
     * 不该用流量时，把正在下 / 排队的都暂停（网络变成计费、改了设置、网盘引擎的任务有变化时调用；前台服务每秒也调一次）。
     * 暂停了新任务时提醒用户。
     */
    fun check() {
        if (!blocked || appCtx == null) return
        var n = DownloadRepo.tasks.filter { it.status == "queued" || it.status == "running" }
            .count { DownloadRepo.pause(it, byNet = true) }
        val pan = PanEngine.tasks.values.filter { it.active && it.id !in exemptPan && it.id !in heldPan }.map { it.id }
        if (pan.isNotEmpty()) {
            heldPan += pan
            saveHeld()
            PanEngine.call("pauseMany", JSONObject().put("ids", JSONArray(pan)))
            n += pan.size
        }
        if (AppUpdate.pauseForNet()) n++
        if (n > 0) held()
    }

    /** 有任务被流量保护暂停了：问用户（ask）+ 通知栏提醒，前台服务保持运行 */
    fun held() {
        val ctx = appCtx ?: return
        if (mode == "ask") asking = true
        told = true
        Notifier.metered(ctx, remaining())
        DownloadService.start(ctx)
    }

    /** 连回不计费的网络，或者用户同意用流量：恢复流量保护暂停的任务 */
    private fun release() {
        asking = false
        val ctx = appCtx ?: return
        Notifier.cancelMetered(ctx)
        val videos = DownloadRepo.tasks.filter { it.status == "paused" && it.heldByNet }
        videos.forEach { DownloadRepo.resume(it) }
        val pan = resumeHeldPan()
        val update = AppUpdate.resumeFromNet()
        if (videos.isNotEmpty() || pan > 0 || update) {
            DownloadService.start(ctx)
            onMessage?.invoke(if (metered) "继续用流量下载" else "已连上 Wi-Fi，继续下载")
        }
    }

    /**
     * 恢复流量保护暂停的、现在可以下的（已经不拦了，或者用户同意了这个任务）。还没停下来的留着，
     * 停下来后由 [onPanTasks] 接着恢复。返回恢复了几个
     */
    private fun resumeHeldPan(): Int {
        val pan = heldPan.filter { PanEngine.tasks[it]?.status == "paused" && (!blocked || it in exemptPan) }
        heldPan -= pan.toSet()
        // 下完、失败、删掉的不用再管
        heldPan.retainAll { PanEngine.tasks[it]?.status.let { s -> s == "running" || s == "queued" || s == "paused" } }
        saveHeld()
        if (pan.isNotEmpty()) PanEngine.call("resumeMany", JSONObject().put("ids", JSONArray(pan)))
        return pan.size
    }

    /** 等 Wi-Fi 的网盘任务记在手机里：App 被关掉、更新以后重新打开，连上 Wi-Fi 照样自己接着下，不会变成「已暂停」一直停着 */
    private fun saveHeld() {
        if (restored) prefs?.edit()?.putStringSet("held", heldPan.toSet())?.apply()
    }

    private val prefs get() = appCtx?.getSharedPreferences("pan", Context.MODE_PRIVATE)

    /** 网盘引擎的任务有变化：在移动数据下新开始的任务先暂停；暂停到一半已经不拦了的，停下来后接着下 */
    fun onPanTasks() {
        if (!restored && PanEngine.tasksLoaded) {
            restored = true
            // 关掉时还没停下来的，引擎会自己接着下：不算等 Wi-Fi 的，下面照样拦
            heldPan += prefs?.getStringSet("held", null).orEmpty().filter { PanEngine.tasks[it]?.status == "paused" }
            if (heldPan.isNotEmpty()) told = true
        }
        if (blocked) check()
        if (heldPan.isNotEmpty()) resumeHeldPan()
    }

    /** 视频任务刚停下来：要是这时已经不拦了（暂停到一半连回了 Wi-Fi），马上接着下 */
    fun onVideoStopped(task: DownloadTask) {
        if (task.status == "paused" && task.heldByNet && !blocked) DownloadRepo.resume(task)
    }

    /**
     * 对话框 / 通知里选了「继续用流量下载」：这段用移动数据的时间里不再拦（ask）；
     * 只用 Wi-Fi（wifi）时只让现在暂停着的这些继续，新加的下载照样等 Wi-Fi
     */
    fun continueOnMetered() {
        allowMetered = true
        DownloadRepo.tasks.filter { it.heldByNet }.forEach { it.exemptNet = true }
        exemptPan += heldPan
        AppUpdate.allowMetered()
        release()
    }

    /** 更新窗口里点了「用流量下载」：只放行软件的新版安装包，暂停着的别的下载照样等 Wi-Fi */
    fun continueUpdate() {
        AppUpdate.allowMetered()
        AppUpdate.resumeFromNet()
    }

    /** 前台服务每秒调一次：停着等 Wi-Fi 的都取消了（或者单独放行了），「下载已暂停」的提醒和对话框也收掉。
     *  留着的话，点里面的「继续用流量下载」会把以后新加的下载放行 */
    fun tidy() {
        if (!told || AppUpdate.held || DownloadRepo.tasks.any { it.heldByNet && (it.active || it.status == "paused") } ||
            heldPan.any { id -> PanEngine.tasks[id]?.let { it.active || it.status == "paused" } == true }) return
        told = false
        asking = false
        appCtx?.let { Notifier.cancelMetered(it) }
    }

    /** 对话框里选了「等连上 Wi-Fi」（或者关掉了对话框）：任务继续暂停着 */
    fun waitForWifi() {
        asking = false
    }

    /** 用户自己点了网盘任务的「继续」：在移动数据下也不再拦这几个 */
    fun userResumedPan(ids: Collection<String>) {
        heldPan -= ids.toSet()
        saveHeld()
        if (blocked) exemptPan += ids
    }

    /** 用户自己暂停了网盘任务：连回 Wi-Fi 时不替用户继续 */
    fun userPausedPan(ids: Collection<String>) {
        heldPan -= ids.toSet()
        saveHeld()
    }

    /** 流量保护暂停的任务还剩多少没下（字节；不知道大小的不算） */
    fun remaining(): Long =
        DownloadRepo.tasks.filter { it.status == "paused" && it.heldByNet }.sumOf { maxOf(0L, it.total - it.done) } +
            heldPan.mapNotNull { PanEngine.tasks[it] }.sumOf { if (it.size > 0) maxOf(0L, it.size - it.downloaded) else 0L } +
            (if (AppUpdate.held) AppUpdate.remaining else 0L)

    /** 这个网盘引擎任务是流量保护暂停的 */
    fun isHeld(panId: String) = panId in heldPan

    /** 流量保护暂停着几个任务 */
    fun heldCount(): Int = DownloadRepo.tasks.count { it.status == "paused" && it.heldByNet } +
        heldPan.count { PanEngine.tasks[it]?.status == "paused" } + (if (AppUpdate.held) 1 else 0)
}
