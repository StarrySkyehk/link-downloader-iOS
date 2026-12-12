package rpc

import (
	"bytes"
	"encoding/json"
	"strings"
	"sync"
	"testing"
	"time"
)

func TestRPCEngineLifecycle(t *testing.T) {
	dataDir := t.TempDir()
	dlDir := t.TempDir()

	prot, err := KeyProtectorFromHex("000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f")
	if err != nil {
		t.Fatalf("KeyProtectorFromHex failed: %v", err)
	}
	cipherBlob, err := prot.Protect([]byte("secret-token"))
	if err != nil {
		t.Fatalf("Protect failed: %v", err)
	}
	plain, err := prot.Unprotect(cipherBlob)
	if err != nil || !bytes.Equal(plain, []byte("secret-token")) {
		t.Fatalf("Unprotect mismatch: got %q, err %v", string(plain), err)
	}

	var mu sync.Mutex
	msgs := make([]map[string]any, 0)
	notify := make(chan struct{}, 32)

	eng, err := Start(Options{
		DataDir:     dataDir,
		DownloadDir: dlDir,
		AppVersion:  "2.7.0-test",
		Protector:   prot,
		Emit: func(line []byte) {
			var m map[string]any
			if jerr := json.Unmarshal(line, &m); jerr != nil {
				t.Errorf("invalid emitted json %q: %v", string(line), jerr)
				return
			}
			mu.Lock()
			msgs = append(msgs, m)
			mu.Unlock()
			select {
			case notify <- struct{}{}:
			default:
			}
		},
	})
	if err != nil {
		t.Fatalf("Start failed: %v", err)
	}

	waitReply := func(id int64) map[string]any {
		t.Helper()
		deadline := time.After(3 * time.Second)
		for {
			mu.Lock()
			for _, m := range msgs {
				if rid, ok := m["id"].(float64); ok && int64(rid) == id {
					mu.Unlock()
					return m
				}
			}
			mu.Unlock()
			select {
			case <-notify:
			case <-deadline:
				t.Fatalf("timeout waiting for reply id=%d", id)
			}
		}
	}

	// Verify ready event emitted
	mu.Lock()
	hasReady := false
	for _, m := range msgs {
		if m["event"] == "ready" {
			hasReady = true
			break
		}
	}
	mu.Unlock()
	if !hasReady {
		t.Fatalf("expected ready event, got %+v", msgs)
	}

	// 1. ping
	if eng.HandleLine([]byte(`{"id":1,"method":"ping","params":{}}`)) {
		t.Fatal("ping returned shutdown=true")
	}
	r1 := waitReply(1)
	if r1["result"] != Version {
		t.Fatalf("ping result = %v, want %s", r1["result"], Version)
	}

	// 2. detect (Baidu, Quark, 123Pan, Mega, Magnet)
	sample := "https://pan.baidu.com/s/1abcDEF 提取码: ab12 https://pan.quark.cn/s/999888 " +
		"https://www.123pan.com/s/abcd-1234 https://mega.nz/file/Zk3mQ9pL#Xq1_AbCdEfGhIjKlMnOpQrStUvWxYz0123456789-Ab " +
		"magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567"
	reqBytes, _ := json.Marshal(map[string]any{
		"id":     2,
		"method": "detect",
		"params": map[string]any{"text": sample},
	})
	eng.HandleLine(reqBytes)
	r2 := waitReply(2)
	res2, ok := r2["result"].(map[string]any)
	if !ok {
		t.Fatalf("detect unexpected result: %+v", r2)
	}
	shares, _ := res2["shares"].([]any)
	if len(shares) < 5 {
		t.Fatalf("expected 5 detected shares, got %d (%+v)", len(shares), shares)
	}

	// 3. tgDetect
	eng.HandleLine([]byte(`{"id":3,"method":"tgDetect","params":{"text":"看这里 https://t.me/testchannel/42"}}`))
	r3 := waitReply(3)
	tgArr, ok := r3["result"].([]any)
	if !ok || len(tgArr) != 1 {
		t.Fatalf("tgDetect unexpected result: %+v", r3)
	}

	// 4. accounts
	eng.HandleLine([]byte(`{"id":4,"method":"accounts","params":{}}`))
	r4 := waitReply(4)
	if errStr, _ := r4["error"].(string); errStr != "" {
		t.Fatalf("accounts failed: %s", errStr)
	}

	// 5. listTasks
	eng.HandleLine([]byte(`{"id":5,"method":"listTasks","params":{}}`))
	r5 := waitReply(5)
	if errStr, _ := r5["error"].(string); errStr != "" {
		t.Fatalf("listTasks failed: %s", errStr)
	}

	// 6. shutdown
	if !eng.HandleLine([]byte(`{"id":6,"method":"shutdown","params":{}}`)) {
		t.Fatal("shutdown expected true")
	}
	r6 := waitReply(6)
	if r6["result"] != true {
		t.Fatalf("shutdown result = %v, want true", r6["result"])
	}
	// Idempotent second shutdown
	eng.Shutdown()
	_ = strings.TrimSpace("")
}
