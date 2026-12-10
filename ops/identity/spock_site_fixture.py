"""A real Spock site for the tests of hub-only tools (inventory class 5).

SpockSite starts a postgres-spock container whose kratos database is a Spock
node and holds the site's hub record, as ory-narrow-repset installs it: the
table goat_hub_site and the readers goat_hub_name(), goat_local_node() and
goat_node_is_site(), taken at test time from
ops/postgres/spock/hub-authority/kratos.sql. The rest of that file guards
Kratos's own tables, which this database does not have. ory-site-is-hub.sh
reads exactly these, from the container postgres-a; a tool run with env()
finds a docker on its PATH that sends postgres-a to this container (as the
partition harness's ory_pg_path does) and reads this site as a deployed one.

available() is false when docker or the image (GOAT_SPOCK_IMAGE, default
postgres-spock:harness, built by ops/postgres/spock/ci-image.sh) is absent;
the tests skip then.
"""
import os
import shutil
import subprocess
import tempfile
import time
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
KRATOS_SQL = os.path.join(HERE, "..", "postgres", "spock", "hub-authority", "kratos.sql")
IMAGE = os.environ.get("GOAT_SPOCK_IMAGE", "postgres-spock:harness")
HUB_OBJECTS = ("public.goat_hub_site", "goat_hub_name()", "goat_local_node()", "goat_node_is_site(")


def available():
    if not shutil.which("docker"):
        return False
    return subprocess.run(["docker", "image", "inspect", IMAGE], capture_output=True).returncode == 0


def hub_record_sql():
    """The statements of kratos.sql that make the hub record and its readers."""
    out, stmt, in_body = [], [], False
    with open(KRATOS_SQL, encoding="utf-8") as f:
        for line in f:
            if not stmt and (not line.strip() or line.lstrip().startswith("--")):
                continue
            stmt.append(line)
            if line.count("$$") % 2:
                in_body = not in_body
            if not in_body and line.rstrip().endswith(";"):
                text = "".join(stmt)
                head = text.split("\n", 1)[0]
                if head.startswith(("CREATE", "REVOKE")) and any(o in head for o in HUB_OBJECTS):
                    out.append(text)
                stmt = []
    return "".join(out)


class SpockSite:
    """A container whose kratos database is the Spock node `node`."""

    def __init__(self, node):
        self.name = f"hubsite-{uuid.uuid4().hex[:10]}"
        subprocess.run(["docker", "run", "-d", "--name", self.name, "-e", "POSTGRES_PASSWORD=fixture", IMAGE,
                        "postgres", "-c", "config_file=/etc/postgresql/postgresql.conf"],
                       check=True, capture_output=True)
        try:
            self._wait()
            self.psql("postgres", "SELECT 1")
            if self.psql("postgres", "SELECT count(*) FROM pg_database WHERE datname = 'kratos'") == "0":
                self.psql("postgres", "CREATE DATABASE kratos")
            self.psql("kratos", "CREATE EXTENSION IF NOT EXISTS spock")
            self.psql("kratos", f"SELECT spock.node_create('{node}', 'host=localhost dbname=kratos user=postgres')")
            self.psql("kratos", hub_record_sql())
        except BaseException:
            self.close()
            raise

    def _wait(self):
        # The image's entrypoint starts the server once for its init scripts,
        # stops it, then starts it for good: ready twice.
        for _ in range(120):
            logs = subprocess.run(["docker", "logs", self.name], capture_output=True, text=True)
            if (logs.stdout + logs.stderr).count("ready to accept connections") >= 2:
                return
            time.sleep(0.5)
        raise RuntimeError(f"{self.name} did not come up")

    def psql(self, db, sql):
        r = subprocess.run(["docker", "exec", "-i", "-u", "postgres", self.name, "psql", "-d", db,
                            "-v", "ON_ERROR_STOP=1", "-tAq"], input=sql, capture_output=True, text=True)
        if r.returncode:
            raise RuntimeError(f"psql on {self.name}/{db}: {r.stderr.strip()}")
        return r.stdout.strip()

    def set_hub(self, hub):
        """Record hub as the goatnet's hub, as ory-narrow-repset writes goatnet_hub_site."""
        self.psql("kratos", f"DELETE FROM public.goat_hub_site; INSERT INTO public.goat_hub_site (name) VALUES ('{hub}');")

    def env(self):
        """The environment to run a tool in: PATH starts with a docker that
        sends postgres-a to this container and everything else to docker."""
        if not hasattr(self, "_shim"):
            self._shim = tempfile.mkdtemp(prefix="hubsite-path-")
            with open(os.path.join(self._shim, "docker"), "w") as f:
                f.write("#!/usr/bin/env bash\nargs=()\n"
                        f'for a in "$@"; do [[ "$a" == postgres-a ]] && a={self.name}; args+=("$a"); done\n'
                        f'exec {shutil.which("docker")} "${{args[@]}}"\n')
            os.chmod(os.path.join(self._shim, "docker"), 0o700)
        return dict(os.environ, PATH=self._shim + os.pathsep + os.environ.get("PATH", ""))

    def close(self):
        subprocess.run(["docker", "rm", "-f", self.name], capture_output=True)
        if hasattr(self, "_shim"):
            shutil.rmtree(self._shim, ignore_errors=True)
