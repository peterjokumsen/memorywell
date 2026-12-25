package publish

import (
	"archive/zip"
	"bytes"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"regexp"
	"sort"
	"strings"
	"time"
)

const (
	pythonRuntimeVersion      = "3.11"
	coreWheelPackage          = "memorywell_core"
	coreDistributionName      = "memorywell-core"
	backendsDir               = "backends"
	pythonRequirementsFile    = "requirements.txt"
	pythonFunctionAppFile     = "function_app.py"
	pythonHostJSONFile        = "host.json"
	pythonFuncIgnoreFile      = ".funcignore"
	pythonPackageManifestFile = "package_manifest.json"
	pythonLocalSettingsFile   = "local.settings.json"
	toolchainsDir             = ".github"
	toolchainsSubdir          = "toolchains"
	pythonVersionFile         = "python-version"
	publishDir                = ".memwell"
)

type pythonHostSpec struct {
	Name        string
	PackageName string
	ModuleName  string
}

var pythonHosts = map[string]pythonHostSpec{
	"bff": {
		Name:        "bff",
		PackageName: "memorywell-bff",
		ModuleName:  "memorywell_bff",
	},
	"workers": {
		Name:        "workers",
		PackageName: "memorywell-workers",
		ModuleName:  "memorywell_workers",
	},
}

type pythonArtifact struct {
	Host         string
	StagingDir   string
	ZipPath      string
	ManifestPath string
	WheelPath    string
	WheelSHA     string
	Files        map[string]string
}

var requirementLinePattern = regexp.MustCompile(`^[A-Za-z0-9_.-]+==[^\s;]+(?:\s*;.*)?$`)
var projectVersionPattern = regexp.MustCompile(`(?m)^version\s*=\s*"([^"]+)"`)

// pythonArtifactFingerprint hashes every Python source/package/runtime/lock
// input shared by the hosts so Core or lock changes invalidate both publish
// caches without relying on a host-only directory hash.
func addPythonFingerprintFile(files *[]string, root, relative string) {
	path := filepath.Join(root, filepath.FromSlash(relative))
	if info, err := os.Stat(path); err == nil && !info.IsDir() {
		*files = append(*files, relative)
	} else {
		*files = append(*files, "\x00missing:"+relative)
	}
}

func walkPythonFingerprintFiles(files *[]string, root, relative string) {
	base := filepath.Join(root, filepath.FromSlash(relative))
	_ = filepath.WalkDir(base, func(path string, entry os.DirEntry, err error) error {
		if err != nil || entry.IsDir() {
			if entry != nil && entry.IsDir() && (entry.Name() == "__pycache__" || entry.Name() == ".venv") {
				return filepath.SkipDir
			}
			return nil
		}
		if strings.HasSuffix(entry.Name(), ".py") {
			rel, relErr := filepath.Rel(root, path)
			if relErr == nil {
				*files = append(*files, filepath.ToSlash(rel))
			}
		}
		return nil
	})
}

func collectPythonFingerprintFiles(root, host string, spec pythonHostSpec) []string {
	var files []string
	addFile := func(relative string) { addPythonFingerprintFile(&files, root, relative) }
	walkPython := func(relative string) { walkPythonFingerprintFiles(&files, root, relative) }
	addFile(toolchainsDir + "/" + toolchainsSubdir + "/" + pythonVersionFile)
	addFile(backendsDir + "/pyproject.toml")
	addFile(backendsDir + "/uv.lock")
	addFile(backendsDir + "/core/pyproject.toml")
	walkPython(backendsDir + "/core/memorywell_core")
	addFile(backendsDir + "/" + host + "/pyproject.toml")
	addFile(backendsDir + "/" + host + "/" + pythonFunctionAppFile)
	addFile(backendsDir + "/" + host + "/" + pythonHostJSONFile)
	addFile(backendsDir + "/" + host + "/" + pythonRequirementsFile)
	addFile(backendsDir + "/" + host + "/" + pythonFuncIgnoreFile)
	walkPython(backendsDir + "/" + host + "/" + spec.ModuleName)
	addFile("tools/ci-cli/memwell_ci/backend_packaging.py")
	sort.Strings(files)
	return files
}

func hashPythonFingerprintFiles(root string, files []string) string {
	hash := sha256.New()
	seen := map[string]bool{}
	for _, relative := range files {
		if seen[relative] {
			continue
		}
		seen[relative] = true
		hash.Write([]byte(relative))
		hash.Write([]byte{0})
		if strings.HasPrefix(relative, "\x00missing:") {
			hash.Write([]byte("<missing>"))
			hash.Write([]byte{0})
			continue
		}
		data, err := os.ReadFile(filepath.Join(root, filepath.FromSlash(relative)))
		if err != nil {
			hash.Write([]byte("<unreadable>"))
		} else {
			hash.Write(data)
		}
		hash.Write([]byte{0})
	}
	return hex.EncodeToString(hash.Sum(nil))
}

func pythonArtifactFingerprint(root, host string) string {
	spec, ok := pythonHosts[host]
	if !ok {
		return ""
	}
	files := collectPythonFingerprintFiles(root, host, spec)
	return hashPythonFingerprintFiles(root, files)
}

func preparePythonArtifact(opts Options, host string) (pythonArtifact, error) {
	spec, ok := pythonHosts[host]
	if !ok {
		return pythonArtifact{}, fmt.Errorf("unsupported Python publish host %q", host)
	}
	root := opts.Config.Root
	hostDir := filepath.Join(root, "backends", host)
	coreDir := filepath.Join(root, "backends", "core")
	artifact := pythonArtifact{
		Host:         host,
		StagingDir:   filepath.Join(root, publishDir, "publish", host),
		ZipPath:      filepath.Join(root, publishDir, "publish", host+".zip"),
		ManifestPath: filepath.Join(root, publishDir, "publish", host, pythonPackageManifestFile),
	}
	for _, required := range []string{
		filepath.Join(hostDir, pythonFunctionAppFile),
		filepath.Join(hostDir, pythonHostJSONFile),
		filepath.Join(hostDir, pythonRequirementsFile),
		filepath.Join(coreDir, "pyproject.toml"),
		filepath.Join(coreDir, "memorywell_core"),
		filepath.Join(root, toolchainsDir, toolchainsSubdir, pythonVersionFile),
	} {
		if _, err := os.Stat(required); err != nil {
			return artifact, fmt.Errorf("missing required Python publish input: %s", required)
		}
	}
	if opts.Log.DryRun() {
		return artifact, nil
	}
	if err := os.RemoveAll(artifact.StagingDir); err != nil {
		return artifact, fmt.Errorf("clean staging directory: %w", err)
	}
	if err := os.MkdirAll(artifact.StagingDir, 0o755); err != nil {
		return artifact, fmt.Errorf("create staging directory: %w", err)
	}
	if err := validatePythonInputs(root, host); err != nil {
		return artifact, err
	}
	copyIfExists := func(relative string) error {
		source := filepath.Join(hostDir, relative)
		data, err := os.ReadFile(source)
		if err != nil {
			return err
		}
		target := filepath.Join(artifact.StagingDir, relative)
		if err := os.MkdirAll(filepath.Dir(target), 0o755); err != nil {
			return err
		}
		return os.WriteFile(target, data, 0o644)
	}
	for _, relative := range []string{pythonFunctionAppFile, pythonHostJSONFile} {
		if err := copyIfExists(relative); err != nil {
			return artifact, err
		}
	}
	packageDir := filepath.Join(hostDir, spec.ModuleName)
	if err := copyPythonTree(packageDir, filepath.Join(artifact.StagingDir, spec.ModuleName)); err != nil {
		return artifact, err
	}
	wheelData, wheelName, wheelVersion, coreWheelSHA, err := buildCoreWheel(
		root,
		filepath.Join(artifact.StagingDir, "wheels"),
	)
	if err != nil {
		return artifact, err
	}
	_ = wheelData
	artifact.WheelPath = filepath.Join(artifact.StagingDir, "wheels", wheelName)
	artifact.WheelSHA = coreWheelSHA
	requirements, err := readPinnedRequirements(filepath.Join(hostDir, pythonRequirementsFile))
	if err != nil {
		return artifact, err
	}
	requirements = append(requirements, "./wheels/"+wheelName)
	if err := os.WriteFile(
		filepath.Join(artifact.StagingDir, pythonRequirementsFile),
		[]byte(strings.Join(requirements, "\n")+"\n"),
		0o644,
	); err != nil {
		return artifact, err
	}
	if err := writeFuncIgnore(hostDir, artifact.StagingDir); err != nil {
		return artifact, err
	}
	if err := os.WriteFile(
		filepath.Join(artifact.StagingDir, pythonLocalSettingsFile),
		[]byte("{\n  \"IsEncrypted\": false,\n  \"Values\": {\n    \"FUNCTIONS_WORKER_RUNTIME\": \"python\"\n  }\n}\n"),
		0o644,
	); err != nil {
		return artifact, err
	}
	if err := validateStagedArtifact(artifact.StagingDir, spec); err != nil {
		return artifact, err
	}
	manifest, files, err := buildPythonManifest(
		root,
		artifact.StagingDir,
		spec,
		wheelName,
		wheelVersion,
		coreWheelSHA,
	)
	if err != nil {
		return artifact, err
	}
	manifestJSON, err := json.MarshalIndent(manifest, "", "  ")
	if err != nil {
		return artifact, err
	}
	if err := os.WriteFile(artifact.ManifestPath, append(manifestJSON, '\n'), 0o644); err != nil {
		return artifact, err
	}
	artifact.Files = files
	if err := writeDeterministicZip(
		artifact.StagingDir,
		artifact.ZipPath,
		files,
		pythonPackageManifestFile,
	); err != nil {
		return artifact, err
	}
	return artifact, nil
}

func validatePythonInputs(root, host string) error {
	runtimePath := filepath.Join(root, toolchainsDir, toolchainsSubdir, pythonVersionFile)
	runtimeBytes, err := os.ReadFile(runtimePath)
	if err != nil {
		return fmt.Errorf("read Python runtime pin: %w", err)
	}
	runtime := strings.TrimSpace(string(runtimeBytes))
	if runtime != pythonRuntimeVersion {
		return fmt.Errorf("unsupported Python runtime %q; expected %s", runtime, pythonRuntimeVersion)
	}
	hostDir := filepath.Join(root, "backends", host)
	if _, err := readPinnedRequirements(filepath.Join(hostDir, pythonRequirementsFile)); err != nil {
		return err
	}
	checkWritable := func(path string) error {
		info, err := os.Lstat(path)
		if err != nil {
			return err
		}
		if info.Mode()&os.ModeSymlink != 0 {
			return fmt.Errorf("symlink not allowed in Python publish input: %s", path)
		}
		return nil
	}
	for _, path := range []string{
		filepath.Join(hostDir, pythonFunctionAppFile),
		filepath.Join(hostDir, pythonHostJSONFile),
		filepath.Join(hostDir, pythonRequirementsFile),
	} {
		if err := checkWritable(path); err != nil {
			return err
		}
	}
	return nil
}

func readPinnedRequirements(path string) ([]string, error) {
	data, err := os.ReadFile(path)
	if err != nil {
		return nil, fmt.Errorf("read requirements %s: %w", path, err)
	}
	seen := map[string]bool{}
	var lines []string
	for _, raw := range strings.Split(string(data), "\n") {
		line := strings.TrimSpace(raw)
		if line == "" || strings.HasPrefix(line, "#") {
			continue
		}
		if strings.HasPrefix(line, "-") || strings.Contains(line, " @ ") ||
			strings.Contains(line, "://") || strings.Contains(line, "memorywell-") {
			return nil, fmt.Errorf("requirements must be pinned external PyPI versions: %s", line)
		}
		if !requirementLinePattern.MatchString(line) {
			return nil, fmt.Errorf("requirements must be pinned with ==: %s", line)
		}
		if seen[line] {
			continue
		}
		seen[line] = true
		lines = append(lines, line)
	}
	if len(lines) == 0 {
		return nil, fmt.Errorf("requirements file is empty: %s", path)
	}
	sort.Strings(lines)
	return lines, nil
}

func copyPythonTree(source, target string) error {
	return filepath.WalkDir(source, func(path string, entry os.DirEntry, err error) error {
		if err != nil {
			return err
		}
		if entry.Type()&os.ModeSymlink != 0 {
			return fmt.Errorf("symlink not allowed in Python package: %s", path)
		}
		if entry.IsDir() {
			if entry.Name() == "__pycache__" || entry.Name() == ".venv" || entry.Name() == "tests" {
				return filepath.SkipDir
			}
			return nil
		}
		if !strings.HasSuffix(entry.Name(), ".py") {
			return nil
		}
		rel, err := filepath.Rel(source, path)
		if err != nil {
			return err
		}
		destination := filepath.Join(target, rel)
		if err := os.MkdirAll(filepath.Dir(destination), 0o755); err != nil {
			return err
		}
		data, err := os.ReadFile(path)
		if err != nil {
			return err
		}
		return os.WriteFile(destination, data, 0o644)
	})
}

type wheelEntry struct {
	Name string
	Data []byte
}

func buildCoreWheel(root, wheelsDir string) ([]byte, string, string, string, error) {
	coreDir := filepath.Join(root, "backends", "core")
	pyproject, err := os.ReadFile(filepath.Join(coreDir, "pyproject.toml"))
	if err != nil {
		return nil, "", "", "", fmt.Errorf("read Core pyproject.toml: %w", err)
	}
	matches := projectVersionPattern.FindSubmatch(pyproject)
	if len(matches) < 2 {
		return nil, "", "", "", fmt.Errorf("Core pyproject.toml is missing project version")
	}
	version := string(matches[1])
	wheelName := fmt.Sprintf("%s-%s-py3-none-any.whl", coreWheelPackage, version)
	var entries []wheelEntry
	packageDir := filepath.Join(coreDir, "memorywell_core")
	if err := filepath.WalkDir(packageDir, func(path string, entry os.DirEntry, err error) error {
		if err != nil {
			return err
		}
		if entry.Type()&os.ModeSymlink != 0 {
			return fmt.Errorf("symlink not allowed in Core package: %s", path)
		}
		if entry.IsDir() {
			if entry.Name() == "__pycache__" || entry.Name() == ".venv" {
				return filepath.SkipDir
			}
			return nil
		}
		if !strings.HasSuffix(entry.Name(), ".py") {
			return nil
		}
		rel, err := filepath.Rel(packageDir, path)
		if err != nil {
			return err
		}
		data, err := os.ReadFile(path)
		if err != nil {
			return err
		}
		entries = append(entries, wheelEntry{
			Name: "memorywell_core/" + filepath.ToSlash(rel),
			Data: data,
		})
		return nil
	}); err != nil {
		return nil, "", "", "", err
	}
	if len(entries) == 0 {
		return nil, "", "", "", fmt.Errorf("Core package has no Python modules: %s", packageDir)
	}
	metadata := strings.Join([]string{
		"Metadata-Version: 2.1",
		"Name: " + coreDistributionName,
		"Version: " + version,
		"Requires-Python: >=3.11,<3.12",
		"",
	}, "\n")
	wheelMetadata := strings.Join([]string{
		"Wheel-Version: 1.0",
		"Generator: memorywell-go-packager",
		"Root-Is-Purelib: true",
		"Tag: py3-none-any",
		"",
	}, "\n")
	distInfo := fmt.Sprintf("memorywell_core-%s.dist-info", version)
	entries = append(entries,
		wheelEntry{Name: distInfo + "/METADATA", Data: []byte(metadata)},
		wheelEntry{Name: distInfo + "/WHEEL", Data: []byte(wheelMetadata)},
	)
	sort.Slice(entries, func(i, j int) bool { return entries[i].Name < entries[j].Name })
	var record bytes.Buffer
	for _, entry := range entries {
		digest := sha256.Sum256(entry.Data)
		encoded := base64.RawURLEncoding.EncodeToString(digest[:])
		fmt.Fprintf(&record, "%s,sha256=%s,%d\n", entry.Name, encoded, len(entry.Data))
	}
	recordName := distInfo + "/RECORD"
	entries = append(entries, wheelEntry{Name: recordName, Data: record.Bytes()})
	sort.Slice(entries, func(i, j int) bool { return entries[i].Name < entries[j].Name })
	var buffer bytes.Buffer
	writer := zip.NewWriter(&buffer)
	for _, entry := range entries {
		header := &zip.FileHeader{
			Name:     entry.Name,
			Method:   zip.Deflate,
			Modified: time.Date(1980, 1, 1, 0, 0, 0, 0, time.UTC),
		}
		header.SetMode(0o644)
		handle, err := writer.CreateHeader(header)
		if err != nil {
			return nil, "", "", "", err
		}
		if _, err := handle.Write(entry.Data); err != nil {
			return nil, "", "", "", err
		}
	}
	if err := writer.Close(); err != nil {
		return nil, "", "", "", err
	}
	if err := os.MkdirAll(wheelsDir, 0o755); err != nil {
		return nil, "", "", "", err
	}
	data := buffer.Bytes()
	if err := os.WriteFile(filepath.Join(wheelsDir, wheelName), data, 0o644); err != nil {
		return nil, "", "", "", err
	}
	sum := sha256.Sum256(data)
	return data, wheelName, version, hex.EncodeToString(sum[:]), nil
}

func writeFuncIgnore(hostDir, stagingDir string) error {
	var lines []string
	if data, err := os.ReadFile(filepath.Join(hostDir, pythonFuncIgnoreFile)); err == nil {
		for _, line := range strings.Split(string(data), "\n") {
			trimmed := strings.TrimSpace(line)
			if trimmed != "" {
				lines = append(lines, trimmed)
			}
		}
	}
	required := []string{
		pythonLocalSettingsFile,
		"tests/",
		"__pycache__/",
		"*.pyc",
		".venv/",
	}
	for _, entry := range required {
		found := false
		for _, existing := range lines {
			if existing == entry {
				found = true
				break
			}
		}
		if !found {
			lines = append(lines, entry)
		}
	}
	return os.WriteFile(
		filepath.Join(stagingDir, pythonFuncIgnoreFile),
		[]byte(strings.Join(lines, "\n")+"\n"),
		0o644,
	)
}

func validateStagedPath(stagingDir, path string, entry os.DirEntry) error {
	if entry.Type()&os.ModeSymlink != 0 {
		return fmt.Errorf("symlink found in staged artifact: %s", path)
	}
	if entry.IsDir() {
		forbiddenDirs := map[string]bool{
			"tests": true, "__pycache__": true, ".venv": true, "bin": true, "obj": true,
		}
		if forbiddenDirs[entry.Name()] {
			return fmt.Errorf("forbidden directory in staged artifact: %s", path)
		}
		return nil
	}
	rel, _ := filepath.Rel(stagingDir, path)
	lower := strings.ToLower(filepath.ToSlash(rel))
	if strings.HasPrefix(filepath.Base(lower), ".env") || lower == pythonLocalSettingsFile+".template" {
		return fmt.Errorf("secret/template file in staged artifact: %s", rel)
	}
	forbiddenSuffixes := []string{
		".cs", ".csproj", ".sln", ".slnx", ".dll", ".pdb", ".exe",
	}
	for _, suffix := range forbiddenSuffixes {
		if strings.HasSuffix(lower, suffix) {
			return fmt.Errorf("forbidden file in staged artifact: %s", rel)
		}
	}
	return nil
}

func validateStagedArtifact(stagingDir string, spec pythonHostSpec) error {
	return filepath.WalkDir(stagingDir, func(path string, entry os.DirEntry, err error) error {
		if err != nil {
			return err
		}
		return validateStagedPath(stagingDir, path, entry)
	})
}

func buildPythonManifest(
	root, stagingDir string,
	spec pythonHostSpec,
	wheelName, wheelVersion, wheelSHA string,
) (map[string]any, map[string]string, error) {
	files := map[string]string{}
	err := filepath.WalkDir(stagingDir, func(path string, entry os.DirEntry, err error) error {
		if err != nil {
			return err
		}
		if entry.IsDir() {
			return nil
		}
		rel, err := filepath.Rel(stagingDir, path)
		if err != nil {
			return err
		}
		rel = filepath.ToSlash(rel)
		if rel == pythonLocalSettingsFile || rel == pythonPackageManifestFile || rel == pythonFuncIgnoreFile {
			return nil
		}
		data, err := os.ReadFile(path)
		if err != nil {
			return err
		}
		sum := sha256.Sum256(data)
		files[rel] = hex.EncodeToString(sum[:])
		return nil
	})
	if err != nil {
		return nil, nil, err
	}
	requirementsData, err := os.ReadFile(filepath.Join(stagingDir, pythonRequirementsFile))
	if err != nil {
		return nil, nil, err
	}
	requirementsSum := sha256.Sum256(requirementsData)
	lockData, err := os.ReadFile(filepath.Join(root, "backends", "uv.lock"))
	if err != nil {
		return nil, nil, err
	}
	lockSum := sha256.Sum256(lockData)
	toolchainData, err := os.ReadFile(filepath.Join(root, toolchainsDir, toolchainsSubdir, pythonVersionFile))
	if err != nil {
		return nil, nil, err
	}
	runtime := strings.TrimSpace(string(toolchainData))
	manifest := map[string]any{
		"schemaVersion": 1,
		"host":          spec.Name,
		"packageName":   spec.PackageName,
		"runtime": map[string]any{
			"name":    "python",
			"version": pythonRuntimeVersion,
		},
		"pythonVersion": runtime,
		"coreWheel": map[string]any{
			"filename": wheelName,
			"version":  wheelVersion,
			"sha256":   wheelSHA,
		},
		"requirements": map[string]any{
			"filename": pythonRequirementsFile,
			"sha256":   hex.EncodeToString(requirementsSum[:]),
		},
		"lockSha256": hex.EncodeToString(lockSum[:]),
		"files":      files,
	}
	return manifest, files, nil
}

func writeDeterministicZip(stagingDir, zipPath string, files map[string]string, extraFiles ...string) error {
	if err := os.MkdirAll(filepath.Dir(zipPath), 0o755); err != nil {
		return err
	}
	names := make([]string, 0, len(files)+len(extraFiles))
	for name := range files {
		names = append(names, name)
	}
	names = append(names, extraFiles...)
	sort.Strings(names)
	var buffer bytes.Buffer
	writer := zip.NewWriter(&buffer)
	for _, name := range names {
		data, err := os.ReadFile(filepath.Join(stagingDir, filepath.FromSlash(name)))
		if err != nil {
			return err
		}
		header := &zip.FileHeader{
			Name:     name,
			Method:   zip.Deflate,
			Modified: time.Date(1980, 1, 1, 0, 0, 0, 0, time.UTC),
		}
		header.SetMode(0o644)
		handle, err := writer.CreateHeader(header)
		if err != nil {
			return err
		}
		if _, err := handle.Write(data); err != nil {
			return err
		}
	}
	if err := writer.Close(); err != nil {
		return err
	}
	return os.WriteFile(zipPath, buffer.Bytes(), 0o644)
}

func stagedArtifactSummary(artifact pythonArtifact) string {
	return fmt.Sprintf("staged %d files (core wheel sha256=%s)", len(artifact.Files), artifact.WheelSHA)
}

func copyFileAtomic(source, target string) error {
	data, err := os.ReadFile(source)
	if err != nil {
		return err
	}
	if err := os.MkdirAll(filepath.Dir(target), 0o755); err != nil {
		return err
	}
	return os.WriteFile(target, data, 0o644)
}

func readFileDigest(path string) (string, error) {
	file, err := os.Open(path)
	if err != nil {
		return "", err
	}
	defer file.Close()
	hash := sha256.New()
	if _, err := io.Copy(hash, file); err != nil {
		return "", err
	}
	return hex.EncodeToString(hash.Sum(nil)), nil
}
