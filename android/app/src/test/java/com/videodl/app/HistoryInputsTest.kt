package com.videodl.app

import org.junit.Assert.*
import org.junit.Test

class HistoryInputsTest {
    @Test fun visibleOrder() {
        val rows = List(201) { i ->
            ParseRecord(i.toLong(), if (i == 7) "pan" else "video", "同名", "", "", if (i == 0) "bad" else "link${i % 100}", "", 0.0, -1)
        }
        assertTrue(historyInputs(rows, emptySet()).isEmpty())
        assertEquals(listOf("link7"), historyInputs(rows, setOf(7L)))
        val selected = setOf(107L, 200L, 0L, 7L, 401L)
        assertEquals(listOf("bad", "link7", "link7", "link0"), historyInputs(rows, selected))
        assertEquals(listOf("link7"), historyInputs(rows.subList(1, 10), selected))
    }
}
