package acl

import (
	"reflect"
	"strings"
	"testing"
)

func TestWritersListsIngressPutsPerSlotForCertificatesOnly(t *testing.T) {
	conf, err := Render([]byte(base), sources(), []string{"*/**"}, Options{
		HealthKey: "ops/pod/health/p", Reserved: []string{"pod-cn", "fabric-cn"},
	})
	if err != nil {
		t.Fatal(err)
	}
	got, err := Writers(conf)
	if err != nil {
		t.Fatal(err)
	}
	set := func(g ...string) map[string]bool {
		m := map[string]bool{}
		for _, s := range g {
			m[s] = true
		}
		return m
	}
	// Deletes, queries, egress, the health key the pod's own subject writes, and the
	// fabric subject's grants are all left out; a volatile key counts for its slot.
	want := map[string]map[string]bool{
		a: set(a+".g1 ingress put "+a+"/**", a+".g1 ingress put volatile/"+a+"/**", a+".g1 ingress put "+a+"/**/@adv/**"),
		b: set("adapter.g1 ingress put " + b + "/**"),
	}
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("Writers =\n%v\nwant\n%v", got, want)
	}
}

func TestWritersRefusesAnUnreadableConfiguration(t *testing.T) {
	conf, err := Render([]byte(base), sources(), nil, Options{})
	if err != nil {
		t.Fatal(err)
	}
	broken := strings.Replace(string(conf), `"rules":[`, `"rules":`, 1)
	if got, err := Writers([]byte(broken)); err == nil || got != nil {
		t.Fatalf("Writers(unreadable) = %v, %v; want nil and an error", got, err)
	}
}

func TestRenderWithNoReadSetAddsNoReadRules(t *testing.T) {
	conf, err := Render([]byte(base), sources(), nil, Options{})
	if err != nil {
		t.Fatal(err)
	}
	if strings.Contains(string(conf), "carriage-read-") {
		t.Fatalf("read rules rendered with an empty read set:\n%s", conf)
	}
	if !strings.Contains(string(conf), "carriage-src-") {
		t.Fatalf("source rules missing:\n%s", conf)
	}
}
