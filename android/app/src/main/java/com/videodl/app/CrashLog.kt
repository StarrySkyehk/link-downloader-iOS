package com.videodl.app

import java.io.File
import java.nio.file.Files
import java.nio.file.StandardCopyOption
import java.util.Date

/** 只存到应用私有目录。错误原文、网址、线程名和 Go 参数都可能带有登录信息，只保留可确认的诊断字段。 */
internal object CrashLog {
    private val recent = ArrayDeque<String>()
    private val topics = listOf("无法识别的请求", "读取请求失败", "编码输出失败", "网络出错", "部分内容无法读取",
        "代理设置无效", "退出时保存或停止下载超时", "仍有下载或清理未结束", "保存任务列表失败",
        "清理残留临时文件失败", "下载出错", "序列化任务列表失败", "panic", "fatal error", "goroutine")
    private val failures = listOf("timeout", "connection refused", "no such host", "no space left", "permission denied",
        "context canceled", "connection reset", "unexpected EOF", "nil pointer", "out of range", "out of memory")
    private val time = Regex("""^\d\d:\d\d:\d\d """)
    private val goSource = Regex("""^(?:[\w.-]+/)*([A-Za-z_][\w-]{0,48}\.go:\d+) \+0x[\da-f]+$""")

    private val symbol = Regex("""[\w.\$<>-]{1,200}""")

    /** 在收集时就打码，不缓存原文。 */
    @Synchronized
    fun engine(raw: String): String {
        val line = raw.take(2048).trim()
        val stamp = time.find(line)?.value.orEmpty()
        val text = line.removePrefix(stamp)
        val topic = topics.firstOrNull { text.startsWith(it) }
            ?: if (text.contains(" 异常（")) "引擎异常" else goSource.find(text)?.groupValues?.get(1)
        val kind = failures.firstOrNull { text.contains(it, ignoreCase = true) }
        val safe = stamp + listOfNotNull(topic, kind).joinToString(" ").ifEmpty { "[已隐藏]" }
        if (recent.size >= 60) recent.removeFirst()
        recent.addLast(safe)
        return safe
    }

    fun install(dir: File) {
        val previous = Thread.getDefaultUncaughtExceptionHandler()
        Thread.setDefaultUncaughtExceptionHandler { thread, error ->
            try {
                save(dir, error)
            } finally {
                previous?.uncaughtException(thread, error)
            }
        }
    }

    fun save(dir: File, error: Throwable? = null, exit: Int? = null) {
        runCatching {
            val log = buildString {
                appendLine(Date())
                if (exit != null) appendLine("引擎退出 $exit")
                var cause = error
                for (depth in 0 until 8) {
                    val e = cause ?: break
                    appendLine(e.javaClass.name)
                    for (frame in e.stackTrace.take(100)) {
                        val name = frame.className + "." + frame.methodName
                        if (symbol.matches(name)) appendLine("  at $name:" + frame.lineNumber)
                    }
                    cause = e.cause
                }
                appendLine("引擎最近输出")
                appendLine(tail())
            }
            val target = File(dir, if (error == null) "engine.log" else "crash.log")
            val tmp = File.createTempFile("crash-", ".tmp", dir)
            try {
                tmp.writeText(log)
                Files.move(tmp.toPath(), target.toPath(), StandardCopyOption.REPLACE_EXISTING)     // renameTo 在 Windows 上盖不掉已有的文件
            } finally {
                tmp.delete()
            }
        }
    }

    @Synchronized private fun tail() = recent.joinToString("\n")
}
