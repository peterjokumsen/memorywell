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
	flagName            = "--name"
	flagResourceGroup   = "--resource-group"
	flagQuery           = "--query"
	flagStdout          = "--stdout"
	flagFile            = "--file"
	fileExtBicep        = ".bicep"
	fileExtBicepParam   = ".bicepparam"
	buildFailedPrefix   = "build failed: "
	lintFailedPrefix    = "lint failed: "
	formatFailedPrefix  = "format failed: "
	formatIndentKind    = "--indent-kind"
	formatIndentSize    = "--indent-size"
	formatFinalNewline  = "--insert-final-newline"
	formatIndentValue   = "Space"
	formatIndentAmount  = "2"
	functionAppLabel    = "Function App "
	resourceGroupLabel  = "Resource group "
	legacyProjectRoot   = "infra"
	legacyOutputDir     = "build/bicep"
	diagnosticSeparator = "\n"
)

// Bicep validation operations exposed through the CLI and Nx targets.
const (
	OperationBuild       = "build"
	OperationLint        = "lint"
	OperationFormatCheck = "format-check"
	OperationFormat      = "format"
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
	// ProjectRoot is a workspace-relative Bicep project root. Empty keeps the
	// legacy infra/ behavior.
	ProjectRoot string
	// Files is an explicit list of workspace-relative files. When non-empty it
	// takes precedence over ProjectRoot discovery.
	Files []string
	// Operation selects build (default), lint, format-check or format.
	Operation string
}

// GroupChecker is implemented by the check command.
type GroupChecker interface {
	CheckGroup(ctx context.Context, rg string, summary bool) int
}

type bicepValidator struct {
	opts      Options
	mode      string
	operation string
	outDir    string
	failures  int
	count     int
}

// RunBicep compiles every .bicep and .bicepparam file under infra/ by default,
// or runs the requested operation for an explicit project or file list.
func RunBicep(ctx context.Context, opts Options) int {
	operation, err := normalizeOperation(opts.Operation)
	if err != nil {
		opts.Log.Error(err.Error())
		return 1
	}
	mode, code := selectCompiler(opts)
	if code != 0 {
		return code
	}
	bicepFiles, paramFiles, err := collectFiles(opts)
	if err != nil {
		opts.Log.Error(err.Error())
		return 1
	}
	outDir := ""
	if operation == OperationBuild {
		outDir = resolveOutDir(opts)
	}
	validator := &bicepValidator{
		opts:      opts,
		mode:      mode,
		operation: operation,
		outDir:    outDir,
	}
	opts.Log.InitCommandLog("validate-bicep")
	opts.Log.Info("Compiler: " + mode)
	opts.Log.Info("Operation: " + operation)
	if operation == OperationBuild {
		opts.Log.Info("Output: " + outDir)
	}
	switch operation {
	case OperationBuild:
		validator.compileBicepFiles(ctx, bicepFiles)
		if !opts.SkipParams {
			validator.compileParamFiles(ctx, paramFiles)
		}
	case OperationLint:
		validator.lintBicepFiles(ctx, bicepFiles)
	case OperationFormatCheck:
		validator.formatCheckFiles(ctx, append(append([]string{}, bicepFiles...), paramFiles...))
	case OperationFormat:
		validator.formatFiles(ctx, append(append([]string{}, bicepFiles...), paramFiles...))
	}
	return validator.summary(mode)
}

func normalizeOperation(operation string) (string, error) {
	if operation == "" {
		return OperationBuild, nil
	}
	switch operation {
	case OperationBuild, OperationLint, OperationFormatCheck, OperationFormat:
		return operation, nil
	default:
		return "", fmt.Errorf("unknown validate bicep operation: %s", operation)
	}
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
		outDir = legacyOutputDir
	}
	if !filepath.IsAbs(outDir) {
		outDir = filepath.Join(opts.Config.Root, outDir)
	}
	return outDir
}

func collectFiles(opts Options) (bicepFiles, paramFiles []string, err error) {
	if len(opts.Files) > 0 {
		for _, rel := range opts.Files {
			rel := strings.TrimSpace(rel)
			if rel == "" {
				continue
			}
			path, err := workspaceFilePath(opts.Config.Root, rel)
			if err != nil {
				return nil, nil, err
			}
			switch filepath.Ext(path) {
			case fileExtBicep:
				bicepFiles = append(bicepFiles, path)
			case fileExtBicepParam:
				paramFiles = append(paramFiles, path)
			}
		}
		sort.Strings(bicepFiles)
		sort.Strings(paramFiles)
		return bicepFiles, paramFiles, nil
	}
	root := opts.ProjectRoot
	if root == "" {
		root = legacyProjectRoot
	}
	dir, err := workspaceFilePath(opts.Config.Root, root)
	if err != nil {
		return nil, nil, err
	}
	bicepFiles, paramFiles = collectBicepFiles(dir)
	return bicepFiles, paramFiles, nil
}

func workspaceFilePath(root, relative string) (string, error) {
	if filepath.IsAbs(relative) {
		return "", fmt.Errorf("expected workspace-relative path, got %q", relative)
	}
	cleaned := filepath.Clean(filepath.FromSlash(relative))
	if cleaned == ".." || strings.HasPrefix(cleaned, ".."+string(filepath.Separator)) {
		return "", fmt.Errorf("path escapes workspace root: %q", relative)
	}
	return filepath.Join(root, cleaned), nil
}

func collectBicepFiles(infra string) (bicepFiles, paramFiles []string) {
	_ = filepath.WalkDir(infra, func(path string, entry os.DirEntry, err error) error {
		if err != nil || entry.IsDir() {
			return nil
		}
		switch filepath.Ext(path) {
		case fileExtBicep:
			bicepFiles = append(bicepFiles, path)
		case fileExtBicepParam:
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

func (v *bicepValidator) lintBicepFiles(ctx context.Context, files []string) {
	for _, file := range files {
		v.count++
		if !v.lintBicep(ctx, file) {
			v.failures++
		}
	}
}

func (v *bicepValidator) formatCheckFiles(ctx context.Context, files []string) {
	for _, file := range files {
		v.count++
		if !v.checkFormat(ctx, file) {
			v.failures++
		}
	}
}

func (v *bicepValidator) formatFiles(ctx context.Context, files []string) {
	for _, file := range files {
		v.count++
		if !v.formatFile(ctx, file) {
			v.failures++
		}
	}
}

func (v *bicepValidator) summary(mode string) int {
	v.opts.Log.Step("Summary")
	v.opts.Log.LogVars("Compiler="+mode, "Operation="+v.operation, fmt.Sprintf("Files=%d", v.count), fmt.Sprintf("Failed=%d", v.failures))
	if v.operation == OperationBuild {
		v.opts.Log.LogVars("Output=" + v.outDir)
	}
	if v.failures > 0 {
		v.opts.Log.Error(fmt.Sprintf("%d of %d file(s) failed %s.", v.failures, v.count, v.operation))
		return 1
	}
	v.opts.Log.Success(fmt.Sprintf("All %d file(s) %s.", v.count, successVerb(v.operation)))
	return 0
}

func successVerb(operation string) string {
	switch operation {
	case OperationLint:
		return "linted cleanly"
	case OperationFormatCheck:
		return "formatted cleanly"
	case OperationFormat:
		return "formatted"
	default:
		return "compiled cleanly"
	}
}

func (v *bicepValidator) buildBicep(ctx context.Context, file string) bool {
	return v.buildFile(ctx, file, "build ", "build", fileExtBicep, ".json")
}

func (v *bicepValidator) buildParam(ctx context.Context, file string) bool {
	return v.buildFile(ctx, file, "build-params ", "build-params", fileExtBicepParam, ".parameters.json")
}

func (v *bicepValidator) buildFile(ctx context.Context, file, groupPrefix, command, sourceExt, outputExt string) bool {
	rel, _ := filepath.Rel(v.opts.Config.Root, file)
	v.opts.Log.Group(groupPrefix + rel)
	defer v.opts.Log.EndGroup()

	var cmd az.Command
	if v.mode == "az" {
		cmd = az.AZ("bicep", command, flagFile, file, flagStdout)
	} else {
		cmd = az.Cmd("bicep", command, file, flagStdout)
	}
	result := v.opts.Az.Capture(ctx, cmd, false)
	return v.finish(result, rel, strings.TrimSuffix(rel, sourceExt)+outputExt)
}

func (v *bicepValidator) lintBicep(ctx context.Context, file string) bool {
	rel, _ := filepath.Rel(v.opts.Config.Root, file)
	v.opts.Log.Group("lint " + rel)
	defer v.opts.Log.EndGroup()

	cmd := v.lintCommand(file)
	result := v.opts.Az.Capture(ctx, cmd, false)
	if result.ExitCode != 0 {
		v.opts.Log.Error(lintFailedPrefix + rel)
		if detail := diagnosticText(result.Stderr, result.Stdout); detail != "" {
			v.opts.Log.Error(detail)
		}
		return false
	}
	if warnings := warningText(result.Stderr, result.Stdout); warnings != "" {
		v.opts.Log.Error(lintFailedPrefix + rel)
		v.opts.Log.Error(warnings)
		return false
	}
	v.opts.Log.Success("ok " + rel)
	return true
}

func (v *bicepValidator) checkFormat(ctx context.Context, file string) bool {
	rel, _ := filepath.Rel(v.opts.Config.Root, file)
	v.opts.Log.Group("format-check " + rel)
	defer v.opts.Log.EndGroup()

	original, err := os.ReadFile(file)
	if err != nil {
		v.opts.Log.Error(formatFailedPrefix + rel)
		v.opts.Log.Error(err.Error())
		return false
	}
	cmd := v.formatCommand(file, true, false)
	result := v.opts.Az.Capture(ctx, cmd, false)
	if result.ExitCode != 0 {
		v.opts.Log.Error(formatFailedPrefix + rel)
		if detail := diagnosticText(result.Stderr, result.Stdout); detail != "" {
			v.opts.Log.Error(detail)
		}
		return false
	}
	if warnings := warningText(result.Stderr, ""); warnings != "" {
		v.opts.Log.Error(formatFailedPrefix + rel)
		v.opts.Log.Error(warnings)
		return false
	}
	if string(original) != result.Stdout {
		v.opts.Log.Error(formatFailedPrefix + rel)
		v.opts.Log.Error("file is not formatted; run the format target to update it.")
		return false
	}
	v.opts.Log.Success("ok " + rel)
	return true
}

func (v *bicepValidator) formatFile(ctx context.Context, file string) bool {
	rel, _ := filepath.Rel(v.opts.Config.Root, file)
	v.opts.Log.Group("format " + rel)
	defer v.opts.Log.EndGroup()

	if _, err := os.Stat(file); err != nil {
		v.opts.Log.Error(formatFailedPrefix + rel)
		v.opts.Log.Error(err.Error())
		return false
	}
	cmd := v.formatCommand(file, false, true)
	result := v.opts.Az.Capture(ctx, cmd, false)
	if result.ExitCode != 0 {
		v.opts.Log.Error(formatFailedPrefix + rel)
		if detail := diagnosticText(result.Stderr, result.Stdout); detail != "" {
			v.opts.Log.Error(detail)
		}
		return false
	}
	if warnings := warningText(result.Stderr, ""); warnings != "" {
		v.opts.Log.Error(formatFailedPrefix + rel)
		v.opts.Log.Error(warnings)
		return false
	}
	v.opts.Log.Success("formatted " + rel)
	return true
}

func (v *bicepValidator) lintCommand(file string) az.Command {
	if v.mode == "az" {
		return az.AZ("bicep", "lint", flagFile, file)
	}
	return az.Cmd("bicep", "lint", file)
}

func (v *bicepValidator) formatCommand(file string, stdout, writeInPlace bool) az.Command {
	flags := []string{formatIndentKind, formatIndentValue, formatIndentSize, formatIndentAmount, formatFinalNewline}
	if v.mode == "az" {
		args := append([]string{"bicep", "format", flagFile, file}, flags...)
		if stdout {
			args = append(args, flagStdout)
		}
		return az.AZ(args...)
	}
	args := []string{"format", file}
	if stdout {
		args = append(args, flagStdout)
	}
	if writeInPlace {
		args = append(args, "--outfile", file)
	}
	args = append(args, flags...)
	return az.Cmd("bicep", args...)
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

func diagnosticText(outputs ...string) string {
	var lines []string
	for _, out := range outputs {
		for _, line := range strings.Split(out, diagnosticSeparator) {
			trimmed := strings.TrimSpace(line)
			if trimmed != "" {
				lines = append(lines, trimmed)
			}
		}
	}
	return strings.Join(lines, diagnosticSeparator)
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
