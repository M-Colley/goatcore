package config

import (
	"strings"
	"testing"
	"time"
)

// The peer probation durations come from the environment or flags; zero means
// the registry default, and a malformed value stops the start instead of
// silently taking the default.
func TestPeerProbationDurations(t *testing.T) {
	t.Setenv("PORTAL_PEER_PROBATION_CLOSE_PERIOD", "15m")
	cfg, err := LoadFromFlags([]string{"-peer-probation-cure-window", "72h"})
	if err != nil {
		t.Fatal(err)
	}
	if cfg.PeerProbationClosePeriod != 15*time.Minute || cfg.PeerProbationCureWindow != 72*time.Hour || cfg.PeerProbationReminderInterval != 0 {
		t.Fatalf("durations = %v %v %v", cfg.PeerProbationClosePeriod, cfg.PeerProbationCureWindow, cfg.PeerProbationReminderInterval)
	}
	t.Setenv("PORTAL_PEER_PROBATION_REMINDER_INTERVAL", "two days")
	if _, err := LoadFromFlags(nil); err == nil || !strings.Contains(err.Error(), "PORTAL_PEER_PROBATION_REMINDER_INTERVAL") {
		t.Fatalf("malformed duration: want an error naming the variable, got %v", err)
	}
}
