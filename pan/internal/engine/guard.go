package engine

import (
	"errors"
	"log"
	"runtime/debug"
)

// Guard 在当前协程内隔离第三方适配器等的异常。堆栈留在日志里，界面只给可读的错误。
func Guard(where string, run func() error) (err error) {
	defer func() {
		if v := recover(); v != nil {
			log.Printf("%s 异常（%T）\\n%s", where, v, debug.Stack())
			err = Permanent(errors.New(where + "遇到内部错误，请重试"))
		}
	}()
	return run()
}
