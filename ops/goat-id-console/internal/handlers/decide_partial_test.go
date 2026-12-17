package handlers

import (
	"bytes"
	"context"
	"html"
	"log/slog"
	"net/http"
	"net/url"
	"strings"
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/onboardstore"
)

// A decision that stops after part of it was recorded says what is recorded
// and what is still open, in the browser and on the machine realm alike. The
// cause goes to the log only.

const storeFault = "synthetic-store-fault"

// onProposalWrite runs body in Postgres before each update of onboard_proposals
// that matches when. raiseFault as body refuses the update.
func onProposalWrite(t *testing.T, s *Server, when, body string) {
	t.Helper()
	onWrite(t, s, "onboard_proposals", when, body)
}

func onWrite(t *testing.T, s *Server, table, when, body string) {
	t.Helper()
	for _, q := range []string{
		`CREATE FUNCTION partial_test_fault() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN ` + body + ` RETURN NEW; END $$`,
		`CREATE TRIGGER partial_test_fault BEFORE UPDATE ON ` + table + ` FOR EACH ROW WHEN (` + when + `) EXECUTE FUNCTION partial_test_fault()`,
	} {
		if _, err := s.Onboard.DB().Exec(q); err != nil {
			t.Fatalf("%s: %v", q, err)
		}
	}
}

// endSessionAtCommit ends the session that moves a proposal to status, at its
// commit: an earlier fault would be a write the database surely rolled back.
func endSessionAtCommit(t *testing.T, s *Server, status string) {
	t.Helper()
	for _, q := range []string{
		`CREATE FUNCTION partial_test_commit() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN PERFORM pg_terminate_backend(pg_backend_pid()); RETURN NULL; END $$`,
		`CREATE CONSTRAINT TRIGGER partial_test_commit AFTER UPDATE ON onboard_proposals DEFERRABLE INITIALLY DEFERRED
		 FOR EACH ROW WHEN (NEW.status = '` + status + `') EXECUTE FUNCTION partial_test_commit()`,
	} {
		if _, err := s.Onboard.DB().Exec(q); err != nil {
			t.Fatalf("%s: %v", q, err)
		}
	}
}

const raiseFault = `RAISE EXCEPTION '` + storeFault + `';`

func captureLog(t *testing.T) *bytes.Buffer {
	t.Helper()
	var buf bytes.Buffer
	prev := slog.Default()
	slog.SetDefault(slog.New(slog.NewJSONHandler(&buf, nil)))
	t.Cleanup(func() { slog.SetDefault(prev) })
	return &buf
}

// decideDoors are the two ways to record one decision.
var decideDoors = map[string]func(t *testing.T, s *Server, id, action string) (int, string){
	"page": func(t *testing.T, s *Server, id, action string) (int, string) {
		rec := webForm(t, s, "/onboarding/"+id+"/"+action, url.Values{})
		return rec.Code, html.UnescapeString(rec.Body.String())
	},
	"api": func(t *testing.T, s *Server, id, action string) (int, string) {
		got := postMachine(t, s.Routes(), "/api/onboard/proposals/"+id+"/"+action, map[string]any{})
		return got.code, strings.NewReplacer(`\u003c`, "<", `\u003e`, ">").Replace(got.body)
	},
}

func assertPartial(t *testing.T, code int, body string, wantCode int, want ...string) {
	t.Helper()
	if code != wantCode {
		t.Errorf("status = %d, want %d: %s", code, wantCode, body)
	}
	for _, w := range want {
		if !strings.Contains(body, w) {
			t.Errorf("answer lacks %q: %s", w, body)
		}
	}
	if strings.Contains(body, storeFault) {
		t.Errorf("the cause reached the answer: %s", body)
	}
}

func TestDecidePartial_OffboardWithOpenKeys(t *testing.T) {
	for door, decide := range decideDoors {
		t.Run(door, func(t *testing.T) {
			f := newOpKeyFixture(t, onboardstore.ProposalOnboarded)
			f.s.Cfg.DevBypassAuth = true
			// The page refuses to mark a person whose login still works.
			f.s.Kratos["tenant"], _ = fakeKratosMulti(t,
				fakeIdent{id: "id-alice", email: "alice@example.test", name: "Alice", state: "inactive"})
			f.s.Cfg.OnboardOperatorAPIKeys["runner-key"] = siteRunnerHandle
			ps, err := f.s.Onboard.ListProposalsFiltered(context.Background(), "", "alice@example.test")
			if err != nil || len(ps) != 1 {
				t.Fatalf("proposal lookup: %v %d", err, len(ps))
			}
			onWrite(t, f.s, "operator_keys", "NEW.status = 'revoked'", raiseFault)
			logs := captureLog(t)
			code, body := decide(t, f.s, ps[0].ID, "offboard")
			assertPartial(t, code, body, http.StatusInternalServerError,
				"This person is recorded as offboarded, but their operator keys could not all be revoked. Any remaining key may still work.",
				"/onboarding/operator-keys", "goat admin operator-key revoke <id>", "offboard_keys_open")
			if !strings.Contains(logs.String(), storeFault) {
				t.Errorf("the cause is not in the log: %s", logs)
			}
			p, err := f.s.Onboard.GetProposal(context.Background(), ps[0].ID)
			if err != nil || p.Status != onboardstore.ProposalOffboarded {
				t.Errorf("proposal = %+v, %v; want offboarded", p, err)
			}
		})
	}
}

func TestDecidePartial_Approve(t *testing.T) {
	const (
		relationshipWrite = `NEW.manifest_json LIKE '%"relationship"%' AND OLD.manifest_json NOT LIKE '%"relationship"%'`
		draftSaved        = "The completed request was saved. This approval was not recorded and gave no access."
		relationshipSaved = "The relationship was saved. This approval was not recorded and gave no access."
		bothSaved         = "The completed request and the relationship were saved. This approval was not recorded and gave no access."
		reviewFirst       = "Open the request in the onboarding queue and check its current state before approving it again."
	)
	registered := func(t *testing.T, s *Server) string {
		registerOrg(t, s, "org142x", "commercial", "national", "ISL")
		return seedGateProposal(t, s, "org142x", "commercial")
	}
	for _, tc := range []struct {
		name   string
		seed   func(t *testing.T, s *Server) string
		status int
		want   []string
		logged string // in the log and not in the answer; "" when the refusal is the operator's to fix
	}{
		{"relationship write", func(t *testing.T, s *Server) string {
			onProposalWrite(t, s, relationshipWrite, raiseFault)
			return registered(t, s)
		}, http.StatusInternalServerError, []string{draftSaved, reviewFirst}, storeFault},
		{"reload", func(t *testing.T, s *Server) string {
			if _, err := s.Onboard.DB().Exec(`ALTER TABLE onboard_proposals ALTER COLUMN note DROP NOT NULL`); err != nil {
				t.Fatal(err)
			}
			onProposalWrite(t, s, relationshipWrite, `NEW.note := NULL;`)
			return registered(t, s)
		}, http.StatusInternalServerError, []string{bothSaved, reviewFirst}, "converting NULL to string"},
		{"organization not registered", func(t *testing.T, s *Server) string {
			s.Cfg.RequireRegisteredOrg = true
			return seedGateProposal(t, s, "org142x", "commercial")
		}, http.StatusConflict, []string{bothSaved, "is not a registered organisation"}, ""},
		{"organization not attached", func(t *testing.T, s *Server) string {
			id := registered(t, s)
			if _, err := s.Onboard.DB().Exec(`UPDATE onboard_proposals SET org_source = $1 WHERE id = $2`, onboardstore.OrgSourceTyped, id); err != nil {
				t.Fatal(err)
			}
			return id
		}, http.StatusConflict, []string{bothSaved, "attach the proposal to it"}, ""},
		{"org registry not readable", func(t *testing.T, s *Server) string {
			id := registered(t, s)
			if _, err := s.Onboard.DB().Exec(`UPDATE onboard_proposals SET org_source = $1 WHERE id = $2`, onboardstore.OrgSourceTyped, id); err != nil {
				t.Fatal(err)
			}
			if err := s.Orgs.Close(); err != nil {
				t.Fatal(err)
			}
			return id
		}, http.StatusServiceUnavailable, []string{bothSaved, "The org registry could not be read"}, "sql: database is closed"},
		{"lint", func(t *testing.T, s *Server) string {
			onProposalWrite(t, s, relationshipWrite, `NEW.manifest_json := '{}';`)
			return registered(t, s)
		}, http.StatusBadRequest, []string{bothSaved, "no longer passes the onboard lint gate"}, ""},
		{"approval write", func(t *testing.T, s *Server) string {
			onProposalWrite(t, s, `NEW.status = 'approved'`, raiseFault)
			return registered(t, s)
		}, http.StatusInternalServerError, []string{bothSaved, reviewFirst}, storeFault},
		{"approval write, complete request", func(t *testing.T, s *Server) string {
			id := registered(t, s)
			if done, left, err := s.CompleteDrafts(context.Background()); err != nil || done != 1 || left != 0 {
				t.Fatalf("complete drafts: %d %d %v", done, left, err)
			}
			onProposalWrite(t, s, `NEW.status = 'approved'`, raiseFault)
			return id
		}, http.StatusInternalServerError, []string{relationshipSaved, reviewFirst}, storeFault},
	} {
		for door, decide := range decideDoors {
			t.Run(tc.name+"/"+door, func(t *testing.T) {
				s := newOnboardTestServer(t)
				withOrgs(t, s, true)
				id := tc.seed(t, s)
				logs := captureLog(t)
				code, body := decide(t, s, id, "approve")
				assertPartial(t, code, body, tc.status, append(tc.want, "approval_not_recorded")...)
				if !strings.Contains(logs.String(), tc.logged) {
					t.Errorf("the log lacks %q: %s", tc.logged, logs)
				}
				var status string
				if err := s.Onboard.DB().Get(&status, `SELECT status FROM onboard_proposals WHERE id = $1`, id); err != nil || status != onboardstore.ProposalSponsorApproved {
					t.Errorf("status = %q, %v; want still at the admin gate", status, err)
				}
			})
		}
	}
}

func TestDecidePartial_SponsorApprove(t *testing.T) {
	for door, decide := range decideDoors {
		t.Run(door, func(t *testing.T) {
			s := newOnboardTestServer(t)
			id := storeDraft(t, s, onboardstore.Prebound{Tier: "developer", Org: "org142x", Sector: "commercial"},
				map[string]any{"name": "Test Enrollee", "email": "enrollee@org142x.test"})
			onProposalWrite(t, s, `NEW.status = 'sponsor_approved'`, raiseFault)
			logs := captureLog(t)
			code, body := decide(t, s, id, "sponsor-approve")
			assertPartial(t, code, body, http.StatusInternalServerError,
				"The completed request was saved. This sponsor approval was not recorded.", "sponsor_approval_not_recorded")
			if !strings.Contains(logs.String(), storeFault) {
				t.Errorf("the cause is not in the log: %s", logs)
			}
			p, err := s.Onboard.GetProposal(context.Background(), id)
			if err != nil || p.Status != onboardstore.ProposalProposed || !p.Complete {
				t.Errorf("proposal = %+v, %v; want complete and still proposed", p, err)
			}
		})
	}
}

// An approval whose reply the database never sent may be recorded or not. The
// answer says so, and names what was saved before it.
func TestDecidePartial_UnconfirmedApproval(t *testing.T) {
	const unknown = "The console could not confirm whether this approval was recorded."
	sponsorDraft := func(t *testing.T, s *Server) string {
		return storeDraft(t, s, onboardstore.Prebound{Tier: "developer", Org: "org142x", Sector: "commercial"},
			map[string]any{"name": "Test Enrollee", "email": "enrollee@org142x.test"})
	}
	for _, tc := range []struct {
		name, action, status string
		seed                 func(t *testing.T, s *Server) string
		want                 string
	}{
		{"admin", "approve", onboardstore.ProposalApproved, func(t *testing.T, s *Server) string {
			withOrgs(t, s, true)
			registerOrg(t, s, "org142x", "commercial", "national", "ISL")
			return seedGateProposal(t, s, "org142x", "commercial")
		}, "The completed request and the relationship were saved. " + unknown},
		{"sponsor", "sponsor-approve", onboardstore.ProposalSponsorApproved, sponsorDraft,
			"The completed request was saved. " + unknown},
		{"sponsor, complete request", "sponsor-approve", onboardstore.ProposalSponsorApproved, func(t *testing.T, s *Server) string {
			id := sponsorDraft(t, s)
			if done, left, err := s.CompleteDrafts(context.Background()); err != nil || done != 1 || left != 0 {
				t.Fatalf("complete drafts: %d %d %v", done, left, err)
			}
			return id
		}, unknown},
	} {
		for door, decide := range decideDoors {
			t.Run(tc.name+"/"+door, func(t *testing.T) {
				s := newOnboardTestServer(t)
				id := tc.seed(t, s)
				endSessionAtCommit(t, s, tc.status)
				logs := captureLog(t)
				code, body := decide(t, s, id, tc.action)
				assertPartial(t, code, body, http.StatusInternalServerError, tc.want, "approval_unconfirmed",
					"check its current state. Approve it again only if it still waits for this approval.")
				if strings.Contains(body, "not recorded") || tc.want == unknown && strings.Contains(body, "saved") {
					t.Errorf("the answer claims more than the console knows: %s", body)
				}
				if !strings.Contains(logs.String(), "57P01") {
					t.Errorf("the log lacks the cause: %s", logs)
				}
			})
		}
	}
}

// With nothing recorded the answer stays the plain one, and the log has the
// cause.
func TestDecide_NothingRecordedKeepsThePlainAnswer(t *testing.T) {
	for _, tc := range []struct{ name, action, when string }{
		{"reject write", "reject", `NEW.status = 'rejected'`},
		{"draft completion", "approve", `NEW.complete <> OLD.complete`},
	} {
		for door, decide := range decideDoors {
			t.Run(tc.name+"/"+door, func(t *testing.T) {
				s := newOnboardTestServer(t)
				id := seedGateProposal(t, s, "org142x", "commercial")
				onProposalWrite(t, s, tc.when, raiseFault)
				logs := captureLog(t)
				code, body := decide(t, s, id, tc.action)
				assertPartial(t, code, body, http.StatusInternalServerError,
					"The console could not complete this decision.", "decide_error")
				if l := logs.String(); !strings.Contains(l, storeFault) || !strings.Contains(l, id) {
					t.Errorf("the log lacks the cause or the request's id: %s", l)
				}
			})
		}
	}
}
