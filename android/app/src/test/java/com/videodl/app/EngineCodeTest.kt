package com.videodl.app

import org.junit.Assert.*
import org.junit.Test

class EngineCodeTest {
    @Test fun codeBeforeText() {
        val seen = mutableListOf<EngineError>()
        val reply = EngineReply(null) { _, error -> seen.add(error) }
        reply.deliver(null, "过期", "other")
        reply.deliver(null, "expired", "session_expired")
        reply.deliver(null, "请先登录", "unknown")
        reply.deliver(null, "new message", "api_required")
        reply.deliver(null, "已取消", "login_expired")
        assertFalse(seen[0].expired)
        assertTrue(seen[1].expired)
        assertFalse(seen[2].login)
        assertTrue(seen[3].login)
        assertTrue(seen[4].login && !seen[4].cancelled)
        assertEquals("已取消", seen[4].message)
    }

    @Test fun previousProtocol() {
        assertTrue(EngineError("已取消").cancelled)
        assertTrue(EngineError("已过期").expired)
        assertTrue(EngineError("请先登录").login)
        assertTrue(EngineError("登录已失效").login)
        assertTrue(EngineError("API ID").login)
        assertFalse(EngineError("没有文件").login)
        assertTrue(EngineError.taskLogin("", true))
        assertFalse(EngineError.taskLogin("other", true))
        assertTrue(EngineError.taskLogin("login_required", false))
    }
}
