#import "PyBridgeRuntime.h"
#include <Python/Python.h>

static VDEncryptBlock sEncryptHandler = nil;
static VDDecryptBlock sDecryptHandler = nil;
static VDJsAvailableBlock sJsAvailableHandler = nil;
static VDJsEvaluateBlock sJsEvaluateHandler = nil;
static VDMediaContainerBlock sMediaContainerHandler = nil;
static VDDownloadProgressBlock sDlProgressHandler = nil;
static VDDownloadRetryBlock sDlRetryHandler = nil;
static VDTokenCancelledBlock sDlCancelledHandler = nil;
static VDParseNoteBlock sParseNoteHandler = nil;
static VDPageFetchBlock sPageFetchHandler = nil;
static VDPageWatchBlock sPageWatchHandler = nil;
static VDCommentProgressBlock sCommentProgressHandler = nil;
static VDTokenCancelledBlock sCommentCancelledHandler = nil;
static VDCoreProgressBlock sCoreProgressHandler = nil;
static VDOpenBrowserBlock sOpenBrowserHandler = nil;
static VDTrashFileBlock sTrashFileHandler = nil;
static BOOL sRuntimeStarted = NO;

static NSString *jsonErrorString(NSString *msg) {
    NSData *data = [NSJSONSerialization dataWithJSONObject:@{@"error": msg ?: @"未知错误"} options:0 error:nil];
    if (!data) {
        return @"{\"error\":\"未知错误\"}";
    }
    return [[NSString alloc] initWithData:data encoding:NSUTF8StringEncoding] ?: @"{\"error\":\"未知错误\"}";
}

// ---------------------------------------------------------------- _ios_native built-in C module

static PyObject *ios_encrypt(PyObject *self, PyObject *args) {
    const char *plain = NULL;
    if (!PyArg_ParseTuple(args, "s", &plain)) return NULL;
    NSString *input = [NSString stringWithUTF8String:plain];
    VDEncryptBlock block = sEncryptHandler;
    if (!block || !input) {
        return PyUnicode_FromString(plain ?: "");
    }
    __block NSString *out = nil;
    Py_BEGIN_ALLOW_THREADS
    @autoreleasepool {
        out = block(input);
    }
    Py_END_ALLOW_THREADS
    if (!out) {
        PyErr_SetString(PyExc_RuntimeError, "Keychain encrypt failed");
        return NULL;
    }
    return PyUnicode_FromString([out UTF8String]);
}

static PyObject *ios_decrypt(PyObject *self, PyObject *args) {
    const char *blob = NULL;
    if (!PyArg_ParseTuple(args, "s", &blob)) return NULL;
    NSString *input = [NSString stringWithUTF8String:blob];
    VDDecryptBlock block = sDecryptHandler;
    if (!block || !input) {
        return PyUnicode_FromString(blob ?: "");
    }
    __block NSString *out = nil;
    Py_BEGIN_ALLOW_THREADS
    @autoreleasepool {
        out = block(input);
    }
    Py_END_ALLOW_THREADS
    if (!out) {
        PyErr_SetString(PyExc_ValueError, "Keychain decrypt failed");
        return NULL;
    }
    return PyUnicode_FromString([out UTF8String]);
}

static PyObject *ios_js_available(PyObject *self, PyObject *args) {
    VDJsAvailableBlock block = sJsAvailableHandler;
    if (!block) Py_RETURN_FALSE;
    BOOL ok = NO;
    Py_BEGIN_ALLOW_THREADS
    @autoreleasepool {
        ok = block();
    }
    Py_END_ALLOW_THREADS
    if (ok) Py_RETURN_TRUE;
    Py_RETURN_FALSE;
}

static PyObject *ios_js_evaluate(PyObject *self, PyObject *args) {
    const char *code = NULL;
    if (!PyArg_ParseTuple(args, "s", &code)) return NULL;
    NSString *src = [NSString stringWithUTF8String:code];
    VDJsEvaluateBlock block = sJsEvaluateHandler;
    if (!block || !src) {
        PyErr_SetString(PyExc_RuntimeError, "JS engine unavailable");
        return NULL;
    }
    __block NSString *out = nil;
    Py_BEGIN_ALLOW_THREADS
    @autoreleasepool {
        out = block(src);
    }
    Py_END_ALLOW_THREADS
    if (!out) {
        PyErr_SetString(PyExc_RuntimeError, "JS evaluation returned nil");
        return NULL;
    }
    return PyUnicode_FromString([out UTF8String]);
}

static PyObject *ios_media_container_for(PyObject *self, PyObject *args) {
    const char *codec = NULL;
    long w = 0, h = 0;
    double fps = 0.0;
    int hdr = 0;
    if (!PyArg_ParseTuple(args, "slldp", &codec, &w, &h, &fps, &hdr)) return NULL;
    VDMediaContainerBlock block = sMediaContainerHandler;
    NSString *codecStr = codec ? [NSString stringWithUTF8String:codec] : @"";
    if (!block) {
        if ([codecStr isEqualToString:@"h264"] || [codecStr isEqualToString:@"h265"]) {
            return PyUnicode_FromString("mp4");
        }
        return PyUnicode_FromString("");
    }
    __block NSString *res = @"";
    Py_BEGIN_ALLOW_THREADS
    @autoreleasepool {
        res = block(codecStr, (NSInteger)w, (NSInteger)h, fps, hdr ? YES : NO) ?: @"";
    }
    Py_END_ALLOW_THREADS
    return PyUnicode_FromString([res UTF8String]);
}

static PyObject *ios_dl_progress(PyObject *self, PyObject *args) {
    long long token = 0, done = 0, total = 0, speed = 0;
    const char *stage = "";
    if (!PyArg_ParseTuple(args, "LLLLs", &token, &done, &total, &speed, &stage)) return NULL;
    VDDownloadProgressBlock block = sDlProgressHandler;
    if (block) {
        NSString *stageStr = stage ? [NSString stringWithUTF8String:stage] : @"";
        Py_BEGIN_ALLOW_THREADS
        @autoreleasepool {
            block((int64_t)token, (int64_t)done, (int64_t)total, (int64_t)speed, stageStr ?: @"");
        }
        Py_END_ALLOW_THREADS
    }
    Py_RETURN_NONE;
}

static PyObject *ios_dl_is_cancelled(PyObject *self, PyObject *args) {
    long long token = 0;
    if (!PyArg_ParseTuple(args, "L", &token)) return NULL;
    VDTokenCancelledBlock block = sDlCancelledHandler;
    BOOL cancelled = NO;
    if (block) {
        Py_BEGIN_ALLOW_THREADS
        @autoreleasepool {
            cancelled = block((int64_t)token);
        }
        Py_END_ALLOW_THREADS
    }
    if (cancelled) Py_RETURN_TRUE;
    Py_RETURN_FALSE;
}

static PyObject *ios_dl_retry(PyObject *self, PyObject *args) {
    long long token = 0;
    const char *text = "";
    if (!PyArg_ParseTuple(args, "Ls", &token, &text)) return NULL;
    VDDownloadRetryBlock block = sDlRetryHandler;
    if (block) {
        NSString *msg = text ? [NSString stringWithUTF8String:text] : @"";
        Py_BEGIN_ALLOW_THREADS
        @autoreleasepool {
            block((int64_t)token, msg ?: @"");
        }
        Py_END_ALLOW_THREADS
    }
    Py_RETURN_NONE;
}

static PyObject *ios_parse_note(PyObject *self, PyObject *args) {
    long long token = 0;
    const char *text = "";
    if (!PyArg_ParseTuple(args, "Ls", &token, &text)) return NULL;
    VDParseNoteBlock block = sParseNoteHandler;
    BOOL keep = YES;
    if (block) {
        NSString *msg = text ? [NSString stringWithUTF8String:text] : @"";
        Py_BEGIN_ALLOW_THREADS
        @autoreleasepool {
            keep = block((int64_t)token, msg ?: @"");
        }
        Py_END_ALLOW_THREADS
    }
    if (keep) Py_RETURN_TRUE;
    Py_RETURN_FALSE;
}

static PyObject *ios_page_fetch(PyObject *self, PyObject *args) {
    const char *url = "";
    const char *marks = "";
    if (!PyArg_ParseTuple(args, "ss", &url, &marks)) return NULL;
    VDPageFetchBlock block = sPageFetchHandler;
    if (!block || !url) return PyUnicode_FromString("");
    NSString *u = [NSString stringWithUTF8String:url];
    NSString *m = marks ? [NSString stringWithUTF8String:marks] : @"";
    if (!u) return PyUnicode_FromString("");
    __block NSString *res = nil;
    Py_BEGIN_ALLOW_THREADS
    @autoreleasepool {
        res = block(u, m ?: @"");
    }
    Py_END_ALLOW_THREADS
    return PyUnicode_FromString(res ? [res UTF8String] : "");
}

static PyObject *ios_page_watch(PyObject *self, PyObject *args) {
    const char *url = "";
    const char *playJs = "";
    if (!PyArg_ParseTuple(args, "ss", &url, &playJs)) return NULL;
    VDPageWatchBlock block = sPageWatchHandler;
    if (!block || !url) return PyUnicode_FromString("{}");
    NSString *u = [NSString stringWithUTF8String:url];
    NSString *js = playJs ? [NSString stringWithUTF8String:playJs] : @"";
    if (!u) return PyUnicode_FromString("{}");
    __block NSString *res = nil;
    Py_BEGIN_ALLOW_THREADS
    @autoreleasepool {
        res = block(u, js ?: @"");
    }
    Py_END_ALLOW_THREADS
    return PyUnicode_FromString(res ? [res UTF8String] : "{}");
}

static PyObject *ios_comment_progress(PyObject *self, PyObject *args) {
    long long token = 0;
    const char *jsonStr = "";
    if (!PyArg_ParseTuple(args, "Ls", &token, &jsonStr)) return NULL;
    VDCommentProgressBlock block = sCommentProgressHandler;
    if (block) {
        NSString *payload = jsonStr ? [NSString stringWithUTF8String:jsonStr] : @"{}";
        Py_BEGIN_ALLOW_THREADS
        @autoreleasepool {
            block((int64_t)token, payload ?: @"{}");
        }
        Py_END_ALLOW_THREADS
    }
    Py_RETURN_NONE;
}

static PyObject *ios_comment_is_cancelled(PyObject *self, PyObject *args) {
    long long token = 0;
    if (!PyArg_ParseTuple(args, "L", &token)) return NULL;
    VDTokenCancelledBlock block = sCommentCancelledHandler;
    BOOL cancelled = NO;
    if (block) {
        Py_BEGIN_ALLOW_THREADS
        @autoreleasepool {
            cancelled = block((int64_t)token);
        }
        Py_END_ALLOW_THREADS
    }
    if (cancelled) Py_RETURN_TRUE;
    Py_RETURN_FALSE;
}

static PyObject *ios_core_progress(PyObject *self, PyObject *args) {
    long long token = 0;
    double progress = 0.0;
    if (!PyArg_ParseTuple(args, "Ld", &token, &progress)) return NULL;
    VDCoreProgressBlock block = sCoreProgressHandler;
    if (block) {
        Py_BEGIN_ALLOW_THREADS
        @autoreleasepool {
            block((int64_t)token, progress);
        }
        Py_END_ALLOW_THREADS
    }
    Py_RETURN_NONE;
}

static PyObject *ios_open_browser(PyObject *self, PyObject *args) {
    const char *url = "";
    if (!PyArg_ParseTuple(args, "s", &url)) return NULL;
    VDOpenBrowserBlock block = sOpenBrowserHandler;
    if (block && url) {
        NSString *u = [NSString stringWithUTF8String:url];
        if (u) {
            Py_BEGIN_ALLOW_THREADS
            @autoreleasepool {
                block(u);
            }
            Py_END_ALLOW_THREADS
        }
    }
    Py_RETURN_NONE;
}

static PyObject *ios_trash_file(PyObject *self, PyObject *args) {
    const char *path = "";
    if (!PyArg_ParseTuple(args, "s", &path)) return NULL;
    VDTrashFileBlock block = sTrashFileHandler;
    BOOL ok = NO;
    if (block && path) {
        NSString *p = [NSString stringWithUTF8String:path];
        if (p) {
            Py_BEGIN_ALLOW_THREADS
            @autoreleasepool {
                ok = block(p);
            }
            Py_END_ALLOW_THREADS
        }
    }
    if (ok) Py_RETURN_TRUE;
    Py_RETURN_FALSE;
}

static PyMethodDef ios_native_methods[] = {
    {"encrypt", ios_encrypt, METH_VARARGS, "Encrypt base64 bytes"},
    {"decrypt", ios_decrypt, METH_VARARGS, "Decrypt base64 bytes"},
    {"js_available", ios_js_available, METH_NOARGS, "Check JSC availability"},
    {"js_evaluate", ios_js_evaluate, METH_VARARGS, "Evaluate JS code"},
    {"media_container_for", ios_media_container_for, METH_VARARGS, "Check hardware media container"},
    {"dl_progress", ios_dl_progress, METH_VARARGS, "Report download progress"},
    {"dl_retry", ios_dl_retry, METH_VARARGS, "Report download/clip retry message"},
    {"dl_is_cancelled", ios_dl_is_cancelled, METH_VARARGS, "Check download cancellation"},
    {"parse_note", ios_parse_note, METH_VARARGS, "Report slow parse note and check card retention"},
    {"page_fetch", ios_page_fetch, METH_VARARGS, "Fetch webpage HTML via background WKWebView"},
    {"page_watch", ios_page_watch, METH_VARARGS, "Watch webpage network hits via background WKWebView"},
    {"comment_progress", ios_comment_progress, METH_VARARGS, "Report comment fetch progress"},
    {"comment_is_cancelled", ios_comment_is_cancelled, METH_VARARGS, "Check comment cancellation"},
    {"core_progress", ios_core_progress, METH_VARARGS, "Report core update progress"},
    {"open_browser", ios_open_browser, METH_VARARGS, "Open system browser URL"},
    {"trash_file", ios_trash_file, METH_VARARGS, "Move file to system trash"},
    {NULL, NULL, 0, NULL}
};

static struct PyModuleDef ios_native_module = {
    PyModuleDef_HEAD_INIT,
    "_ios_native",
    "Native iOS bridge callbacks",
    -1,
    ios_native_methods
};

static PyObject *PyInit_ios_native(void) {
    return PyModule_Create(&ios_native_module);
}

// ---------------------------------------------------------------- PyBridgeRuntime

@implementation PyBridgeRuntime

+ (void)setEncryptHandler:(VDEncryptBlock)encrypt decryptHandler:(VDDecryptBlock)decrypt {
    sEncryptHandler = [encrypt copy];
    sDecryptHandler = [decrypt copy];
}

+ (void)setJsAvailableHandler:(VDJsAvailableBlock)available evaluateHandler:(VDJsEvaluateBlock)evaluate {
    sJsAvailableHandler = [available copy];
    sJsEvaluateHandler = [evaluate copy];
}

+ (void)setMediaContainerHandler:(VDMediaContainerBlock)handler {
    sMediaContainerHandler = [handler copy];
}

+ (void)setDownloadProgressHandler:(VDDownloadProgressBlock)progress
                isCancelledHandler:(VDTokenCancelledBlock)cancelled
                      retryHandler:(nullable VDDownloadRetryBlock)retry {
    sDlProgressHandler = [progress copy];
    sDlCancelledHandler = [cancelled copy];
    sDlRetryHandler = [retry copy];
}

+ (void)setParseNoteHandler:(nullable VDParseNoteBlock)handler {
    sParseNoteHandler = [handler copy];
}

+ (void)setPageFetchHandler:(nullable VDPageFetchBlock)fetch watchHandler:(nullable VDPageWatchBlock)watch {
    sPageFetchHandler = [fetch copy];
    sPageWatchHandler = [watch copy];
}

+ (void)setCommentProgressHandler:(VDCommentProgressBlock)progress isCancelledHandler:(VDTokenCancelledBlock)cancelled {
    sCommentProgressHandler = [progress copy];
    sCommentCancelledHandler = [cancelled copy];
}

+ (void)setCoreProgressHandler:(VDCoreProgressBlock)progress {
    sCoreProgressHandler = [progress copy];
}

+ (void)setBrowserOpenerHandler:(VDOpenBrowserBlock)opener trashFileHandler:(VDTrashFileBlock)trash {
    sOpenBrowserHandler = [opener copy];
    sTrashFileHandler = [trash copy];
}

+ (BOOL)isReady {
    return sRuntimeStarted;
}

+ (BOOL)startRuntime:(NSError * _Nullable * _Nullable)error {
    @synchronized (self) {
        if (sRuntimeStarted) return YES;

        NSString *resPath = [[NSBundle mainBundle] resourcePath];
        NSString *pythonHome = [resPath stringByAppendingPathComponent:@"python"];
        NSString *pythonLibDir = [pythonHome stringByAppendingPathComponent:@"lib"];
        NSString *pythonVerDir = [pythonLibDir stringByAppendingPathComponent:@"python3.13"];
        NSString *pythonDynload = [pythonVerDir stringByAppendingPathComponent:@"lib-dynload"];
        NSString *pycore = [resPath stringByAppendingPathComponent:@"pycore"];
        NSString *appPackages = [resPath stringByAppendingPathComponent:@"app_packages"];
        NSString *iosPython = [resPath stringByAppendingPathComponent:@"ios_python"];

        setenv("PYTHONHOME", [pythonHome UTF8String], 1);
        setenv("PYTHONUNBUFFERED", "1", 1);

        PyImport_AppendInittab("_ios_native", PyInit_ios_native);

        PyPreConfig preconfig;
        PyPreConfig_InitIsolatedConfig(&preconfig);
        preconfig.utf8_mode = 1;
        PyStatus status = Py_PreInitialize(&preconfig);
        if (PyStatus_Exception(status)) {
            if (error) {
                *error = [NSError errorWithDomain:@"PyBridgeRuntime" code:1 userInfo:@{
                    NSLocalizedDescriptionKey: [NSString stringWithFormat:@"Python PreInit failed: %s", status.err_msg ?: "unknown"]
                }];
            }
            return NO;
        }

        PyConfig config;
        PyConfig_InitIsolatedConfig(&config);
        config.buffered_stdio = 0;
        config.write_bytecode = 0;
        config.install_signal_handlers = 0; // 避免覆盖 Go 运行时的信号处理器
        config.module_search_paths_set = 1;

        status = PyConfig_SetBytesString(&config, &config.home, [pythonHome UTF8String]);
        if (PyStatus_Exception(status)) {
            PyConfig_Clear(&config);
            if (error) {
                *error = [NSError errorWithDomain:@"PyBridgeRuntime" code:2 userInfo:@{
                    NSLocalizedDescriptionKey: [NSString stringWithFormat:@"Python home failed: %s", status.err_msg ?: "unknown"]
                }];
            }
            return NO;
        }

        NSArray<NSString *> *paths = @[pythonVerDir, pythonDynload, pycore, appPackages, iosPython];
        for (NSString *p in paths) {
            wchar_t *wp = Py_DecodeLocale([p UTF8String], NULL);
            if (wp != NULL) {
                status = PyWideStringList_Append(&config.module_search_paths, wp);
                PyMem_RawFree(wp);
                if (PyStatus_Exception(status)) break;
            }
        }
        if (PyStatus_Exception(status)) {
            PyConfig_Clear(&config);
            if (error) {
                *error = [NSError errorWithDomain:@"PyBridgeRuntime" code:3 userInfo:@{
                    NSLocalizedDescriptionKey: [NSString stringWithFormat:@"Python path failed: %s", status.err_msg ?: "unknown"]
                }];
            }
            return NO;
        }

        status = Py_InitializeFromConfig(&config);
        PyConfig_Clear(&config);
        if (PyStatus_Exception(status)) {
            if (error) {
                *error = [NSError errorWithDomain:@"PyBridgeRuntime" code:4 userInfo:@{
                    NSLocalizedDescriptionKey: [NSString stringWithFormat:@"Python init failed: %s", status.err_msg ?: "unknown"]
                }];
            }
            return NO;
        }

        // 释放主线程 GIL，允许后台线程按需调用 PyGILState_Ensure
        PyEval_SaveThread();
        sRuntimeStarted = YES;
        return YES;
    }
}

+ (NSString *)dispatchModule:(NSString *)moduleName function:(NSString *)functionName argsJSON:(NSString *)argsJSON {
    if (!sRuntimeStarted) {
        return jsonErrorString(@"Python 运行环境尚未启动");
    }

    PyGILState_STATE gstate = PyGILState_Ensure();
    NSString *resultStr = nil;

    PyObject *mod = PyImport_ImportModule([moduleName UTF8String]);
    if (mod != NULL) {
        PyObject *res = PyObject_CallMethod(mod, "_dispatch", "ss", [functionName UTF8String], [argsJSON UTF8String]);
        if (res != NULL) {
            if (PyUnicode_Check(res)) {
                const char *utf8 = PyUnicode_AsUTF8(res);
                resultStr = utf8 ? [NSString stringWithUTF8String:utf8] : jsonErrorString(@"UTF-8 解码失败");
            } else {
                PyObject *strObj = PyObject_Str(res);
                if (strObj) {
                    const char *utf8 = PyUnicode_AsUTF8(strObj);
                    resultStr = utf8 ? [NSString stringWithUTF8String:utf8] : jsonErrorString(@"返回值转换失败");
                    Py_DECREF(strObj);
                }
            }
            Py_DECREF(res);
        }
        Py_DECREF(mod);
    }

    if (resultStr == nil && PyErr_Occurred()) {
        PyObject *ptype = NULL, *pvalue = NULL, *ptraceback = NULL;
        PyErr_Fetch(&ptype, &pvalue, &ptraceback);
        PyErr_NormalizeException(&ptype, &pvalue, &ptraceback);
        NSString *errMsg = @"Python 调用失败";
        if (pvalue) {
            PyObject *s = PyObject_Str(pvalue);
            if (s) {
                const char *utf8 = PyUnicode_AsUTF8(s);
                if (utf8) errMsg = [NSString stringWithUTF8String:utf8];
                Py_DECREF(s);
            }
        }
        Py_XDECREF(ptype);
        Py_XDECREF(pvalue);
        Py_XDECREF(ptraceback);
        resultStr = jsonErrorString(errMsg);
    }

    PyGILState_Release(gstate);
    return resultStr ?: jsonErrorString(@"Python 返回空结果");
}

@end
