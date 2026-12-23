package deploy

import (
	"encoding/json"
	"fmt"
	"regexp"
	"strconv"
	"strings"

	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/failure"
	"github.com/peterjokumsen/memorywell/tools/memwell-cli/internal/log"
)

// AdditionalInfo describes one ARM additionalInfo entry.
type AdditionalInfo struct {
	Type string
	Info map[string]any
}

// ARMError is one normalized Azure/ARM error or operation status entry.
type ARMError struct {
	Code           string
	Message        string
	Target         string
	ResourceType   string
	ResourceName   string
	Path           string
	Line           int
	Column         int
	Status         string
	OperationState string
	CorrelationID  string
	DeploymentID   string
	AdditionalInfo []AdditionalInfo
	Details        []ARMError
}

// DeploymentDiagnostic is the parsed result of a failed deployment or command.
type DeploymentDiagnostic struct {
	Errors   []ARMError
	Notes    []string
	Raw      string
	ExitCode int
}

// RootError is one actionable root cause with concise resource context
// propagated from its enclosing deployment errors.
type RootError struct {
	Code         string
	Message      string
	Resource     string
	ResourceType string
	Status       string
	Path         string
	Line         int
	Column       int
}

// HasStructured reports whether any ARM JSON error was extracted.
func (d *DeploymentDiagnostic) HasStructured() bool {
	return d != nil && len(d.Errors) > 0
}

// RootErrors returns every actionable leaf cause, omitting generic deployment
// wrappers when a more specific cause exists. If only wrappers or plain text
// are available, it returns a truthful fallback cause.
func (d *DeploymentDiagnostic) RootErrors() []RootError {
	if d == nil {
		return nil
	}
	var roots, fallbacks []RootError
	seen := map[string]bool{}
	add := func(dst *[]RootError, root RootError) {
		key := strings.ToLower(root.Code) + "\x00" + root.Message + "\x00" + root.Resource + "\x00" + root.ResourceType
		if seen[key] {
			return
		}
		seen[key] = true
		*dst = append(*dst, root)
	}
	var walk func(e ARMError, ancestors []ARMError)
	walk = func(e ARMError, ancestors []ARMError) {
		if len(e.Details) > 0 {
			next := append(append([]ARMError{}, ancestors...), e)
			rootsBefore, fallbacksBefore := len(roots), len(fallbacks)
			for _, child := range e.Details {
				walk(child, next)
			}
			// A non-generic parent whose children only produced generic
			// wrappers is itself the most specific available cause.
			if !failure.IsGenericCode(e.Code) && len(roots) == rootsBefore && len(fallbacks) > fallbacksBefore {
				add(&roots, toRootError(e, ancestors))
			}
			return
		}
		if strings.TrimSpace(e.Code) == "" && strings.TrimSpace(e.Message) == "" {
			return
		}
		root := toRootError(e, ancestors)
		if failure.IsGenericCode(root.Code) {
			add(&fallbacks, root)
		} else {
			add(&roots, root)
		}
	}
	for _, err := range d.Errors {
		walk(err, nil)
	}
	if len(roots) > 0 {
		return roots
	}
	if len(fallbacks) > 0 {
		return fallbacks
	}
	lines := sanitizedFallbackLines(d.Raw)
	message := strings.Join(lines, " ")
	if message == "" {
		message = fmt.Sprintf("Azure CLI exited %d without diagnostic output.", d.ExitCode)
	}
	return []RootError{{Message: log.Redact(message)}}
}

func toRootError(e ARMError, ancestors []ARMError) RootError {
	root := RootError{
		Code:         strings.TrimSpace(e.Code),
		Message:      log.Redact(cleanARMMessage(e.Code, e.Message)),
		Resource:     strings.TrimSpace(e.ResourceName),
		ResourceType: strings.TrimSpace(e.ResourceType),
		Status:       strings.TrimSpace(e.Status),
		Path:         strings.TrimSpace(e.Path),
		Line:         e.Line,
		Column:       e.Column,
	}
	if root.Status == "" {
		root.Status = failure.DefaultStatus(root.Code)
	}
	if root.Resource == "" && strings.EqualFold(root.Code, "ServerIsBusy") {
		if m := serverNameRE.FindStringSubmatch(root.Message); len(m) == 2 {
			root.Resource = m[1]
		}
	}
	if root.Resource == "" || root.ResourceType == "" {
		candidates := []string{e.Target}
		for i := len(ancestors) - 1; i >= 0; i-- {
			candidates = append(candidates, ancestors[i].Target)
		}
		fallbackName, fallbackType := "", ""
		for _, target := range candidates {
			name, typ := providerResourceFromTarget(target)
			if name == "" {
				continue
			}
			if strings.EqualFold(typ, "Microsoft.Resources/deployments") {
				if fallbackName == "" {
					fallbackName, fallbackType = name, typ
				}
				continue
			}
			if root.Resource == "" {
				root.Resource = name
			}
			if root.ResourceType == "" {
				root.ResourceType = typ
			}
			break
		}
		if root.Resource == "" && fallbackName != "" {
			root.Resource = fallbackName
			if root.ResourceType == "" {
				root.ResourceType = fallbackType
			}
		}
	}
	return root
}

var serverNameRE = regexp.MustCompile(`(?i)server\s+['"]([^'"]+)['"]`)

func providerResourceFromTarget(target string) (string, string) {
	lower := strings.ToLower(target)
	idx := strings.Index(lower, "/providers/")
	if idx < 0 {
		return "", ""
	}
	rest := strings.Trim(target[idx+len("/providers/"):], "/")
	parts := strings.Split(rest, "/")
	if len(parts) < 3 {
		return "", ""
	}
	return parts[2], parts[0] + "/" + parts[1]
}

// Primary returns the most relevant root error, or nil.
func (d *DeploymentDiagnostic) Primary() *ARMError {
	roots := d.RootErrors()
	if len(roots) == 0 {
		return nil
	}
	root := roots[0]
	return &ARMError{
		Code: root.Code, Message: root.Message, ResourceName: root.Resource,
		ResourceType: root.ResourceType, Status: root.Status,
		Path: root.Path, Line: root.Line, Column: root.Column,
	}
}

// FailureReason returns a concise classification for summaries.
func (d *DeploymentDiagnostic) FailureReason() string {
	if d == nil {
		return "deployment failed"
	}
	roots := d.RootErrors()
	if len(roots) == 0 {
		return "deployment failed"
	}
	root := roots[0]
	text := strings.ToLower(root.Code + " " + root.Message)
	if strings.Contains(text, "timeout") || strings.Contains(text, "timed out") {
		return "deployment timed out"
	}
	finding := failure.Analyze(failure.Cause{
		Code: root.Code, Message: root.Message, Resource: root.Resource,
		ResourceType: root.ResourceType, Status: root.Status,
		Path: root.Path, Line: root.Line, Column: root.Column,
	})
	switch finding.Category {
	case failure.CategoryTemplate:
		return "template validation failed"
	case failure.CategoryConfiguration:
		return "deployment rejected"
	case failure.CategoryTransientConflict:
		if strings.EqualFold(root.Code, "ServerIsBusy") {
			return "PostgreSQL server is busy"
		}
		return "resource conflict"
	case failure.CategoryThrottling:
		return "request throttled"
	case failure.CategoryAuthentication:
		return "authentication failed"
	case failure.CategoryAuthorization:
		return "authorization failed"
	case failure.CategoryQuota:
		return "quota or capacity limit reached"
	case failure.CategoryNetwork:
		return "network connectivity failure"
	default:
		return "deployment failed"
	}
}

// Lines renders deduplicated, sanitized diagnostic lines.
func (d *DeploymentDiagnostic) Lines() []string {
	if d == nil {
		return nil
	}
	var lines []string
	seen := map[string]bool{}
	add := func(line string) {
		line = strings.TrimSpace(log.Redact(line))
		if line == "" || seen[line] {
			return
		}
		seen[line] = true
		lines = append(lines, line)
	}
	for _, err := range d.Errors {
		emit := func(e ARMError, prefix string) {}
		emit = func(e ARMError, prefix string) {
			msg := cleanARMMessage(e.Code, e.Message)
			code := e.Code
			if code == "" {
				code = "Error"
			}
			if msg != "" {
				add(fmt.Sprintf("%s%s: %s", prefix, code, msg))
			} else {
				add(fmt.Sprintf("%s%s", prefix, code))
			}
			if e.ResourceType != "" {
				add(fmt.Sprintf("%sResource type: %s", prefix, e.ResourceType))
			}
			if e.ResourceName != "" {
				add(fmt.Sprintf("%sResource name: %s", prefix, e.ResourceName))
			}
			if e.Path != "" || e.Line > 0 || e.Column > 0 {
				location := e.Path
				if location == "" {
					location = "<template>"
				}
				if e.Line > 0 || e.Column > 0 {
					location += fmt.Sprintf(" (line %d, column %d)", e.Line, e.Column)
				}
				add(fmt.Sprintf("%sTemplate path: %s", prefix, location))
			}
			if e.Target != "" {
				add(fmt.Sprintf("%sTarget: %s", prefix, e.Target))
			}
			if e.CorrelationID != "" {
				add(fmt.Sprintf("%sCorrelation ID: %s", prefix, e.CorrelationID))
			}
			if e.DeploymentID != "" {
				add(fmt.Sprintf("%sDeployment ID: %s", prefix, e.DeploymentID))
			}
			for _, detail := range e.Details {
				emit(detail, prefix+"  ")
			}
		}
		emit(err, "")
	}
	for _, note := range d.Notes {
		add(note)
	}
	if len(lines) == 0 {
		for _, line := range sanitizedFallbackLines(d.Raw) {
			add(line)
		}
	}
	if len(lines) == 0 {
		add(fmt.Sprintf("Azure CLI exited %d without diagnostic output.", d.ExitCode))
	}
	return lines
}

// ParseDeploymentDiagnostic extracts structured ARM errors from command output
// (including ERROR:-prefixed JSON) and falls back to sanitized stderr/text.
func ParseDeploymentDiagnostic(output string, exitCode int) *DeploymentDiagnostic {
	diag := &DeploymentDiagnostic{Raw: output, ExitCode: exitCode}
	objects := extractJSONObjects(output)
	for _, object := range objects {
		parseObjectErrors(object, &diag.Errors, 0)
	}
	diag.Errors = dedupeARMErrors(diag.Errors)
	if primary := diag.Primary(); primary != nil && (primary.Code == "InvalidTemplate" || strings.Contains(primary.Message, "Deployment template validation failed")) {
		// Extract resource/template context from the template validation text.
		if primary.ResourceType == "" {
			if m := templateTypeRE.FindStringSubmatch(primary.Message); len(m) == 2 {
				primary.ResourceType = m[1]
			}
		}
		if primary.Path == "" {
			if m := templateResourceRE.FindStringSubmatch(primary.Message); len(m) == 2 {
				primary.Path = m[1]
			}
		}
		if primary.Line == 0 || primary.Column == 0 {
			if m := templateLineRE.FindStringSubmatch(primary.Message); len(m) == 3 {
				primary.Line, _ = strconv.Atoi(m[1])
				primary.Column, _ = strconv.Atoi(m[2])
			}
		}
	}
	return diag
}

var (
	templateTypeRE     = regexp.MustCompile(`of type '([^']+)'`)
	templateResourceRE = regexp.MustCompile(`The template resource '([^']+)'`)
	templateLineRE     = regexp.MustCompile(`at line '?(\d+)'? and column '?(\d+)'?`)
	pleaseSeeRE        = regexp.MustCompile(`(?i)\s*Please see https?://\S+.*$`)
	correlationIDRE    = regexp.MustCompile(`(?i)Correlation ID:\s*([A-Za-z0-9-]+)`)
)

func cleanARMMessage(code, message string) string {
	msg := strings.TrimSpace(message)
	if msg == "" {
		return ""
	}
	msg = strings.TrimPrefix(msg, "ERROR:")
	msg = strings.TrimSpace(msg)
	if idx := strings.Index(msg, "Deployment template validation failed:"); idx >= 0 {
		rest := msg[idx+len("Deployment template validation failed:"):]
		rest = strings.TrimSpace(rest)
		rest = strings.TrimPrefix(rest, "'")
		if valid := strings.Index(rest, "is not valid. "); valid >= 0 {
			rest = rest[valid+len("is not valid. "):]
		}
		rest = pleaseSeeRE.ReplaceAllString(rest, "")
		rest = strings.TrimSpace(rest)
		rest = strings.Trim(rest, "'\"")
		rest = strings.TrimSuffix(rest, ".")
		if rest != "" {
			rest += "."
		}
		if rest != "" {
			msg = rest
		}
	}
	msg = pleaseSeeRE.ReplaceAllString(msg, "")
	msg = strings.TrimSpace(msg)
	msg = strings.Trim(msg, "'")
	msg = strings.TrimSpace(msg)
	return log.Redact(msg)
}

// extractJSONObjects finds balanced JSON object substrings even when preceded
// by ERROR: or other prefix text.
func extractJSONObjects(text string) []any {
	var objects []any
	for i := 0; i < len(text); i++ {
		if text[i] != '{' {
			continue
		}
		end := matchingBrace(text, i)
		if end < 0 {
			continue
		}
		candidate := text[i : end+1]
		decoder := json.NewDecoder(strings.NewReader(candidate))
		decoder.UseNumber()
		var value any
		if err := decoder.Decode(&value); err == nil {
			objects = append(objects, value)
			i = end
		}
	}
	return objects
}

func matchingBrace(text string, open int) int {
	depth := 0
	inString := false
	escaped := false
	for i := open; i < len(text); i++ {
		c := text[i]
		if inString {
			if escaped {
				escaped = false
				continue
			}
			if c == '\\' {
				escaped = true
			} else if c == '"' {
				inString = false
			}
			continue
		}
		switch c {
		case '"':
			inString = true
		case '{':
			depth++
		case '}':
			depth--
			if depth == 0 {
				return i
			}
		}
	}
	return -1
}

func parseObjectErrors(value any, out *[]ARMError, depth int) {
	if depth > 16 {
		return
	}
	mapping, ok := value.(map[string]any)
	if !ok {
		if list, ok := value.([]any); ok {
			for _, item := range list {
				parseObjectErrors(item, out, depth+1)
			}
		}
		return
	}
	hadErrorObject := false
	if nested, ok := lookup(mapping, "error"); ok {
		switch nested.(type) {
		case map[string]any, []any:
			parseObjectErrors(nested, out, depth+1)
			hadErrorObject = true
		}
	}
	if props, ok := lookup(mapping, "properties"); ok {
		if propMap, ok := props.(map[string]any); ok {
			if _, hasErr := lookup(propMap, "error"); hasErr {
				parseObjectErrors(props, out, depth+1)
			} else if hasOperationStatus(propMap) {
				*out = append(*out, parseOperationError(propMap))
			}
		}
	}
	if hasARMFields(mapping) && !isOperationOnly(mapping) {
		err := parseARMError(mapping, depth)
		*out = append(*out, err)
		return
	}
	if hasOperationStatus(mapping) && !hadErrorObject {
		*out = append(*out, parseOperationError(mapping))
	}
}

func parseARMError(mapping map[string]any, depth int) ARMError {
	err := ARMError{
		Code:          stringField(mapping, "code"),
		Message:       stringField(mapping, "message"),
		Target:        stringField(mapping, "target"),
		ResourceType:  stringField(mapping, "resourceType"),
		ResourceName:  stringField(mapping, "resourceName"),
		CorrelationID: firstString(mapping, "correlationId", "correlationID"),
		DeploymentID:  firstString(mapping, "deploymentId", "deploymentID"),
		Path:          stringField(mapping, "path"),
		Line:          intField(mapping, "lineNumber"),
		Column:        intField(mapping, "linePosition"),
	}
	if resource, ok := lookup(mapping, "targetResource"); ok {
		if rm, ok := resource.(map[string]any); ok {
			if value := firstString(rm, "resourceName", "name"); value != "" {
				err.ResourceName = value
			}
			if value := firstString(rm, "resourceType", "type"); value != "" {
				err.ResourceType = value
			}
		}
	}
	if value := firstString(mapping, "statusMessage", "statusCode"); value != "" && err.Message == "" {
		err.Message = value
	}
	if infoList, ok := lookup(mapping, "additionalInfo"); ok {
		if list, ok := infoList.([]any); ok {
			for _, item := range list {
				im, ok := item.(map[string]any)
				if !ok {
					continue
				}
				ai := AdditionalInfo{Type: stringField(im, "type")}
				if info, ok := lookup(im, "info"); ok {
					if infoMap, ok := info.(map[string]any); ok {
						ai.Info = infoMap
					}
				}
				err.AdditionalInfo = append(err.AdditionalInfo, ai)
				applyAdditionalInfo(&err, ai.Info)
			}
		}
	}
	if details, ok := lookup(mapping, "details"); ok {
		if list, ok := details.([]any); ok {
			for _, item := range list {
				if dm, ok := item.(map[string]any); ok {
					if depth < 16 {
						err.Details = append(err.Details, parseARMError(dm, depth+1))
					}
				}
			}
		}
	}
	if depth < 16 {
		for _, key := range []string{"innererror", "innerError", "inner_error"} {
			if nested, ok := lookup(mapping, key); ok {
				for _, inner := range parseNestedErrors(nested, depth+1) {
					err.Details = append(err.Details, inner)
				}
			}
		}
	}
	if err.Code == "" && err.Message == "" {
		// Operation status entries may carry status/statusCode instead of error.
		err.Code = firstString(mapping, "statusCode", "status", "provisioningState")
		err.Message = firstString(mapping, "message", "statusMessage")
	}
	if err.CorrelationID == "" {
		if m := correlationIDRE.FindStringSubmatch(err.Message); len(m) == 2 {
			err.CorrelationID = m[1]
		}
	}
	if status := firstString(mapping, "status", "statusCode"); status != "" && !strings.EqualFold(status, err.Code) {
		switch strings.ToLower(status) {
		case "failed", "succeeded", "running", "canceled", "cancelled", "pending":
		default:
			err.Status = status
		}
	}
	applyTemplateMessageContext(&err)
	err.Message = cleanARMMessage(err.Code, err.Message)
	return err
}

func parseNestedErrors(value any, depth int) []ARMError {
	if depth > 16 {
		return nil
	}
	switch typed := value.(type) {
	case map[string]any:
		if hasARMFields(typed) {
			return []ARMError{parseARMError(typed, depth)}
		}
		var out []ARMError
		for _, key := range []string{"error", "innererror", "innerError", "inner_error"} {
			if nested, ok := lookup(typed, key); ok {
				out = append(out, parseNestedErrors(nested, depth+1)...)
			}
		}
		return out
	case []any:
		var out []ARMError
		for _, item := range typed {
			out = append(out, parseNestedErrors(item, depth+1)...)
		}
		return out
	default:
		return nil
	}
}

func applyTemplateMessageContext(err *ARMError) {
	if err.Code != "InvalidTemplate" && !strings.Contains(err.Message, "Deployment template validation failed") {
		return
	}
	if err.ResourceType == "" {
		if m := templateTypeRE.FindStringSubmatch(err.Message); len(m) == 2 {
			err.ResourceType = m[1]
		}
	}
	if err.Path == "" {
		if m := templateResourceRE.FindStringSubmatch(err.Message); len(m) == 2 {
			err.Path = m[1]
		}
	}
	if err.Line == 0 || err.Column == 0 {
		if m := templateLineRE.FindStringSubmatch(err.Message); len(m) == 3 {
			err.Line, _ = strconv.Atoi(m[1])
			err.Column, _ = strconv.Atoi(m[2])
		}
	}
}

func applyAdditionalInfo(err *ARMError, info map[string]any) {
	if info == nil {
		return
	}
	if err.Path == "" {
		err.Path = stringField(info, "path")
	}
	if err.Line == 0 {
		err.Line = intField(info, "lineNumber")
	}
	if err.Column == 0 {
		err.Column = intField(info, "linePosition")
	}
}

func parseOperationError(mapping map[string]any) ARMError {
	err := ARMError{
		Code:           firstString(mapping, "statusCode", "code", "provisioningState"),
		Message:        firstString(mapping, "message", "statusMessage", "provisioningState"),
		OperationState: firstString(mapping, "provisioningState", "status"),
		Target:         stringField(mapping, "target"),
		CorrelationID:  firstString(mapping, "correlationId", "correlationID"),
		DeploymentID:   firstString(mapping, "deploymentId", "deploymentID"),
	}
	if resource, ok := lookup(mapping, "targetResource"); ok {
		if rm, ok := resource.(map[string]any); ok {
			err.ResourceName = firstString(rm, "resourceName", "name")
			err.ResourceType = firstString(rm, "resourceType", "type")
		}
	}
	if err.Message == "" {
		err.Message = err.OperationState
	}
	err.Message = cleanARMMessage(err.Code, err.Message)
	return err
}

func dedupeARMErrors(input []ARMError) []ARMError {
	seen := map[string]*ARMError{}
	var addDetail func(parent, child *ARMError)
	addDetail = func(parent, child *ARMError) {
		key := errKey(*child)
		for i := range parent.Details {
			if errKey(parent.Details[i]) == key {
				for j := range child.Details {
					addDetail(&parent.Details[i], &child.Details[j])
				}
				return
			}
		}
		parent.Details = append(parent.Details, *child)
	}
	var clone func(ARMError) *ARMError
	clone = func(err ARMError) *ARMError {
		key := errKey(err)
		if existing, ok := seen[key]; ok {
			for i := range err.Details {
				if child := clone(err.Details[i]); child != nil {
					addDetail(existing, child)
				}
			}
			return nil
		}
		copyErr := err
		copyErr.Details = nil
		node := &copyErr
		seen[key] = node
		for i := range err.Details {
			if child := clone(err.Details[i]); child != nil {
				addDetail(node, child)
			}
		}
		return node
	}
	output := make([]ARMError, 0, len(input))
	for _, err := range input {
		if node := clone(err); node != nil {
			output = append(output, *node)
		}
	}
	return output
}
func errKey(err ARMError) string {
	return err.Code + "\x00" + err.Message + "\x00" + err.ResourceType + "\x00" + err.ResourceName + "\x00" + err.Target
}

func hasARMFields(mapping map[string]any) bool {
	_, hasCode := lookup(mapping, "code")
	_, hasMsg := lookup(mapping, "message")
	_, hasDetails := lookup(mapping, "details")
	return hasCode || hasMsg || hasDetails
}

func isOperationOnly(mapping map[string]any) bool {
	_, hasProps := lookup(mapping, "properties")
	_, hasCode := lookup(mapping, "code")
	_, hasMsg := lookup(mapping, "message")
	return hasProps && !hasCode && !hasMsg
}

func hasOperationStatus(mapping map[string]any) bool {
	for _, key := range []string{"statusCode", "provisioningState", "statusMessage", "targetResource", "status"} {
		if _, ok := lookup(mapping, key); ok {
			return true
		}
	}
	return false
}

func lookup(mapping map[string]any, key string) (any, bool) {
	if value, ok := mapping[key]; ok {
		return value, true
	}
	for candidate, value := range mapping {
		if strings.EqualFold(candidate, key) {
			return value, true
		}
	}
	return nil, false
}

func stringField(mapping map[string]any, key string) string {
	value, ok := lookup(mapping, key)
	if !ok {
		return ""
	}
	return stringValue(value)
}

func stringValue(value any) string {
	switch v := value.(type) {
	case string:
		return v
	case json.Number:
		return v.String()
	case fmt.Stringer:
		return v.String()
	default:
		return ""
	}
}

func firstString(mapping map[string]any, keys ...string) string {
	for _, key := range keys {
		if value := stringField(mapping, key); value != "" {
			return value
		}
	}
	if keys[0] == "correlationId" || keys[0] == "deploymentId" {
		// additionalInfo sometimes stores identifiers nested.
		for _, key := range keys {
			if value, ok := lookup(mapping, key); ok {
				if nested, ok := value.(map[string]any); ok {
					if v := firstString(nested, "value", "name", "id"); v != "" {
						return v
					}
				}
			}
		}
	}
	return ""
}

func intField(mapping map[string]any, key string) int {
	value, ok := lookup(mapping, key)
	if !ok {
		return 0
	}
	switch v := value.(type) {
	case json.Number:
		n, _ := v.Int64()
		return int(n)
	case float64:
		return int(v)
	case string:
		n, _ := strconv.Atoi(strings.TrimSpace(v))
		return n
	default:
		return 0
	}
}

func sanitizedFallbackLines(raw string) []string {
	text := strings.TrimSpace(log.Redact(raw))
	if text == "" {
		return nil
	}
	text = strings.TrimPrefix(text, "ERROR:")
	var lines []string
	for _, line := range strings.Split(text, "\n") {
		line = strings.TrimSpace(line)
		if line == "" || strings.HasPrefix(line, "WARNING:") {
			continue
		}
		lines = append(lines, line)
	}
	if len(lines) > 20 {
		lines = lines[len(lines)-20:]
	}
	return lines
}
