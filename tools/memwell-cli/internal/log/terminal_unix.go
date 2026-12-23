//go:build linux || darwin || freebsd || openbsd || netbsd || dragonfly

package log

import (
	"os"
	"syscall"
	"unsafe"
)

type terminalWinsize struct {
	Row    uint16
	Col    uint16
	Xpixel uint16
	Ypixel uint16
}

func terminalSize(file *os.File) (width, height int) {
	if file == nil {
		return 0, 0
	}
	var size terminalWinsize
	_, _, errno := syscall.Syscall(
		syscall.SYS_IOCTL,
		file.Fd(),
		uintptr(syscall.TIOCGWINSZ),
		uintptr(unsafe.Pointer(&size)),
	)
	if errno != 0 {
		return 0, 0
	}
	return int(size.Col), int(size.Row)
}
