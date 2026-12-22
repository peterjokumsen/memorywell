package screenshotreport

import "strings"

// ExpectedScenario describes one expected screenshot coverage cell without
// creating an actual image entry or affecting summary counts.
type ExpectedScenario struct {
	Platform string `json:"platform"`
	App      string `json:"app"`
	Device   string `json:"device"`
	State    string `json:"state"`
	Theme    string `json:"theme,omitempty"`
	Outcome  string `json:"outcome,omitempty"`
}

var expectedDevices = []string{"desktop-chrome", "ipad-gen-7", "pixel-7"}

var expectedAppStates = map[string][]string{
	"web-shell": {
		"guest-landing",
		"signed-in",
		"signed-in-dashboard",
		"signed-in-dashboard-dark",
		"remote-unavailable",
	},
	"web-dashboard": {
		"populated",
		"populated-dark",
		"onboarding",
		"empty-chronicles",
		"multi-chronicle",
		"long-content",
		"error",
	},
	"web-timeline": {
		"populated",
		"populated-dark",
		"empty",
		"varied-memories",
		"no-match",
		"error",
	},
	"web-capture": {
		"ready",
		"ready-dark",
		"saved",
		"validation",
		"error",
	},
	"web-chat": {
		"ready",
		"conversation",
		"conversation-dark",
		"error",
	},
	"web-review": {
		"pending",
		"pending-dark",
		"all-clear",
		"error",
	},
	"web-admin": {
		"populated",
		"populated-dark",
		"empty-contributors",
		"empty-households",
		"error",
	},
	"web-admin-invite-claim": {
		"ready",
		"ready-dark",
		"claimed",
		"validation",
		"error",
	},
}

var expectedApps = []string{
	"web-shell",
	"web-dashboard",
	"web-timeline",
	"web-capture",
	"web-chat",
	"web-review",
	"web-admin",
	"web-admin-invite-claim",
}

// DefaultWebExpectedCoverage returns the documented screenshot matrix for all
// web apps and emulated devices. Mobile overflow captures are applicable only
// to the Pixel 7 project; other devices record that limitation explicitly.
func DefaultWebExpectedCoverage() []ExpectedScenario {
	var scenarios []ExpectedScenario
	for _, app := range expectedApps {
		for _, state := range expectedAppStates[app] {
			theme := "light"
			if strings.HasSuffix(state, "-dark") {
				theme = "dark"
			}
			for _, device := range expectedDevices {
				scenarios = append(scenarios, ExpectedScenario{
					Platform: PlatformWeb,
					App:      app,
					Device:   device,
					State:    state,
					Theme:    theme,
				})
			}
		}
	}
	for _, state := range []string{"mobile-overflow-open", "mobile-overflow-open-dark"} {
		theme := "light"
		if strings.HasSuffix(state, "-dark") {
			theme = "dark"
		}
		for _, device := range expectedDevices {
			outcome := ""
			if device != "pixel-7" {
				outcome = "not-applicable"
			}
			scenarios = append(scenarios, ExpectedScenario{
				Platform: PlatformWeb,
				App:      "web-shell",
				Device:   device,
				State:    state,
				Theme:    theme,
				Outcome:  outcome,
			})
		}
	}
	return scenarios
}
