// Package workspace_release publishes Nx project versions after their release PR lands.
package workspace_release

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os/exec"
	"path/filepath"
	"slices"
	"sort"
	"strings"
)

const (
	gitRevParseCommand = "rev-parse"
	commitObjectSuffix = "^{commit}"
)

// Command describes one external process invocation.
type Command struct {
	Name  string
	Args  []string
	Dir   string
	Stdin []byte
}

// Result contains a process exit code and its captured output.
type Result struct {
	Stdout   string
	Stderr   string
	ExitCode int
}

// Runner executes external commands.
type Runner interface {
	Run(context.Context, Command) Result
}

// Options configures publishing tags and GitHub Releases for a merged release
// commit.
type Options struct {
	Root    string
	BaseSHA string
	HeadSHA string
	DryRun  bool
	Out     io.Writer
	Runner  Runner
}

// Project is an Nx project and its workspace-relative root.
type Project struct {
	Name string
	Root string
}

// VersionChange describes one project version changed by a release commit.
type VersionChange struct {
	Project         string
	Root            string
	PreviousVersion string
	Version         string
}

type projectGraph struct {
	Graph struct {
		Nodes map[string]struct {
			Data struct {
				Root string `json:"root"`
			} `json:"data"`
		} `json:"nodes"`
	} `json:"graph"`
}

type packageManifest struct {
	Version string `json:"version"`
}

// Publish creates project tags and GitHub Releases for version changes
// between baseSHA and headSHA. Existing tags are never moved.
func Publish(ctx context.Context, opts Options) error {
	if opts.BaseSHA == "" || opts.HeadSHA == "" {
		return errors.New("base and head commit SHAs are required")
	}
	if opts.Root == "" {
		opts.Root = "."
	}
	if opts.Out == nil {
		opts.Out = io.Discard
	}
	if opts.Runner == nil {
		opts.Runner = execRunner{}
	}

	baseSHA, headSHA, err := resolveRange(ctx, opts)
	if err != nil {
		return err
	}
	changes, err := detectVersionChanges(ctx, opts, baseSHA, headSHA)
	if err != nil {
		return err
	}
	notesByChange := make([]string, len(changes))
	for i, change := range changes {
		changelogPath := filepath.ToSlash(filepath.Join(change.Root, "CHANGELOG.md"))
		changelog, err := output(ctx, opts, "git", "show", headSHA+":"+changelogPath)
		if err != nil {
			return err
		}
		notes, err := changelogEntry(changelog, change.Version)
		if err != nil {
			return fmt.Errorf("%s: %w", change.Project, err)
		}
		notesByChange[i] = notes
	}

	for i, change := range changes {
		tag := change.Project + "@" + change.Version
		if err := publishTagAndRelease(ctx, opts, tag, headSHA, notesByChange[i]); err != nil {
			return fmt.Errorf("%s: %w", tag, err)
		}
	}

	if len(changes) == 0 {
		fmt.Fprintf(opts.Out, "No project versions changed between %s and %s.\n", baseSHA, headSHA)
	}
	return nil
}

// PullRequestBody renders the pull request description for version changes
// between baseSHA and headSHA.
func PullRequestBody(ctx context.Context, opts Options) (string, error) {
	if opts.BaseSHA == "" || opts.HeadSHA == "" {
		return "", errors.New("base and head commit SHAs are required")
	}
	if opts.Root == "" {
		opts.Root = "."
	}
	if opts.Runner == nil {
		opts.Runner = execRunner{}
	}

	baseSHA, headSHA, err := resolveRange(ctx, opts)
	if err != nil {
		return "", err
	}
	changes, err := detectVersionChanges(ctx, opts, baseSHA, headSHA)
	if err != nil {
		return "", err
	}
	return renderPullRequestBody(changes), nil
}

func resolveRange(ctx context.Context, opts Options) (string, string, error) {
	baseSHA, err := resolveCommit(ctx, opts, opts.BaseSHA)
	if err != nil {
		return "", "", err
	}
	headSHA, err := resolveCommit(ctx, opts, opts.HeadSHA)
	if err != nil {
		return "", "", err
	}
	return strings.TrimSpace(baseSHA), strings.TrimSpace(headSHA), nil
}

func detectVersionChanges(ctx context.Context, opts Options, baseSHA, headSHA string) ([]VersionChange, error) {
	graphJSON, err := output(ctx, opts, "pnpm", "exec", "nx", "graph", "--print")
	if err != nil {
		return nil, err
	}
	projects, err := parseProjects([]byte(graphJSON))
	if err != nil {
		return nil, err
	}

	baseManifests := make(map[string][]byte, len(projects))
	headManifests := make(map[string][]byte, len(projects))
	releasableProjects := make([]Project, 0, len(projects))
	for _, project := range projects {
		root, err := projectRoot(project.Root)
		if err != nil {
			return nil, fmt.Errorf("project %s: %w", project.Name, err)
		}
		project.Root = root
		manifestPath := filepath.ToSlash(filepath.Join(root, "package.json"))
		headManifest, exists, err := readOptionalAt(ctx, opts, headSHA, manifestPath)
		if err != nil {
			return nil, err
		}
		if !exists {
			continue
		}
		baseManifest, exists, err := readOptionalAt(ctx, opts, baseSHA, manifestPath)
		if err != nil {
			return nil, err
		}
		if exists {
			baseManifests[project.Name] = []byte(baseManifest)
		}
		headManifests[project.Name] = []byte(headManifest)
		releasableProjects = append(releasableProjects, project)
	}

	return versionChanges(releasableProjects, baseManifests, headManifests)
}

func renderPullRequestBody(changes []VersionChange) string {
	var body strings.Builder
	body.WriteString("Automated version and changelog update created by Nx Release.\n\n")
	if len(changes) == 0 {
		body.WriteString("No project versions changed.\n")
	} else {
		body.WriteString("Updated projects:\n\n")
		for _, change := range changes {
			previous := change.PreviousVersion
			if previous == "" {
				previous = "(new)"
			}
			fmt.Fprintf(&body, "- `%s`: %s → %s\n", change.Project, previous, change.Version)
		}
	}
	body.WriteString("\nTags and GitHub Releases will be published after this PR is merged into `main`.\n")
	return body.String()
}

func parseProjects(data []byte) ([]Project, error) {
	var graph projectGraph
	if err := json.Unmarshal(data, &graph); err != nil {
		return nil, fmt.Errorf("parse Nx project graph: %w", err)
	}

	projects := make([]Project, 0, len(graph.Graph.Nodes))
	for name, node := range graph.Graph.Nodes {
		if strings.HasSuffix(name, ".Tests") || isBackendTestRoot(node.Data.Root) {
			continue
		}
		if node.Data.Root == "" {
			return nil, fmt.Errorf("project %s has no root in Nx graph", name)
		}
		projects = append(projects, Project{Name: name, Root: node.Data.Root})
	}
	sort.Slice(projects, func(i, j int) bool { return projects[i].Name < projects[j].Name })
	return projects, nil
}

func isBackendTestRoot(root string) bool {
	clean := filepath.ToSlash(filepath.Clean(root))
	if clean == "." || strings.HasPrefix(clean, "../") {
		return false
	}
	return strings.HasPrefix(clean, "backends/") && strings.HasSuffix(clean, "/tests")
}

func projectRoot(root string) (string, error) {
	clean := filepath.Clean(root)
	if filepath.IsAbs(clean) || clean == ".." || strings.HasPrefix(clean, ".."+string(filepath.Separator)) {
		return "", fmt.Errorf("root %q must be inside the workspace", root)
	}
	return clean, nil
}

func versionChanges(
	projects []Project,
	baseManifests, headManifests map[string][]byte,
) ([]VersionChange, error) {
	var changes []VersionChange
	for _, project := range projects {
		head, ok := headManifests[project.Name]
		if !ok {
			return nil, fmt.Errorf("project %s has no package manifest at head", project.Name)
		}
		headVersion, err := manifestVersion(head)
		if err != nil {
			return nil, fmt.Errorf("project %s head manifest: %w", project.Name, err)
		}
		if headVersion == "" {
			return nil, fmt.Errorf("project %s has no version in its head manifest", project.Name)
		}

		baseVersion := ""
		if base, ok := baseManifests[project.Name]; ok {
			baseVersion, err = manifestVersion(base)
			if err != nil {
				return nil, fmt.Errorf("project %s base manifest: %w", project.Name, err)
			}
			if baseVersion == "" {
				return nil, fmt.Errorf("project %s has no version in its base manifest", project.Name)
			}
		}
		if baseVersion != headVersion {
			changes = append(changes, VersionChange{
				Project:         project.Name,
				Root:            project.Root,
				PreviousVersion: baseVersion,
				Version:         headVersion,
			})
		}
	}
	return changes, nil
}

func manifestVersion(data []byte) (string, error) {
	var manifest packageManifest
	if err := json.Unmarshal(data, &manifest); err != nil {
		return "", err
	}
	return manifest.Version, nil
}

func changelogEntry(changelog, version string) (string, error) {
	changelog = strings.ReplaceAll(changelog, "\r\n", "\n")
	lines := strings.Split(strings.TrimRight(changelog, "\n"), "\n")
	start := -1
	for i, line := range lines {
		if line == "## "+version || strings.HasPrefix(line, "## "+version+" (") {
			start = i
			break
		}
	}
	if start < 0 {
		return "", fmt.Errorf("no changelog entry found for version %s", version)
	}

	end := start + 1
	for end < len(lines) && !strings.HasPrefix(lines[end], "## ") {
		end++
	}
	return strings.TrimSpace(strings.Join(lines[start:end], "\n")) + "\n", nil
}

func readOptionalAt(ctx context.Context, opts Options, ref, path string) (string, bool, error) {
	listing, err := output(ctx, opts, "git", "ls-tree", "-r", "--name-only", ref, "--", path)
	if err != nil {
		return "", false, err
	}
	found := false
	for _, entry := range strings.Split(strings.TrimSpace(listing), "\n") {
		if entry == path {
			found = true
			break
		}
	}
	if !found {
		return "", false, nil
	}
	content, err := output(ctx, opts, "git", "show", ref+":"+path)
	return content, err == nil, err
}

func publishTagAndRelease(ctx context.Context, opts Options, tag, headSHA, notes string) error {
	localTags, err := output(ctx, opts, "git", "tag", "--list", tag)
	if err != nil {
		return err
	}
	localExists := slices.Contains(strings.Fields(localTags), tag)
	if localExists {
		localTarget, err := resolveCommit(ctx, opts, tag)
		if err != nil {
			return err
		}
		if strings.TrimSpace(localTarget) != headSHA {
			return fmt.Errorf("local tag already points to %s, not %s", strings.TrimSpace(localTarget), headSHA)
		}
	}

	remoteTarget, err := remoteTagTarget(ctx, opts, tag)
	if err != nil {
		return err
	}
	if remoteTarget != "" && remoteTarget != headSHA {
		return fmt.Errorf("tag already points to %s, not %s", remoteTarget, headSHA)
	}

	if opts.DryRun {
		if localExists || remoteTarget != "" {
			fmt.Fprintf(opts.Out, "Tag already points at %s; would ensure GitHub Release: %s\n", headSHA, tag)
		} else {
			fmt.Fprintf(opts.Out, "Would create tag and GitHub Release: %s at %s\n", tag, headSHA)
		}
		return nil
	}

	if remoteTarget == "" {
		if !localExists {
			if err := run(ctx, opts, "git", "tag", tag, headSHA); err != nil {
				return err
			}
		}
		if err := run(ctx, opts, "git", "push", "origin", "refs/tags/"+tag); err != nil {
			return err
		}
	}

	release := opts.Runner.Run(ctx, Command{
		Name: "gh",
		Args: []string{"release", "view", tag},
		Dir:  opts.Root,
	})
	if release.ExitCode == 0 {
		fmt.Fprintf(opts.Out, "GitHub Release already exists: %s\n", tag)
		return nil
	}
	if !releaseNotFound(release) {
		return commandError("gh", []string{"release", "view", tag}, release)
	}

	if err := runWithStdin(ctx, opts, []byte(notes), "gh", "release", "create", tag,
		"--title", tag, "--notes-file", "-", "--target", headSHA); err != nil {
		return err
	}
	fmt.Fprintf(opts.Out, "Created GitHub Release: %s\n", tag)
	return nil
}

func remoteTagTarget(ctx context.Context, opts Options, tag string) (string, error) {
	ref := "refs/tags/" + tag
	result, err := output(ctx, opts, "git", "ls-remote", "origin", ref, ref+"^{}")
	if err != nil {
		return "", err
	}
	tagTarget, peeledTarget := "", ""
	for _, line := range strings.Split(strings.TrimSpace(result), "\n") {
		if line == "" {
			continue
		}
		fields := strings.Fields(line)
		if len(fields) != 2 {
			return "", fmt.Errorf("unexpected git ls-remote output for %s: %q", tag, line)
		}
		switch fields[1] {
		case ref:
			tagTarget = fields[0]
		case ref + "^{}":
			peeledTarget = fields[0]
		default:
			return "", fmt.Errorf("unexpected git ls-remote ref for %s: %q", tag, fields[1])
		}
	}
	if peeledTarget != "" {
		return peeledTarget, nil
	}
	return tagTarget, nil
}

func releaseNotFound(result Result) bool {
	message := strings.ToLower(result.Stderr)
	return strings.Contains(message, "release not found") ||
		strings.Contains(message, "http 404") ||
		strings.Contains(message, "404 not found")
}

func output(ctx context.Context, opts Options, name string, args ...string) (string, error) {
	result := opts.Runner.Run(ctx, Command{Name: name, Args: args, Dir: opts.Root})
	if result.ExitCode != 0 {
		return "", commandError(name, args, result)
	}
	return result.Stdout, nil
}

func resolveCommit(ctx context.Context, opts Options, revision string) (string, error) {
	return output(ctx, opts, "git", gitRevParseCommand, "--verify", revision+commitObjectSuffix)
}

func run(ctx context.Context, opts Options, name string, args ...string) error {
	return runWithStdin(ctx, opts, nil, name, args...)
}

func runWithStdin(ctx context.Context, opts Options, stdin []byte, name string, args ...string) error {
	result := opts.Runner.Run(ctx, Command{Name: name, Args: args, Dir: opts.Root, Stdin: stdin})
	if result.ExitCode != 0 {
		return commandError(name, args, result)
	}
	return nil
}

func commandError(name string, args []string, result Result) error {
	message := strings.TrimSpace(result.Stderr)
	command := strings.Join(append([]string{name}, args...), " ")
	if message == "" {
		return fmt.Errorf("%s exited %d", command, result.ExitCode)
	}
	return fmt.Errorf("%s exited %d: %s", command, result.ExitCode, message)
}

type execRunner struct{}

func (execRunner) Run(ctx context.Context, cmd Command) Result {
	process := exec.CommandContext(ctx, cmd.Name, cmd.Args...)
	process.Dir = cmd.Dir
	if cmd.Stdin != nil {
		process.Stdin = bytes.NewReader(cmd.Stdin)
	}
	var stdout, stderr bytes.Buffer
	process.Stdout = &stdout
	process.Stderr = &stderr
	err := process.Run()
	result := Result{Stdout: stdout.String(), Stderr: stderr.String()}
	if err == nil {
		return result
	}
	var exitError *exec.ExitError
	if errors.As(err, &exitError) {
		result.ExitCode = exitError.ExitCode()
		return result
	}
	result.ExitCode = 1
	result.Stderr = strings.TrimSpace(result.Stderr + "\n" + err.Error())
	return result
}
