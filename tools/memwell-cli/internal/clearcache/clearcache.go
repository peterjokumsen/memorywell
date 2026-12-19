// Package clearcache removes the provision and publish skip caches.
package clearcache

import (
	"fmt"
	"io"
	"os"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/config"
)

// Targets accepted by the command.
const (
	TargetAll       = "all"
	TargetProvision = "provision"
	TargetPublish   = "publish"
)

// Options are the dependencies for one run.
type Options struct {
	Config config.Config
	Out    io.Writer
	Err    io.Writer
}

// Run removes the requested caches. An unknown target returns exit code 2.
func Run(opts Options, target string) int {
	if target == "" {
		target = TargetAll
	}
	switch target {
	case TargetAll, TargetProvision, TargetPublish:
	default:
		fmt.Fprintf(opts.Err, "Unknown target: %s (expected all|provision|publish)\n", target)
		return 2
	}
	if target == TargetAll || target == TargetProvision {
		remove(opts.Out, opts.Config.ProvisionCachePath())
	}
	if target == TargetAll || target == TargetPublish {
		remove(opts.Out, opts.Config.PublishCachePath())
	}
	return 0
}

func remove(out io.Writer, path string) {
	info, err := os.Stat(path)
	if err != nil || info.IsDir() {
		fmt.Fprintf(out, "Not found: %s\n", path)
		return
	}
	if err := os.Remove(path); err != nil {
		fmt.Fprintf(out, "Could not remove %s: %v\n", path, err)
		return
	}
	fmt.Fprintf(out, "Removed %s\n", path)
}
