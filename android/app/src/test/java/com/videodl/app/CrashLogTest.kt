package com.videodl.app

import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

class CrashLogTest {
    @get:Rule val folder = TemporaryFolder()

    @Test fun maskedAndBounded() {
        val other = folder.newFile("someone.tmp").apply { writeText("untouched") }
        val old = folder.newFile("crash.log").apply { writeText("older") }
        CrashLog.engine("00:00:01 保存任务列表失败：private")
        repeat(61) { CrashLog.engine("Cookie: private") }
        CrashLog.engine("10:15:00 网络出错：https://test.invalid/private timeout")
        CrashLog.engine("下载出错（private）：token=private")
        CrashLog.engine("https://test.invalid/private.go:47")
        val e = RuntimeException("private", IllegalArgumentException("private"))
        e.stackTrace = e.stackTrace + StackTraceElement("https://test.invalid/private", "cookie=private", "private", 17)
        CrashLog.save(folder.root, e)
        val text = old.readText()
        assertTrue(text.contains("CrashLogTest.maskedAndBounded"))
        assertTrue(text.contains("IllegalArgumentException"))
        assertTrue(text.contains("10:15:00 网络出错 timeout"))
        assertFalse(text.contains("保存任务列表失败"))
        assertFalse(text.contains("private"))
        CrashLog.save(folder.root, exit = 1)
        assertEquals(text, old.readText())
        assertEquals("untouched", other.readText())
        assertEquals(3, folder.root.listFiles()!!.size)
    }
}
