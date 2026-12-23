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

const defaultFailureReason = "deployment failed"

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
	collector := &rootErrorCollector{seen: map[string]bool{}}
	for _, err := range d.Errors {
		collector.walk(err, nil)
	}
	if len(collector.roots) > 0 {
		return collector.roots
	}
	if len(collector.fallbacks) > 0 {
		return collector.fallbacks
	}
	return fallbackRootErrors(d)
}

type rootErrorCollector struct {
	roots     []RootError
	fallbacks []RootError
	seen      map[string]bool
}

func (c *rootErrorCollector) walk(e ARMError, ancestors []ARMError) {
	if len(e.Details) > 0 {
		next := append(append([]ARMError{}, ancestors...), e)
		c.walkDetails(e, next)
		return
	}
	if strings.TrimSpace(e.Code) == "" && strings.TrimSpace(e.Message) == "" {
		return
	}
	root := toRootError(e, ancestors)
	if failure.IsGenericCode(root.Code) {
		c.add(&c.fallbacks, root)
		return
	}
	c.add(&c.roots, root)
}

func (c *rootErrorCollector) walkDetails(e ARMError, ancestors []ARMError) {
	rootsBefore, fallbacksBefore := len(c.roots), len(c.fallbacks)
	for _, child := range e.Details {
		c.walk(child, ancestors)
	}
	// A non-generic parent whose children only produced generic wrappers is
	// itself the most specific available cause.
	if failure.IsGenericCode(e.Code) || len(c.roots) != rootsBefore || len(c.fallbacks) == fallbacksBefore {
		return
	}
	c.add(&c.roots, toRootError(e, ancestors))
}

func (c *rootErrorCollector) add(dst *[]RootError, root RootError) {
	key := strings.ToLower(root.Code) + "\x00" + root.Message + "\x00" + root.Resource + "\x00" + root.ResourceType
	if c.seen[key] {
		return
	}
	c.seen[key] = true
	*dst = append(*dst, root)
}

func fallbackRootErrors(d *DeploymentDiagnostic) []RootError {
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
	fillServerBusyResource(&root)
	if root.Resource == "" || root.ResourceType == "" {
		fillRootResourceFromTargets(&root, e, ancestors)
	}
	return root
}

func fillServerBusyResource(root *RootError) {
	if root.Resource != "" || !strings.EqualFold(root.Code, "ServerIsBusy") {
		return
	}
	if m := serverNameRE.FindStringSubmatch(root.Message); len(m) == 2 {
		root.Resource = m[1]
	}
}

func fillRootResourceFromTargets(root *RootError, e ARMError, ancestors []ARMError) {
	name, resourceType, fallbackName, fallbackType := resolveTargetResource(targetCandidates(e, ancestors))
	if root.Resource == "" {
		root.Resource = name
	}
	if root.ResourceType == "" {
		root.ResourceType = resourceType
	}
	if root.Resource == "" && fallbackName != "" {
		root.Resource = fallbackName
		if root.ResourceType == "" {
			root.ResourceType = fallbackType
		}
	}
}

func targetCandidates(e ARMError, ancestors []ARMError) []string {
	candidates := []string{e.Target}
	for i := len(ancestors) - 1; i >= 0; i-- {
		candidates = append(candidates, ancestors[i].Target)
	}
	return candidates
}

func resolveTargetResource(candidates []string) (name, resourceType, fallbackName, fallbackType string) {
	for _, target := range candidates {
		candidateName, candidateType := providerResourceFromTarget(target)
		if candidateName == "" {
			continue
		}
		if strings.EqualFold(candidateType, "Microsoft.Resources/deployments") {
			if fallbackName == "" {
				fallbackName, fallbackType = candidateName, candidateType
			}
			continue
		}
		return candidateName, candidateType, fallbackName, fallbackType
	}
	return "", "", fallbackName, fallbackType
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
		return defaultFailureReason
	}
	roots := d.RootErrors()
	if len(roots) == 0 {
		return defaultFailureReason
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
		return defaultFailureReason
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
		appendARMErrorLines(add, err, "")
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

func appendARMErrorLines(add func(string), e ARMError, prefix string) {
	code := e.Code
	if code == "" {
		code = "Error"
	}
	if msg := cleanARMMessage(e.Code, e.Message); msg != "" {
		add(fmt.Sprintf("%s%s: %s", prefix, code, msg))
	} else {
		add(fmt.Sprintf("%s%s", prefix, code))
	}
	for _, line := range armErrorDetailLines(e) {
		add(prefix + line)
	}
	for _, detail := range e.Details {
		appendARMErrorLines(add, detail, prefix+"  ")
	}
}

func armErrorDetailLines(e ARMError) []string {
	var lines []string
	if e.ResourceType != "" {
		lines = append(lines, "Resource type: "+e.ResourceType)
	}
	if e.ResourceName != "" {
		lines = append(lines, "Resource name: "+e.ResourceName)
	}
	if location := armTemplateLocation(e); location != "" {
		lines = append(lines, "Template path: "+location)
	}
	if e.Target != "" {
		lines = append(lines, "Target: "+e.Target)
	}
	if e.CorrelationID != "" {
		lines = append(lines, "Correlation ID: "+e.CorrelationID)
	}
	if e.DeploymentID != "" {
		lines = append(lines, "Deployment ID: "+e.DeploymentID)
	}
	return lines
}

func armTemplateLocation(e ARMError) string {
	if e.Path == "" && e.Line == 0 && e.Column == 0 {
		return ""
	}
	location := e.Path
	if location == "" {
		location = "<template>"
	}
	if e.Line > 0 || e.Column > 0 {
		location += fmt.Sprintf(" (line %d, column %d)", e.Line, e.Column)
	}
	return location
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
	applyPrimaryTemplateContext(diag.Primary())
	return diag
}

func applyPrimaryTemplateContext(primary *ARMError) {
	if primary == nil {
		return
	}
	if primary.Code != "InvalidTemplate" && !strings.Contains(primary.Message, "Deployment template validation failed") {
		return
	}
	applyTemplateMessageContext(primary)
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
	switch typed := value.(type) {
	case map[string]any:
		parseObjectErrorMap(typed, out, depth)
	case []any:
		for _, item := range typed {
			parseObjectErrors(item, out, depth+1)
		}
	}
}

func parseObjectErrorMap(mapping map[string]any, out *[]ARMError, depth int) {
	hadErrorObject := parseErrorMember(mapping, out, depth)
	parsePropertiesMember(mapping, out, depth)
	if hasARMFields(mapping) && !isOperationOnly(mapping) {
		*out = append(*out, parseARMError(mapping, depth))
		return
	}
	if hasOperationStatus(mapping) && !hadErrorObject {
		*out = append(*out, parseOperationError(mapping))
	}
}

func parseErrorMember(mapping map[string]any, out *[]ARMError, depth int) bool {
	nested, ok := lookup(mapping, "error")
	if !ok {
		return false
	}
	switch nested.(type) {
	case map[string]any, []any:
		parseObjectErrors(nested, out, depth+1)
		return true
	default:
		return false
	}
}

func parsePropertiesMember(mapping map[string]any, out *[]ARMError, depth int) {
	props, ok := lookup(mapping, "properties")
	if !ok {
		return
	}
	propMap, ok := props.(map[string]any)
	if !ok {
		return
	}
	if _, hasErr := lookup(propMap, "error"); hasErr {
		parseObjectErrors(props, out, depth+1)
		return
	}
	if hasOperationStatus(propMap) {
		*out = append(*out, parseOperationError(propMap))
	}
}

func parseARMError(mapping map[string]any, depth int) ARMError {
	err := baseARMError(mapping)
	applyTargetResource(&err, mapping)
	applyStatusMessageFallback(&err, mapping)
	applyAdditionalInfoList(&err, mapping)
	appendARMErrorDetails(&err, mapping, depth)
	appendARMInnerErrors(&err, mapping, depth)
	applyOperationStatusFallback(&err, mapping)
	applyCorrelationFallback(&err)
	applyStatusField(&err, mapping)
	applyTemplateMessageContext(&err)
	err.Message = cleanARMMessage(err.Code, err.Message)
	return err
}

func baseARMError(mapping map[string]any) ARMError {
	return ARMError{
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
}

func applyTargetResource(err *ARMError, mapping map[string]any) {
	resource, ok := lookup(mapping, "targetResource")
	if !ok {
		return
	}
	rm, ok := resource.(map[string]any)
	if !ok {
		return
	}
	if value := firstString(rm, "resourceName", "name"); value != "" {
		err.ResourceName = value
	}
	if value := firstString(rm, "resourceType", "type"); value != "" {
		err.ResourceType = value
	}
}

func applyStatusMessageFallback(err *ARMError, mapping map[string]any) {
	if err.Message != "" {
		return
	}
	if value := firstString(mapping, "statusMessage", "statusCode"); value != "" {
		err.Message = value
	}
}

func applyAdditionalInfoList(err *ARMError, mapping map[string]any) {
	infoList, ok := lookup(mapping, "additionalInfo")
	if !ok {
		return
	}
	list, ok := infoList.([]any)
	if !ok {
		return
	}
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
		applyAdditionalInfo(err, ai.Info)
	}
}

func appendARMErrorDetails(err *ARMError, mapping map[string]any, depth int) {
	details, ok := lookup(mapping, "details")
	if !ok || depth >= 16 {
		return
	}
	list, ok := details.([]any)
	if !ok {
		return
	}
	for _, item := range list {
		if dm, ok := item.(map[string]any); ok {
			err.Details = append(err.Details, parseARMError(dm, depth+1))
		}
	}
}

func appendARMInnerErrors(err *ARMError, mapping map[string]any, depth int) {
	if depth >= 16 {
		return
	}
	for _, key := range []string{"innererror", "innerError", "inner_error"} {
		nested, ok := lookup(mapping, key)
		if !ok {
			continue
		}
		err.Details = append(err.Details, parseNestedErrors(nested, depth+1)...)
	}
}

func applyOperationStatusFallback(err *ARMError, mapping map[string]any) {
	if err.Code != "" || err.Message != "" {
		return
	}
	// Operation status entries may carry status/statusCode instead of error.
	err.Code = firstString(mapping, "statusCode", "status", "provisioningState")
	err.Message = firstString(mapping, "message", "statusMessage")
}

func applyCorrelationFallback(err *ARMError) {
	if err.CorrelationID != "" {
		return
	}
	if m := correlationIDRE.FindStringSubmatch(err.Message); len(m) == 2 {
		err.CorrelationID = m[1]
	}
}

func applyStatusField(err *ARMError, mapping map[string]any) {
	status := firstString(mapping, "status", "statusCode")
	if status == "" || strings.EqualFold(status, err.Code) {
		return
	}
	switch strings.ToLower(status) {
	case "failed", "succeeded", "running", "canceled", "cancelled", "pending":
		return
	default:
		err.Status = status
	}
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
	output := make([]ARMError, 0, len(input))
	for _, err := range input {
		if node := dedupeARMError(err, seen); node != nil {
			output = append(output, *node)
		}
	}
	return output
}

func dedupeARMError(err ARMError, seen map[string]*ARMError) *ARMError {
	key := errKey(err)
	if existing, ok := seen[key]; ok {
		mergeARMErrorChildren(existing, err.Details, seen)
		return nil
	}
	copyErr := err
	copyErr.Details = nil
	node := &copyErr
	seen[key] = node
	mergeARMErrorChildren(node, err.Details, seen)
	return node
}

func mergeARMErrorChildren(parent *ARMError, details []ARMError, seen map[string]*ARMError) {
	for i := range details {
		if child := dedupeARMError(details[i], seen); child != nil {
			addARMErrorDetail(parent, child)
		}
	}
}

func addARMErrorDetail(parent, child *ARMError) {
	key := errKey(*child)
	for i := range parent.Details {
		if errKey(parent.Details[i]) != key {
			continue
		}
		for j := range child.Details {
			addARMErrorDetail(&parent.Details[i], &child.Details[j])
		}
		return
	}
	parent.Details = append(parent.Details, *child)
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
	if len(keys) == 0 || (keys[0] != "correlationId" && keys[0] != "deploymentId") {
		return ""
	}
	return nestedIdentifier(mapping, keys)
}

func nestedIdentifier(mapping map[string]any, keys []string) string {
	// additionalInfo sometimes stores identifiers nested.
	for _, key := range keys {
		value, ok := lookup(mapping, key)
		if !ok {
			continue
		}
		nested, ok := value.(map[string]any)
		if !ok {
			continue
		}
		if v := firstString(nested, "value", "name", "id"); v != "" {
			return v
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
