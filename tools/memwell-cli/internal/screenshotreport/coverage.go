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

const (
	webShellApp      = "web-shell"
	populatedDark    = "populated-dark"
	errorDark        = "error-dark"
	readyDark        = "ready-dark"
	pixelSevenDevice = "pixel-7"
)

var expectedDevices = []string{"desktop-chrome", "ipad-gen-7", pixelSevenDevice}

var expectedAppStates = map[string][]string{
	webShellApp: {
		"guest-landing",
		"guest-landing-dark",
		"signed-in",
		"signed-in-dashboard",
		"signed-in-dashboard-dark",
		"remote-unavailable",
		"remote-unavailable-dark",
		"chronicle-switcher-open",
		"onboarding-setup",
		"onboarding-setup-dark",
		"onboarding-awaiting-invite",
		"onboarding-session-error",
	},
	"web-dashboard": {
		"populated",
		populatedDark,
		"onboarding",
		"onboarding-dark",
		"empty-chronicles",
		"empty-chronicles-dark",
		"empty-memories",
		"empty-memories-dark",
		"multi-chronicle",
		"multi-chronicle-dark",
		"long-content",
		"long-content-dark",
		"privacy-menu-open",
		"error",
		errorDark,
		"activity-error",
		"activity-error-dark",
	},
	"web-timeline": {
		"populated",
		populatedDark,
		"empty",
		"varied-memories",
		"varied-memories-dark",
		"filters-active",
		"no-match",
		"error",
		errorDark,
	},
	"web-capture": {
		"ready",
		readyDark,
		"saved",
		"saved-dark",
		"validation",
		"validation-dark",
		"error",
		errorDark,
	},
	"web-integrations": {
		"ready",
		readyDark,
		"active",
		"active-dark",
		"error",
		errorDark,
	},
	"web-review": {
		"pending",
		"pending-dark",
		"duplicate-context",
		"duplicate-context-dark",
		"all-clear",
		"all-clear-dark",
		"error",
		errorDark,
	},
	"web-admin": {
		"populated",
		populatedDark,
		"empty-contributors",
		"empty-contributors-dark",
		"empty-households",
		"empty-households-dark",
		"invitations",
		"error",
	},
	"web-admin-invite-claim": {
		"ready",
		readyDark,
		"claimed",
		"pending-confirmation",
		"validation",
		"validation-dark",
		"error",
		errorDark,
	},
}

var expectedApps = []string{
	webShellApp,
	"web-dashboard",
	"web-timeline",
	"web-capture",
	"web-integrations",
	"web-review",
	"web-admin",
	"web-admin-invite-claim",
}

func expectedTheme(state string) string {
	if strings.HasSuffix(state, "-dark") {
		return "dark"
	}
	return "light"
}

func deviceScenarios(app, state string, outcomeForDevice func(string) string) []ExpectedScenario {
	theme := expectedTheme(state)
	scenarios := make([]ExpectedScenario, 0, len(expectedDevices))
	for _, device := range expectedDevices {
		scenarios = append(scenarios, ExpectedScenario{
			Platform: PlatformWeb,
			App:      app,
			Device:   device,
			State:    state,
			Theme:    theme,
			Outcome:  outcomeForDevice(device),
		})
	}
	return scenarios
}

func standardOutcome(string) string {
	return ""
}

func mobileOverflowOutcome(device string) string {
	if device == pixelSevenDevice {
		return ""
	}
	return "not-applicable"
}

// DefaultWebExpectedCoverage returns the documented screenshot matrix for all
// web apps and emulated devices. Mobile overflow captures are applicable only
// to the Pixel 7 project; other devices record that limitation explicitly.
func DefaultWebExpectedCoverage() []ExpectedScenario {
	var scenarios []ExpectedScenario
	for _, app := range expectedApps {
		for _, state := range expectedAppStates[app] {
			scenarios = append(scenarios, deviceScenarios(app, state, standardOutcome)...)
		}
	}
	for _, state := range []string{"mobile-overflow-open", "mobile-overflow-open-dark"} {
		scenarios = append(
			scenarios,
			deviceScenarios(webShellApp, state, mobileOverflowOutcome)...,
		)
	}
	return scenarios
}
