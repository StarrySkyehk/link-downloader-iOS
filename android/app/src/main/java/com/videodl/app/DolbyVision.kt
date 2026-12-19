package com.videodl.app

import java.io.File
import java.io.RandomAccessFile

/**
 * 下载到的视频文件里的杜比视界标记，用来在旧系统上合并。
 *
 * 安卓 12 及以下的 MediaMuxer 不认杜比视界（安卓 13 才加上），加轨道时报「Failed to add the track to the muxer」（反馈 #16）。
 * 杜比视界的画面本身就是一条 H.265，只是 MP4 的样本描述（stsd）里多一个 dvcC / dvvC 小盒子，告诉播放器怎么还原颜色。所以：
 * 1. [hidden]：合并时先把下载的文件里的标记藏起来，系统就当成普通 H.265 合并；
 * 2. [restore]：合并好以后，把标记原样放进新文件，还是完整的杜比视界。
 * 手机没有杜比视界解码器且片源兼容时只做第 1 步，存成普通 HDR（见 [Muxer.merge]）。
 */
class DolbyVision private constructor(
    private val entryAt: Long,           // 样本描述的四字母名字在文件里的位置
    private val entry: String,           // hvc1 / hev1 / dvh1 / dvhe
    private val boxAt: Long,             // 标记小盒子在文件里的位置
    private val box: ByteArray,          // 整个小盒子（带 8 字节的头）
) {
    /** 规格号，如 5、8 */
    val profile: Int get() = (box[10].toInt() and 0xFF) shr 1

    /** 画面本身是不是正常的 HDR（不认杜比视界的播放器也能放）。规格 5 不是：当普通视频放，颜色是紫绿的 */
    val compatible: Boolean
        get() = profile == 4 || profile == 7 || ((box[12].toInt() and 0xFF) shr 4).let { it != 0 && it != 15 }

    /** 把标记藏起来再做 [work]，做完（不管成不成）恢复原样，重试时文件还是好的 */
    fun <T> hidden(video: File, work: () -> T): T {
        rename(video, PLAIN[entry] ?: entry, "free")
        try {
            return work()
        } finally {
            rename(video, entry, String(box, 4, 4, Charsets.ISO_8859_1))
        }
    }

    private fun rename(video: File, entryName: String, boxName: String) = RandomAccessFile(video, "rw").use {
        it.seek(entryAt)
        it.write(entryName.toByteArray(Charsets.ISO_8859_1))
        it.seek(boxAt + 4)
        it.write(boxName.toByteArray(Charsets.ISO_8859_1))
    }

    /** 把标记放进合并好的文件。新的索引（moov）接在文件末尾，旧的改名叫 free（播放器会跳过），画面数据一点不动 */
    fun restore(merged: File) = RandomAccessFile(merged, "rw").use { f ->
        val (at, moov) = readMoov(f) ?: error("找不到 moov")
        val path = entryPath(moov) ?: error("找不到视频轨道")
        val cut = path.last().end
        val out = ByteArray(moov.size + box.size)
        moov.copyInto(out, 0, 0, cut)
        box.copyInto(out, cut)
        moov.copyInto(out, cut + box.size, cut)
        path.forEach {
            // moov 可能使用 64 位尺寸。MAX_MOOV 限制内高 32 位为零，只更新低 32 位。
            val sizeAt = if (it.at == 0 && getInt(moov, 0) == 1) 12 else it.at
            putInt(out, sizeAt, it.size + box.size)
        }
        // 和安卓 13 自己的写法一样：能当普通 HDR 放的叫 hvc1（不认杜比视界的播放器也打得开），不能的叫 dvh1
        (if (compatible) "hvc1" else "dvh1").toByteArray(Charsets.ISO_8859_1).copyInto(out, path.last().at + 4)
        f.seek(f.length())
        f.write(out)
        f.seek(at + 4)
        f.write("free".toByteArray(Charsets.ISO_8859_1))
    }

    private class Box(val at: Int, val size: Int, val type: String) {
        val end get() = at + size
    }

    companion object {
        const val MIME = "video/dolby-vision"
        private val MARKS = setOf("dvcC", "dvvC", "dvwC")
        private val PLAIN = mapOf("dvh1" to "hvc1", "dvhe" to "hev1")
        private val ENTRIES = setOf("hvc1", "hev1", "dvh1", "dvhe")
        private const val ENTRY_HEAD = 86                // 视频的样本描述：头 8 字节 + 固定字段 78 字节，后面才是小盒子
        private const val MAX_MOOV = 64L * 1024 * 1024

        /** 不是杜比视界（或者不是 MP4）返回 null */
        fun find(video: File): DolbyVision? = runCatching {
            RandomAccessFile(video, "r").use { f ->
                find(f.length()) { at, bytes -> f.seek(at); f.readFully(bytes) }
            }
        }.getOrNull()

        /** 远程片段也只读头和目录。跳过画面数据，不改动源文件。 */
        internal fun find(length: Long, read: (Long, ByteArray) -> Unit): DolbyVision? {
            val (at, moov) = readMoov(length, read) ?: return null
            val entry = entryPath(moov)?.last() ?: return null
            val mark = boxes(moov, entry.at + ENTRY_HEAD, entry.end).firstOrNull { it.type in MARKS && it.size >= 13 }
                ?: return null
            return DolbyVision(at + entry.at + 4, entry.type, at + mark.at, moov.copyOfRange(mark.at, mark.end))
        }

        private fun readMoov(f: RandomAccessFile) = readMoov(f.length()) { at, bytes -> f.seek(at); f.readFully(bytes) }

        /** 读出整个 moov 盒子：在文件里的位置 + 内容 */
        private fun readMoov(length: Long, read: (Long, ByteArray) -> Unit): Pair<Long, ByteArray>? {
            var at = 0L
            val head = ByteArray(8)
            while (length - at >= 8) {
                read(at, head)
                val type = String(head, 4, 4, Charsets.ISO_8859_1)
                var size = getInt(head, 0).toLong() and 0xFFFFFFFFL
                if (size == 1L) {
                    if (length - at < 16) return null
                    read(at + 8, head)
                    size = (getInt(head, 0).toLong() shl 32) or (getInt(head, 4).toLong() and 0xFFFFFFFFL)
                    if (size < 16) return null
                } else if (size == 0L) {
                    size = length - at
                }
                if (size < 8 || size > length - at) return null
                if (type == "moov") {
                    if (size > MAX_MOOV) return null
                    return at to ByteArray(size.toInt()).also { read(at, it) }
                }
                at += size
            }
            return null
        }

        /** 从 moov 一层层走到 H.265 视频的样本描述，返回路过的每一层 */
        private fun entryPath(moov: ByteArray): List<Box>? {
            val top = Box(0, moov.size, "moov")
            val header = if (getInt(moov, 0) == 1) 16 else 8
            for (trak in boxes(moov, header, top.end).filter { it.type == "trak" }) {
                val path = mutableListOf(top, trak)
                for (name in listOf("mdia", "minf", "stbl", "stsd")) {
                    path += boxes(moov, path.last().at + 8, path.last().end).firstOrNull { it.type == name } ?: break
                }
                if (path.last().type != "stsd") continue
                val entry = boxes(moov, path.last().at + 16, path.last().end).firstOrNull() ?: continue
                if (entry.type in ENTRIES && entry.size >= ENTRY_HEAD) return path + entry
            }
            return null
        }

        private fun boxes(b: ByteArray, from: Int, to: Int): List<Box> {
            val out = mutableListOf<Box>()
            var at = from
            while (at + 8 <= to) {
                val size = getInt(b, at)
                if (size < 8 || size > to - at) break
                out += Box(at, size, String(b, at + 4, 4, Charsets.ISO_8859_1))
                at += size
            }
            return out
        }

        private fun getInt(b: ByteArray, at: Int): Int =
            (b[at].toInt() and 0xFF shl 24) or (b[at + 1].toInt() and 0xFF shl 16) or
                (b[at + 2].toInt() and 0xFF shl 8) or (b[at + 3].toInt() and 0xFF)

        private fun putInt(b: ByteArray, at: Int, v: Int) {
            for (i in 0..3) b[at + i] = (v ushr (24 - 8 * i)).toByte()
        }
    }
}

/** 旧系统只能按 HEVC 写轨道，剪完后恢复标记。不能把规格 5 当普通 HDR。 */
internal class ClipDolby(private val keep: DolbyVision?, val hevc: Boolean, val note: String) {
    fun finish(out: File) {
        if (keep != null && DolbyVision.find(out) == null) keep.restore(out)
    }
}

internal fun clipDolby(marker: DolbyVision?, playable: Boolean, sdk: Int): ClipDolby {
    if (!playable && marker?.compatible == true)
        return ClipDolby(null, true, "这台手机不支持杜比视界，已自动存成普通 HDR")
    check(marker != null || sdk >= 33) { "无法保留杜比视界标记" }
    val note = if (playable) "" else "这台手机不支持杜比视界，可能放不出来或颜色不对；想在手机上看，请下载 HDR 或普通版本"
    return ClipDolby(marker, sdk < 33, note)
}
