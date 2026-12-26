package com.videodl.app

import org.junit.Assert.*
import org.junit.Test
import org.json.JSONArray
import org.json.JSONObject

class HistoryInputsTest {
    @Test fun visibleOrder() {
        val rows = List(201) { i -> JSONArray().put(i).put(if (i == 0) "bad" else "link${i % 100}") }
        fun inputs(ids: Set<Long>, visible: List<JSONArray> = rows) =
            HistoryRequest(shares, ids).targets(JSONArray(visible)).values.toList()
        assertTrue(inputs(emptySet()).isEmpty())
        assertEquals(listOf("link7"), inputs(setOf(7L)))
        val selected = setOf(107L, 200L, 0L, 7L, 401L)
        assertEquals(listOf("bad", "link7", "link7", "link0"), inputs(selected))
        assertEquals(listOf("link7"), inputs(selected, rows.subList(1, 10)))
    }

    private val downloads = HistoryScope("downloads", 21, "", "名称")
    private val shares = HistoryScope("parses", 32, "pan", "")
    private val records = JSONArray().apply {
        for (i in 753 downTo 1) put(JSONArray().put(i).put(if (i == 3) "" else " link$i "))
    }

    @Test fun selectAllIncludesUnshownRowsInOrderAndSupportsDeselecting() {
        for (scope in listOf(downloads, shares, HistoryScope("parses", -1, "video", ""))) {
            val picker = HistoryPicker()
            picker.start()
            val all = picker.begin(scope, all = true)!!
            val rows = all.targets(records)
            assertTrue(picker.finish(all, scope))
            picker.selectAll(rows.keys)
            assertEquals(753, picker.selected!!.size)
            assertTrue(picker.allSelected)
            picker.toggle(753)
            assertFalse(picker.allSelected)
            val request = picker.begin(scope)!!
            val chosen = request.targets(records)
            assertEquals(752, chosen.size)
            assertEquals(752L, chosen.keys.first())
            assertEquals(1L, chosen.keys.last())
            assertEquals("link752", chosen.values.first())
            assertEquals("", chosen[3L])
            assertTrue(picker.finish(request, scope))
            picker.toggle(753)
            assertTrue(picker.allSelected)
            picker.unselectAll()
            assertTrue(picker.selected!!.isEmpty())
            assertEquals(753, picker.begin(scope)!!.targets(records).size)
        }
    }

    @Test fun changingSectionSearchModeOrLeavingInvalidatesPendingReads() {
        for (other in listOf(shares, downloads.copy(section = 27), downloads.copy(query = ""),
                downloads.copy(mode = "parses"), downloads.copy(kind = "pan"))) {
            val picker = HistoryPicker()
            picker.start()
            val read = picker.begin(downloads)!!
            assertFalse(picker.finish(read, other))
            picker.cancel()
            picker.start()
            val old = picker.begin(downloads)!!
            picker.cancel()
            picker.start()
            val newer = picker.begin(downloads)!!
            assertNull(picker.begin(downloads))
            assertFalse(picker.finish(old, downloads))
            assertTrue(picker.finish(newer, downloads))
        }
    }

    @Test fun deletionSnapshotNeverBroadensWhenRowsMoveOrArrive() {
        val picker = HistoryPicker()
        picker.start()
        picker.toggle(1)
        picker.toggle(9999)
        val query = picker.begin(downloads)!!
        picker.toggle(2)
        val ids = query.targets(records).keys
        assertEquals(setOf(1L), ids)
        assertTrue(picker.finish(query, downloads))
        val plan = picker.askDelete(downloads, ids)
        assertEquals(setOf(1L), plan.ids)
        records.put(JSONArray().put(9999).put("new"))
        assertEquals(setOf(1L), plan.ids)
        assertFalse(picker.confirm(plan, shares))
        picker.cancel()
        assertFalse(picker.confirm(plan, downloads))
        picker.start()
        picker.toggle(5000)
        val stale = picker.begin(downloads)!!
        assertTrue(stale.targets(records).isEmpty())
        assertTrue(picker.finish(stale, downloads))
    }

    @Test fun noCheckboxMeansAllButStillRequiresExactlyOneConfirmation() {
        val picker = HistoryPicker()
        val ids = picker.begin(shares)!!.targets(records).keys
        assertEquals(753, ids.size)
        picker.cancel()
        val canceled = picker.askDelete(shares, ids)
        picker.dismissDelete()
        val next = picker.askDelete(shares, ids)
        assertFalse(picker.confirm(canceled, shares))
        assertTrue(picker.confirm(next, shares))
        assertFalse(picker.confirm(next, shares))
        assertTrue(next.description("分享测试").contains("分享测试"))
        assertTrue(next.description("分享测试").contains("保留"))
        assertTrue(HistoryDeletion(downloads, ids).description("分类").contains("名称"))
    }

    @Test fun onlyActuallyDeletedDownloadIdsAreReported() {
        val plan = HistoryDeletion(downloads, setOf(1L, 8L))
        assertEquals(setOf(8L), plan.removed(JSONArray("[8, 8, 92]")))
        assertTrue(plan.removed(JSONArray("[]")).isEmpty())
    }

    @Test fun removingDownloadsClearsOnlyMatchingBadgesAndDuplicatePrompt() {
        val result = JSONObject("""{"history":[
            {"id":81,"quality":"720p","uri":"same","ts":1},
            {"id":82,"quality":"1080p","uri":"same","ts":2}
        ]}""")
        val first = VideoItem(1L, "a", 1).apply { state = "ok"; history = historyHits(result) }
        val second = VideoItem(2L, "b", 1).apply { state = "ok"; history = first.history.toList() }
        val cards = listOf(first, second)
        val prompt = first to first.history[0]
        assertEquals(listOf(81L, 82L), first.history.map { it.id })
        assertSame(prompt, removeDownloadHits(cards, setOf(100L), prompt))
        assertNull(removeDownloadHits(cards, setOf(81L), prompt))
        for (item in cards) assertEquals(listOf("1080p"), item.history.map { it.quality })
        assertTrue(first.removedDuringParse.isEmpty())
    }

    @Test fun inFlightParseCannotRestoreDeletedBadges() {
        val card = VideoItem(1L, "a", 1)
        val result = JSONObject("""{"history":[
            {"id":1,"quality":"旧","uri":"first","ts":1},
            {"id":2,"quality":"旧","uri":"second","ts":2},
            {"id":3,"quality":"新","uri":"first","ts":3}
        ]}""")
        removeDownloadHits(listOf(card), setOf(1L), null)
        removeDownloadHits(listOf(card), setOf(2L), null)
        assertEquals(listOf(3L), historyHits(result, card.removedDuringParse).map { it.id })
    }

    @Test fun listRefreshKeepsHiddenSelectionsButNeverAddsNewRows() {
        val picker = HistoryPicker()
        picker.start()
        val ids = (1L..753L).toSet()
        picker.selectAll(ids)
        picker.updateVisible((753L downTo 254L).toSet())
        assertTrue(picker.allSelected)
        picker.updateVisible((754L downTo 255L).toSet())
        assertFalse(picker.allSelected)
        assertEquals(ids, picker.selected)
        picker.updateVisible(setOf(2L, 3L, 754L))
        assertEquals(setOf(2L, 3L), picker.selected)
        picker.toggle(754L)
        assertTrue(picker.allSelected)
        picker.updateVisible(setOf(999L))
        assertNull("勾选项全部消失时退出多选，不能把操作换成全部删除", picker.selected)
    }

    @Test fun confirmationClearlyIdentifiesAllRecordsAndNeverDeletesNothing() {
        val picker = HistoryPicker()
        picker.start()
        val every = picker.askDelete(shares, setOf(3L, 4L))
        assertTrue(every.title.contains("全部"))
        assertTrue(every.title.contains("2 条解析记录"))
        picker.dismissDelete()
        picker.toggle(3)
        val one = picker.askDelete(shares, setOf(3L))
        assertFalse(one.title.contains("全部"))
        picker.dismissDelete()
        assertFalse(picker.confirm(picker.askDelete(shares, emptySet()), shares))
    }
}
