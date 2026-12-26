package com.videodl.app

import org.junit.Assert.*
import org.junit.Test

class UcWebLoginTest {
    @Test fun onlyTheUcDrivePageCanFinishLogin() {
        assertTrue(isUcLoginPage("https://drive.uc.cn/"))
        assertTrue(isUcLoginPage("https://DRIVE.UC.CN/list#/all"))
        for (url in listOf(null, "", "http://drive.uc.cn", "https://drive.uc.cn.example.org/", "https://example.org/?drive.uc.cn",
            "https://drive.uc.cn:8043", "https://user@drive.uc.cn", "file:///drive.uc.cn", "https://drive.uc.cn\\@example.org/")) {
            assertFalse(url, isUcLoginPage(url))
        }
    }

    @Test fun keepOnlyTheUcLoginPair() {
        assertEquals("__pus=one; __puus=two==", ucLoginCookie("other=ignored; __puus=two==; __pus=one"))
        assertEquals("__pus=one", ucLoginCookie("__pus=one"))
        for (value in listOf(null, "", "__pus=", "x__pus=bad", "__puus=other", "__pus=one; __pus=two",
            "__pus=one\r\nextra", "__pus=one two", "__pus=one,other", "__pus=one\\other")) {
            assertNull(ucLoginCookie(value))
        }
    }

    @Test fun oneUseTicketStaysInMemory() {
        val result = UcLoginResult()
        val old = result.save("first")
        val current = result.save("second")
        assertNotEquals("second", current)
        assertNull(result.take(old))
        assertEquals("second", result.take(current))
        assertNull(result.take(current))
        assertNull(result.take(null))
    }
}
