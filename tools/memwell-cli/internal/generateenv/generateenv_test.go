package generateenv

import (
	"bytes"
	"context"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/config"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

const exampleEnv = `# generated template
BASE_NAME=memwell
ENVIRONMENT=dev
LOCATION=westeurope
SUBSCRIPTION_ID=
ENABLE_POSTGRES=false
POSTGRES_ADMIN_PASSWORD=
DEVELOPER_OBJECT_ID=
EXTRA=keep-me
`

func setup(t *testing.T) (Options, *bytes.Buffer, string) {
	t.Helper()
	root := t.TempDir()
	if err := os.WriteFile(filepath.Join(root, ".env.example"), []byte(exampleEnv), 0o644); err != nil {
		t.Fatal(err)
	}
	buf := &bytes.Buffer{}
	logger := log.New(log.Options{Out: buf, Format: log.FormatLocal})
	fake := &az.Fake{Handler: func(cmd az.Command) az.Result {
		switch {
		case len(cmd.Args) > 0 && cmd.Args[0] == "account":
			return az.Result{Stdout: "sub-123\n"}
		case len(cmd.Args) > 0 && cmd.Args[0] == "ad":
			return az.Result{Stdout: "oid-456\n"}
		}
		return az.Result{}
	}}
	opts := Options{
		Config:   config.FromEnv(root, map[string]string{"BASE_NAME": "memwell"}),
		Log:      logger,
		Az:       fake,
		LookPath: func(string) bool { return true },
		Now:      func() time.Time { return time.Date(2026, 12, 19, 10, 0, 0, 0, time.UTC) },
	}
	return opts, buf, root
}

func TestRunCreatesDotEnv(t *testing.T) {
	opts, buf, root := setup(t)
	if code := Run(context.Background(), opts, Params{Location: "northeurope"}); code != 0 {
		t.Fatalf("code = %d, log = %s", code, buf.String())
	}
	data, err := os.ReadFile(filepath.Join(root, ".env"))
	if err != nil {
		t.Fatal(err)
	}
	text := string(data)
	for _, want := range []string{
		"BASE_NAME=memwell", "ENVIRONMENT=dev", "LOCATION=northeurope",
		"SUBSCRIPTION_ID=sub-123", "DEVELOPER_OBJECT_ID=oid-456", "EXTRA=keep-me",
	} {
		if !strings.Contains(text, want) {
			t.Errorf(".env missing %q:\n%s", want, text)
		}
	}
	password := ""
	for _, line := range strings.Split(text, "\n") {
		if strings.HasPrefix(line, "POSTGRES_ADMIN_PASSWORD=") {
			password = strings.TrimPrefix(line, "POSTGRES_ADMIN_PASSWORD=")
		}
	}
	if len(password) != 32 {
		t.Errorf("password length = %d, want 32", len(password))
	}
	info, err := os.Stat(filepath.Join(root, ".env"))
	if err != nil {
		t.Fatal(err)
	}
	if info.Mode().Perm() != 0o600 {
		t.Errorf("mode = %o", info.Mode().Perm())
	}
}

func TestRunRefusesExistingWithoutForce(t *testing.T) {
	opts, _, root := setup(t)
	existing := filepath.Join(root, ".env")
	if err := os.WriteFile(existing, []byte("OLD=1\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	if code := Run(context.Background(), opts, Params{}); code != 1 {
		t.Fatalf("code = %d", code)
	}
	data, _ := os.ReadFile(existing)
	if string(data) != "OLD=1\n" {
		t.Fatalf(".env was modified: %q", data)
	}
}

func TestRunForceBacksUp(t *testing.T) {
	opts, _, root := setup(t)
	existing := filepath.Join(root, ".env")
	if err := os.WriteFile(existing, []byte("OLD=1\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	if code := Run(context.Background(), opts, Params{Force: true}); code != 0 {
		t.Fatalf("code = %d", code)
	}
	backup := existing + ".bak.20261219-100000"
	data, err := os.ReadFile(backup)
	if err != nil {
		t.Fatalf("backup missing: %v", err)
	}
	if string(data) != "OLD=1\n" {
		t.Fatalf("backup = %q", data)
	}
}

func TestRunValidationFailures(t *testing.T) {
	tests := []struct {
		name    string
		params  Params
		example string
		mutate  func(*Options)
		want    string
	}{
		{name: "invalid base name", params: Params{BaseName: "Bad_Name"}, want: "Invalid --base-name"},
		{name: "invalid environment", params: Params{Environment: "staging"}, want: "Invalid --environment"},
		{name: "invalid location", params: Params{Location: "bad region!"}, want: "Invalid --location"},
		{name: "missing location", example: strings.Replace(exampleEnv, "LOCATION=westeurope", "LOCATION=", 1), want: "--location is required"},
		{name: "missing az", mutate: func(o *Options) { o.LookPath = func(string) bool { return false } }, want: "az CLI not found"},
		{name: "missing required key", example: strings.Replace(exampleEnv, "DEVELOPER_OBJECT_ID=\n", "", 1), want: "is missing DEVELOPER_OBJECT_ID"},
		{name: "prefix is not a key match", example: strings.Replace(exampleEnv, "BASE_NAME=memwell", "XBASE_NAME=memwell", 1), want: "is missing BASE_NAME"},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			opts, buf, root := setup(t)
			if tt.example != "" {
				if err := os.WriteFile(filepath.Join(root, ".env.example"), []byte(tt.example), 0o644); err != nil {
					t.Fatal(err)
				}
			}
			if tt.mutate != nil {
				tt.mutate(&opts)
			}
			if code := Run(context.Background(), opts, tt.params); code != 1 {
				t.Fatalf("code = %d", code)
			}
			if !strings.Contains(buf.String(), tt.want) {
				t.Fatalf("log = %q, want %q", buf.String(), tt.want)
			}
		})
	}
}

func TestRunSubscriptionFailure(t *testing.T) {
	opts, buf, _ := setup(t)
	opts.Az = &az.Fake{Handler: func(cmd az.Command) az.Result {
		if cmd.Args[0] == "account" {
			return az.Result{ExitCode: 1}
		}
		return az.Result{}
	}}
	if code := Run(context.Background(), opts, Params{}); code != 1 {
		t.Fatalf("code = %d", code)
	}
	if !strings.Contains(buf.String(), "Could not read the current subscription") {
		t.Fatalf("log = %q", buf.String())
	}
}

func TestRunWithoutSignedInUser(t *testing.T) {
	opts, buf, root := setup(t)
	opts.Az = &az.Fake{Handler: func(cmd az.Command) az.Result {
		if cmd.Args[0] == "account" {
			return az.Result{Stdout: "sub-123\n"}
		}
		return az.Result{ExitCode: 1}
	}}
	if code := Run(context.Background(), opts, Params{}); code != 0 {
		t.Fatalf("code = %d", code)
	}
	if !strings.Contains(buf.String(), "DEVELOPER_OBJECT_ID left empty") {
		t.Fatalf("log = %q", buf.String())
	}
	data, _ := os.ReadFile(filepath.Join(root, ".env"))
	if !strings.Contains(string(data), "DEVELOPER_OBJECT_ID=\n") {
		t.Fatalf(".env = %q", data)
	}
}

func TestRunMissingExample(t *testing.T) {
	opts, buf, root := setup(t)
	if err := os.Remove(filepath.Join(root, ".env.example")); err != nil {
		t.Fatal(err)
	}
	if code := Run(context.Background(), opts, Params{}); code != 1 {
		t.Fatalf("code = %d", code)
	}
	if !strings.Contains(buf.String(), "Missing ") {
		t.Fatalf("log = %q", buf.String())
	}
}

func TestGeneratePassword(t *testing.T) {
	first, err := generatePassword(32)
	if err != nil {
		t.Fatal(err)
	}
	if len(first) != 32 {
		t.Fatalf("length = %d", len(first))
	}
	for _, r := range first {
		if !strings.ContainsRune(passwordAlphabet, r) {
			t.Fatalf("unexpected character %q", r)
		}
	}
	second, _ := generatePassword(32)
	if first == second {
		t.Fatal("two generated passwords should differ")
	}
}
