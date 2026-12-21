// Package validate compiles Bicep templates and probes provisioned Azure
// resources.
package validate

import (
	"context"
	"fmt"
	"os"
	"path/filepath"
	"sort"
	"strings"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/az"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/config"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

const (
	flagName           = "--name"
	flagResourceGroup  = "--resource-group"
	flagQuery          = "--query"
	flagStdout         = "--stdout"
	buildFailedPrefix  = "build failed: "
	functionAppLabel   = "Function App "
	resourceGroupLabel = "Resource group "
)

// Options are the dependencies for one validate invocation.
type Options struct {
	Config     config.Config
	Log        *log.Logger
	Az         az.Runner
	OutDir     string
	SkipParams bool
	LookPath   func(string) bool
	Checker    GroupChecker
	HTTP       HTTPDoer
}

// GroupChecker is implemented by the check command.
type GroupChecker interface {
	CheckGroup(ctx context.Context, rg string, summary bool) int
}

type bicepValidator struct {
	opts     Options
	mode     string
	outDir   string
	failures int
	count    int
}

// RunBicep compiles every .bicep and .bicepparam file under infra/.
func RunBicep(ctx context.Context, opts Options) int {
	mode, code := selectCompiler(opts)
	if code != 0 {
		return code
	}
	outDir := resolveOutDir(opts)
	validator := &bicepValidator{opts: opts, mode: mode, outDir: outDir}
	opts.Log.InitCommandLog("validate-bicep")
	opts.Log.Info("Compiler: " + mode)
	opts.Log.Info("Output: " + outDir)

	bicepFiles, paramFiles := collectBicepFiles(filepath.Join(opts.Config.Root, "infra"))
	validator.compileBicepFiles(ctx, bicepFiles)
	if !opts.SkipParams {
		validator.compileParamFiles(ctx, paramFiles)
	}
	return validator.summary(mode, outDir)
}

// selectCompiler resolves BICEP_MODE (auto by default) to az or bicep.
func selectCompiler(opts Options) (string, int) {
	lookPath := opts.LookPath
	if lookPath == nil {
		lookPath = az.Which
	}
	mode := os.Getenv("BICEP_MODE")
	if mode == "" {
		mode = "auto"
	}
	if mode == "auto" {
		switch {
		case lookPath("az"):
			mode = "az"
		case lookPath("bicep"):
			mode = "bicep"
		default:
			opts.Log.Error("Neither 'az' nor 'bicep' is on PATH.")
			return "", 1
		}
	}
	if mode != "az" && mode != "bicep" {
		opts.Log.Error("Unknown BICEP_MODE: " + mode)
		return "", 1
	}
	return mode, 0
}

func resolveOutDir(opts Options) string {
	outDir := opts.OutDir
	if outDir == "" {
		outDir = filepath.Join("build", "bicep")
	}
	if !filepath.IsAbs(outDir) {
		outDir = filepath.Join(opts.Config.Root, outDir)
	}
	return outDir
}

func collectBicepFiles(infra string) (bicepFiles, paramFiles []string) {
	_ = filepath.WalkDir(infra, func(path string, entry os.DirEntry, err error) error {
		if err != nil || entry.IsDir() {
			return nil
		}
		switch filepath.Ext(path) {
		case ".bicep":
			bicepFiles = append(bicepFiles, path)
		case ".bicepparam":
			paramFiles = append(paramFiles, path)
		}
		return nil
	})
	sort.Strings(bicepFiles)
	sort.Strings(paramFiles)
	return bicepFiles, paramFiles
}

func (v *bicepValidator) compileBicepFiles(ctx context.Context, files []string) {
	for _, file := range files {
		v.count++
		if !v.buildBicep(ctx, file) {
			v.failures++
		}
	}
}

func (v *bicepValidator) compileParamFiles(ctx context.Context, files []string) {
	for _, file := range files {
		v.count++
		if !v.buildParam(ctx, file) {
			v.failures++
		}
	}
}

func (v *bicepValidator) summary(mode, outDir string) int {
	v.opts.Log.Step("Summary")
	v.opts.Log.LogVars(
		"Compiler="+mode,
		fmt.Sprintf("Files=%d", v.count),
		fmt.Sprintf("Failed=%d", v.failures),
		"Output="+outDir,
	)
	if v.failures > 0 {
		v.opts.Log.Error(fmt.Sprintf("%d of %d file(s) failed to build.", v.failures, v.count))
		return 1
	}
	v.opts.Log.Success(fmt.Sprintf("All %d file(s) compiled cleanly.", v.count))
	return 0
}

func (v *bicepValidator) buildBicep(ctx context.Context, file string) bool {
	return v.buildFile(ctx, file, "build ", "build", ".bicep", ".json")
}

func (v *bicepValidator) buildParam(ctx context.Context, file string) bool {
	return v.buildFile(ctx, file, "build-params ", "build-params", ".bicepparam", ".parameters.json")
}

func (v *bicepValidator) buildFile(ctx context.Context, file, groupPrefix, command, sourceExt, outputExt string) bool {
	rel, _ := filepath.Rel(v.opts.Config.Root, file)
	v.opts.Log.Group(groupPrefix + rel)
	defer v.opts.Log.EndGroup()

	var cmd az.Command
	if v.mode == "az" {
		cmd = az.AZ("bicep", command, "--file", file, flagStdout)
	} else {
		cmd = az.Cmd("bicep", command, file, flagStdout)
	}
	result := v.opts.Az.Capture(ctx, cmd, false)
	return v.finish(result, rel, strings.TrimSuffix(rel, sourceExt)+outputExt)
}

func (v *bicepValidator) finish(result az.Result, rel, outRel string) bool {
	if result.ExitCode != 0 {
		v.opts.Log.Error(buildFailedPrefix + rel)
		if detail := strings.TrimSpace(result.Stderr); detail != "" {
			v.opts.Log.Error(detail)
		}
		return false
	}
	if warnings := warningText(result.Stderr, result.Stdout); warnings != "" {
		v.opts.Log.Error(buildFailedPrefix + rel)
		v.opts.Log.Error(warnings)
		return false
	}
	outPath := filepath.Join(v.outDir, outRel)
	if err := os.MkdirAll(filepath.Dir(outPath), 0o755); err != nil {
		v.opts.Log.Error(buildFailedPrefix + rel)
		v.opts.Log.Error(err.Error())
		return false
	}
	if err := os.WriteFile(outPath, []byte(result.Stdout), 0o644); err != nil {
		v.opts.Log.Error(buildFailedPrefix + rel)
		v.opts.Log.Error(err.Error())
		return false
	}
	v.opts.Log.Success("ok " + rel)
	return true
}

func warningText(outputs ...string) string {
	var lines []string
	for _, out := range outputs {
		for _, line := range strings.Split(out, "\n") {
			if isWarningLine(line) {
				lines = append(lines, strings.TrimSpace(line))
			}
		}
	}
	return strings.Join(lines, "\n")
}

func isWarningLine(line string) bool {
	trimmed := strings.ToLower(strings.TrimSpace(line))
	if trimmed == "" {
		return false
	}
	return strings.HasPrefix(trimmed, "warning") ||
		strings.Contains(trimmed, "warning:") ||
		strings.Contains(trimmed, " warning ")
}
