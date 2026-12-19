package main

import "testing"

func TestExclusiveDirectory(t *testing.T) {
	dir := t.TempDir()
	unlock, err := lockDir(dir)
	if err != nil {
		t.Fatal(err)
	}
	other, err := lockDir(dir)
	if err == nil {
		other()
		t.Error("第二个引擎也取得锁")
	}
	unlock()
	unlock, err = lockDir(dir)
	if err != nil {
		t.Fatal(err)
	}
	unlock()
}
