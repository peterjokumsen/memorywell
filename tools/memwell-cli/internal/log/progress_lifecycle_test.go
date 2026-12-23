package log

import (
	"bytes"
	"errors"
	"math"
	"os"
	"regexp"
	"strings"
	"testing"
	"time"
)

func newFakeTTYLogger(t *testing.T, clock func() time.Time) (*Logger, *bytes.Buffer) {
	t.Helper()
	tty := true
	buf := &bytes.Buffer{}
	return New(Options{
		Root:    t.TempDir(),
		Format:  FormatLocal,
		Out:     buf,
		Data:    &bytes.Buffer{},
		TTY:     &tty,
		Unicode: true,
		Color:   false,
		Now:     clock,
	}), buf
}

func fixedClock() time.Time {
	return time.Date(2026, 12, 22, 12, 0, 0, 0, time.UTC)
}

func assertFraction(t *testing.T, label string, got, want float64) {
	t.Helper()
	if math.Abs(got-want) > 1e-6 {
		t.Fatalf("%s fraction = %v, want %v", label, got, want)
	}
}

func TestProgressStepsRecursivePropagation(t *testing.T) {
	logger, _ := newFakeTTYLogger(t, fixedClock)
	var observed float64
	logger.ProgressSteps(2, "Provisioning all", func(all *Progress) {
		logger.ProgressSteps(5, "Provisioning environment", func(env *Progress) {
			logger.ProgressSteps(4, "Child work", func(child *Progress) {
				child.Advance()
				observed = all.Fraction()
				assertFraction(t, "env", env.Fraction(), 1.0/20.0)
				child.Advance()
				child.Advance()
				child.Advance()
			})
			assertFraction(t, "env after child", env.Fraction(), 1.0/5.0)
		})
		assertFraction(t, "all after child", all.Fraction(), 1.0/10.0)
	})
	assertFraction(t, "grandparent", observed, 1.0/40.0)
}

func TestProgressStepsEarlyExitKeepsCompletedFraction(t *testing.T) {
	logger, _ := newFakeTTYLogger(t, fixedClock)
	var afterInner, afterOuter float64
	logger.ProgressSteps(2, "all", func(all *Progress) {
		logger.ProgressSteps(1, "parent", func(parent *Progress) {
			logger.ProgressSteps(4, "child", func(child *Progress) {
				child.Advance()
			})
			afterInner = parent.Fraction()
		})
		afterOuter = all.Fraction()
	})
	assertFraction(t, "parent", afterInner, 0.25)
	assertFraction(t, "all", afterOuter, 0.125)
}

func TestProgressStepsMultipleChildrenRebalanceRemainingShare(t *testing.T) {
	logger, _ := newFakeTTYLogger(t, fixedClock)
	logger.ProgressSteps(1, "parent", func(parent *Progress) {
		logger.ProgressSteps(2, "first", func(first *Progress) {
			first.Advance()
		})
		assertFraction(t, "after partial first", parent.Fraction(), 0.5)
		logger.ProgressSteps(2, "second", func(second *Progress) {
			second.Advance()
			assertFraction(t, "after second half", parent.Fraction(), 0.75)
			second.Advance()
			assertFraction(t, "after second complete", parent.Fraction(), 1)
		})
		assertFraction(t, "final", parent.Fraction(), 1)
	})
}

func TestProgressStepsUnderWaitRendersSeparateBarAndDoesNotAdvanceWait(t *testing.T) {
	logger, buf := newFakeTTYLogger(t, fixedClock)
	logger.ProgressSteps(1, "outer", func(parent *Progress) {
		logger.ProgressWait("waiting on deployment", func() {
			logger.ProgressSteps(2, "child under wait", func(child *Progress) {
				child.Advance()
				assertFraction(t, "wait child", child.Fraction(), 0.5)
			})
		})
		assertFraction(t, "outer", parent.Fraction(), 0.5)
	})
	out := buf.String()
	var waitRow, childRow string
	for _, line := range strings.Split(out, "\n") {
		cleaned := stripANSI(line)
		if strings.Contains(cleaned, "waiting on deployment") && !strings.Contains(cleaned, "child under wait") {
			waitRow = cleaned
		}
		if strings.Contains(cleaned, "child under wait") && strings.Contains(cleaned, "[") {
			childRow = cleaned
		}
	}
	if waitRow == "" || childRow == "" {
		t.Fatalf("expected wait and child rows:\n%s", out)
	}
	if strings.Contains(waitRow, "[") {
		t.Fatalf("wait row must not render bar columns: %q", waitRow)
	}
	if !strings.Contains(childRow, "[") || !strings.Contains(childRow, "%") {
		t.Fatalf("child row must render a bar: %q", childRow)
	}
	if !strings.Contains(childRow, "  [") {
		t.Fatalf("child row should be indented under wait: %q", childRow)
	}
}

func TestNonTTYProgressEmitsPlainLinesOnly(t *testing.T) {
	buf := &bytes.Buffer{}
	logger := New(Options{
		Root:   t.TempDir(),
		Format: FormatLocal,
		Out:    buf,
		Data:   &bytes.Buffer{},
		Now:    fixedClock,
	})
	logger.ProgressSteps(2, "Plain phase", func(p *Progress) {
		p.Advance()
		p.Advance()
	})
	logger.ProgressWait("Plain wait", func() {
		logger.ProgressSteps(1, "Nested plain", func(p *Progress) { p.Advance() })
	})
	out := buf.String()
	if strings.Contains(out, "\x1b") || strings.Contains(out, "█") || strings.Contains(out, "[#") || strings.Contains(out, "[░") {
		t.Fatalf("non-TTY output contains bars/ANSI: %q", out)
	}
	for _, want := range []string{"Plain phase", "Plain wait", "Nested plain", "2 completed"} {
		if !strings.Contains(out, want) {
			t.Errorf("non-TTY output missing %q:\n%s", want, out)
		}
	}
}

func TestGitHubProgressEmitsNoANSIOrBars(t *testing.T) {
	buf := &bytes.Buffer{}
	tty := true
	logger := New(Options{
		Root:    t.TempDir(),
		Format:  FormatGitHub,
		Out:     buf,
		Data:    &bytes.Buffer{},
		TTY:     &tty,
		Unicode: true,
		Now:     fixedClock,
	})
	logger.ProgressSteps(1, "Phase", func(p *Progress) { p.Advance() })
	out := buf.String()
	if strings.Contains(out, "\x1b") || strings.Contains(out, "[#") {
		t.Fatalf("GitHub output contains TTY bars/ANSI: %q", out)
	}
	if !strings.Contains(out, "Phase") {
		t.Fatalf("GitHub output missing phase description: %q", out)
	}
}

func TestActionLifecycleTTYSuccessFailureAndNesting(t *testing.T) {
	base := fixedClock()
	tick := 0
	clock := func() time.Time {
		tick++
		return base.Add(time.Duration(tick) * time.Second)
	}
	logger, buf := newFakeTTYLogger(t, clock)
	_ = logger.Action("Outer action", func() error {
		if err := logger.Action("Inner action", func() error { return nil }); err != nil {
			return err
		}
		return errors.New("boom")
	})
	out := stripANSI(buf.String())
	for _, want := range []string{
		"▼ Outer action",
		"  ▼ Inner action",
		"✓   Inner action (elapsed: 1s)",
		"✗ Outer action — boom (elapsed: 3s)",
	} {
		if !strings.Contains(out, want) {
			t.Errorf("output missing %q:\n%s", want, out)
		}
	}
	if strings.Count(out, "boom") != 1 {
		t.Fatalf("failure should be reported once:\n%s", out)
	}
	if strings.Contains(out, "▼   ") {
		t.Fatalf("unexpected indentation layout:\n%s", out)
	}
}

func TestProgressCacheHitSkipStatusAndSummary(t *testing.T) {
	logger, buf := newFakeTTYLogger(t, fixedClock)
	logger.ProgressSteps(3, "Publishing functions", func(p *Progress) {
		p.SkipAll("cache-hit")
	})
	out := stripANSI(buf.String())
	if !strings.Contains(out, "[cache-hit]") {
		t.Fatalf("cache-hit label missing:\n%s", out)
	}
	if !strings.Contains(out, "0 completed, 3 skipped, 0 failed") {
		t.Fatalf("skip summary missing:\n%s", out)
	}
}

func TestTTYFailureTextSurvivesRedrawsAndAncestorKeepsCompletion(t *testing.T) {
	logger, buf := newFakeTTYLogger(t, fixedClock)
	var allFraction float64
	logger.ProgressSteps(2, "all", func(all *Progress) {
		logger.ProgressSteps(2, "child", func(child *Progress) {
			child.Advance()
			logger.Error("structured failure detail")
			child.Fail()
		})
		allFraction = all.Fraction()
	})
	if allFraction != 0.25 {
		t.Fatalf("ancestor fraction = %v, want 0.25", allFraction)
	}
	out := stripANSI(buf.String())
	if !strings.Contains(out, "structured failure detail") {
		t.Fatalf("failure text lost after redraw:\n%s", out)
	}
	if !strings.Contains(out, "1 failed") {
		t.Fatalf("failure counts missing from summary:\n%s", out)
	}
}

func TestRedaction(t *testing.T) {
	cases := []struct {
		name   string
		input  string
		secret string
	}{
		{"password kv", "password=hunter2", "hunter2"},
		{"json token", `{"accessToken": "abc123"}`, "abc123"},
		{"connection string", "connectionString=Server=x;Password=hunter2", "hunter2"},
		{"url credentials", "https://user:hunter2@example.com/path", "hunter2"},
		{"bearer", "Authorization: Bearer abc123", "abc123"},
		{"sas", "https://blob.example.com/c?sv=1&sig=abc123", "abc123"},
		{"arm param", "postgresAdministratorPassword=hunter2", "hunter2"},
	}
	for _, tt := range cases {
		t.Run(tt.name, func(t *testing.T) {
			got := Redact(tt.input)
			if strings.Contains(got, tt.secret) {
				t.Fatalf("secret leaked: %q -> %q", tt.input, got)
			}
		})
	}
	buf := &bytes.Buffer{}
	logger := New(Options{Root: t.TempDir(), Out: buf, Format: FormatLocal})
	logger.SetRunLogPath(t.TempDir() + "/run.log")
	logger.Info("token=secret-value")
	if strings.Contains(buf.String(), "secret-value") {
		t.Fatal("secret leaked to console")
	}
	logData, err := os.ReadFile(logger.RunLogPath())
	if err != nil {
		t.Fatal(err)
	}
	if strings.Contains(string(logData), "secret-value") {
		t.Fatal("secret leaked to run log")
	}
}

var ansiEscapeRE = regexp.MustCompile("\x1b\\[[0-9;?]*[A-Za-z]")

func stripANSI(value string) string {
	return ansiEscapeRE.ReplaceAllString(value, "")
}
