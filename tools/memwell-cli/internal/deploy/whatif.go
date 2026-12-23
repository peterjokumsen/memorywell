package deploy

import (
	"io"
	"os"
	"strings"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

// AnalyzeWhatIf reports whether what-if output contains destructive changes.
// Azure what-if marks removals with '-' and modifications with '~'.
func AnalyzeWhatIf(text string) bool {
	if text == "" {
		return false
	}
	if strings.Contains(strings.ToLower(text), "delete") {
		return true
	}
	for _, line := range strings.Split(text, "\n") {
		stripped := strings.TrimSpace(line)
		if strings.HasPrefix(stripped, "-") && !strings.Contains(strings.ToLower(stripped), "delete") {
			return true
		}
	}
	return false
}

// SummarizeWhatIfDrift returns the lines describing destructive changes.
func SummarizeWhatIfDrift(text string) []string {
	var out []string
	for _, line := range strings.Split(text, "\n") {
		stripped := strings.TrimSpace(line)
		if stripped == "" {
			continue
		}
		if strings.Contains(strings.ToLower(stripped), "delete") || strings.HasPrefix(stripped, "-") {
			out = append(out, stripped)
		}
	}
	return out
}

// PromptDestructiveConfirmation warns about destructive drift and asks for
// confirmation on a TTY.
func PromptDestructiveConfirmation(logger *log.Logger, stdin io.Reader, text string, yes bool) bool {
	if yes || os.Getenv("CI") == "true" || !IsTTY(stdin) {
		return true
	}
	summary := SummarizeWhatIfDrift(text)
	if len(summary) == 0 {
		return true
	}
	logger.Info("Destructive changes detected:")
	for _, line := range summary {
		logger.Warn("  " + line)
	}
	line, err := logger.Prompt(stdin, "Proceed with destructive changes? [y/N] ")
	return parseConfirmAnswer(line, err)
}
