package main

import (
	"bytes"
	"strings"
	"testing"
)

func TestHasFlag(t *testing.T) {
	tests := []struct {
		args []string
		flag string
		want bool
	}{
		{[]string{"provision", "--dry-run"}, "--dry-run", true},
		{[]string{"-y", "publish"}, "-y", true},
		{[]string{"publish"}, "--yes", false},
		{nil, "--ci", false},
	}
	for _, tt := range tests {
		if got := hasFlag(tt.args, tt.flag); got != tt.want {
			t.Errorf("hasFlag(%v, %q) = %t, want %t", tt.args, tt.flag, got, tt.want)
		}
	}
}

func TestRunHelpAndVersion(t *testing.T) {
	tests := []struct {
		args []string
		want string
	}{
		{[]string{"version"}, "dev"},
		{[]string{"--version"}, "dev"},
		{[]string{"--help"}, "memwell - MemoryWell automation CLI"},
		{[]string{"help"}, "memwell - MemoryWell automation CLI"},
		{nil, "memwell - MemoryWell automation CLI"},
	}
	for _, tt := range tests {
		stdout, stderr := &bytes.Buffer{}, &bytes.Buffer{}
		if code := run(tt.args, stdout, stderr, strings.NewReader("")); code != 0 {
			t.Fatalf("args %v: code = %d, stderr = %s", tt.args, code, stderr.String())
		}
		if !strings.Contains(stdout.String(), tt.want) {
			t.Errorf("args %v: stdout = %q, want %q", tt.args, stdout.String(), tt.want)
		}
	}
}

func TestRunUnknownCommand(t *testing.T) {
	stdout, stderr := &bytes.Buffer{}, &bytes.Buffer{}
	if code := run([]string{"nope"}, stdout, stderr, strings.NewReader("")); code != 2 {
		t.Fatalf("code = %d", code)
	}
	if !strings.Contains(stderr.String(), "Unknown command: nope") {
		t.Fatalf("stderr = %q", stderr.String())
	}
}
