// pan-engine：网盘下载核心的后台进程，给电脑版界面（Python）和安卓版用。
//
// 用法：pan-engine.exe -data <数据目录> -download <默认下载目录>
//
// 通信（UTF-8，一行一个 JSON）：
//
//	标准输入：请求 {"id":1,"method":"openShare","params":{...}}（id 为 0 表示不需要回复）
//	标准输出：回复 {"id":1,"result":...} 或 {"id":1,"error":"..."}；
//	          事件 {"event":"ready"|"tasks"|"progress"|"addProgress"|"listProgress"|"tgScanProgress"|"captcha"|"fatal","data":...}
//	标准错误：日志
//
// 标准输入关闭（界面退出或崩溃）时保存进度后退出；也可以发 shutdown 请求。
// 业务逻辑都在 internal/core（和原来的 PanDL 网盘下载器同一套），RPC 会话在 internal/rpc。
package main

import (
	"bufio"
	"errors"
	"flag"
	"io"
	"log"
	"os"
	"sync"

	"pandl/internal/rpc"
)

func main() {
	dataDir := flag.String("data", "", "保存任务、账号和设置的目录")
	downloadDir := flag.String("download", "", "默认下载目录")
	appVersion := flag.String("app-version", "", "软件版本（Telegram 的「设备」列表里显示）")
	flag.Parse()
	log.SetOutput(os.Stderr)
	log.SetFlags(log.Ltime)

	var outMu sync.Mutex
	out := bufio.NewWriter(os.Stdout)
	emit := func(b []byte) {
		outMu.Lock()
		defer outMu.Unlock()
		out.Write(b)
		out.WriteByte('\n')
		out.Flush()
	}
	fatal := func(msg string) {
		rpc.EmitFatal(emit, msg)
		os.Exit(2)
	}

	if *dataDir == "" {
		fatal("缺少 -data 参数")
	}
	if err := os.MkdirAll(*dataDir, 0o755); err != nil {
		fatal("无法创建数据目录：" + err.Error())
	}
	unlock, err := lockDir(*dataDir)
	if err != nil {
		fatal("网盘下载数据正被另一个窗口使用，请先关闭它")
	}
	defer unlock()

	prot, err := rpc.KeyProtectorFromEnv()
	if err != nil {
		fatal("账号加密密钥不对：" + err.Error())
	}

	eng, err := rpc.Start(rpc.Options{
		DataDir:     *dataDir,
		DownloadDir: *downloadDir,
		AppVersion:  *appVersion,
		Protector:   prot,
		Emit:        emit,
	})
	if err != nil {
		fatal(err.Error())
	}

	in := bufio.NewReaderSize(os.Stdin, 1<<20)
	for {
		line, err := in.ReadBytes('\n')
		if len(line) > 0 && eng.HandleLine(line) {
			return
		}
		if err != nil {
			if !errors.Is(err, io.EOF) {
				log.Printf("读取请求失败：%v", err)
			}
			eng.Shutdown() // 界面已经退出：保存进度
			return
		}
	}
}
