package com.videodl.app

import org.junit.Assert.*
import org.junit.Test
import java.security.ProviderException
import javax.crypto.AEADBadTagException

class PanKeyTest {
    @Test fun transientFailureCannotReplaceAKey() {
        val first = ByteArray(32) { 7 }
        var created = 0
        val create = { created++; ByteArray(32) { 3 } }
        for (cause in listOf(ProviderException(), IllegalStateException(), IllegalArgumentException())) {
            assertSame(cause, runCatching { PanKey.resolve("old", { throw cause }, create) }.exceptionOrNull())
        }
        assertTrue(runCatching { PanKey.resolve("old", { ByteArray(0) }, create) }.isFailure)
        assertArrayEquals(first, PanKey.resolve("old", { first }, create))
        assertEquals(0, created)
        PanKey.resolve(null, { error("not stored") }, create)
        PanKey.resolve("old", { throw AEADBadTagException() }, create)
        assertEquals(2, created)
    }
}
