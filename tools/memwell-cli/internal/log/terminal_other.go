//go:build !(linux || darwin || freebsd || openbsd || netbsd || dragonfly)

package log

import "os"

func terminalSize(*os.File) (width, height int) { return 0, 0 }
