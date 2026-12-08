// pan-ios：编译为 iOS 静态库（-buildmode=c-archive），在 App 进程内直接运行网盘 / BT / Telegram 下载核心。
package main

/*
#include <stdlib.h>

typedef void (*PanEventCallback)(const char *jsonLine);

static inline void panInvokeCallback(PanEventCallback cb, const char *msg) {
	if (cb != NULL) {
		cb(msg);
	}
}
*/
import "C"

import (
	"sync"
	"unsafe"

	"pandl/internal/rpc"
)

var (
	engineMu sync.Mutex
	active   *rpc.Engine
)

//export PanEngineStart
func PanEngineStart(dataDir, downloadDir, appVersion, keyHex *C.char, cb C.PanEventCallback) C.int {
	engineMu.Lock()
	defer engineMu.Unlock()

	if active != nil {
		active.Shutdown()
		active = nil
	}

	emit := func(b []byte) {
		if cb == nil {
			return
		}
		cs := C.CString(string(b))
		C.panInvokeCallback(cb, cs)
		C.free(unsafe.Pointer(cs))
	}

	prot, err := rpc.KeyProtectorFromHex(C.GoString(keyHex))
	if err != nil {
		rpc.EmitFatal(emit, "账号加密密钥不对："+err.Error())
		return 1
	}

	eng, err := rpc.Start(rpc.Options{
		DataDir:     C.GoString(dataDir),
		DownloadDir: C.GoString(downloadDir),
		AppVersion:  C.GoString(appVersion),
		Protector:   prot,
		Emit:        emit,
	})
	if err != nil {
		rpc.EmitFatal(emit, err.Error())
		return 2
	}
	active = eng
	return 0
}

//export PanEngineSend
func PanEngineSend(jsonLine *C.char) C.int {
	if jsonLine == nil {
		return -1
	}
	line := C.GoString(jsonLine)

	engineMu.Lock()
	eng := active
	engineMu.Unlock()
	if eng == nil {
		return -1
	}

	if eng.HandleLine([]byte(line)) {
		engineMu.Lock()
		if active == eng {
			active = nil
		}
		engineMu.Unlock()
	}
	return 0
}

//export PanEngineStop
func PanEngineStop() {
	engineMu.Lock()
	eng := active
	active = nil
	engineMu.Unlock()
	if eng != nil {
		eng.Shutdown()
	}
}

func main() {}
