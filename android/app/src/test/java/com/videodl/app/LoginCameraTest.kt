package com.videodl.app

import android.webkit.PermissionRequest.RESOURCE_AUDIO_CAPTURE
import android.webkit.PermissionRequest.RESOURCE_VIDEO_CAPTURE
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Test

class LoginCameraTest {
    private fun sites(page: String? = "https://x.com/i/flow/login", origin: String = "https://x.com/",
                      site: String = "x.com", resources: Array<String> = arrayOf(RESOURCE_VIDEO_CAPTURE)) =
        loginCameraSites(site, page, origin, resources)

    @Test fun showsTheActualRequestingHostIncludingEmbeddedVerification() {
        assertEquals(LoginCameraSites("x.com", "x.com"), sites())
        assertEquals(LoginCameraSites("x.com", "check.example.org"),
            sites(page = "https://X.COM:443/i/flow/login?step=2", origin = "https://check.example.org:443/"))
        assertEquals(LoginCameraSites("twitter.com", "twitter.com"),
            sites(page = "https://twitter.com/", origin = "https://twitter.com"))
    }

    @Test fun onlyXLoginAndSecureOrigins() {
        assertNull(sites(site = "other.test"))
        assertNull(sites(page = null))
        for (url in listOf("", "data:,test", "about:blank", "http://x.com", "https://x.com:9443",
                "https://x.com@other.test", "https://other.test@x.com", "https://x.com:bad", "https://x.com:/",
                "https://x.com\\@other.test/", "https://localhost", "https://127.0.0.1", "https://[::1]/",
                "https://[::ffff:127.0.0.1]/")) {
            assertNull(url, sites(page = url))
            assertNull(url, sites(origin = url))
        }
        for (url in listOf("https://t.co/", "https://x.com.other.test", "https://notx.com", "https://other.test/?x.com"))
            assertNull(url, sites(page = url))
        for (url in listOf("https://x.com/login", "https://x.com?x", "https://x.com/#x"))
            assertNull(url, sites(origin = url))
    }

    @Test fun rejectsAudioMixedAndFutureResources() {
        for (resources in listOf(emptyArray(), arrayOf(RESOURCE_AUDIO_CAPTURE), arrayOf("unknown"),
                arrayOf(RESOURCE_VIDEO_CAPTURE, RESOURCE_AUDIO_CAPTURE), arrayOf(RESOURCE_VIDEO_CAPTURE, "unknown")))
            assertNull(sites(resources = resources))
    }

    private val first = Any()
    private val next = Any()
    private var current = true
    private val answers = mutableListOf<Pair<Any, Boolean>>()
    private var prompts = 0
    private val camera = LoginCameraRequests<Any>({ current }, { q, allowed -> answers.add(q to allowed) }, { prompts++ })

    @Test fun evenAfterQrScanningEachPageRequestNeedsConfirmation() {
        camera.offer(first)
        assertSame(first, camera.question)
        assertTrue(answers.isEmpty())
        camera.allow(first, hasPermission = true)
        camera.offer(next)
        assertSame(next, camera.question)
        camera.dismiss(next)
        camera.allow(next, hasPermission = true)
        assertEquals(listOf(first to true, next to false), answers)
        assertEquals(0, prompts)
    }

    @Test fun singlePermissionPromptAndSingleReply() {
        camera.offer(first)
        camera.allow(first, hasPermission = false)
        camera.allow(first, hasPermission = false)
        assertEquals(1, prompts)
        assertNull(camera.question)
        camera.offer(next)
        assertEquals(listOf(next to false), answers)
        camera.permissionResult(true)
        camera.permissionResult(true)
        assertEquals(listOf(next to false, first to true), answers)
    }

    @Test fun neverGiveAStaleSystemResultToAnotherPage() {
        camera.offer(first)
        camera.allow(first, hasPermission = false)
        camera.dismiss(first, withdrawn = true)
        camera.offer(next)
        camera.permissionResult(true)
        assertEquals(listOf(next to false), answers)
        camera.offer(next)
        assertSame(next, camera.question)
        camera.dismiss(first)
        camera.allow(next, hasPermission = false)
        assertTrue(camera.permissionResult(false))
        assertEquals(listOf(next to false, next to false), answers)
    }

    @Test fun recheckPageWhileAskingAndBeforeGranting() {
        camera.offer(first)
        current = false
        camera.allow(first, hasPermission = false)
        assertEquals(0, prompts)
        camera.offer(next)
        assertNull(camera.question)
        current = true
        camera.offer(first)
        camera.allow(first, hasPermission = false)
        current = false
        assertFalse(camera.permissionResult(true))
        assertEquals(listOf(first to false, next to false, first to false), answers)
    }

    @Test fun leavingOrClosingThePageDeclinesExactlyOnce() {
        camera.offer(first)
        camera.allow(first, hasPermission = false)
        camera.dismiss(first)
        camera.dismiss(first)
        assertFalse(camera.permissionResult(true))
        assertEquals(listOf(first to false), answers)
        camera.offer(next)
        camera.dismiss(next, withdrawn = true)
        camera.allow(next, hasPermission = true)
        assertEquals(listOf(first to false), answers)
    }
}
