package com.videodl.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class DefaultQualityTest {
    private fun video(res: Int) = QualityOpt("${res}p", "${res}p", "video", 0, res, 1)
    private val audio = QualityOpt("仅音频", "音频", "audio", 0, 0, 1)
    private val videos = listOf(video(2160), video(1080), video(720), video(360))

    @Test fun aResolutionNeverTurnsAnImagePostIntoAVideo() {
        for (kind in listOf("image", "gallery")) {
            val post = listOf(QualityOpt("图片", "图片", kind, 0, 0, 1), video(720), audio)
            assertEquals(kind, 0, pickByRes(post, 720))
            assertEquals(kind, 0, pickDefaultQuality(post, 720, audioOnly = true))
        }
    }

    @Test fun savedChoicesAndFallbacks() {
        assertEquals(listOf(0, 1080, 720, 480, 360), VIDEO_RESOLUTIONS.keys.toList())
        for (res in VIDEO_RESOLUTIONS.keys) assertEquals(res, savedResolution(res))
        for (res in listOf(-1, 123, 9999)) assertEquals(0, savedResolution(res))
        assertEquals(0, pickDefaultQuality(videos, 0, false))
        assertEquals(1, pickDefaultQuality(videos, 1080, false))
        assertEquals(3, pickDefaultQuality(videos, 480, false))
        assertEquals(1, pickDefaultQuality(videos.take(2) + audio, 360, false))
        assertEquals(2, pickDefaultQuality(videos + video(480).copy(preview = true), 720, false))
        assertEquals(0, pickDefaultQuality(listOf(audio), 720, false))
    }

    @Test fun explicitEpisodeChoiceThenAudioThenPreferredResolution() {
        val full = videos + audio
        assertEquals(4, pickDefaultQuality(full, 720, audioOnly = true))
        assertEquals(2, pickDefaultQuality(videos, 720, audioOnly = true))
        assertEquals(0, pickDefaultQuality(full, 720, audioOnly = true, autoRes = 0))
        assertEquals(1, pickDefaultQuality(full, 720, audioOnly = true, autoRes = 1080))
        assertEquals(3, pickDefaultQuality(full, 720, audioOnly = false, autoRes = 360))
    }
}

class DrawerGroupsTest {
    @Test fun groupsAreIndependentAndRestoredAfterReopening() {
        var saved = emptySet<String>()
        fun reopen() = DrawerGroups(saved) { saved = it }
        val drawer = reopen()
        assertTrue(drawer.expanded("video"))
        assertTrue(drawer.expanded("pan"))
        drawer.toggle("video")
        assertFalse(drawer.expanded("video"))
        assertTrue(drawer.expanded("pan"))
        drawer.toggle("pan")
        val again = reopen()
        assertFalse(again.expanded("video"))
        assertFalse(again.expanded("pan"))
        again.toggle("video")
        assertTrue(again.expanded("video"))
        assertFalse(again.expanded("pan"))
        assertEquals(setOf("pan"), saved)
    }
}
