package teardown

import (
	"bytes"
	"context"
	"strings"
	"testing"
	"time"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/config"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/deploy"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

func newOptions(t *testing.T, h func(az.Command) az.Result) (Options, *bytes.Buffer) {
	t.Helper()
	buf := &bytes.Buffer{}
	logger := log.New(log.Options{Out: buf, Format: log.FormatLocal})
	cfg := config.FromEnv(t.TempDir(), map[string]string{
		"BASE_NAME": "mw", "ENVIRONMENT": "dev", "SUBSCRIPTION_ID": "sub",
	})
	fake := &az.Fake{Handler: h}
	return Options{
		Config: cfg,
		Log:    logger,
		Az:     fake,
		Sub:    deploy.New(fake, logger),
		Sleep:  func(time.Duration) {},
	}, buf
}

func defaultHandler(extra func(az.Command) (az.Result, bool)) func(az.Command) az.Result {
	return func(cmd az.Command) az.Result {
		if extra != nil {
			if result, handled := extra(cmd); handled {
				return result
			}
		}
		joined := strings.Join(cmd.Args, " ")
		switch {
		case strings.Contains(joined, "group exists"):
			return az.Result{Stdout: "true\n"}
		case strings.Contains(joined, "keyvault list-deleted"):
			return az.Result{}
		case strings.Contains(joined, "keyvault show"):
			return az.Result{ExitCode: 1}
		}
		return az.Result{}
	}
}

func TestRunDeletesEnvironmentGroup(t *testing.T) {
	opts, buf := newOptions(t, defaultHandler(nil))
	if code := Run(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d", code)
	}
	ran := opts.Az.(*az.Fake).Ran()
	var deletes int
	for _, cmd := range ran {
		if len(cmd.Args) > 1 && cmd.Args[0] == "group" && cmd.Args[1] == "delete" {
			deletes++
			if cmd.Args[2] != "--name" || cmd.Args[3] != "rg-mw-dev" {
				t.Fatalf("unexpected delete: %v", cmd.Args)
			}
		}
	}
	if deletes != 1 {
		t.Fatalf("deletes = %d", deletes)
	}
	if !strings.Contains(buf.String(), "kept (pass --shared") {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestRunSkipsMissingGroup(t *testing.T) {
	opts, buf := newOptions(t, func(cmd az.Command) az.Result {
		if strings.Contains(strings.Join(cmd.Args, " "), "group exists") {
			return az.Result{Stdout: "false\n"}
		}
		return az.Result{}
	})
	if code := Run(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d", code)
	}
	if !strings.Contains(buf.String(), "not found; skipping delete") {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestRunGroupExistsFailure(t *testing.T) {
	opts, _ := newOptions(t, func(cmd az.Command) az.Result {
		if strings.Contains(strings.Join(cmd.Args, " "), "group exists") {
			return az.Result{ExitCode: 1}
		}
		return az.Result{}
	})
	if code := Run(context.Background(), opts); code != 1 {
		t.Fatalf("code = %d", code)
	}
}

func TestRunPurgesLiveVault(t *testing.T) {
	polls := 0
	opts, buf := newOptions(t, defaultHandler(func(cmd az.Command) (az.Result, bool) {
		joined := strings.Join(cmd.Args, " ")
		switch {
		case strings.Contains(joined, "keyvault show"):
			return az.Result{}, true
		case strings.Contains(joined, "keyvault list-deleted"):
			polls++
			if polls >= 3 {
				return az.Result{Stdout: "kv-mw-dev\n"}, true
			}
			return az.Result{}, true
		}
		return az.Result{}, false
	}))
	opts.PurgeVault = true
	if code := Run(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d", code)
	}
	var purged bool
	for _, cmd := range opts.Az.(*az.Fake).Ran() {
		if len(cmd.Args) > 1 && cmd.Args[0] == "keyvault" && cmd.Args[1] == "purge" {
			purged = true
		}
	}
	if !purged {
		t.Fatal("vault was not purged")
	}
	if !strings.Contains(buf.String(), "vault purged") {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestRunPurgesAlreadyDeletedVault(t *testing.T) {
	opts, buf := newOptions(t, func(cmd az.Command) az.Result {
		joined := strings.Join(cmd.Args, " ")
		switch {
		case strings.Contains(joined, "group exists"):
			return az.Result{Stdout: "false\n"}
		case strings.Contains(joined, "keyvault list-deleted"):
			return az.Result{Stdout: "kv-mw-dev\n"}
		}
		return az.Result{}
	})
	opts.PurgeVault = true
	if code := Run(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d", code)
	}
	if !strings.Contains(buf.String(), "Key Vault kv-mw-dev purged.") {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestRunVaultNothingToPurge(t *testing.T) {
	opts, buf := newOptions(t, defaultHandler(nil))
	opts.PurgeVault = true
	if code := Run(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d", code)
	}
	if !strings.Contains(buf.String(), "neither live nor soft-deleted") {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestRunPurgeWaitTimesOut(t *testing.T) {
	opts, buf := newOptions(t, defaultHandler(func(cmd az.Command) (az.Result, bool) {
		joined := strings.Join(cmd.Args, " ")
		switch {
		case strings.Contains(joined, "keyvault show"):
			return az.Result{}, true
		case strings.Contains(joined, "keyvault list-deleted"):
			return az.Result{}, true
		}
		return az.Result{}, false
	}))
	opts.PurgeVault = true
	opts.WaitMinutes = 1
	if code := Run(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d", code)
	}
	if !strings.Contains(buf.String(), "not soft-deleted in time") {
		t.Fatalf("output = %q", buf.String())
	}
}

func TestRunDeletesSharedGroup(t *testing.T) {
	opts, buf := newOptions(t, defaultHandler(nil))
	opts.Shared = true
	if code := Run(context.Background(), opts); code != 0 {
		t.Fatalf("code = %d", code)
	}
	var sharedDeleted bool
	for _, cmd := range opts.Az.(*az.Fake).Ran() {
		if len(cmd.Args) > 3 && cmd.Args[0] == "group" && cmd.Args[1] == "delete" && cmd.Args[3] == "rg-mw-shared" {
			sharedDeleted = true
		}
	}
	if !sharedDeleted {
		t.Fatal("shared group was not deleted")
	}
	if !strings.Contains(buf.String(), "Teardown complete") {
		t.Fatalf("output = %q", buf.String())
	}
}
