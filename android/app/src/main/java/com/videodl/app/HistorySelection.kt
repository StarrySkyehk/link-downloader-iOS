package com.videodl.app

import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import org.json.JSONArray

internal const val HISTORY_PAGE_SIZE = 500

/** 同一个成品地址可以有不同记录，按真正删除的编号同步所有解析卡片和重复下载提示。 */
internal fun removeDownloadHits(cards: List<VideoItem>, ids: Set<Long>,
                                prompt: Pair<VideoItem, HistoryHit>?): Pair<VideoItem, HistoryHit>? {
    if (ids.isEmpty()) return prompt
    for (item in cards) {
        if (item.history.any { it.id in ids }) item.history = item.history.filterNot { it.id in ids }
        if (item.state == "parsing")
            item.removedDuringParse = if (item.removedDuringParse.isEmpty()) ids else item.removedDuringParse + ids
    }
    return prompt?.takeUnless { it.second.id in ids }
}

internal data class HistoryScope(val mode: String, val section: Long, val kind: String, val query: String) {
    val downloads get() = mode == "downloads"
    val label get() = if (downloads) "下载记录" else "解析记录"
}

/** 只有明确点了「全部」才传 null。原来勾选的记录已被移走时结果为空，不能退回到全部。 */
internal class HistoryRequest(val scope: HistoryScope, private val selected: Set<Long>?) {
    fun targets(rows: JSONArray): Map<Long, String> = buildMap {
        for (i in 0 until rows.length()) {
            val row = rows.getJSONArray(i)
            val id = row.getLong(0)
            if (selected == null || id in selected) put(id, row.getString(1).trim())
        }
    }
}

/** 弹窗显示的是这次确认的条数。随后新增的记录不会被删除，移出范围的由数据库再过滤。 */
internal class HistoryDeletion(val scope: HistoryScope, val ids: Set<Long>, val all: Boolean = false) {
    val title get() = "删除${if (all) "全部" else ""} ${ids.size} 条${scope.label}？"

    fun description(sectionName: String?): String {
        val where = when {
            scope.section >= 0 -> sectionName?.let { "「$it」分区" } ?: "当前分区"
            scope.downloads -> "「已下载的视频」"
            scope.kind == "pan" -> "「网盘」"
            scope.kind == "video" -> "「视频」"
            else -> "「全部」"
        } + if (scope.query.isNotEmpty()) "中搜索「${scope.query}」的结果" else ""
        return "只删除${where}里的这 ${ids.size} 条${scope.label}。已下载的文件会保留，删除的记录无法恢复。"
    }

    fun removed(result: JSONArray): Set<Long> = buildSet {
        for (i in 0 until result.length()) result.getLong(i).takeIf { it in ids }?.let { add(it) }
    }
}

/** 多选按记录编号保存，避免同名、重复链接串选。每次读取、确认只接受发起时的那一份。 */
internal class HistoryPicker {
    var selected by mutableStateOf<Set<Long>?>(null)
        private set
    private var all by mutableStateOf(emptySet<Long>())
    private var reading by mutableStateOf<HistoryRequest?>(null)
    var deletion by mutableStateOf<HistoryDeletion?>(null)
        private set
    val busy get() = reading != null || deletion != null
    val allSelected get() = all.isNotEmpty() && selected == all

    fun start() { if (!busy) selected = emptySet() }
    fun cancel() {
        selected = null
        all = emptySet()
        reading = null
        deletion = null
    }

    fun toggle(id: Long) {
        if (busy) return
        val ids = selected ?: return
        selected = if (id in ids) ids - id else ids + id
    }

    fun selectAll(ids: Set<Long>) {
        all = ids.toSet()
        selected = all
    }

    fun unselectAll() { selected = emptySet() }

    /** 达到显示上限时，没显示的编号也可能仍在范围内。只有确定列表完整才能剔除失效项。 */
    fun updateVisible(visible: Set<Long>) {
        val ids = selected ?: return
        if (busy) return
        if (visible.size >= HISTORY_PAGE_SIZE) {
            if (!all.containsAll(visible)) all = emptySet()
            return
        }
        all = visible
        val kept = ids.intersect(visible)
        if (visible.isEmpty() || ids.isNotEmpty() && kept.isEmpty()) cancel() else selected = kept
    }

    fun begin(scope: HistoryScope, all: Boolean = false): HistoryRequest? {
        if (busy) return null
        val ids = if (all) null else selected?.takeIf { it.isNotEmpty() }
        return HistoryRequest(scope, ids).also { reading = it }
    }

    fun finish(request: HistoryRequest, scope: HistoryScope): Boolean {
        if (reading !== request) return false
        reading = null
        return request.scope == scope
    }

    fun askDelete(scope: HistoryScope, ids: Set<Long>) =
        HistoryDeletion(scope, ids.toSet(), all = selected.isNullOrEmpty()).also { deletion = it }
    fun dismissDelete() { deletion = null }

    fun confirm(plan: HistoryDeletion, scope: HistoryScope): Boolean {
        if (deletion !== plan) return false
        cancel()
        return plan.scope == scope && plan.ids.isNotEmpty()
    }
}
