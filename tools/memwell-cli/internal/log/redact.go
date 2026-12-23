package log

import "regexp"

const redactedAssignment = "${1}***"

// redactors applies conservative secret scrubbing to text destined for the
// terminal, CI output, persistent run logs, and copyable diagnostic hints.
var redactors = []struct {
	re   *regexp.Regexp
	repl string
}{
	{
		// PEM private key blocks.
		regexp.MustCompile(`(?s)-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?-----END [A-Z0-9 ]*PRIVATE KEY-----`),
		"[REDACTED PRIVATE KEY]",
	},
	{
		// Connection strings may contain several semicolon-separated values.
		regexp.MustCompile(`(?i)(connection[_ -]?string\s*[:=]\s*)("[^"]*"|'[^']*'|[^\r\n,}]+)`),
		redactedAssignment,
	},
	{
		// Credentials embedded in URLs.
		regexp.MustCompile(`([a-zA-Z][a-zA-Z0-9+.-]*://)([^/\s:@]+):([^@\s/]+)@`),
		"${1}***@",
	},
	{
		regexp.MustCompile(`(?i)\b(Bearer)\s+[A-Za-z0-9._~+/=-]+`),
		"${1} ***",
	},
	{
		regexp.MustCompile(`(?i)(authorization\s*[:=]\s*)(basic|bearer)?\s*[^\s"']+`),
		redactedAssignment,
	},
	{
		// Azure SAS query parameters.
		regexp.MustCompile(`(?i)([?&](?:sig|signature|sas|skoid|sktid|skt|ske|sks|skv|code)=)[^&\s"']+`),
		redactedAssignment,
	},
	{
		// Quoted JSON-style sensitive fields.
		regexp.MustCompile(`(?i)("(?:password|passwd|pwd|client_?secret|connection_?string|token|access_?token|refresh_?token|account_?key|shared_?access_?key|api_?key|function_?key|secret|key)"\s*:\s*)("[^"]*"|'[^']*'|[^,\s}]+)`),
		`${1}"***"`,
	},
	{
		// key=value or key: value forms with sensitive key names.
		regexp.MustCompile(`(?i)\b([a-z0-9_.-]*(?:password|passwd|secret|token|account_?key|connection_?string|shared_?access_?key|api_?key|function_?key)[a-z0-9_.-]*)(\s*[:=]\s*)("[^"]*"|'[^']*'|[^\s;,&]+)`),
		"${1}${2}***",
	},
	{
		// Bare key field (but not longer identifiers such as postgresConnKey).
		regexp.MustCompile(`(?i)(^|[\s;"'{(,])key(\s*[:=]\s*)("[^"]*"|'[^']*'|[^\s;,&]+)`),
		"${1}key${2}***",
	},
}

// Redact scrubs credentials, tokens, connection strings, and private data from
// a diagnostic or log line.
func Redact(text string) string {
	if text == "" {
		return text
	}
	for _, r := range redactors {
		text = r.re.ReplaceAllString(text, r.repl)
	}
	return text
}
