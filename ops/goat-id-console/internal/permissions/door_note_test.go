package permissions

import "testing"

func TestDoorNoteNamesAnUnknownDoorValue(t *testing.T) {
	got := Service{Door: "side-gate"}.DoorNote()
	want := "Unknown door value side-gate — treat the column as unverified."
	if got != want {
		t.Fatalf("DoorNote() = %q, want %q", got, want)
	}
	if got := (Service{}).DoorNote(); got != "No door declared. Treat the column as unverified." {
		t.Fatalf("DoorNote() with no door = %q", got)
	}
}
