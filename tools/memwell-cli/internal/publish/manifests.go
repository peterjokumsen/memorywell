package publish

import (
	"encoding/json"
	"fmt"
	"net/url"
	"os"
	"path/filepath"
	"regexp"
	"sort"
	"strings"
)

var (
	imagePattern      = regexp.MustCompile(`^[a-z0-9]+([._/-][a-z0-9]+)*$`)
	appRolePattern    = regexp.MustCompile(`^[a-z0-9]+(-[a-z0-9]+)*$`)
	healthPathPattern = regexp.MustCompile(`^/[\w/.-]*$`)
	brunoVarPattern   = regexp.MustCompile(`^[A-Za-z_][A-Za-z0-9_]*$`)
	hostPattern       = regexp.MustCompile(`^[a-zA-Z0-9][a-zA-Z0-9.-]*[a-zA-Z0-9]$`)
)

type manifestFields struct {
	Image      *string `json:"image"`
	Context    *string `json:"context"`
	Dockerfile *string `json:"dockerfile"`
	AppRole    *string `json:"appRole"`
	HealthPath *string `json:"healthPath"`
	BrunoVar   *string `json:"brunoVar"`
}

// containerEntry is one validated container manifest.
type containerEntry struct {
	Name       string
	Image      string
	Context    string
	Dockerfile string
	AppRole    string
	HealthPath string
	BrunoVar   string
}

type containerSet struct {
	Entries []containerEntry
}

func (c containerSet) dirs() []string {
	return c.field(func(e containerEntry) string { return e.Name })
}
func (c containerSet) images() []string {
	return c.field(func(e containerEntry) string { return e.Image })
}
func (c containerSet) contexts() []string {
	return c.field(func(e containerEntry) string { return e.Context })
}
func (c containerSet) dockerfiles() []string {
	return c.field(func(e containerEntry) string { return e.Dockerfile })
}
func (c containerSet) appRoles() []string {
	return c.field(func(e containerEntry) string { return e.AppRole })
}
func (c containerSet) healthPaths() []string {
	return c.field(func(e containerEntry) string { return e.HealthPath })
}
func (c containerSet) brunoVars() []string {
	return c.field(func(e containerEntry) string { return e.BrunoVar })
}

func (c containerSet) field(get func(containerEntry) string) []string {
	out := make([]string, len(c.Entries))
	for i, entry := range c.Entries {
		out[i] = get(entry)
	}
	return out
}

func discoverManifests(root string) []string {
	var manifests []string
	for _, pattern := range []string{"*/container.json", "*/*/container.json"} {
		matches, _ := filepath.Glob(filepath.Join(root, pattern))
		sort.Strings(matches)
		manifests = append(manifests, matches...)
	}
	return manifests
}

func normalizeManifest(fields manifestFields, name string) (image, context, dockerfile, appRole, healthPath, brunoVar string) {
	image = name
	if fields.Image != nil && *fields.Image != "" {
		image = *fields.Image
	}
	context = "."
	if fields.Context != nil && *fields.Context != "" {
		context = *fields.Context
	}
	dockerfile = "Dockerfile"
	if fields.Dockerfile != nil && *fields.Dockerfile != "" {
		dockerfile = *fields.Dockerfile
	}
	appRole = "-"
	if fields.AppRole != nil {
		appRole = *fields.AppRole
	}
	if fields.HealthPath != nil {
		healthPath = *fields.HealthPath
	}
	if fields.BrunoVar != nil {
		brunoVar = *fields.BrunoVar
	}
	return image, context, dockerfile, appRole, healthPath, brunoVar
}

func validateManifestFields(opts Options, entry containerEntry, manifest string) bool {
	rel, _ := filepath.Rel(opts.Config.Root, manifest)
	if !imagePattern.MatchString(entry.Image) {
		opts.Log.Error(fmt.Sprintf("Invalid image name '%s' in %s", entry.Image, rel))
		return false
	}
	if entry.AppRole != "-" && entry.AppRole != "" && !appRolePattern.MatchString(entry.AppRole) {
		opts.Log.Error(fmt.Sprintf("Invalid appRole '%s' in %s", entry.AppRole, rel))
		return false
	}
	if entry.HealthPath != "" && !healthPathPattern.MatchString(entry.HealthPath) {
		opts.Log.Error("Invalid healthPath '" + entry.HealthPath + "'")
		return false
	}
	if entry.BrunoVar != "" && !brunoVarPattern.MatchString(entry.BrunoVar) {
		opts.Log.Error("Invalid brunoVar '" + entry.BrunoVar + "'")
		return false
	}
	return true
}

func resolveContext(opts Options, containerDir, context, dockerfile string) (string, bool) {
	contextPath, err := filepath.Abs(filepath.Join(containerDir, context))
	if err != nil {
		opts.Log.Error("Build context '" + context + "' does not exist")
		return "", false
	}
	if resolved, err := filepath.EvalSymlinks(contextPath); err == nil {
		contextPath = resolved
	}
	root, _ := filepath.Abs(opts.Config.Root)
	rel, err := filepath.Rel(root, contextPath)
	if err != nil || rel == ".." || strings.HasPrefix(rel, ".."+string(filepath.Separator)) {
		opts.Log.Error("Build context escapes " + root)
		return "", false
	}
	info, err := os.Stat(contextPath)
	if err != nil || !info.IsDir() {
		opts.Log.Error("Build context '" + context + "' does not exist")
		return "", false
	}
	if info, err := os.Stat(filepath.Join(contextPath, dockerfile)); err != nil || info.IsDir() {
		opts.Log.Error("Dockerfile '" + dockerfile + "' not found")
		return "", false
	}
	return contextPath, true
}

func collectContainers(opts Options, only []string) (*containerSet, bool) {
	manifests := discoverManifests(opts.Config.Root)
	seen := map[string]bool{}
	set := &containerSet{}
	for _, manifest := range manifests {
		entry, keep, ok := processManifest(opts, manifest, only, seen)
		if !ok {
			return nil, false
		}
		if keep {
			set.Entries = append(set.Entries, entry)
		}
	}
	if len(only) > 0 && len(set.Entries) == 0 {
		opts.Log.Error("No container matched: " + strings.Join(only, " "))
		return nil, false
	}
	if len(set.Entries) == 0 {
		opts.Log.Error("No containers discovered under " + opts.Config.Root)
		return nil, false
	}
	return set, true
}

// processManifest validates one manifest. keep reports whether it survives the
// --only filter; ok is false on validation errors.
func processManifest(opts Options, manifest string, only []string, seen map[string]bool) (entry containerEntry, keep, ok bool) {
	containerDir := filepath.Dir(manifest)
	name := filepath.Base(containerDir)
	data, err := os.ReadFile(manifest)
	if err != nil {
		opts.Log.Error("could not read " + manifest)
		return containerEntry{}, false, false
	}
	var fields manifestFields
	if err := json.Unmarshal(data, &fields); err != nil {
		rel, _ := filepath.Rel(opts.Config.Root, manifest)
		opts.Log.Error("Invalid container manifest: " + rel)
		return containerEntry{}, false, false
	}
	image, context, dockerfile, appRole, healthPath, brunoVar := normalizeManifest(fields, name)
	if seen[image] {
		opts.Log.Error("Duplicate image '" + image + "'")
		return containerEntry{}, false, false
	}
	entry = containerEntry{Name: name, Image: image, Dockerfile: dockerfile, AppRole: appRole, HealthPath: healthPath, BrunoVar: brunoVar}
	if !validateManifestFields(opts, entry, manifest) {
		return containerEntry{}, false, false
	}
	seen[image] = true
	contextPath, resolved := resolveContext(opts, containerDir, context, dockerfile)
	if !resolved {
		return containerEntry{}, false, false
	}
	entry.Context = contextPath
	if len(only) > 0 && !contains(only, name) && !contains(only, image) {
		return entry, false, true
	}
	return entry, true, true
}

func contains(values []string, want string) bool {
	for _, value := range values {
		if value == want {
			return true
		}
	}
	return false
}

func printContainerList(opts Options, set containerSet) {
	for _, entry := range set.Entries {
		app := opts.appNameForRole(entry.AppRole)
		if app == "" {
			app = "<none>"
		}
		opts.Log.Info(fmt.Sprintf(
			"  %-12s %-22s %-18s %-22s %-14s %s",
			entry.Name, entry.Image, entry.Dockerfile, app,
			orNone(entry.HealthPath), orNone(entry.BrunoVar),
		))
	}
}

func orNone(value string) string {
	if value == "" {
		return "<none>"
	}
	return value
}

func printDryRunContainers(opts Options, set containerSet, tag, imageTag string) {
	for _, entry := range set.Entries {
		if opts.Config.IsGHCR() {
			base := opts.Config.RegistryImagePrefix() + "/" + entry.Image
			opts.Log.Info(fmt.Sprintf(
				"  (cd %s && docker login ghcr.io -u %s --password-stdin && docker build --file %s -t %s:%s -t %s:%s . && docker push %s:%s && docker push %s:%s)",
				entry.Context, opts.Config.GitHubOwner, entry.Dockerfile,
				base, tag, base, imageTag, base, tag, base, imageTag,
			))
			continue
		}
		opts.Log.Info(fmt.Sprintf(
			"  (cd %s && az acr build -r %s --file %s -t %s:%s -t %s:%s .)",
			entry.Context, opts.Config.SharedACRName, entry.Dockerfile,
			entry.Image, tag, entry.Image, imageTag,
		))
	}
}

func parseHTTPSURL(raw string) (*url.URL, error) {
	parsed, err := url.Parse(raw)
	if err != nil {
		return nil, err
	}
	host := parsed.Hostname()
	if parsed.Scheme != "https" || host == "" || strings.ContainsAny(host, "/?#@") || !hostPattern.MatchString(host) {
		return nil, fmt.Errorf("unsafe URL: %s", raw)
	}
	return parsed, nil
}
