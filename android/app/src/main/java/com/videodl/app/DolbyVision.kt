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
 * 手机没有杜比视界解码器时只做第 1 步，存成普通 HDR（见 [Muxer.merge]）。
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
        path.forEach { putInt(out, it.at, it.size + box.size) }        // 外面每一层都变大了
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
                val (at, moov) = readMoov(f) ?: return@use null
                val entry = entryPath(moov)?.last() ?: return@use null
                val mark = boxes(moov, entry.at + ENTRY_HEAD, entry.end).firstOrNull { it.type in MARKS && it.size >= 13 }
                    ?: return@use null
                DolbyVision(at + entry.at + 4, entry.type, at + mark.at, moov.copyOfRange(mark.at, mark.end))
            }
        }.getOrNull()

        /** 读出整个 moov 盒子：在文件里的位置 + 内容 */
        private fun readMoov(f: RandomAccessFile): Pair<Long, ByteArray>? {
            var at = 0L
            val head = ByteArray(16)
            while (at + 8 <= f.length()) {
                f.seek(at)
                f.readFully(head, 0, 8)
                var size = getInt(head, 0).toLong() and 0xFFFFFFFFL
                if (size == 1L) {                        // 很大的盒子（几 GB 的画面数据）：真正的大小在后面 8 字节
                    f.readFully(head, 8, 8)
                    size = (getInt(head, 8).toLong() shl 32) or (getInt(head, 12).toLong() and 0xFFFFFFFFL)
                } else if (size == 0L) {
                    size = f.length() - at
                }
                if (size < 8 || at + size > f.length()) return null
                if (String(head, 4, 4, Charsets.ISO_8859_1) == "moov") {
                    if (size > MAX_MOOV) return null
                    return at to ByteArray(size.toInt()).also { f.seek(at); f.readFully(it) }
                }
                at += size
            }
            return null
        }

        /** 从 moov 一层层走到 H.265 视频的样本描述，返回路过的每一层 */
        private fun entryPath(moov: ByteArray): List<Box>? {
            val top = Box(0, moov.size, "moov")
            for (trak in boxes(moov, 8, top.end).filter { it.type == "trak" }) {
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
