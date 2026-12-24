package screenshotreport

import (
	_ "embed"
	"fmt"
	"os"
	"path/filepath"
)

const (
	reportThemeCSSFileName = "report-theme.css"
	reportThemeJSFileName  = "report-theme.js"
)

//go:embed assets/report-theme.css
var reportThemeCSS []byte

//go:embed assets/report-theme.js
var reportThemeJS []byte

// writeSiteThemeAssets publishes the canonical report theme tokens and runtime
// alongside the root landing page so it stays independent of any individual
// report directory or retained site snapshot.
func writeSiteThemeAssets(siteDir string) error {
	if err := os.MkdirAll(siteDir, 0o755); err != nil {
		return err
	}
	for name, content := range map[string][]byte{
		reportThemeCSSFileName: reportThemeCSS,
		reportThemeJSFileName:  reportThemeJS,
	} {
		if err := os.WriteFile(filepath.Join(siteDir, name), content, 0o644); err != nil {
			return fmt.Errorf("write %s: %w", name, err)
		}
	}
	return nil
}
