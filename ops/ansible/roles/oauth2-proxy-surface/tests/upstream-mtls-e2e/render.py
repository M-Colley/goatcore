#!/usr/bin/env python3
"""Render both ends of the admit door's sign-in hop for upstream-mtls-e2e-probe.sh.

Writes <out>/door.env (oauth2-proxy-surface.env.j2 through ansible-playbook, as
the role renders it for the admit door of a service named wiki) and
<out>/door-admit.args (door-admit's command from the door-admit role's
docker-compose.yml.j2, one argument per line). The mode is the goatnet's switch
for both ends, door_admit_mtls: `mtls` or `plain`.

The admit door's sign-in vars are the ones external-service.yml sets for it:
the ID token passed to door-admit, the whole session in the cookie.

Usage: render.py <out dir> mtls|plain <door-admit upstream URL>
Needs: ansible-playbook on PATH, jinja2, pyyaml.
"""
import importlib.util
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ANSIBLE = HERE.parents[3]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def main():
    if len(sys.argv) != 4 or sys.argv[2] not in ("mtls", "plain"):
        sys.exit("usage: render.py <out dir> mtls|plain <door-admit upstream URL>")
    out, mode, upstream = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
    mtls = mode == "mtls"
    o2p = load("o2p_render", ANSIBLE / "tests/oauth2-proxy-upstream-mtls/test_upstream_mtls_render.py")
    door = load("door_admit_render", ANSIBLE / "roles/door-admit/tests/test_render.py")

    env = o2p.render(o2p.ENV, dict(
        o2p.DOOR,
        oauth2_proxy_surface_upstream_mtls=mtls,
        oauth2_proxy_surface_upstream_port="8443" if mtls else "8080",
        oauth2_proxy_surface_pass_id_token=True,
        oauth2_proxy_surface_session_cookie_minimal=False,
    ))
    (out / "door.env").write_text(env)

    services = door.compose(door_admit_mtls=mtls, door_admit_upstream=upstream,
                            spire_trust_domain=o2p.TD)
    args = services["door-admit-wiki"]["command"]
    (out / "door-admit.args").write_text("".join(a + "\n" for a in args))
    for p in ("door.env", "door-admit.args"):
        os.chmod(out / p, 0o644)


if __name__ == "__main__":
    main()
