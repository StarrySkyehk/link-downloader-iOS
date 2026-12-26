package com.videodl.app

import android.app.Application
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONObject

internal class CommentModel(private val vm: MainViewModel) {
    // ------------------------------------------------------------ 抓评论（见 CommentUi.kt）
    var commentJob by mutableStateOf<CommentJob?>(null)
    /** YouTube Data API v3 密钥（可选，抓 YouTube 评论用官方接口） */
    var ytApiKey by mutableStateOf(vm.prefs.getString("yt_api_key", "") ?: "")

    fun changeYtApiKey(key: String) {
        ytApiKey = key.trim()
        vm.prefs.edit().putString("yt_api_key", ytApiKey).apply()
        vm.toast(if (ytApiKey.isEmpty()) "已清空密钥，YouTube 评论改用内置方式" else "已保存密钥，YouTube 评论改用官方接口")
    }

    /** 上次选的。抖音能选的少，单独记，不盖掉 B站的选择 */
    fun optsFor(job: CommentJob) = CommentOpts.fromJson(vm.prefs.getString(job.optsKey, null),
        if (job.douyin) CommentOpts(maxMain = 200, subMode = "none") else CommentOpts())

    /** 每个视频上次抓的评论（重新打开「抓取评论」时直接显示）：{视频键: 结果} */
    private fun savedComments(): JSONObject = runCatching { JSONObject(vm.prefs.getString("comment_exports", "{}") ?: "{}") }
        .getOrDefault(JSONObject())

    private fun rememberComments(keys: Collection<String>, res: CommentResult) {
        val all = savedComments()
        keys.filter { it.isNotEmpty() }.forEach { all.put(it, res.toJson()) }
        if (all.length() > 300) {                    // 只留最近 300 个视频
            val sorted = all.keys().asSequence().toList().sortedBy { all.getJSONObject(it).optLong("time") }
            sorted.take(all.length() - 300).forEach { all.remove(it) }
        }
        vm.prefs.edit().putString("comment_exports", all.toString()).apply()
    }

    /** 打开「抓取评论」窗口；已经有一个在抓：把它打开（同时只抓一个，免得被 B站限流） */
    fun openComments(url: String, title: String, count: Int = 0) {
        val j = commentJob
        if (j != null && j.running) {
            j.shown = true
            if (j.url != url) vm.toast("「${j.title.take(16)}」的评论还在抓，抓完再开始新的")
            return
        }
        val job = CommentJob(url, title, count)
        savedComments().optJSONObject(commentKey(url))?.let { job.result = CommentResult.fromJson(vm.getApplication(), it) }
        commentJob = job
    }

    /** 关窗口：还在抓就在后台继续，抓完提示 */
    fun closeComments() {
        val j = commentJob ?: return
        if (j.running) {
            j.shown = false
            vm.toast("评论在后台继续抓，抓完会提示你")
        } else commentJob = null
    }

    fun stopComments(job: CommentJob) {
        job.stopping = true
        job.cb?.cancelled = true
    }

    fun startComments(job: CommentJob, opts: CommentOpts) {
        vm.prefs.edit().putString(job.optsKey, opts.toJson()).apply()
        job.running = true; job.stopping = false; job.error = ""; job.result = null; job.needLogin = false; job.signedIn = false
        job.status = job.starting; job.frac = 0f
        val cb = CommentCallback { d -> vm.viewModelScope.launch(Dispatchers.Main) { if (job.running) job.apply(d) } }
        job.cb = cb
        val app = vm.getApplication<Application>()
        vm.viewModelScope.launch(Dispatchers.IO) {
            val stage = java.io.File(app.cacheDir, "comments").apply { deleteRecursively(); mkdirs() }
            val r = runCatching { PyBridge.commentsFetch(job.url, opts.toJson(), stage.absolutePath, cb, ytApiKey) }
                .getOrElse { JSONObject().put("error", it.message ?: "出错了") }
            val saved = if (r.has("error")) null else runCatching {
                withContext(Dispatchers.Main) { job.status = "正在存到「下载」文件夹…"; job.frac = 0.98f }
                saveCommentFiles(app, r)
            }
            stage.deleteRecursively()
            withContext(Dispatchers.Main) {
                job.running = false
                job.stopping = false
                job.needLogin = r.optBoolean("need_login")
                val res = saved?.getOrNull()
                when {
                    res != null -> {
                        job.result = res
                        job.frac = 1f
                        rememberComments(listOf(commentKey(job.url), r.optString("key")), res)
                        if (!job.shown) { vm.toast("「${res.title.take(16)}」的评论已保存，在「下载/链接解析下载器/评论」"); job.shown = true }
                    }
                    else -> {
                        job.error = r.optString("error").ifEmpty { saveError(saved?.exceptionOrNull()) }
                        if (!job.shown) { vm.toast("评论没抓到：${job.error}"); job.shown = true }
                    }
                }
            }
        }
    }
}
