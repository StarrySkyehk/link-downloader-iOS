package com.videodl.app

import kotlinx.coroutines.CancellationException
import org.junit.Assert.*
import org.junit.Test

class AppInitTest {
    @Test fun brokenPythonAndHistory() {
        val calls = mutableListOf<String>()
        for (cause in listOf(UnsatisfiedLinkError(), IllegalStateException("db full"))) {
            val result = bridgeResult {
                calls += "attempt"
                if (calls.isNotEmpty()) throw cause
                calls += "saved"
            }
            assertSame(cause, result.exceptionOrNull())
        }
        assertEquals(listOf("attempt", "attempt"), calls)
        assertEquals(5, bridgeResult { 5 }.getOrThrow())
    }

    @Test(expected = CancellationException::class)
    fun leavingPage() {
        bridgeResult { throw CancellationException() }
    }
}
