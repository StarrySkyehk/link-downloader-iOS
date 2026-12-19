package com.videodl.app

import org.junit.Assert.*
import org.junit.Test

class EngineRestartsTest {
    @Test fun exitBeforeAndAfterReady() {
        for (starts in listOf(true, false)) {
            val budget = EngineRestarts()
            repeat(7) { i ->
                if (starts) budget.ready(2_000L * i)
                assertEquals(i < 3, budget.retry(2_000L * i + 100))
            }
            budget.ready(20_000)
            assertTrue(budget.retry(80_000))
            repeat(2) { assertTrue(budget.retry(81_000)) }
            assertFalse(budget.retry(82_000))
            budget.reset()
            assertTrue(budget.retry(82_000))
        }
    }
}
