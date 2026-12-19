package com.videodl.app

import org.junit.Assert.assertEquals
import org.junit.Test

class SiteKeyTest {
    @Test fun domains() {
        mapOf("a.test.co.uk" to "test.co.uk", ".B.Test.Com.CN" to "test.com.cn",
            "a.test.org.uk" to "test.org.uk", "xhslink.cn" to "xiaohongshu.com",
            "m.rednote.com" to "xiaohongshu.com", "notrednote.com" to "notrednote.com",
            "t.co" to "x.com", "www.twitter.com" to "x.com", "m.b23.tv" to "bilibili.com",
            "youtu.be" to "youtube.com", "google.com" to "google.com").forEach { (host, key) ->
            assertEquals(host, key, siteKey(host))
        }
    }
}
