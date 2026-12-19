package com.videodl.app

/** 保留存盘、Python 和 Go 的原值。引擎任务完成是 completed，视频和整批完成是 done。 */
internal object TaskStatus {
    const val QUEUED = "queued"
    const val RUNNING = "running"
    const val PAUSED = "paused"
    const val FAILED = "failed"
    const val COMPLETED = "completed"
    const val DONE = "done"
    const val CANCELLED = "cancelled"
    const val MERGING = "merging"
    const val CONVERTING = "converting"
    const val BURNING = "burning"
    const val SAVING = "saving"
    const val FINISHING = "finishing"
}
