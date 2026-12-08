// SPDX-License-Identifier: Apache-2.0

package main

import (
	"encoding/base64"
	"encoding/json"
	"fmt"
	"html"
	"net/http"
	"slices"
	"strings"
)

// Rules is the expanded rule document ops/door-admit/expand_rule.py writes at deploy time.
type Rules struct {
	Service  string `json:"service"`
	RuleText string `json:"rule_text"`
	Contact  string `json:"contact"`
	Admit    Admit  `json:"admit"`
}

// Admit lists who may enter: organization ids (already expanded to descendants and
// nations), groups, and e-mail addresses.
type Admit struct {
	AffIDs []string `json:"aff_ids"`
	Groups []string `json:"groups"`
	Emails []string `json:"emails"`
}

// claimsFrom returns the payload of a Bearer JWT, or nil when there is none, it does
// not parse, or it is not a JSON object. The signature is not checked here: the
// listener admits only the door's oauth2-proxy by its SPIFFE ID (ADR 1302 decision 5).
func claimsFrom(auth string) map[string]any {
	if len(auth) < 7 || !strings.EqualFold(auth[:7], "bearer ") {
		return nil
	}
	parts := strings.Split(strings.TrimSpace(auth[7:]), ".")
	if len(parts) != 3 {
		return nil
	}
	// The JWT alphabet is base64url without padding; the standard alphabet and
	// padding are accepted too, as door_admit.py accepted them.
	payload := strings.NewReplacer("-", "+", "_", "/", "=", "").Replace(parts[1])
	raw, err := base64.RawStdEncoding.DecodeString(payload)
	if err != nil {
		return nil
	}
	var claims map[string]any
	if err := json.Unmarshal(raw, &claims); err != nil || claims == nil {
		return nil
	}
	return claims
}

// claimString is a claim's value when it is a string, otherwise "".
func claimString(claims map[string]any, key string) string {
	s, _ := claims[key].(string)
	return s
}

// decide admits the person when their organization, one of their groups, or their
// e-mail address is in the rule. reason says which, or why not.
func decide(claims map[string]any, admit Admit) (bool, string) {
	affID := ""
	if aff, ok := claims["aff"].(map[string]any); ok {
		affID, _ = aff["id"].(string)
	}
	if affID != "" && slices.Contains(admit.AffIDs, affID) {
		return true, "organization " + affID
	}
	var groups []string
	switch g := claims["groups"].(type) {
	case string:
		if g != "" {
			groups = []string{g}
		}
	case []any:
		for _, v := range g {
			if s, ok := v.(string); ok {
				groups = append(groups, s)
			}
		}
	}
	var hits []string
	for _, g := range groups {
		if slices.Contains(admit.Groups, g) {
			hits = append(hits, g)
		}
	}
	if len(hits) > 0 {
		slices.Sort(hits)
		return true, "group " + hits[0]
	}
	if email := strings.ToLower(strings.TrimSpace(claimString(claims, "email"))); email != "" {
		for _, e := range admit.Emails {
			if strings.ToLower(strings.TrimSpace(e)) == email {
				return true, "e-mail allowlist"
			}
		}
	}
	if len(claims) == 0 {
		return false, "no sign-in token reached the door"
	}
	if affID == "" {
		affID = "(none recorded)"
	}
	return false, fmt.Sprintf("organization %s is not admitted", affID)
}

// bodyLength is the request body's length, or a status and text to refuse with.
// Go's HTTP server has already refused a malformed or conflicting Content-Length.
func bodyLength(r *http.Request, limit int64) (int64, int, string) {
	if len(r.TransferEncoding) > 0 {
		return 0, http.StatusLengthRequired, "Transfer-Encoding is not accepted; send Content-Length\n"
	}
	if r.ContentLength > limit {
		return 0, http.StatusRequestEntityTooLarge, "request body too large\n"
	}
	if r.ContentLength < 0 {
		return 0, http.StatusBadRequest, "bad Content-Length\n"
	}
	return r.ContentLength, 0, ""
}

const refusedPage = `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Not admitted</title><style>body{font:15px/1.5 system-ui,sans-serif;margin:0;background:#f6f7f9;color:#16202a}
main{max-width:620px;margin:64px auto;padding:0 16px}h1{font-size:20px}code{background:#e9edf0;padding:1px 5px;border-radius:4px}
@media (prefers-color-scheme:dark){body{background:#0f1418;color:#e6edf3}code{background:#24262b}}</style></head>
<body><main><h1>%s: you are signed in but not admitted</h1>
<p>This page is open to: %s.</p>
<p>You are signed in as <code>%s</code>. Reason: %s.</p>
<p>If you belong to an admitted organization, ask a goatnet administrator to record your organization on your account. %s</p>
</main></body></html>`

// esc escapes text for the refusal page exactly as Python's html.escape does, so the
// page matches door_admit.py's byte for byte: html.EscapeString, with its numeric
// quote references written as html.escape writes them.
func esc(s string) string { return pyQuotes.Replace(html.EscapeString(s)) }

var pyQuotes = strings.NewReplacer("&#39;", "&#x27;", "&#34;", "&quot;")

func refusal(rules Rules, who, reason string) []byte {
	service, rule := rules.Service, rules.RuleText
	if service == "" {
		service = "This service"
	}
	if rule == "" {
		rule = "listed people"
	}
	if who == "" {
		who = "unknown"
	}
	return fmt.Appendf(nil, refusedPage, esc(service), esc(rule), esc(who), esc(reason), esc(rules.Contact))
}
