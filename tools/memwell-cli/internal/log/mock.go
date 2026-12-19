package log

// MockRule is one ordered dry-run responder.
type MockRule struct {
	// Match decides whether the rule applies to an argv.
	Match func(argv []string) bool
	// Respond produces the mocked stdout.
	Respond func(argv []string) string
}

// MockRegistry is an ordered list of (predicate, responder) rules used in
// dry-run mode. Rules are evaluated first match wins.
type MockRegistry struct {
	rules []MockRule
}

// NewMockRegistry returns an empty registry.
func NewMockRegistry() *MockRegistry { return &MockRegistry{} }

// Register appends a rule. Registration order is evaluation order.
func (r *MockRegistry) Register(match func(argv []string) bool, respond func(argv []string) string) {
	r.rules = append(r.rules, MockRule{Match: match, Respond: respond})
}

// Len is the number of registered rules.
func (r *MockRegistry) Len() int { return len(r.rules) }

// Respond returns the first matching mock output, or "".
func (r *MockRegistry) Respond(argv []string) string {
	for _, rule := range r.rules {
		if rule.Match != nil && rule.Match(argv) {
			if rule.Respond != nil {
				return rule.Respond(argv)
			}
			return ""
		}
	}
	return ""
}
