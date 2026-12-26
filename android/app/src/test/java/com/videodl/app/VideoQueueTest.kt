package com.videodl.app

import org.junit.Assert.*
import org.junit.Test

class VideoQueueTest {
    private fun task(id: Long, status: String): DownloadTask {
        val item = VideoItem(id, "demo", 0).apply {
            options = listOf(QualityOpt("HD", "HD", "video", 100, 720, 1))
        }
        return DownloadTask(id, item, 0, false, false).apply {
            if (status == TaskStatus.RUNNING) {
                assertTrue(schedule())
                assertTrue(claim(false, DownloadCallback { _, _, _, _ -> }))
            } else this.status = status
        }
    }

    @Test fun clearFinishedKeepsPausedFailedAndActive() {
        val rows = listOf(TaskStatus.QUEUED, TaskStatus.RUNNING, TaskStatus.MERGING, TaskStatus.PAUSED,
            TaskStatus.FAILED, TaskStatus.CANCELLED, TaskStatus.DONE).mapIndexed { i, s -> task(i.toLong(), s) }
        assertEquals(listOf(TaskStatus.CANCELLED, TaskStatus.DONE), rows.filter { it.clearable }.map { it.status })
    }

    @Test fun batchPauseIgnoresFinishingCancelledAndRepeatedRequests() {
        val running = task(1, TaskStatus.RUNNING)
        val waiting = task(2, TaskStatus.QUEUED)
        val merging = task(3, TaskStatus.MERGING)
        val saving = task(4, TaskStatus.SAVING)
        val cancelling = task(5, TaskStatus.RUNNING)
        DownloadRepo.cancel(cancelling)
        val rows = listOf(running, waiting, merging, saving, cancelling)
        assertEquals(2, rows.count { DownloadRepo.pause(it) })
        assertEquals(0, rows.count { DownloadRepo.pause(it) })
        assertTrue(running.pausing && running.isCancelled)
        assertFalse(cancelling.pausing)
        assertEquals(TaskStatus.PAUSED, waiting.status)
        assertEquals(TaskStatus.MERGING, merging.status)
        assertEquals(TaskStatus.SAVING, saving.status)
        assertFalse(DownloadRepo.pause(running, byNet = true))
        assertFalse(running.heldByNet)
    }

    @Test fun cancelAllDropsUnfinishedOnly() {
        val states = listOf(TaskStatus.RUNNING, TaskStatus.QUEUED, TaskStatus.PAUSED, TaskStatus.MERGING, TaskStatus.BURNING,
            TaskStatus.SAVING, TaskStatus.FINISHING, TaskStatus.DONE, TaskStatus.FAILED)
        fun left() = DownloadRepo.tasks.map { it.status }
        try {
            DownloadRepo.tasks.addAll(states.mapIndexed { i, s -> task(i.toLong(), s) })
            val running = DownloadRepo.tasks[0]
            assertEquals(3, DownloadRepo.cancelAll(false))
            assertEquals(states - TaskStatus.QUEUED - TaskStatus.PAUSED, left())    // 正在下的要等它停下来
            assertTrue(running.cancelling && running.isCancelled)
            running.status = TaskStatus.CANCELLED
            DownloadRepo.stopped(running)
            assertEquals(states.drop(3), left())
            assertEquals(1, DownloadRepo.cancelAll(true))
            assertEquals(states.drop(3) - TaskStatus.FAILED, left())
            assertEquals(0, DownloadRepo.cancelAll(true))
        } finally { DownloadRepo.tasks.clear() }
    }

    /** 「全部取消」时正好下完了、出错了，或者刚停下来就点了重试：不从列表移除 */
    @Test fun cancelAllKeepsWhatEndedAnotherWay() {
        for (end in listOf(TaskStatus.DONE, TaskStatus.FAILED)) try {
            val t = task(1, TaskStatus.RUNNING)
            DownloadRepo.tasks.add(t)
            DownloadRepo.cancelAll(false)
            t.status = end
            DownloadRepo.stopped(t)
            assertEquals(listOf(t), DownloadRepo.tasks.toList())
            // 以后单独取消它，不会跟着上一次「全部取消」被移除
            t.status = TaskStatus.CANCELLED
            DownloadRepo.stopped(t)
            assertEquals(listOf(t), DownloadRepo.tasks.toList())
        } finally { DownloadRepo.tasks.clear() }
    }

    @Test fun cancelAllQuestion() {
        fun ask(waiting: Int, vararg states: String) = CancelAsk(states.mapIndexed { i, s -> task(i.toLong(), s) }, waiting)
        val all = ask(2, TaskStatus.RUNNING, TaskStatus.QUEUED, TaskStatus.QUEUED, TaskStatus.MERGING, TaskStatus.FAILED, TaskStatus.DONE)
        assertEquals("取消没下完的 5 个任务？", all.title)
        assertEquals("下载中 1 个、等待中 2 个，都会停下并从列表移除。下到一半的部分会删掉，以后要从头下。已经下好的文件不动。\n" +
            "还在解析的 2 个照常解析，解析完不再自动下载。\n已经下完、正在合并处理的会做完。", all.text)
        assertEquals(1, all.failed)
        assertEquals("还在解析的 1 个照常解析，解析完不再自动下载。", ask(1).text)
        val bad = ask(0, TaskStatus.FAILED, TaskStatus.FAILED, TaskStatus.DONE)
        assertEquals("清掉失败的 2 个任务？", bad.title)
        assertEquals("会从列表移除，下到一半的部分会删掉，以后要从头下。已经下好的文件不动。", bad.text)
    }

    @Test fun blockedAndAlreadyScheduledTasksStaySingle() {
        val t = task(1, TaskStatus.QUEUED)
        assertTrue(t.schedule())
        assertTrue(DownloadRepo.pause(t))
        assertFalse(t.schedule())
        assertFalse(t.claim(false, DownloadCallback { _, _, _, _ -> }))
        t.status = TaskStatus.QUEUED
        assertFalse(t.claim(true, DownloadCallback { _, _, _, _ -> }))
        assertTrue(t.heldByNet)
        assertEquals(TaskStatus.PAUSED, t.status)
    }
}
