package com.videodl.app

import org.junit.Assert.*
import org.junit.Test

class SharedInputTest {
    @Test fun classify() {
        assertTrue(looksLikeLoginFile("# Netscape HTTP Cookie File"))
        assertTrue(looksLikeLoginFile(".one.example\tTRUE\t/\tFALSE\t0\tmarker\tfake"))
        assertFalse(looksLikeLoginFile("https://example.invalid/a"))
        assertFalse(looksLikeLoginFile("d4:infod4:name1:aee"))
        assertFalse(looksLikeLoginFile("普通文字"))
    }

    @Test fun largeTorrentDoesNotUseTextLimit() {
        val prefix = "d4:infod4:name1:aee"
        val data = ByteArray(4 * 1024 * 1024 + 1)
        prefix.toByteArray().copyInto(data)
        val input = data.inputStream()
        assertTrue(looksLikeTorrent(readSharedText(input)))
        assertTrue(input.available() > 0)
    }

    @Test fun shortReadsAndOversize() {
        val raw = "第一行\n.one.example\tTRUE\t/\tFALSE\t0\tmarker\tfake"
        val input = object : java.io.ByteArrayInputStream(raw.toByteArray()) {
            override fun read(b: ByteArray, off: Int, len: Int) = super.read(b, off, minOf(len, 3))
        }
        assertEquals(raw, readSharedText(input))
        assertThrows(IllegalArgumentException::class.java) {
            readSharedText(ByteArray(4 * 1024 * 1024 + 1).inputStream())
        }
    }
}
