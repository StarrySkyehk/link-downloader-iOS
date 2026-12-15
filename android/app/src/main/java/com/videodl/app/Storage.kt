package com.videodl.app

import android.content.ContentResolver
import android.content.ContentValues
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.net.Uri
import android.os.Environment
import android.provider.DocumentsContract
import android.provider.DocumentsContract.Document
import android.provider.MediaStore
import java.io.File

/**
 * 保存到手机的「下载/链接解析下载器」文件夹（Android 10+ 不需要存储权限）。网盘文件在里面的「网盘」文件夹。
 *
 * 保存位置（设置 → 下载 →「保存位置」，存在 settings 的 save_location / save_tree / save_hide）：
 *  - download（默认）：「下载/链接解析下载器」，图文在相册「图片/链接解析下载器」；
 *  - movies：视频存「影片/链接解析下载器」（个别手机的相册不显示「下载」里的视频），其余同默认；
 *  - tree：用户自己选的文件夹（系统文件夹授权，可以选「.」开头的隐藏文件夹），视频、字幕、图文、封面都放这里；
 *    save_hide 开着时文件夹里放 .nomedia，相册不显示。
 * 网盘、磁力、Telegram 是 Go 引擎直接写文件，还在「下载/链接解析下载器」里（帮助里写明了）。
 */
object Storage {
    const val FOLDER = "链接解析下载器"
    const val DANMAKU_FOLDER = "弹幕数据"
    const val SUBS_FOLDER = "字幕"          // 主文件夹里只放视频（用户要求）

    private fun prefs(ctx: Context) = ctx.getSharedPreferences("settings", Context.MODE_PRIVATE)
    fun location(ctx: Context): String = prefs(ctx).getString("save_location", "download") ?: "download"

    /** 自己选的文件夹（选了「自选文件夹」、而且还有写权限时）；否则 null（存到默认位置） */
    fun tree(ctx: Context): Uri? {
        if (location(ctx) != "tree") return null
        val s = prefs(ctx).getString("save_tree", "").orEmpty()
        if (s.isEmpty()) return null
        val u = Uri.parse(s)
        return u.takeIf { ctx.contentResolver.persistedUriPermissions.any { p -> p.uri == u && p.isWritePermission } }
    }

    /** 选好文件夹后：记住授权（重启手机也有效），放掉以前选的那个 */
    fun chooseTree(ctx: Context, uri: Uri) {
        val r = ctx.contentResolver
        val flags = Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_WRITE_URI_PERMISSION
        r.takePersistableUriPermission(uri, flags)
        r.persistedUriPermissions.filter { it.uri != uri }.forEach { runCatching { r.releasePersistableUriPermission(it.uri, flags) } }
        prefs(ctx).edit().putString("save_tree", uri.toString()).putString("save_location", "tree").apply()
        applyHide(ctx)
    }

    /** 给用户看的文件夹名：「内部存储/Movies/.私密」「SD 卡/视频」 */
    fun treeLabel(tree: Uri): String {
        val id = runCatching { DocumentsContract.getTreeDocumentId(tree) }.getOrDefault("")
        val vol = id.substringBefore(':')
        val path = id.substringAfter(':', "")
        val root = when {
            vol == "primary" -> "内部存储"
            vol.isEmpty() || tree.authority != "com.android.externalstorage.documents" -> ""
            else -> "SD 卡"
        }
        return listOf(root, path).filter { it.isNotEmpty() }.joinToString("/").ifEmpty { "选的文件夹" }
    }

    /** 视频现在存在哪（给用户看）：「下载/链接解析下载器」「影片/链接解析下载器」「内部存储/Movies/.私密」 */
    fun describe(ctx: Context): String = tree(ctx)?.let { treeLabel(it) } ?: when (location(ctx)) {
        "movies" -> "影片/$FOLDER"
        else -> "下载/$FOLDER"
    }

    /** 字幕、弹幕数据存在哪（给用户看，见 saveExtra） */
    fun describeExtra(ctx: Context, subfolder: String): String = (tree(ctx)?.let { treeLabel(it) } ?: "下载/$FOLDER") + "/$subfolder"

    /** 图文帖的图片存在哪（给用户看） */
    fun describePictures(ctx: Context): String = tree(ctx)?.let { treeLabel(it) } ?: "相册「$FOLDER」"

    /** 「不让相册显示」：自选文件夹里放（或删掉）.nomedia。「.」开头的隐藏文件夹本来就不显示 */
    fun applyHide(ctx: Context) {
        val tree = tree(ctx) ?: return
        val hide = prefs(ctx).getBoolean("save_hide", false)
        runCatching {
            val r = ctx.contentResolver
            val root = DocumentsContract.getTreeDocumentId(tree)
            val existing = findChild(r, tree, root, ".nomedia")
            if (hide && existing == null) {
                DocumentsContract.createDocument(r, DocumentsContract.buildDocumentUriUsingTree(tree, root),
                    "application/octet-stream", ".nomedia")
            } else if (!hide && existing != null) {
                DocumentsContract.deleteDocument(r, DocumentsContract.buildDocumentUriUsingTree(tree, existing.first))
            }
        }.onFailure { android.util.Log.w("videodl", "设置 .nomedia 失败", it) }
    }

    /** 下载好的视频、音频（主文件）：按保存位置存；GIF 是图片，存到相册（「图片/链接解析下载器」） */
    fun saveMedia(ctx: Context, src: File, displayName: String, mime: String, isCancelled: () -> Boolean = { false }): Uri {
        if (mime.startsWith("image/")) return saveToPictures(ctx, src, "", displayName, mime, isCancelled)
        tree(ctx)?.let { return writeToTree(ctx, it, "", displayName, mime) { out -> copy(src, out, isCancelled) } }
        if (location(ctx) == "movies" && mime.startsWith("video/")) {
            return save(ctx, MediaStore.Video.Media.EXTERNAL_CONTENT_URI, "${Environment.DIRECTORY_MOVIES}/$FOLDER",
                displayName, mime) { out -> copy(src, out, isCancelled) }
        }
        return saveToDownloads(ctx, src, displayName, mime, isCancelled = isCancelled)
    }

    /** 字幕、弹幕数据这些附属文件：自选文件夹时放在它里面的子文件夹，否则在「下载/链接解析下载器/<子文件夹>」 */
    fun saveExtra(ctx: Context, src: File, displayName: String, mime: String, subfolder: String): Uri {
        tree(ctx)?.let { return writeToTree(ctx, it, subfolder, displayName, mime) { out -> copy(src, out) { false } } }
        return saveToDownloads(ctx, src, displayName, mime, subfolder)
    }

    private fun copy(src: File, out: java.io.OutputStream, isCancelled: () -> Boolean) {
        src.inputStream().use { input ->
            val buf = ByteArray(1 shl 20)
            while (true) {
                if (isCancelled()) throw java.util.concurrent.CancellationException("已取消")
                val n = input.read(buf)
                if (n < 0) break
                out.write(buf, 0, n)
            }
        }
    }

    /** 在自选文件夹（下面的 subPath 子文件夹，没有就建）里新建文件并写入；同名时系统会自动加「 (1)」 */
    private fun writeToTree(ctx: Context, tree: Uri, subPath: String, displayName: String, mime: String,
                            write: (java.io.OutputStream) -> Unit): Uri {
        val r = ctx.contentResolver
        var dirId = DocumentsContract.getTreeDocumentId(tree)
        for (part in subPath.split('/').filter { it.isNotEmpty() }) {
            dirId = findChild(r, tree, dirId, part)?.takeIf { it.second == Document.MIME_TYPE_DIR }?.first
                ?: DocumentsContract.createDocument(r, DocumentsContract.buildDocumentUriUsingTree(tree, dirId), Document.MIME_TYPE_DIR, part)
                    ?.let { DocumentsContract.getDocumentId(it) }
                ?: error("没法在保存位置建文件夹「$part」")
        }
        val uri = DocumentsContract.createDocument(r, DocumentsContract.buildDocumentUriUsingTree(tree, dirId), mime, displayName)
            ?: error("没法在保存位置「${treeLabel(tree)}」新建文件")
        try {
            r.openOutputStream(uri, "w")!!.use(write)
        } catch (e: Exception) {
            runCatching { DocumentsContract.deleteDocument(r, uri) }
            throw e
        }
        return uri
    }

    /** 文件夹里叫 name 的文件：(documentId, mime)；没有返回 null */
    private fun findChild(r: ContentResolver, tree: Uri, parentId: String, name: String): Pair<String, String>? {
        val children = DocumentsContract.buildChildDocumentsUriUsingTree(tree, parentId)
        r.query(children, arrayOf(Document.COLUMN_DOCUMENT_ID, Document.COLUMN_DISPLAY_NAME, Document.COLUMN_MIME_TYPE),
            null, null, null)?.use { c ->
            while (c.moveToNext()) if (c.getString(1) == name) return c.getString(0) to (c.getString(2) ?: "")
        }
        return null
    }

    /** 自选文件夹里的文件读不到真实路径（云盘上传要路径）：复制一份到缓存，传完删掉 */
    fun cacheCopy(ctx: Context, uri: Uri, name: String): String? = runCatching {
        val dir = File(ctx.cacheDir, "cloud_upload").apply { mkdirs() }
        val f = File(dir, safeName(name, 120))
        ctx.contentResolver.openInputStream(uri)!!.use { input -> f.outputStream().use { input.copyTo(it, 1 shl 20) } }
        f.path
    }.getOrNull()

    fun safeName(name: String, limit: Int = 80): String =
        name.replace('|', '｜').replace(':', '：').replace('?', '？')      // 和电脑版一致：换成全角
            .replace(Regex("[\\\\/*\"<>\\r\\n\\t]+"), " ").replace(Regex("\\s{2,}"), " ")
            .trim().trim('.').take(limit).let { if (it.lastOrNull()?.isHighSurrogate() == true) it.dropLast(1) else it }     // 表情别切成半个
            .ifBlank { "video" }

    /** content:// 地址对应的真实文件路径（App 自己保存的文件可以按路径读，上传谷歌云盘用）；找不到返回 null */
    fun pathOf(ctx: Context, uri: Uri): String? = runCatching {
        if (uri.scheme == "file") return uri.path
        if (uri.authority == "com.android.externalstorage.documents") {      // 自选文件夹里的文件
            val id = DocumentsContract.getDocumentId(uri)
            return if (id.startsWith("primary:")) "${Environment.getExternalStorageDirectory().path}/${id.removePrefix("primary:")}"
                .takeIf { File(it).canRead() } else null
        }
        ctx.contentResolver.query(uri, arrayOf(MediaStore.MediaColumns.DATA), null, null, null)?.use {
            if (it.moveToFirst()) it.getString(0) else null
        }
    }.getOrNull()?.takeIf { java.io.File(it).isFile }

    /** [subfolder]：在「下载/链接解析下载器」下再建一层（如「弹幕数据」）。
     *  [isCancelled]：大文件复制中途点了「取消」就停下，写了一半的文件删掉（抛 CancellationException） */
    fun saveToDownloads(ctx: Context, src: File, displayName: String, mime: String, subfolder: String = "",
                        isCancelled: () -> Boolean = { false }): Uri {
        val dir = "${Environment.DIRECTORY_DOWNLOADS}/$FOLDER" + if (subfolder.isNotEmpty()) "/$subfolder" else ""
        return save(ctx, MediaStore.Downloads.EXTERNAL_CONTENT_URI, dir, displayName, mime) { out -> copy(src, out, isCancelled) }
    }

    /** 图文帖的图片（和实况视频）存到相册：「图片/链接解析下载器/<标题>/」。视频走视频库（同一个文件夹，相册里一起显示）。 */
    fun saveToPictures(ctx: Context, src: File, folder: String, displayName: String, mime: String,
                       isCancelled: () -> Boolean = { false }): Uri {
        tree(ctx)?.let { return writeToTree(ctx, it, folder, displayName, mime) { out -> copy(src, out, isCancelled) } }
        val dir = "${Environment.DIRECTORY_PICTURES}/$FOLDER" + if (folder.isNotEmpty()) "/$folder" else ""
        val collection = if (mime.startsWith("video/")) MediaStore.Video.Media.EXTERNAL_CONTENT_URI
                         else MediaStore.Images.Media.EXTERNAL_CONTENT_URI
        return save(ctx, collection, dir, displayName, mime) { out -> copy(src, out, isCancelled) }
    }

    /** 封面存到相册（「图片/链接解析下载器」），统一转成 JPG，相册和各种 App 都能直接看。 */
    fun saveCover(ctx: Context, src: File, displayName: String): Uri {
        val dir = "${Environment.DIRECTORY_PICTURES}/$FOLDER"
        val isJpeg = src.extension.lowercase() in setOf("jpg", "jpeg")
        val bmp = if (isJpeg) null else BitmapFactory.decodeFile(src.absolutePath)
        val write: (java.io.OutputStream) -> Unit = { out ->
            if (bmp != null) {
                bmp.compress(Bitmap.CompressFormat.JPEG, 95, out)
                bmp.recycle()
            } else {
                src.inputStream().use { it.copyTo(out) }
            }
        }
        tree(ctx)?.let { return writeToTree(ctx, it, "", "$displayName.jpg", "image/jpeg", write) }   // 自选文件夹：封面也放这里
        return save(ctx, MediaStore.Images.Media.EXTERNAL_CONTENT_URI, dir, "$displayName.jpg", "image/jpeg", write)
    }

    private fun save(ctx: Context, collection: Uri, relativePath: String, displayName: String, mime: String,
                     write: (java.io.OutputStream) -> Unit): Uri {
        val resolver = ctx.contentResolver
        val values = ContentValues().apply {
            put(MediaStore.MediaColumns.DISPLAY_NAME, displayName)
            put(MediaStore.MediaColumns.MIME_TYPE, mime)
            put(MediaStore.MediaColumns.RELATIVE_PATH, relativePath)
            put(MediaStore.MediaColumns.IS_PENDING, 1)
        }
        val uri = resolver.insert(collection, values) ?: error("无法在「$relativePath」创建文件")
        try {
            resolver.openOutputStream(uri)!!.use(write)
        } catch (e: Exception) {
            resolver.delete(uri, null, null)
            throw e
        }
        values.clear()
        values.put(MediaStore.MediaColumns.IS_PENDING, 0)
        resolver.update(uri, values, null, null)
        return uri
    }

    fun mimeOf(ext: String): String = when (ext.lowercase()) {
        "mp4", "m4v" -> "video/mp4"
        "webm" -> "video/webm"
        "ts" -> "video/mp2t"
        "m4a" -> "audio/mp4"
        "mp3" -> "audio/mpeg"
        "jpg", "jpeg" -> "image/jpeg"
        "webp" -> "image/webp"
        "png" -> "image/png"
        "gif" -> "image/gif"
        "heic" -> "image/heic"
        "avif" -> "image/avif"
        "mov" -> "video/quicktime"
        "xml" -> "text/xml"
        else -> "application/octet-stream"
    }
}
