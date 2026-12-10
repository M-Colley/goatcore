package handlers

import (
	"net/http"
	"net/url"
	"testing"

	"github.com/usareur-af/goatcore/ops/goat-id-console/internal/siteid"
)

// ADR 1205 D6: an administrator's recovery link and second-factor reset for
// a person are made only at the site that owns the identity
// (metadata_admin.owner_site; none recorded = the hub). At any other site the
// console refuses them with 409 not_owner, naming the owner, and Kratos is
// not called.

func ownedBy(rt *tcKratos, id, site string) {
	if site == "" {
		delete(rt.ids[id], "metadata_admin")
		return
	}
	rt.ids[id]["metadata_admin"] = map[string]interface{}{"owner_site": site}
}

func TestIdentityOwner_recoveryLinkOnlyAtOwner(t *testing.T) {
	s, rt := tcServer(t)
	s.Cfg.Site = siteid.Identity{Site: "site_b", Hub: "site_a"}

	ownedBy(rt, tcU, "site_a")
	rec := tcPost(t, s, tcAsIAM, "/users/"+tcU+"/recovery-link?idp=tenant", url.Values{})
	if rec.Code != http.StatusConflict || len(rt.mints) != 0 {
		t.Fatalf("mint at site_b for an identity site_a owns: %d mints=%v, want 409 and none", rec.Code, rt.mints)
	}

	ownedBy(rt, tcU, "")
	rec = tcPost(t, s, tcAsIAM, "/users/"+tcU+"/recovery-link?idp=tenant", url.Values{})
	if rec.Code != http.StatusConflict || len(rt.mints) != 0 {
		t.Fatalf("mint at site_b for an identity with no owner_site (the hub's): %d mints=%v, want 409 and none", rec.Code, rt.mints)
	}

	ownedBy(rt, tcU, "site_b")
	rec = tcPost(t, s, tcAsIAM, "/users/"+tcU+"/recovery-link?idp=tenant", url.Values{})
	if rec.Code != http.StatusOK || len(rt.mints) != 1 {
		t.Fatalf("mint at the owner site_b: %d mints=%v, want 200 and one", rec.Code, rt.mints)
	}
}

func TestIdentityOwner_reset2FAOnlyAtOwner(t *testing.T) {
	s, rt := tcServer(t)
	s.Cfg.Site = siteid.Identity{Site: "site_b", Hub: "site_a"}
	wc, err := siteid.ParseWriteClasses("2")
	if err != nil {
		t.Fatal(err)
	}
	s.Cfg.WriteClasses = wc

	ownedBy(rt, tcU, "site_a")
	rec := tcPost(t, s, tcAsIAM, "/users/"+tcU+"/reset-2fa?idp=tenant", url.Values{})
	if rec.Code != http.StatusConflict {
		t.Fatalf("reset-2fa at site_b for an identity site_a owns: %d, want 409", rec.Code)
	}
	ownedBy(rt, tcU, "site_b")
	rec = tcPost(t, s, tcAsIAM, "/users/"+tcU+"/reset-2fa?idp=tenant", url.Values{})
	if rec.Code == http.StatusConflict {
		t.Fatalf("reset-2fa at the owner site_b was refused as not the owner")
	}
}

func TestIdentityOwner_singleSiteAndHub(t *testing.T) {
	s, rt := tcServer(t)
	ownedBy(rt, tcU, "site_a")
	if rec := tcPost(t, s, tcAsIAM, "/users/"+tcU+"/recovery-link?idp=tenant", url.Values{}); rec.Code != http.StatusOK {
		t.Fatalf("single-site console: %d, want 200", rec.Code)
	}
	s.Cfg.Site = siteid.Identity{Site: "site_a", Hub: "site_a"}
	ownedBy(rt, tcU, "")
	if rec := tcPost(t, s, tcAsIAM, "/users/"+tcU+"/recovery-link?idp=tenant", url.Values{}); rec.Code != http.StatusOK {
		t.Fatalf("hub, identity with no owner_site: %d, want 200", rec.Code)
	}
}
