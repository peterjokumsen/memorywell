package deploy

import (
	"time"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/failure"
)

// ProgressKind classifies structured deployment progress events.
type ProgressKind string

const (
	ProgressPreparing  ProgressKind = "preparing"
	ProgressSubmitting ProgressKind = "submitting"
	ProgressAccepted   ProgressKind = "accepted"
	ProgressStatus     ProgressKind = "status"
	ProgressWaiting    ProgressKind = "waiting"
	ProgressTerminal   ProgressKind = "terminal"
)

// ProgressResource is one observed Azure resource operation.
type ProgressResource struct {
	ID     string
	Name   string
	Type   string
	State  string
	Status string
}

// DeploymentProgress is a structured deployment progression update for a
// renderer. Field values are safe for display and already redacted.
type DeploymentProgress struct {
	Kind                      ProgressKind
	Deployment                string
	Scope                     string
	Subscription              string
	ResourceGroup             string
	Environment               string
	Template                  string
	Action                    string
	Stage                     string
	Detail                    string
	State                     string
	Elapsed                   time.Duration
	LastCheck                 time.Time
	Accepted                  bool
	DryRun                    bool
	Heartbeat                 bool
	StateChanged              bool
	OperationsAvailable       bool
	OperationsTotal           int
	OperationsSucceeded       int
	OperationsRunning         int
	OperationsFailed          int
	OperationsPending         int
	OperationsUnknown         int
	OperationsUnavailableText string
	Operations                []ProgressResource
	Outcome                   string
	ExitCode                  int
	Failure                   *DeploymentFailure
	Verbose                   []string
}

// ProgressReporter receives deployment progression updates.
type ProgressReporter interface {
	DeploymentProgress(DeploymentProgress)
}

// DeploymentFailure is the structured failure summary for a failed deployment.
type DeploymentFailure struct {
	Deployment    string
	Scope         string
	Subscription  string
	ResourceGroup string
	Environment   string
	Template      string
	Action        string
	Operation     string
	Reason        string
	Code          string
	Message       string
	Status        string
	Causes        []failure.Finding
	Details       []string
	NextStep      string
	Hints         []string
	Context       []string
	ExitCode      int
	Elapsed       time.Duration
	State         string
	Accepted      bool
	LogPath       string
}

func (d *DeploymentFailure) copy() *DeploymentFailure {
	if d == nil {
		return nil
	}
	clone := *d
	clone.Details = append([]string{}, d.Details...)
	clone.Hints = append([]string{}, d.Hints...)
	clone.Context = append([]string{}, d.Context...)
	clone.Causes = append([]failure.Finding{}, d.Causes...)
	return &clone
}
