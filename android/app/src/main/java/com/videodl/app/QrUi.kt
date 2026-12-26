package com.videodl.app

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.graphics.Bitmap
import android.graphics.ImageDecoder
import android.graphics.ImageFormat
import android.graphics.Matrix
import android.graphics.SurfaceTexture
import android.hardware.camera2.CameraCaptureSession
import android.hardware.camera2.CameraCharacteristics
import android.hardware.camera2.CameraDevice
import android.hardware.camera2.CameraManager
import android.hardware.camera2.CaptureRequest
import android.hardware.camera2.params.OutputConfiguration
import android.hardware.camera2.params.SessionConfiguration
import android.media.ImageReader
import android.net.Uri
import android.os.Handler
import android.os.HandlerThread
import android.util.Size
import android.view.Surface
import android.view.TextureView
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import androidx.core.content.ContextCompat
import com.google.zxing.BarcodeFormat
import com.google.zxing.BinaryBitmap
import com.google.zxing.DecodeHintType
import com.google.zxing.LuminanceSource
import com.google.zxing.MultiFormatReader
import com.google.zxing.PlanarYUVLuminanceSource
import com.google.zxing.RGBLuminanceSource
import com.google.zxing.common.GlobalHistogramBinarizer
import com.google.zxing.common.HybridBinarizer
import com.google.zxing.multi.qrcode.QRCodeMultiReader
import com.google.zxing.qrcode.QRCodeReader
import java.util.concurrent.Executor
import kotlin.math.abs
import kotlin.math.max

/*
 * 网盘分享二维码（1-6）：「+」→「扫二维码 / 识别图片」打开扫码界面（系统 Camera2 取画面 + ZXing 解码，不依赖谷歌服务；
 * 没用 CameraX：它会让安装包大 6 MB），
 * 底下「从相册选图片」识别海报、截图；在相册里「分享 → 识别二维码」也行（清单里的 QrShare 别名）。
 * 识别到的链接照常解析（网盘分享、视频都行）。电脑版同样的功能在 app/qr_import.py。
 */

object QrCodes {
    private val LINK = Regex("https?://\\S+|magnet:\\?\\S+", RegexOption.IGNORE_CASE)
    private val HINTS: Map<DecodeHintType, Any> = mapOf(
        DecodeHintType.TRY_HARDER to true,
        DecodeHintType.POSSIBLE_FORMATS to listOf(BarcodeFormat.QR_CODE),
        DecodeHintType.CHARACTER_SET to "UTF-8",
        DecodeHintType.ALSO_INVERTED to true,
    )

    /** 相册里的一张图（分享海报、截图）里的二维码文字 */
    fun fromUri(ctx: Context, uri: Uri): List<String> {
        val bmp = loadBitmap(ctx, uri, 2400)
        try {
            var out = fromBitmap(bmp)
            if (out.isEmpty() && max(bmp.width, bmp.height) > 1200) {
                // 缩小一半再试：有的二维码在大图里反而认不出（摩尔纹、压缩出来的色块）
                val small = Bitmap.createScaledBitmap(bmp, bmp.width / 2, bmp.height / 2, true)
                out = fromBitmap(small)
                small.recycle()
            }
            return out
        } finally {
            bmp.recycle()
        }
    }

    fun fromBitmap(bmp: Bitmap): List<String> {
        val w = bmp.width
        val h = bmp.height
        val px = IntArray(w * h)
        bmp.getPixels(px, 0, w, 0, 0, w, h)
        return decode(RGBLuminanceSource(w, h, px))
    }

    /** 一张图里可能有几个二维码：都认出来（同一个只算一次） */
    private fun decode(src: LuminanceSource): List<String> {
        for (bin in listOf(HybridBinarizer(src), GlobalHistogramBinarizer(src))) {
            val bb = BinaryBitmap(bin)
            runCatching { QRCodeMultiReader().decodeMultiple(bb, HINTS) }.getOrNull()
                ?.mapNotNull { it.text?.trim()?.takeIf(String::isNotEmpty) }?.distinct()
                ?.takeIf { it.isNotEmpty() }?.let { return it }
            runCatching { QRCodeReader().decode(bb, HINTS) }.getOrNull()?.text?.trim()
                ?.takeIf { it.isNotEmpty() }?.let { return listOf(it) }
        }
        return emptyList()
    }

    private fun loadBitmap(ctx: Context, uri: Uri, maxSide: Int): Bitmap =
        ImageDecoder.decodeBitmap(ImageDecoder.createSource(ctx.contentResolver, uri)) { dec, info, _ ->
            val s = info.size
            val m = max(s.width, s.height)
            if (m > maxSide) {
                val k = maxSide.toFloat() / m
                dec.setTargetSize((s.width * k).toInt().coerceAtLeast(1), (s.height * k).toInt().coerceAtLeast(1))
            }
            dec.allocator = ImageDecoder.ALLOCATOR_SOFTWARE     // getPixels 要软件位图
        }

    /** 识别结果里的链接（空 = 没有），和不是链接时给用户的提示。说法和电脑版 app/qr_import.explain 一致 */
    fun explain(texts: List<String>): Pair<String, String> {
        val links = texts.filter { LINK.containsMatchIn(it) }
        if (links.isNotEmpty()) return links.joinToString("\n") to ""
        if (texts.isNotEmpty()) {
            val first = texts[0].replace('\n', ' ')
            return "" to "二维码里不是链接：「${first.take(40)}${if (first.length > 40) "…" else ""}」"
        }
        return "" to "图片里没有找到二维码。微信小程序码（圆形的）识别不了；二维码太小、太模糊、被遮住也识别不了，可以截一张只有二维码的图再试"
    }
}

/**
 * 相机取景 + 逐帧找二维码（Camera2：预览画到 TextureView，同时用 ImageReader 拿 YUV 画面，只用亮度 Y 平面解码；
 * 二维码转多少度都认得，不用管画面方向）。1280×720 左右的预览 + YUV 是所有相机都保证支持的组合。
 */
private class QrCamera(
    private val ctx: Context, private val view: TextureView,
    private val onFound: (String) -> Unit, private val onError: (String) -> Unit,
) {
    private val thread = HandlerThread("qr-camera").apply { start() }
    private val handler = Handler(thread.looper)
    private val onThread = Executor { handler.post(it) }
    private var device: CameraDevice? = null
    private var session: CameraCaptureSession? = null
    private var reader: ImageReader? = null
    @Volatile private var done = false
    private val zx = MultiFormatReader().apply {
        setHints(mapOf(DecodeHintType.POSSIBLE_FORMATS to listOf(BarcodeFormat.QR_CODE), DecodeHintType.CHARACTER_SET to "UTF-8"))
    }

    @android.annotation.SuppressLint("MissingPermission")      // 调用前已经确认有相机权限
    fun start(texture: SurfaceTexture, viewW: Int, viewH: Int) {
        try {
            val mgr = ctx.getSystemService(CameraManager::class.java)
            val id = mgr.cameraIdList.firstOrNull {
                mgr.getCameraCharacteristics(it).get(CameraCharacteristics.LENS_FACING) == CameraCharacteristics.LENS_FACING_BACK
            } ?: mgr.cameraIdList.firstOrNull() ?: return onError(NO_CAMERA)
            val ch = mgr.getCameraCharacteristics(id)
            val sizes = ch.get(CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP)?.getOutputSizes(ImageFormat.YUV_420_888)
            // 挑最接近 1280×720 的（不超过 1920×1080）：够清楚，解码也快
            val size = sizes?.filter { it.width <= 1920 && it.height <= 1080 }
                ?.minByOrNull { abs(it.width * it.height - 1280 * 720) } ?: Size(640, 480)
            texture.setDefaultBufferSize(size.width, size.height)
            // 相机画面在屏幕自然方向（手机竖、平板横）上是多宽多高：传感器多半是横着装的，手机上要换过来
            val turned = (ch.get(CameraCharacteristics.SENSOR_ORIENTATION) ?: 90) % 180 != 0
            view.post { if (turned) fitPreview(size.height, size.width, viewW, viewH) else fitPreview(size.width, size.height, viewW, viewH) }
            val preview = Surface(texture)
            val r = ImageReader.newInstance(size.width, size.height, ImageFormat.YUV_420_888, 2)
            reader = r
            r.setOnImageAvailableListener({ rd ->
                val img = rd.acquireLatestImage() ?: return@setOnImageAvailableListener
                try {
                    if (!done) decode(img)
                } finally {
                    img.close()
                }
            }, handler)
            val afModes = ch.get(CameraCharacteristics.CONTROL_AF_AVAILABLE_MODES) ?: IntArray(0)
            mgr.openCamera(id, object : CameraDevice.StateCallback() {
                override fun onOpened(d: CameraDevice) {
                    if (done) { d.close(); return }
                    device = d
                    val outs = listOf(OutputConfiguration(preview), OutputConfiguration(r.surface))
                    d.createCaptureSession(SessionConfiguration(SessionConfiguration.SESSION_REGULAR, outs, onThread,
                        object : CameraCaptureSession.StateCallback() {
                            override fun onConfigured(s: CameraCaptureSession) {
                                if (done) return
                                session = s
                                val req = d.createCaptureRequest(CameraDevice.TEMPLATE_PREVIEW).apply {
                                    addTarget(preview)
                                    addTarget(r.surface)
                                    if (CaptureRequest.CONTROL_AF_MODE_CONTINUOUS_PICTURE in afModes)
                                        set(CaptureRequest.CONTROL_AF_MODE, CaptureRequest.CONTROL_AF_MODE_CONTINUOUS_PICTURE)
                                }
                                runCatching { s.setRepeatingRequest(req.build(), null, handler) }.onFailure { fail(it) }
                            }

                            override fun onConfigureFailed(s: CameraCaptureSession) = fail(null)
                        }))
                }

                override fun onDisconnected(d: CameraDevice) = d.close()
                override fun onError(d: CameraDevice, error: Int) {
                    d.close()
                    fail(IllegalStateException("camera error $error"))
                }
            }, handler)
        } catch (e: Exception) {
            fail(e)
        }
    }

    private fun decode(img: android.media.Image) {
        val plane = img.planes[0]
        val buf = plane.buffer
        val data = ByteArray(buf.remaining())
        buf.get(data)
        val src = PlanarYUVLuminanceSource(data, plane.rowStride, img.height, 0, 0, img.width, img.height, false)
        val text = try {
            zx.decodeWithState(BinaryBitmap(HybridBinarizer(src))).text?.trim()
        } catch (_: Exception) {
            null
        } finally {
            zx.reset()
        }
        if (!text.isNullOrEmpty() && !done) {
            done = true
            view.post { onFound(text) }
        }
    }

    /** 预览铺满整个界面、不变形（多出来的裁掉）。画面的方向系统会自动转正，这里只管比例；
     *  bw、bh：屏幕自然方向时画面有多宽多高 */
    private fun fitPreview(bw: Int, bh: Int, w: Int, h: Int) {
        if (w == 0 || h == 0) return
        val rotation = view.display?.rotation ?: Surface.ROTATION_0
        val m = Matrix()
        val cx = w / 2f
        val cy = h / 2f
        if (rotation == Surface.ROTATION_90 || rotation == Surface.ROTATION_270) {
            val viewRect = android.graphics.RectF(0f, 0f, w.toFloat(), h.toFloat())
            val bufRect = android.graphics.RectF(0f, 0f, bw.toFloat(), bh.toFloat())
            bufRect.offset(cx - bufRect.centerX(), cy - bufRect.centerY())
            m.setRectToRect(viewRect, bufRect, Matrix.ScaleToFit.FILL)
            val s = max(h.toFloat() / bw, w.toFloat() / bh)
            m.postScale(s, s, cx, cy)
            m.postRotate(90f * (rotation - 2), cx, cy)
        } else {
            val s = max(w.toFloat() / bw, h.toFloat() / bh)
            m.setScale(bw * s / w, bh * s / h, cx, cy)
            if (rotation == Surface.ROTATION_180) m.postRotate(180f, cx, cy)
        }
        view.setTransform(m)
    }

    private fun fail(e: Throwable?) {
        android.util.Log.w("videodl", "打开相机失败", e)
        if (!done) view.post { onError(NO_CAMERA) }
    }

    fun stop() {
        done = true
        runCatching { session?.close() }
        runCatching { device?.close() }
        handler.post {
            runCatching { reader?.close() }
            thread.quitSafely()
        }
    }

    companion object {
        const val NO_CAMERA = "打不开相机（这台设备可能没有摄像头，或者相机被别的 App 占用）。可以从相册选一张有二维码的图片"
    }
}

/** 扫二维码：全屏相机画面 + 取景框；底下「从相册选图片」 */
@Composable
fun QrScanner(vm: MainViewModel) {
    val ctx = LocalContext.current
    val close = { vm.showQrScanner = false }
    var granted by remember {
        mutableStateOf(ContextCompat.checkSelfPermission(ctx, Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED)
    }
    var denied by remember { mutableStateOf(false) }
    val askCamera = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { ok ->
        granted = ok
        denied = !ok
    }
    val pickImage = rememberLauncherForActivityResult(ActivityResultContracts.PickVisualMedia()) { uri ->
        if (uri != null) {
            close()
            vm.scanQrImage(uri)
        }
    }
    LaunchedEffect(Unit) { if (!granted) askCamera.launch(Manifest.permission.CAMERA) }
    Dialog(onDismissRequest = close, properties = DialogProperties(usePlatformDefaultWidth = false, decorFitsSystemWindows = false)) {
        Surface(Modifier.fillMaxSize(), color = Color.Black) {
            Box(Modifier.fillMaxSize()) {
                var cameraError by remember { mutableStateOf("") }
                if (granted) CameraPreview(onFound = { text -> close(); vm.onQrTexts(listOf(text)) },
                    onError = { cameraError = it })
                // 取景框（只是提示放哪儿，整个画面都会识别）
                Box(Modifier.align(Alignment.Center).size(250.dp).border(2.dp, Color.White.copy(alpha = 0.85f), RoundedCornerShape(18.dp)))
                Column(Modifier.fillMaxSize().statusBarsPadding().navigationBarsPadding()) {
                    Row(Modifier.fillMaxWidth().padding(horizontal = 6.dp, vertical = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                        RoundIcon(LineIcons.X, close, size = 44.dp, iconSize = 22.dp, tint = Color.White)
                        Text("扫二维码", color = Color.White, fontSize = 17.sp, modifier = Modifier.weight(1f))
                    }
                    Spacer(Modifier.weight(1f))
                    val note = when {
                        cameraError.isNotEmpty() -> cameraError
                        denied -> "没有相机权限，扫不了码。可以从相册选一张有二维码的图片（分享海报、截图），或者在系统设置里允许相机"
                        !granted -> "要用相机扫码，请允许相机权限"
                        else -> "把网盘分享的二维码放进框里（电脑屏幕上的也行）"
                    }
                    Text(note, color = Color.White, fontSize = 14.sp, lineHeight = 20.sp, textAlign = TextAlign.Center,
                        modifier = Modifier.fillMaxWidth().padding(horizontal = 28.dp))
                    Spacer(Modifier.height(16.dp))
                    Row(Modifier.fillMaxWidth().padding(bottom = 28.dp), horizontalArrangement = Arrangement.Center) {
                        OutlineButton("从相册选图片", icon = LineIcons.Image, color = Color.White) {
                            pickImage.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly))
                        }
                        if (denied) {
                            Spacer(Modifier.width(10.dp))
                            OutlineButton("允许相机", color = Color.White) { openAppSettings(ctx) }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun CameraPreview(onFound: (String) -> Unit, onError: (String) -> Unit) {
    val ctx = LocalContext.current
    val found by rememberUpdatedState(onFound)
    val error by rememberUpdatedState(onError)
    val camera = remember { arrayOfNulls<QrCamera>(1) }
    AndroidView({ c ->
        TextureView(c).apply {
            surfaceTextureListener = object : TextureView.SurfaceTextureListener {
                override fun onSurfaceTextureAvailable(st: SurfaceTexture, w: Int, h: Int) {
                    camera[0]?.stop()
                    camera[0] = QrCamera(ctx, this@apply, { found(it) }, { error(it) }).also { it.start(st, w, h) }
                }

                override fun onSurfaceTextureSizeChanged(st: SurfaceTexture, w: Int, h: Int) {}
                override fun onSurfaceTextureDestroyed(st: SurfaceTexture): Boolean {
                    camera[0]?.stop()
                    camera[0] = null
                    return true
                }

                override fun onSurfaceTextureUpdated(st: SurfaceTexture) {}
            }
        }
    }, Modifier.fillMaxSize())
    DisposableEffect(Unit) {
        onDispose {
            camera[0]?.stop()
            camera[0] = null
        }
    }
}

internal fun openAppSettings(ctx: Context) {
    runCatching {
        ctx.startActivity(android.content.Intent(android.provider.Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
            Uri.fromParts("package", ctx.packageName, null)))
    }
}
