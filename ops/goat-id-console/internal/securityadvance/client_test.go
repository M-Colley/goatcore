package securityadvance

import (
	"context"
	"encoding/json"
	"io"
	"net/http"
	"strings"
	"testing"
)

type transportFunc func(*http.Request) (*http.Response, error)

func (f transportFunc) RoundTrip(r *http.Request) (*http.Response, error) { return f(r) }

func response(status int, body string) *http.Response {
	return &http.Response{StatusCode: status, Body: io.NopCloser(strings.NewReader(body)), Header: make(http.Header)}
}

func TestExplicitGrantIsRestrictedToOneRepositoryAndReadPermission(t *testing.T) {
	for _, tc := range []struct {
		name, permission, wantState, putBody string
		putStatus, writes                    int
		wantErr                              bool
	}{
		{"invitation", "none", "invited", `{"id":99}`, 201, 1, false},
		{"immediate access", "none", "active", "", 204, 1, false},
		{"existing read access", "read", "already-has-access", "", 0, 0, false},
		{"existing admin preserved", "admin", "already-has-access", "", 0, 0, false},
		{"unreadable creation response", "none", "unresolved", `{"id":`, 201, 1, true},
		{"uncertain gateway response", "none", "unresolved", "", 502, 1, true},
		{"confirmed rejection", "none", "", "", 403, 1, true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			writes := 0
			client, err := New("example-org/advance-notices", "test-credential", transportFunc(func(r *http.Request) (*http.Response, error) {
				if r.URL.Scheme != "https" || r.URL.Host != "api.github.com" || r.Header.Get("Authorization") != "Bearer test-credential" {
					t.Fatalf("unexpected destination or authorization: %s", r.URL.Redacted())
				}
				switch r.Method + " " + r.URL.Path {
				case "GET /users/example-person":
					return response(200, `{"id":42,"login":"example-person","type":"User"}`), nil
				case "GET /repos/example-org/advance-notices":
					return response(200, `{"full_name":"example-org/advance-notices","private":true,"archived":false,"owner":{"type":"Organization"}}`), nil
				case "GET /repos/example-org/advance-notices/collaborators/example-person/permission":
					return response(200, `{"permission":"`+tc.permission+`"}`), nil
				case "PUT /repos/example-org/advance-notices/collaborators/example-person":
					writes++
					var body map[string]string
					if err := json.NewDecoder(r.Body).Decode(&body); err != nil || len(body) != 1 || body["permission"] != "pull" {
						t.Fatalf("grant body: %#v, %v", body, err)
					}
					return response(tc.putStatus, tc.putBody), nil
				default:
					t.Fatalf("unexpected request: %s %s", r.Method, r.URL.Path)
					return nil, nil
				}
			}))
			if err != nil {
				t.Fatal(err)
			}
			result, err := client.Grant(t.Context(), Account{ID: 42, Login: "example-person"})
			if (err != nil) != tc.wantErr || result.State != tc.wantState || writes != tc.writes {
				t.Fatalf("result=%+v err=%v writes=%d", result, err, writes)
			}
			if result.State == "invited" && result.InvitationID != 99 {
				t.Fatalf("invitation id = %d", result.InvitationID)
			}
		})
	}
}

func TestGrantRefusesChangedAccountAndUnsafeRepositoryBeforeWriting(t *testing.T) {
	for _, tc := range []struct{ name, account, repo string }{
		{"changed id", `{"id":43,"login":"example-person","type":"User"}`, `{"full_name":"example-org/advance-notices","private":true}`},
		{"organization account", `{"id":42,"login":"example-person","type":"Organization"}`, "{}"},
		{"public repository", `{"id":42,"login":"example-person","type":"User"}`, `{"full_name":"example-org/advance-notices","private":false,"owner":{"type":"Organization"}}`},
		{"archived repository", `{"id":42,"login":"example-person","type":"User"}`, `{"full_name":"example-org/advance-notices","private":true,"archived":true,"owner":{"type":"Organization"}}`},
		{"different repository", `{"id":42,"login":"example-person","type":"User"}`, `{"full_name":"example-org/different","private":true,"owner":{"type":"Organization"}}`},
		{"personal repository", `{"id":42,"login":"example-person","type":"User"}`, `{"full_name":"example-org/advance-notices","private":true,"owner":{"type":"User"}}`},
	} {
		t.Run(tc.name, func(t *testing.T) {
			client, err := New("example-org/advance-notices", "test-credential", transportFunc(func(r *http.Request) (*http.Response, error) {
				if r.Method != http.MethodGet {
					t.Fatalf("unexpected write: %s", r.Method)
				}
				if strings.HasPrefix(r.URL.Path, "/users/") {
					return response(200, tc.account), nil
				}
				return response(200, tc.repo), nil
			}))
			if err != nil {
				t.Fatal(err)
			}
			if _, err := client.Grant(t.Context(), Account{ID: 42, Login: "example-person"}); err == nil {
				t.Fatal("unsafe grant succeeded")
			}
		})
	}
}

func TestLookupRejectsInvalidUsernamesWithoutNetwork(t *testing.T) {
	client, err := New("example-org/advance-notices", "test-credential", transportFunc(func(*http.Request) (*http.Response, error) {
		t.Fatal("invalid username reached the network")
		return nil, nil
	}))
	if err != nil {
		t.Fatal(err)
	}
	for _, login := range []string{"", "person@example.org", "https://github.com/person", "../admin", "bad--login"} {
		if _, err := client.Lookup(context.Background(), login); err == nil {
			t.Errorf("accepted %q", login)
		}
	}
}

func TestCredentialAndResponseBodiesStayOutOfErrors(t *testing.T) {
	client, err := New("example-org/advance-notices", "test-credential", transportFunc(func(*http.Request) (*http.Response, error) {
		return response(403, `{"message":"test-credential private operational detail"}`), nil
	}))
	if err != nil {
		t.Fatal(err)
	}
	_, err = client.Lookup(t.Context(), "example-person")
	if err == nil || !strings.Contains(err.Error(), "403") || strings.Contains(err.Error(), "test-credential") || strings.Contains(err.Error(), "private operational") {
		t.Fatalf("unsafe error: %v", err)
	}
}
