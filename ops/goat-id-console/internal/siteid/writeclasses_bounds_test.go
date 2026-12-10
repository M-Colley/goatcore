package siteid

import "testing"

// Classes 1 and 5 are the ends of the range and are real classes; 0 and 6 are not.
func TestWriteClassesRangeEnds(t *testing.T) {
	w := OpenClasses(0, ClassNewRows, ClassDerivedState, 6)
	for c, want := range map[int]bool{0: false, ClassNewRows: true, 2: false, ClassDerivedState: true, 6: false} {
		if got := w.Open(c); got != want {
			t.Errorf("OpenClasses(0,1,5,6).Open(%d) = %v, want %v", c, got, want)
		}
	}
	if got := w.String(); got != "1,5" {
		t.Errorf("String() = %q, want 1,5", got)
	}
	all := OpenClasses(1, 2, 3, 4, 5)
	if all.Open(0) || all.Open(6) || all.Open(-1) {
		t.Error("a class outside 1 to 5 reads as open")
	}
}
