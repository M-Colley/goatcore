// Package securityadvance grants read access to one configured advance-notice
// repository. It has no policy matcher, tier grants or caller-selected targets.
package securityadvance

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"regexp"
	"strings"
	"time"
)

var loginPattern = regexp.MustCompile(`^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?$`)
var repoPattern = regexp.MustCompile(`^[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_.-]+$`)

// Account is the resolved public GitHub profile, not proof of ownership.
type Account struct {
	ID    int64  `json:"id"`
	Login string `json:"login"`
	Name  string `json:"name"`
	Type  string `json:"type"`
}

// Result distinguishes an invitation from access already held.
type Result struct {
	State        string `json:"state"`
	InvitationID int64  `json:"invitation_id,omitempty"`
}

type githubClient struct {
	token string
	http  *http.Client
}

type Client struct {
	repo string
	githubClient
}

func New(repo, token string, transport http.RoundTripper) (*Client, error) {
	if !repoPattern.MatchString(repo) || strings.Contains(repo, "..") {
		return nil, errors.New("SECURITY_ADVANCE_REPO must name one owner/repository")
	}
	if strings.TrimSpace(token) == "" {
		return nil, errors.New("GITHUB_SECURITY_ADVANCE_TOKEN is required for advance-notice access")
	}
	return &Client{repo: repo, githubClient: newGitHubClient(token, transport)}, nil
}

func newGitHubClient(token string, transport http.RoundTripper) githubClient {
	return githubClient{token: token, http: &http.Client{
		Transport: transport, Timeout: 15 * time.Second,
		CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
	}}
}

func (c *Client) Repo() string { return c.repo }

func (c githubClient) request(ctx context.Context, method, path string, body any) (*http.Response, error) {
	var payload io.Reader
	if body != nil {
		b, err := json.Marshal(body)
		if err != nil {
			return nil, err
		}
		payload = bytes.NewReader(b)
	}
	req, err := http.NewRequestWithContext(ctx, method, "https://api.github.com"+path, payload)
	if err != nil {
		return nil, errors.New("could not prepare GitHub request")
	}
	req.Header.Set("Authorization", "Bearer "+c.token)
	req.Header.Set("Accept", "application/vnd.github+json")
	req.Header.Set("X-GitHub-Api-Version", "2022-11-28")
	if body != nil {
		req.Header.Set("Content-Type", "application/json")
	}
	resp, err := c.http.Do(req)
	if err != nil {
		// Do not return transport errors, response bodies or credentials to a
		// page or audit record. A timeout may have happened after a write.
		return nil, errors.New("GitHub request failed; check the repository before retrying")
	}
	return resp, nil
}

func decodeResponse(resp *http.Response, want int, dst any) error {
	defer resp.Body.Close() //nolint:errcheck // Read-only response cleanup.
	if resp.StatusCode != want {
		return fmt.Errorf("GitHub returned HTTP %d", resp.StatusCode)
	}
	if dst == nil {
		return nil
	}
	if err := json.NewDecoder(io.LimitReader(resp.Body, 1<<20)).Decode(dst); err != nil {
		return errors.New("GitHub returned an unreadable response")
	}
	return nil
}

// NormalizeLogin checks the format of an optional username without calling GitHub.
func NormalizeLogin(login string) (string, error) {
	if strings.TrimSpace(login) == "" {
		return "", nil
	}
	login = strings.TrimPrefix(strings.TrimSpace(login), "@")
	if !loginPattern.MatchString(login) || strings.Contains(login, "--") {
		return "", errors.New("enter a GitHub username using up to 39 letters, numbers, and single hyphens between them")
	}
	return login, nil
}

func (c githubClient) Lookup(ctx context.Context, login string) (Account, error) {
	login, err := NormalizeLogin(login)
	if err != nil {
		return Account{}, err
	}
	if login == "" {
		return Account{}, errors.New("enter a GitHub username to preview the account")
	}
	return c.getAccount(ctx, "/users/"+url.PathEscape(login))
}

func (c githubClient) getAccount(ctx context.Context, path string) (Account, error) {
	resp, err := c.request(ctx, http.MethodGet, path, nil)
	if err != nil {
		return Account{}, err
	}
	if resp.StatusCode == http.StatusNotFound {
		_ = resp.Body.Close()
		return Account{}, errors.New("GitHub account not found")
	}
	var account Account
	if err := decodeResponse(resp, http.StatusOK, &account); err != nil {
		return Account{}, err
	}
	if account.ID <= 0 || account.Type != "User" || !loginPattern.MatchString(account.Login) || strings.Contains(account.Login, "--") {
		return Account{}, errors.New("the GitHub profile is not a personal account")
	}
	return account, nil
}

// Grant accepts a previewed account id and re-resolves it before any write.
// The repository and read permission come exclusively from this client.
func (c *Client) Grant(ctx context.Context, account Account) (Result, error) {
	fresh, err := c.Lookup(ctx, account.Login)
	if err != nil {
		return Result{}, err
	}
	if fresh.ID != account.ID {
		return Result{}, errors.New("the GitHub account changed; preview and verify it again")
	}
	base := "/repos/" + c.repo
	resp, err := c.request(ctx, http.MethodGet, base, nil)
	if err != nil {
		return Result{}, err
	}
	var repo struct {
		FullName string `json:"full_name"`
		Private  bool   `json:"private"`
		Archived bool   `json:"archived"`
		Owner    struct {
			Type string `json:"type"`
		} `json:"owner"`
	}
	if err := decodeResponse(resp, http.StatusOK, &repo); err != nil {
		return Result{}, err
	}
	if !strings.EqualFold(repo.FullName, c.repo) || !repo.Private || repo.Archived || repo.Owner.Type != "Organization" {
		return Result{}, errors.New("the configured advance-notice repository must be a private, active organization repository")
	}
	path := base + "/collaborators/" + url.PathEscape(fresh.Login)
	resp, err = c.request(ctx, http.MethodGet, path+"/permission", nil)
	if err != nil {
		return Result{}, err
	}
	var permission struct {
		Permission string `json:"permission"`
	}
	status := resp.StatusCode
	if status == http.StatusOK {
		if err := decodeResponse(resp, http.StatusOK, &permission); err != nil {
			return Result{}, err
		}
		if permission.Permission != "none" && permission.Permission != "" {
			return Result{State: "already-has-access"}, nil
		}
	} else if err := decodeResponse(resp, http.StatusNotFound, nil); err != nil {
		return Result{}, err
	}
	resp, err = c.request(ctx, http.MethodPut, path, map[string]string{"permission": "pull"})
	if err != nil {
		return Result{State: "unresolved"}, err
	}
	if resp.StatusCode == http.StatusNoContent {
		return Result{State: "active"}, decodeResponse(resp, http.StatusNoContent, nil)
	}
	var invitation struct {
		ID int64 `json:"id"`
	}
	status = resp.StatusCode
	if err := decodeResponse(resp, http.StatusCreated, &invitation); err != nil {
		if status >= 400 && status < 500 && status != http.StatusRequestTimeout && status != http.StatusTooManyRequests {
			return Result{}, err
		}
		return Result{State: "unresolved"}, err
	}
	if invitation.ID <= 0 {
		return Result{State: "unresolved"}, errors.New("GitHub did not return an invitation id; check the repository before retrying")
	}
	return Result{State: "invited", InvitationID: invitation.ID}, nil
}
