package com.videodl.app

import android.webkit.PermissionRequest
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import java.net.URI

/** 顶层网页和真正请求相机的网站。X 内嵌的验证页可能来自另一个域名。 */
internal data class LoginCameraSites(val page: String, val requester: String)

private val xLoginHosts = setOf("x.com", "www.x.com", "mobile.x.com", "twitter.com", "www.twitter.com", "mobile.twitter.com")

private fun cameraHost(url: String, origin: Boolean): String? {
    val uri = runCatching { URI(url) }.getOrNull() ?: return null
    val host = uri.host?.lowercase() ?: return null
    val authority = uri.rawAuthority?.lowercase() ?: return null
    if (!uri.scheme.equals("https", true) || (authority != host && authority != "$host:443")) return null
    if (':' in host || '.' !in host || host.substringAfterLast('.').all { it.isDigit() }) return null
    if (origin && (uri.rawPath.orEmpty() !in listOf("", "/") || uri.rawQuery != null || uri.rawFragment != null)) return null
    return host
}

/** 登录别名和短链只用于找 Cookie，不能拿来判断哪个页面可以请求相机。 */
internal fun loginCameraSites(site: String, page: String?, origin: String, resources: Array<String>): LoginCameraSites? {
    if (site != "x.com" || page == null || resources.singleOrNull() != PermissionRequest.RESOURCE_VIDEO_CAPTURE) return null
    val top = cameraHost(page, origin = false)?.takeIf { it in xLoginHosts } ?: return null
    val requester = cameraHost(origin, origin = true) ?: return null
    return LoginCameraSites(top, requester)
}

/** 一次只问一个网站。即使扫码时已经授权 App，网页仍要单独确认，用户同意后才申请系统权限。 */
internal class LoginCameraRequests<T : Any>(
    private val current: (T) -> Boolean,
    private val reply: (T, Boolean) -> Unit,
    private val askPermission: () -> Unit
) {
    var pending by mutableStateOf<T?>(null)
        private set
    private var waiting by mutableStateOf(false)
    val question get() = pending.takeUnless { waiting }

    fun offer(request: T) {
        if (waiting || pending != null || !current(request)) reply(request, false)
        else pending = request
    }

    fun allow(request: T, hasPermission: Boolean) {
        if (question !== request) return
        if (!current(request)) dismiss(request)
        else if (hasPermission) {
            pending = null
            reply(request, true)
        } else {
            waiting = true
            askPermission()
        }
    }

    fun dismiss(request: T, withdrawn: Boolean = false) {
        if (pending !== request) return
        pending = null
        if (!withdrawn) reply(request, false)
        // 系统弹窗还开着时等它的结果回来，不能把旧结果交给下一个请求。
    }

    /** 只在用户拒绝了当前页面的系统权限时，提示可以去设置里打开。 */
    fun permissionResult(granted: Boolean): Boolean {
        if (!waiting) return false
        waiting = false
        val request = pending ?: return false
        pending = null
        val valid = current(request)
        reply(request, valid && granted)
        return valid && !granted
    }
}
