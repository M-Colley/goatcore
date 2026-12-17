package passwordpolicy

import (
	"strings"
	"testing"
)

func TestPolicy(t *testing.T) {
	for _, c := range []string{"a", "界"} {
		for _, n := range []int{14, 15, 16} {
			if (Check(strings.Repeat(c, n)) == nil) != (n >= 15) {
				t.Fatalf("length %d for %s", n, c)
			}
		}
	}
}
