"""
Whether this site may make an administrator's credential change to a Kratos
identity (ADR 1205 D6): only the site that owns the identity may.

The owner is the identity's metadata_admin.owner_site; none recorded means
the hub. A goatnet that names no hub is a single site, where every change is
made. A new identity (none passed) is owned by the site that creates it, so
it needs no check. The Kratos store refuses an administrator's recovery code
or link at a non-owner too (ops/postgres/spock/hub-authority/kratos.sql); this
check names the owner before the call.

    {{ identity | kratos_owner_refusal(this_site, hub_site) }}

returns "" when the change may be made here, otherwise the reason.
"""


def kratos_owner_refusal(identity, site, hub):
    hub = (hub or "").strip()
    site = (site or "").strip()
    if not hub or not identity:
        return ""
    if not site:
        return ("this goatnet names a hub (" + hub + ") but not this site's own "
                "name: set `site` in its goatnet_ory_site_kratos_admin_host_map entry "
                "to the site's Spock node name (its goatnet_site)")
    md = identity.get("metadata_admin") or {}
    owner = (md.get("owner_site") or "").strip() if isinstance(md, dict) else ""
    owner = owner or hub
    if owner == site:
        return ""
    return ("site " + owner + " owns identity " + str(identity.get("id", "")) +
            "; make this change there (ADR 1205 D6)")


class FilterModule:
    def filters(self):
        return {"kratos_owner_refusal": kratos_owner_refusal}
