package screenshotreport

import (
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"time"
)

const (
	DashboardFileName        = "dashboard.json"
	DashboardSchemaVersion   = 1
	DashboardKind            = "ci-dashboard-report"
	maxDashboardReportBytes  = 2 * 1024 * 1024
	maxDashboardExtractChars = 300
)

type dashboardMeta struct {
	GeneratedAt  string
	Title        string
	CandidateSha string
	Conclusion   string
	Status       string
	RunAttempt   int
}

var dashboardRequiredKeys = []string{
	"schemaVersion",
	"kind",
	"generatedAt",
	"repository",
	"status",
	"reportingStatus",
	"noAffected",
	"run",
	"candidate",
	"scope",
	"gate",
	"checks",
	"nx",
	"tests",
	"coverage",
	"sonar",
	"visual",
	"timings",
	"diagnostics",
	"links",
	"producers",
}

func loadDashboardMeta(reportDir string) (*dashboardMeta, bool, error) {
	path := filepath.Join(reportDir, DashboardFileName)
	info, err := os.Lstat(path)
	if errors.Is(err, os.ErrNotExist) {
		return nil, false, nil
	}
	if err != nil {
		return nil, false, err
	}
	if info.Mode()&os.ModeSymlink != 0 || !info.Mode().IsRegular() {
		return nil, false, errors.New("dashboard.json must be a regular non-symlink file")
	}
	if info.Size() > maxDashboardReportBytes {
		return nil, false, fmt.Errorf("dashboard.json exceeds %d bytes", maxDashboardReportBytes)
	}
	data, err := os.ReadFile(path)
	if err != nil {
		return nil, false, err
	}
	var payload map[string]any
	if err := json.Unmarshal(data, &payload); err != nil {
		return nil, false, fmt.Errorf("dashboard.json is invalid JSON: %w", err)
	}
	meta, err := validateDashboardDocument(payload)
	if err != nil {
		return nil, false, err
	}
	return &meta, true, nil
}

func validateDashboardDocument(payload map[string]any) (dashboardMeta, error) {
	if err := validateDashboardShape(payload); err != nil {
		return dashboardMeta{}, err
	}
	return dashboardMetaFromPayload(payload)
}

func validateDashboardShape(payload map[string]any) error {
	for _, key := range dashboardRequiredKeys {
		if _, ok := payload[key]; !ok {
			return fmt.Errorf("dashboard.json is missing %s", key)
		}
	}
	if version, ok := payload["schemaVersion"].(float64); !ok || version != float64(DashboardSchemaVersion) {
		return errors.New("dashboard.json schemaVersion must be 1")
	}
	if kind, ok := payload["kind"].(string); !ok || kind != DashboardKind {
		return fmt.Errorf("dashboard.json kind must be %s", DashboardKind)
	}
	generated, ok := payload["generatedAt"].(string)
	if !ok {
		return errors.New("dashboard.json generatedAt must be a timestamp")
	}
	if _, err := time.Parse(time.RFC3339, generated); err != nil {
		return errors.New("dashboard.json generatedAt must be RFC3339")
	}
	if err := validateDashboardCollections(payload); err != nil {
		return err
	}
	return nil
}

func validateDashboardCollections(payload map[string]any) error {
	for _, key := range []string{"checks", "tests", "diagnostics", "links", "producers"} {
		if _, ok := payload[key].([]any); !ok {
			return fmt.Errorf("dashboard.json %s must be an array", key)
		}
	}
	for _, key := range []string{"run", "candidate", "scope", "gate", "nx", "coverage", "sonar", "visual", "timings"} {
		if _, ok := payload[key].(map[string]any); !ok {
			return fmt.Errorf("dashboard.json %s must be an object", key)
		}
	}
	return nil
}

func dashboardMetaFromPayload(payload map[string]any) (dashboardMeta, error) {
	run := payload["run"].(map[string]any)
	candidate := payload["candidate"].(map[string]any)
	gate := payload["gate"].(map[string]any)
	attempt, err := positiveAttempt(run["attempt"])
	if err != nil {
		return dashboardMeta{}, err
	}
	if runURL, _ := run["url"].(string); runURL != "" && !validPublicHTTPSURL(runURL) {
		return dashboardMeta{}, errors.New("dashboard.json run.url must be a safe https URL")
	}
	return dashboardMeta{
		GeneratedAt:  cleanExtract(stringValue(payload["generatedAt"])),
		Title:        cleanExtract(stringValue(run["title"])),
		CandidateSha: cleanExtract(stringValue(candidate["sha"])),
		Conclusion:   cleanExtract(stringValue(run["conclusion"])),
		Status:       cleanExtract(stringValue(gate["status"])),
		RunAttempt:   attempt,
	}, nil
}

func positiveAttempt(value any) (int, error) {
	number, ok := value.(float64)
	if !ok || number < 1 || number != float64(int(number)) {
		return 0, errors.New("dashboard.json run.attempt must be a positive integer")
	}
	return int(number), nil
}

func stringValue(value any) string {
	text, _ := value.(string)
	return text
}

func cleanExtract(value string) string {
	cleaned := strings.Map(func(r rune) rune {
		if r < 0x20 || r == 0x7f {
			return -1
		}
		return r
	}, strings.TrimSpace(value))
	runes := []rune(cleaned)
	if len(runes) > maxDashboardExtractChars {
		return string(runes[:maxDashboardExtractChars])
	}
	return cleaned
}

func validPublicHTTPSURL(value string) bool {
	parsed, err := parsePublicURL(value)
	return err == nil && parsed
}
