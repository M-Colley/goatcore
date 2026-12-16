package handlers

import (
	"slices"
	"time"

	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/kratos"
)

// recoverySubjectFacts is what the console has read about the identity a
// recovery code would be for (docs/design/recovery-code-approval.md §2). A
// fact that could not be read is marked so; it never defaults to the answer
// that lowers the rule.
type recoverySubjectFacts struct {
	// Identity is the subject as Kratos returned it, nil when Kratos did not
	// answer.
	Identity *kratos.Identity
	// PriorMints is the number of recovery_code_mints rows for the subject;
	// MintsRead is false when the store could not be read.
	PriorMints int
	MintsRead  bool
	// NetBirdRole is the person's NetBird user role ("" when they have no
	// NetBird user); NetBirdRead is false when the NetBird API is not
	// configured or did not answer.
	NetBirdRole string
	NetBirdRead bool
	// RebuildApprover is whether the person's handle is on
	// goatnet_rebuild_approvers; OperatorKey whether they hold an operator key.
	// HandleRead is false when the onboarding store could not say.
	RebuildApprover bool
	OperatorKey     bool
	HandleRead      bool
}

// recoverySubjectClass is §2's answer: a first enrolment needs no approval;
// otherwise Privileged says which second person approves.
type recoverySubjectClass struct {
	FirstEnrolment bool
	Privileged     bool
}

// privilegedGroups are phoenix-import.md §4's admin groups.
var privilegedGroups = []string{"PLATFORM-ADMIN", "IAM-ADMIN"}

// classifyRecoverySubject applies docs/design/recovery-code-approval.md §2.
// lifespan is ory_recovery_lifespan.
func classifyRecoverySubject(f recoverySubjectFacts, now time.Time, lifespan time.Duration) recoverySubjectClass {
	id := f.Identity
	// Privileged: any §4 person row the console reads, or any of them unread.
	// A NetBird role other than user or auditor is privileged, so a role the
	// console does not know never lowers the rule.
	privileged := id == nil || !f.NetBirdRead || !f.HandleRead ||
		(f.NetBirdRole != "" && f.NetBirdRole != "user" && f.NetBirdRole != "auditor") ||
		f.RebuildApprover || f.OperatorKey
	if id != nil {
		// Groups absent from the answer, or not an array, are unread; an
		// explicit empty array is read and grants no group.
		if _, ok := id.MetadataPublic["groups"].([]interface{}); !ok {
			privileged = true
		}
		// Credentials absent from the answer are unread: Kratos lists every
		// identity's credential types, the code identifier at least.
		if id.Credentials == nil {
			privileged = true
		}
		for _, g := range id.Groups() {
			if slices.Contains(privilegedGroups, g) {
				privileged = true
			}
		}
	}
	// First enrolment: no credential, no earlier mint, and created within the
	// recovery lifespan; none of the three can be read as true by default.
	first := id != nil && f.MintsRead && f.PriorMints == 0 && !id.HoldsCredential() &&
		!id.CreatedAt.IsZero() && now.Sub(id.CreatedAt) < lifespan
	return recoverySubjectClass{FirstEnrolment: first, Privileged: privileged}
}

// NeedsApproval is ADR 1319 decision 11: a first enrolment needs only the
// sponsor; a re-bind, and any code for a privileged subject, needs a second
// person.
func (c recoverySubjectClass) NeedsApproval() bool { return !c.FirstEnrolment || c.Privileged }
