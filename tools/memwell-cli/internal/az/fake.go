package az

import (
	"context"
	"sync"
)

// Fake is an in-memory Runner for tests.
type Fake struct {
	// Handler produces the result for a command. Defaults to success.
	Handler func(cmd Command) Result

	mu       sync.Mutex
	ran      []Command
	captured []Command
}

var _ Runner = (*Fake)(nil)

// Run records the command and delegates to Handler.
func (f *Fake) Run(_ context.Context, cmd Command) Result {
	f.mu.Lock()
	f.ran = append(f.ran, cmd)
	f.mu.Unlock()
	return f.respond(cmd)
}

// Capture records the command and delegates to Handler.
func (f *Fake) Capture(_ context.Context, cmd Command, _ bool) Result {
	f.mu.Lock()
	f.captured = append(f.captured, cmd)
	f.mu.Unlock()
	return f.respond(cmd)
}

// Ran returns the commands executed through Run.
func (f *Fake) Ran() []Command {
	f.mu.Lock()
	defer f.mu.Unlock()
	return append([]Command{}, f.ran...)
}

// Captured returns the commands executed through Capture.
func (f *Fake) Captured() []Command {
	f.mu.Lock()
	defer f.mu.Unlock()
	return append([]Command{}, f.captured...)
}

func (f *Fake) respond(cmd Command) Result {
	if f.Handler != nil {
		return f.Handler(cmd)
	}
	return Result{}
}
