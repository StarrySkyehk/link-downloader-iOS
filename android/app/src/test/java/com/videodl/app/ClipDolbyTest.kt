package com.videodl.app

import java.io.File
import java.nio.ByteBuffer
import org.junit.Assert.*
import org.junit.Test
import org.junit.Rule
import org.junit.rules.TemporaryFolder

class ClipDolbyTest {
    @get:Rule val dir = TemporaryFolder()

    // 最小 MP4 目录，只有需要读取和恢复的样本描述，画面数据用固定字节代替。
    private fun box(type: String, data: ByteArray) = ByteBuffer.allocate(8 + data.size)
        .putInt(8 + data.size).put(type.toByteArray()).put(data).array()

    private fun movie(profile: Int): ByteArray {
        val mark = if (profile == 0) byteArrayOf() else box("dvcC", byteArrayOf(1, 0, (profile * 2).toByte(), 0, if (profile == 8) 16 else 0))
        var node = box("stsd", ByteArray(8) + box("hvc1", ByteArray(78) + mark))
        for (type in listOf("stbl", "minf", "mdia", "trak", "moov")) node = box(type, node)
        return box("mdat", ByteArray(256) { it.toByte() }) + node
    }

    @Test fun compatibleFallbackOnlyWithoutDecoder() {
        val user = dir.newFile("user.mp4").apply { writeBytes(movie(8)) }
        val other = dir.newFile("other.task").apply { writeText("mine") }
        val out = dir.newFile("out.mp4")
        val marker = DolbyVision.find(user)!!
        val supported = clipDolby(marker, true, 32)
        assertTrue(supported.note.isEmpty())
        out.writeBytes(movie(0))
        supported.finish(out)
        assertEquals(8, DolbyVision.find(out)?.profile)
        val fallback = clipDolby(marker, false, 32)
        assertTrue(fallback.note.contains("普通 HDR"))
        out.writeBytes(movie(0))
        fallback.finish(out)
        assertNull(DolbyVision.find(out))
        assertArrayEquals(movie(8), user.readBytes())
        assertEquals("mine", other.readText())
    }

    @Test fun profileFiveIsNeverPlainHDR() {
        val source = dir.newFile("input.mp4").apply { writeBytes(movie(5)) }
        val marker = DolbyVision.find(source)!!
        val out = dir.newFile("clip.mp4")
        for (sdk in listOf(31, 32, 33, 35)) for (playable in listOf(true, false)) {
            val plan = clipDolby(marker, playable, sdk)
            out.writeBytes(movie(0))
            plan.finish(out)
            assertEquals(5, DolbyVision.find(out)?.profile)
            assertEquals(playable, plan.note.isEmpty())
            assertFalse(plan.note.contains("普通 HDR"))
            assertArrayEquals(movie(5), source.readBytes())
        }
    }

    @Test fun extendedMoovHeader() {
        fun extended(profile: Int): ByteArray {
            val file = movie(profile)
            val at = 264
            val extendedSize = (file.size - at + 8).toLong()
            return file.copyOfRange(0, at) + ByteBuffer.allocate(16).putInt(1)
                .put("moov".toByteArray()).putLong(extendedSize).array() + file.copyOfRange(at + 8, file.size)
        }
        val input = dir.newFile("input.mp4").apply { writeBytes(extended(5)) }
        val other = dir.newFile("other.mp4").apply { writeBytes(movie(8)) }
        val bytes = input.readBytes()
        val marker = DolbyVision.find(bytes.size.toLong()) { at, dst ->
            bytes.copyInto(dst, 0, at.toInt(), at.toInt() + dst.size)
        }
        assertEquals(5, marker?.profile)
        val clip = dir.newFile("out.mp4").apply { writeBytes(extended(0)) }
        clipDolby(marker, true, 32).finish(clip)
        assertEquals(5, DolbyVision.find(clip)?.profile)
        assertArrayEquals(extended(5), input.readBytes())
        assertArrayEquals(movie(8), other.readBytes())
        assertArrayEquals(bytes.copyOf(264), clip.readBytes().copyOf(264))
    }

    @Test fun rangeReadAndRestore() {
        val data = movie(5)
        val dv = DolbyVision.find(data.size.toLong()) { at, dst ->
            assertTrue(at == 0L || at >= 264)
            data.copyInto(dst, 0, at.toInt(), at.toInt() + dst.size)
        }!!
        assertFalse(dv.compatible)
        val plan = clipDolby(dv, true, 32)
        assertTrue(plan.hevc)
        assertFalse(clipDolby(dv, true, 33).hevc)
        val marked = dir.newFile("already.mp4").apply { writeBytes(data) }
        plan.finish(marked)
        assertArrayEquals(data, marked.readBytes())
        assertTrue(runCatching { clipDolby(null, true, 32) }.isFailure)
    }
}
