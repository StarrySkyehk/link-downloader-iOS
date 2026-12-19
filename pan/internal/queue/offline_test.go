package queue

import (
	"context"
	"encoding/json"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"sync/atomic"
	"syscall"
	"testing"
	"time"

	"pandl/internal/config"
	"pandl/internal/engine"
)

type disconnected struct {
	offline       atomic.Bool
	first, second atomic.Int32
}

func (r *disconnected) Resolve(ctx context.Context, raw json.RawMessage, refresh bool) (*engine.Source, error) {
	if strings.Contains(string(raw), "second") {
		r.second.Add(1)
	} else {
		r.first.Add(1)
	}
	if r.offline.Load() {
		return nil, &net.OpError{Op: "dial", Net: "tcp", Err: syscall.ENETUNREACH}
	}
	return &engine.Source{Size: 4, Open: func(_ context.Context, off, end int64) (io.ReadCloser, error) {
		return io.NopCloser(strings.NewReader("demo"[off:end])), nil
	}}, nil
}

func TestOfflineHoldsQueue(t *testing.T) {
	dl := t.TempDir()
	m := newManager(t, t.TempDir(), dl, newRecorder(), func(c *config.Settings) { c.MaxConcurrent = 1; c.MaxAutoRetries = 1 })
	defer m.Close()
	r := &disconnected{}
	r.offline.Store(true)
	m.Register("fake", r)
	mine := filepath.Join(dl, "mine.txt")
	if err := os.WriteFile(mine, []byte("mine"), 0600); err != nil {
		t.Fatal(err)
	}
	ids := []string{}
	for _, name := range []string{"first", "second"} {
		v, err := m.Add(AddRequest{Provider: "fake", Name: name + ".bin", Size: 4, Source: json.RawMessage(`"` + name + `"`)})
		if err != nil {
			t.Fatal(err)
		}
		ids = append(ids, v.ID)
	}
	waitFor(t, "第一次连接", func() bool { return r.first.Load() > 0 })
	time.Sleep(300 * time.Millisecond)
	m.mu.Lock()
	retry, s := m.tasks[ids[0]].AutoRetries, m.tasks[ids[0]].Status
	m.mu.Unlock()
	if s == StatusFailed || retry != 0 || r.second.Load() != 0 {
		t.Fatalf("无网络却消耗重试或启动下一条：%s retries=%d next=%d", s, retry, r.second.Load())
	}
	r.offline.Store(false)
	for _, id := range ids {
		waitFor(t, "自动恢复", func() bool { return status(m, id) == StatusCompleted })
		v, _ := m.Get(id)
		if b, _ := os.ReadFile(v.FilePath); string(b) != "demo" {
			t.Fatalf("数据不完整 %q", b)
		}
	}
	if b, _ := os.ReadFile(mine); string(b) != "mine" {
		t.Fatal("无关文件变化")
	}
}

type lostStream struct {
	started   atomic.Bool
	resumedAt atomic.Int64
}
type lostReader struct{}

func (lostReader) Read([]byte) (int, error) { return 0, syscall.ENETDOWN }
func (r *lostStream) Resolve(_ context.Context, _ json.RawMessage, _ bool) (*engine.Source, error) {
	return &engine.Source{Size: 4, Open: func(_ context.Context, off, end int64) (io.ReadCloser, error) {
		if !r.started.Swap(true) {
			return io.NopCloser(io.MultiReader(strings.NewReader("de"), lostReader{})), nil
		}
		r.resumedAt.Store(off)
		return io.NopCloser(strings.NewReader("demo"[off:end])), nil
	}}, nil
}

func TestOfflineKeepsWrittenData(t *testing.T) {
	dl := t.TempDir()
	m := newManager(t, t.TempDir(), dl, newRecorder(), func(c *config.Settings) { c.ConnsPerTask = 1 })
	defer m.Close()
	r := &lostStream{}
	m.Register("fake", r)
	other := filepath.Join(dl, "same.bin.pandl")
	if err := os.WriteFile(other, []byte("other"), 0600); err != nil {
		t.Fatal(err)
	}
	v, err := m.Add(AddRequest{Provider: "fake", Name: "same.bin", Size: 4, Source: json.RawMessage(`{}`)})
	if err != nil {
		t.Fatal(err)
	}
	waitFor(t, "前两个字节", func() bool {
		p, _ := m.Get(v.ID)
		return strings.Contains(p.Phase, "重新连接") || p.Status == StatusCompleted || p.Status == StatusFailed
	})
	if err = m.Pause(v.ID); err != nil {
		t.Fatal(err)
	}
	waitFor(t, "暂停后能继续", func() bool { return status(m, v.ID) != StatusRunning })
	p, _ := m.Get(v.ID)
	if p.Status != StatusPaused || p.Downloaded != 2 {
		t.Fatalf("断网不能丢进度 %+v", p)
	}
	if err = m.Resume(v.ID); err != nil {
		t.Fatal(err)
	}
	waitFor(t, "恢复完成", func() bool { return status(m, v.ID) == StatusCompleted })
	p, _ = m.Get(v.ID)
	if b, _ := os.ReadFile(p.FilePath); string(b) != "demo" || r.resumedAt.Load() != 2 {
		t.Fatal("未从断点继续")
	}
	if b, _ := os.ReadFile(other); string(b) != "other" {
		t.Fatal("不应动别的任务的临时文件")
	}
}

type resumeDrive struct {
	calls   atomic.Int32
	written chan struct{}
}

func (r *resumeDrive) Resolve(context.Context, json.RawMessage, bool) (*engine.Source, error) {
	attempt := r.calls.Add(1)
	return &engine.Source{Size: 6, MaxChunk: 2, MaxConns: 1, Open: func(ctx context.Context, off, end int64) (io.ReadCloser, error) {
		if attempt == 1 && off >= 2 {
			return nil, syscall.ENETDOWN
		}
		if attempt == 2 && off >= 4 {
			close(r.written)
			<-ctx.Done()
			return nil, ctx.Err()
		}
		return io.NopCloser(strings.NewReader("abcdef"[off:end])), nil
	}}, nil
}

func TestCheckpointAfterReconnect(t *testing.T) {
	dl := t.TempDir()
	m := newManager(t, t.TempDir(), dl, newRecorder(), nil)
	defer m.Close()
	r := &resumeDrive{written: make(chan struct{})}
	m.Register("fake", r)
	v, err := m.Add(AddRequest{Provider: "fake", Name: "a", Size: 6, Source: json.RawMessage("{}")})
	if err != nil {
		t.Fatal(err)
	}
	select {
	case <-r.written:
	case <-time.After(12 * time.Second):
		t.Fatal("没有自动重连")
	}
	// 只拿运行时的检查点，不能用 Close 重新写过的进度。
	m.tick(true)
	if err = m.flush(); err != nil {
		t.Fatal(err)
	}
	b, err := os.ReadFile(m.tasksPath())
	if err != nil {
		t.Fatal(err)
	}
	m.Close()
	restore := func() *Manager {
		d := t.TempDir()
		if err := os.WriteFile(filepath.Join(d, "tasks.json"), b, 0600); err != nil {
			t.Fatal(err)
		}
		n, err := New(Options{DataDir: d, Defaults: config.Defaults(dl)})
		if err != nil {
			t.Fatal(err)
		}
		t.Cleanup(n.Close)
		n.Register("fake", r)
		n.Start()
		waitFor(t, "从检查点恢复", func() bool {
			s := status(n, v.ID)
			return s == StatusFailed || s == StatusCompleted
		})
		return n
	}
	name := filepath.Join(dl, "a")
	part := name + partialExt
	if err = os.Rename(part, part+".saved"); err != nil {
		t.Fatal(err)
	}
	if err = os.WriteFile(part, []byte("mine!!"), 0600); err != nil {
		t.Fatal(err)
	}
	n := restore()
	if status(n, v.ID) != StatusFailed {
		t.Fatal("误用替换文件")
	}
	n.Close()
	sameFile(t, part, []byte("mine!!"))
	if err = os.Rename(part, part+".other"); err != nil {
		t.Fatal(err)
	}
	if err = os.Rename(part+".saved", part); err != nil {
		t.Fatal(err)
	}
	n = restore()
	got, _ := n.Get(v.ID)
	if got.Status != StatusCompleted {
		t.Fatalf("重连后异常退出不能恢复：%s %s", got.Status, got.Error)
	}
	sameFile(t, name, []byte("abcdef"))
	sameFile(t, part+".other", []byte("mine!!"))
}

func TestTimeoutWaitsWithoutSpendingRetries(t *testing.T) {
	var stuck atomic.Bool
	stuck.Store(true)
	data := randBytes(65536)
	files := &fileServer{data: data, name: "sample.bin"}
	var bill atomic.Int64
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if stuck.Load() {
			<-r.Context().Done()
			return
		}
		if r.Method == "GET" {
			bill.Add(1)
		}
		files.ServeHTTP(w, r)
	}))
	defer srv.Close()
	m := newManager(t, t.TempDir(), t.TempDir(), newRecorder(), func(s *config.Settings) { s.MaxAutoRetries = 1; s.MaxConcurrent = 1; s.ConnsPerTask = 1 })
	defer m.Close()
	m.client.Transport.(*http.Transport).ResponseHeaderTimeout = 100 * time.Millisecond
	v := addURL(t, m, srv.URL+"/sample.bin")
	waitFor(t, "等待网络", func() bool {
		g, _ := m.Get(v.ID)
		return g.Status == StatusFailed || strings.Contains(g.Phase, "重新连接")
	})
	m.mu.Lock()
	retry := m.tasks[v.ID].AutoRetries
	m.mu.Unlock()
	if retry != 0 || status(m, v.ID) == StatusFailed {
		t.Fatalf("耗掉普通重试 %d", retry)
	}
	if bill.Load() != 0 {
		t.Fatal("等待时取了数据")
	}
	stuck.Store(false)
	waitFor(t, "单任务自动恢复", func() bool { return status(m, v.ID) == StatusCompleted })
	g, _ := m.Get(v.ID)
	sameFile(t, g.FilePath, data)
	if bill.Load() > 2 {
		t.Fatalf("重复获取 %d", bill.Load())
	}
}

type simulatedTimeout struct {
	disconnected
}

func (r *simulatedTimeout) Resolve(ctx context.Context, raw json.RawMessage, refresh bool) (*engine.Source, error) {
	if strings.Contains(string(raw), "bad") && r.offline.Load() {
		r.first.Add(1)
		return nil, &net.OpError{Op: "read", Net: "tcp", Err: context.DeadlineExceeded}
	}
	return (&disconnected{}).Resolve(ctx, raw, refresh)
}

type wakeup struct {
	delay time.Duration
	fire  func()
}

func TestTimeoutBackoffAndRetirement(t *testing.T) {
	for _, action := range []string{"alone", "remove", "pause", "restart", "mixed", "multiple", "concurrent"} {
		t.Run(action, func(t *testing.T) {
			dir, dl := t.TempDir(), t.TempDir()
			m := newManager(t, dir, dl, newRecorder(), func(c *config.Settings) {
				c.MaxConcurrent = 1
				if action == "concurrent" {
					c.MaxConcurrent = 4
				}
				c.MaxAutoRetries = 1
			})
			defer m.Close()
			r := &simulatedTimeout{}
			r.offline.Store(true)
			m.Register("fake", r)
			clock := make(chan wakeup, 32)
			m.mu.Lock()
			m.afterFunc = func(delay time.Duration, f func()) *time.Timer {
				clock <- wakeup{delay, f}
				return time.AfterFunc(time.Hour, func() {})
			}
			m.mu.Unlock()
			add := func(name string) string {
				raw, _ := json.Marshal(name)
				v, err := m.Add(AddRequest{Provider: "fake", Name: name, Source: raw, Size: 4})
				if err != nil {
					t.Fatal(err)
				}
				return v.ID
			}
			next := func() wakeup {
				select {
				case tick := <-clock:
					return tick
				case <-time.After(4 * time.Second):
					t.Fatal("未安排重连")
					return wakeup{}
				}
			}
			id := add("bad")
			w := next()
			switch action {
			case "mixed":
				other := add("ok")
				waitFor(t, "其他任务不受影响", func() bool { return status(m, other) == StatusCompleted })
				w.fire()
				next().fire()
				waitFor(t, "单一故障有界重试", func() bool { g, _ := m.Get(id); return g.Status == StatusFailed && g.RetryAt == 0 })
				if r.first.Load() != 3 {
					t.Fatal(r.first.Load())
				}
				return
			case "concurrent":
				add("bad2")
				next()
				fresh := []string{add("bad3"), add("bad4"), add("bad5")}
				w.fire()
				// 此时重试项和新放行的一项可能已经超时。两项都没有取得过数据。
				m.mu.Lock()
				untouched := 0
				for _, k := range fresh {
					if g := m.tasks[k]; g.Status == StatusQueued && g.NetworkWaits == 0 {
						untouched++
					}
				}
				m.mu.Unlock()
				if untouched != 2 {
					t.Fatalf("多条无响应时一次放行 %d 个新任务，预期只放行 1 个", len(fresh)-untouched)
				}
				return
			case "multiple":
				other := add("bad2")
				x := next()
				fresh := add("ok")
				if status(m, fresh) != StatusQueued {
					t.Fatal("多条无响应仍继续启动后续任务")
				}
				r.offline.Store(false)
				x.fire()
				waitFor(t, "第二项", func() bool { return status(m, other) == StatusCompleted })
				waitFor(t, "后续任务", func() bool { return status(m, fresh) == StatusCompleted })
			case "pause", "remove":
				if action == "pause" {
					_ = m.Pause(id)
				} else {
					_ = m.Remove(id, true)
				}
				w.fire()
				if r.first.Load() != 1 || action == "pause" && status(m, id) != StatusPaused || action == "remove" && status(m, id) != "" {
					t.Fatal("迟到唤醒复活任务")
				}
				return
			case "restart":
				m.Close()
				w.fire()
				var err error
				m, err = New(Options{DataDir: dir, Defaults: config.Defaults(dl)})
				if err != nil {
					t.Fatal(err)
				}
				defer m.Close()
				r.offline.Store(false)
				m.Register("fake", r)
				m.Start()
			case "alone":
				for _, d := range []int{5, 15, 45, 135, 300, 300} {
					if w.delay != time.Duration(d)*time.Second {
						t.Fatal(w.delay)
					}
					w.fire()
					w.fire() // 迟到的定时器不能摘掉新的
					w = next()
				}
				m.mu.Lock()
				retries := m.tasks[id].AutoRetries
				m.mu.Unlock()
				if retries != 0 || r.first.Load() != 7 {
					t.Fatal(retries, r.first.Load())
				}
			}
			r.offline.Store(false)
			w.fire()
			waitFor(t, "恢复", func() bool { return status(m, id) == StatusCompleted })
			g, _ := m.Get(id)
			sameFile(t, g.FilePath, []byte("demo"))
		})
	}
}
