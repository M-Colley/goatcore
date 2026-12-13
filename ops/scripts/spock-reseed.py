#!/usr/bin/env python3
"""spock-reseed: rebuild a Spock member after a slot it needs was invalidated.

One step per call, as `goatbuilder join-node <node> --reseed` runs them
(docs/operations/spock-site-rebuild.md; docs/design/goatbuilder-hardware-measurement.md,
"How long a phone may be off"). The NODE is the member being rebuilt: a joiner
site's Postgres or a phone node. The SITE is its founder, the healthy peer it
is copied from. A PEER is another site the node replicates with. Each side is
reached by a command that runs psql there and reads SQL on stdin, for example

    --node-psql "ssh goat@100.127.0.20 sudo docker exec -i postgres-a psql -U postgres"
    --site-psql "docker exec -i rcph-a psql -U postgres"
    --peer-psql "other-site=ssh goat@100.127.0.30 sudo docker exec -i postgres-a psql -U postgres"

Every site writes (ADR 1165), so the node may hold rows the founder lacks. The
rebuild never drops them silently: it exports them first, and replays them or
hands them back afterwards.

Steps, in order; each refuses with its catalog code and exit 1:

  lost       refused first (GB-682) when a side given applied the hub's
             sever_site for the node and no restore_site after it (ADR 1205
             D4: a severed node comes back by a re-seed from the hub and a
             restore_site, never by this rebuild); the reseed step checks
             the same before it changes anything. Then,
             in every database with a Spock node: a slot at a provider for
             one of the node's subscriptions, or the node's slot for the
             founder's subscription from it, reads wal_status = lost, or is
             gone: absent while its subscription is past initializing, as
             after a lost slot was dropped by hand; refused when none is
             (GB-345), and when the node subscribes to a site
             that is not one of the sides given, or has no subscription from
             the founder (GB-390)
  caught-up  the founder has taken the node's own writes (GB-346), so nothing
             written here is only here; passed with a note when the founder's
             slot on the node is lost or gone, since then it never will and the export
             carries them
  export     with no client but this run connected (GB-389), each table of
             the founder's replication sets is compared with the founder by
             primary key and row digest (a table with no primary key is
             refused, GB-390). A row only the node holds, or holds changed,
             written here after the founder's last applied commit from the
             node (spock.progress) is to be REPLAYED after the copy; any other
             such row is for REVIEW (it came from another site, or the founder
             removed it since). Both go to <journal>.export.json, mode 0600,
             with a digest; the step refuses (GB-388) until run with
             --accept <that digest>
  size       the tables to copy are, in total, at most --size-fraction of the
             node's own slot cap (GB-347): the copy is written as WAL on the
             node, and a copy near its cap invalidates the site's slot there
  reseed     the export is still what was accepted (GB-388 otherwise, and the
             export step is opened again), and no client is connected
             (GB-389). The node's other healthy subscriptions are disabled for
             the copy. Each lost subscription of the node is dropped (which
             drops the lost slot) and created again with the same provider,
             replication sets and forwarded origins and no initial copy; so is
             the founder's subscription from the node, when its slot on the
             node is lost. Then, with the subscription from the founder
             disabled, where the founder and the node both run the change
             journal (ADR 1290; --catch-up copy turns this off), the
             founder's journal is applied here from the node's watermark
             (cj.batch_since there, cj.apply here, a batch at a time, by each
             row's origin commit time), and the copy plan is read after it: a
             table that now holds the founder's rows is not copied. Then
             every table of its replication sets that still differs is truncated here
             in one statement in repair mode (not replicated), copied again
             (spock.sub_resync_table without its own truncate, which cascades
             to the tables that reference the one copied, and those are not
             copied again), and the subscription is enabled. The copy runs as
             the roles the subscription's connection strings name: before the
             truncate, each side makes a copy role that cannot log in and
             holds only what the copy needs, and the role that is not a
             superuser becomes a member of it; a copy role an earlier run of
             this node left is dropped first. A database with a copied table
             that has a trigger firing in replica mode (ENABLE ALWAYS or ENABLE
             REPLICA) when the node's role is not a superuser, or row-level
             security that applies to the copy's role on either side, is
             copied instead as the node's own superuser, in one transaction
             inside the reseed marker, as --copy-as owner does; it is refused
             before the truncate (GB-485) only when the node's psql is not a
             superuser. No role is widened. A database where the node runs the
             platform-admin guard but has no copy marker (public.goat_reseed_copy;
             its hub-authority SQL is older) is refused before anything changes
             in it (GB-603) when the founder is the hub: the guard would strip
             every platform admin the copy carries. Each database is journaled as truncated
             before its truncate; run again after it, the step and the export
             step keep the accepted export (the file beside the journal, when
             a refusal dropped its name), and copies exactly the tables the
             journal records its truncate covered; a copy that run left with
             the subscription from the founder still disabled is resumed: what
             it marked is not truncated again, the rest of those tables is
             marked, and the subscription is enabled. A table the truncate would now also
             empty, after another database was truncated, is accepted on this
             step with the --accept digest it names
  synced     every table of the subscription from the founder reads 'r' in
             spock.local_sync_status and it reads replicating, no slot on the
             node reads lost (GB-348; a missing copy role, and a disabled
             subscription from the founder, is named); the copy
             roles are dropped; the disabled subscriptions are enabled again, and they
             and the founder's re-created subscription from the node read
             replicating
             Where the reseed step applied the founder's journal, it is
             applied once more, for what the founder wrote between the plan
             and the slot the subscription took
  replay     each row to replay is written again here, parents before
             children, each in its own statement; it then replicates to the
             founder. A row already here as exported is counted, not written.
             A row that cannot be written, with the reason, and the rows for
             review go to <journal>.handback.json, mode 0600; the step refuses
             (GB-391) while a row was not written, until run with --accept
             <the hand-back's digest>
  converged  each table holds the same rows on the node and the founder, by
             count and digest (GB-349). A peer whose subscription from the
             node is lost too is named: it is rebuilt next, from the founder

Exit 2 when a side cannot be reached or a statement fails: that is not a
refusal, and the journal records the line without a code.

The detector, `slots`, changes nothing and keeps no journal. For the node, in
every database with a Spock node, it lists each subscription the node holds
(its status, and the wal_status of its slot at the provider, when the provider
is one of the sides given) and each slot the node keeps for a subscriber (its
wal_status and whether it is active, and the subscription it feeds, when the
subscriber is one of the sides given). A slot that reads wal_status = lost (or
conflicting), or a subscription's slot at its provider that is gone while the
subscription is past initializing, can never be read again: the line names it
and what rebuilds it.
It exits 0 when every slot can still recover, and 1 with GB-387 when one
cannot. --site-psql and --peer-psql are optional for it; without them the
node's own slots are still read, and a subscription's slot at its provider
reads 'not read'.

--journal FILE records each step's outcome as JSON, so a stopped run resumes
at the step it stopped at: the subscriptions the lost step found, the
subscriptions the reseed step disabled, and a refusal's code and line. A
journal another version of this helper wrote is refused (exit 2). No
connection string is written to it, to the export or to the hand-back file,
or printed: a provider's is read from the subscription before it is dropped
and held in memory, or, for a run that stopped between the drop and the
create, from the provider's own interface. The export and hand-back files
hold row contents, so they are written mode 0600 beside the journal.

  spock-reseed.py <step> --node-psql CMD --site-psql CMD [--peer-psql NAME=CMD ...]
                  [--journal FILE] [--accept DIGEST] [--wait SECONDS] [--size-fraction F]
  spock-reseed.py slots --node-psql CMD [--site-psql CMD]
                  [--peer-psql NAME=CMD ...] [--json]
  spock-reseed.py --self-test
"""
import argparse
import datetime as dt
import hashlib
import inspect
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import time
import urllib.parse

STEPS = ("lost", "caught-up", "export", "size", "reseed", "synced", "replay", "converged")
SCHEMA = "goatbuilder.spock-reseed/v2"
EXPORT_SCHEMA = "goatbuilder.spock-reseed-export/v1"
HANDBACK_SCHEMA = "goatbuilder.spock-reseed-handback/v1"


class Refused(Exception):
    def __init__(self, code, line):
        super().__init__(f"{code}: {line}")
        self.code, self.line = code, line


def now():
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# A value never enters the SQL text. lit() and ident() leave a marker that
# bind() turns into a psql variable: a \\set line before the SQL and :'name'
# (psql quotes it as a literal, whatever standard_conforming_strings says) or
# :"name" (an identifier) where the value is used.
MARK = re.compile("\x01([LI])([0-9a-f]*)\x02")


def lit(s):
    """A SQL string literal, bound as a psql variable."""
    return "\x01L" + str(s).encode().hex() + "\x02"


def ident(s):
    """A SQL identifier, bound as a psql variable."""
    return "\x01I" + str(s).encode().hex() + "\x02"


def psql_set_value(v):
    """`v` as a single-quoted psql meta-command argument."""
    out = v.replace("\\", "\\\\").replace("'", "''").replace("\n", "\\n").replace("\r", "\\r").replace("\t", "\\t")
    return "'" + out + "'"


def bind(sql):
    """The \\set lines for every marker in `sql`, and `sql` with each marker
    replaced by its variable."""
    names, lines = {}, []

    def var(m):
        value = bytes.fromhex(m.group(2)).decode()
        if value not in names:
            names[value] = f"reseed_v{len(names)}"
            lines.append(f"\\set {names[value]} {psql_set_value(value)}\n")
        return (":'" if m.group(1) == "L" else ':"') + names[value] + ("'" if m.group(1) == "L" else '"')
    body = MARK.sub(var, sql)
    return "".join(lines) + body


def shown(sql):
    """`sql` with each marker shown as the literal or identifier it binds."""
    def show(m):
        value = bytes.fromhex(m.group(2)).decode()
        return "'" + value.replace("'", "''") + "'" if m.group(1) == "L" else qi(value)
    return MARK.sub(show, sql)


def arr(items):
    return "ARRAY[" + ",".join(lit(i) for i in items) + "]::text[]"


def redact(text):
    """psql's error lines without a password: password=..., quoted or not,
    and the password in a URI's userinfo (postgresql://user:password@host)."""
    text = re.sub(r"password\s*=\s*'(?:[^'\\]|\\.)*'", "password=<removed>", text)
    text = re.sub(r"password\s*=\s*\S+", "password=<removed>", text)
    return re.sub(r"(://[^/@\s:]*):[^@\s]*@", r"\1:<removed>@", text)


# A database that postgres does not own belongs to a login: that login sets the
# database's search_path and owns its public schema. Every session in such a
# database starts with this line, so names resolve only from pg_catalog and every
# other name in the SQL carries its schema.
CATALOG_PATH = "SET search_path = pg_catalog, pg_temp;\n"
# Every session starts with these, whoever owns the database: it runs as the
# user it connected as (role none, whatever role setting the database carries),
# a string literal reads a backslash as itself, and the session reads no view or
# foreign table outside the system catalogs.
SESSION = ("SET ROLE NONE;\n"
           "SET standard_conforming_strings = on;\n"
           "SET restrict_nonsystem_relation_kind = 'view, foreign-table';\n")
# restrict_nonsystem_relation_kind exists from Postgres 16.4.
SESSION_FLOOR = 160004

# A read of a table's rows takes the table's lock first, then checks in the same
# transaction that the name still means the plain table first looked up, with the
# same owner, and that each column's type (with a domain's base type, an array's
# element type, a composite type's members and a range's subtype) is defined in
# pg_catalog; otherwise it refuses (GB-499) before reading. Rows are read only as
# pg_catalog.format('%s', ...) or row_to_json, which use the columns' own output
# functions; with every type in pg_catalog no cast is defined by the table's owner.
# The check holds the row of the table's schema in pg_namespace (FOR SHARE), so
# the schema cannot be renamed until the read's transaction ends, and only then
# looks the name up: with the table's own lock held, the name means the checked
# table for every statement after it in that transaction.
READ_CHECK = """CREATE FUNCTION pg_temp.reseed_check(rel text, want oid, owner name) RETURNS void
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $f$
DECLARE r record; bad text; t regclass;
BEGIN
  PERFORM 1 FROM pg_namespace n JOIN pg_class c ON c.relnamespace = n.oid WHERE c.oid = want FOR SHARE OF n;
  t := to_regclass(rel);
  SELECT c.oid, c.relkind::text AS kind, pg_get_userbyid(c.relowner) AS who INTO r FROM pg_class c WHERE c.oid = t;
  IF r.oid IS DISTINCT FROM want OR r.kind IS DISTINCT FROM 'r' OR r.who IS DISTINCT FROM owner THEN
    RAISE EXCEPTION 'GB-499: % is not the plain table owned by % that the rebuild looked up (relkind %, owner %)',
      rel, owner, r.kind, r.who;
  END IF;
  WITH RECURSIVE ty(oid, col) AS (
      SELECT a.atttypid, a.attname::text FROM pg_attribute a WHERE a.attrelid = t AND a.attnum > 0 AND NOT a.attisdropped
    UNION
      SELECT v.x, ty.col FROM ty JOIN pg_type y ON y.oid = ty.oid
      CROSS JOIN LATERAL (SELECT y.typbasetype UNION ALL SELECT y.typelem
                          UNION ALL SELECT g.rngsubtype FROM pg_range g WHERE g.rngtypid = y.oid OR g.rngmultitypid = y.oid
                          UNION ALL SELECT m.atttypid FROM pg_attribute m
                                    WHERE y.typrelid <> 0 AND m.attrelid = y.typrelid AND m.attnum > 0 AND NOT m.attisdropped) v(x)
      WHERE v.x <> 0)
  SELECT string_agg(DISTINCT format('%s (%s)', ty.col, format_type(ty.oid, NULL)), ', ') INTO bad
    FROM ty JOIN pg_type y ON y.oid = ty.oid WHERE y.typnamespace <> 'pg_catalog'::regnamespace;
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'GB-499: % has a column whose type is defined outside pg_catalog: %', t, bad;
  END IF;
END $f$;
"""
# Over the table owner's own connection the check holds no catalog row (the
# owner may not lock one); the read runs with the owner's own rights.
READ_CHECK_OWNER = "".join(line for line in READ_CHECK.splitlines(keepends=True) if "FOR SHARE OF n" not in line)
assert READ_CHECK_OWNER != READ_CHECK


class Side:
    """One Postgres, reached by a command that runs psql and reads SQL on stdin."""

    def __init__(self, name, prefix):
        self.name, self.prefix = name, shlex.split(prefix)
        self.owners = {}
        self.rels = {}
        self.floor_checked = False
        self.settings_checked = set()
        self.users = {}
        self.owner_side = False

    def check_floor(self):
        """The server takes SESSION's options (16.4 or later), else GB-498."""
        if self.floor_checked:
            return
        r = subprocess.run(self.prefix + ["-d", "postgres", "-tAXq"],
                           input="SELECT current_setting('server_version_num') || '|' || current_setting('server_version');",
                           capture_output=True, text=True, timeout=300)
        num, _, ver = r.stdout.strip().partition("|")
        if r.returncode != 0 or not num.isdigit():
            err = redact(" ".join(r.stderr.split()))[-600:]
            raise RuntimeError(f"{self.name}: reading the server version failed: {err or r.returncode}")
        if int(num) < SESSION_FLOOR:
            raise Refused("GB-498", f"the Postgres server at the {self.name} runs version {ver} (server_version_num {num}); "
                                    "the rebuild's sessions start with restrict_nonsystem_relation_kind, which needs 16.4 (160004) or later")
        self.floor_checked = True

    def as_user(self, user):
        """The same server, over `user`'s own connection: the prefix's -U names
        that user instead of postgres."""
        if user == "postgres":
            return self
        p = list(self.prefix)
        idx = [i for i, a in enumerate(p[:-1]) if a in ("-U", "--username") and p[i + 1] == "postgres"]
        if len(idx) != 1:
            raise RuntimeError(f"{self.name}: the connection command must give the user postgres with one -U, so the rebuild can connect as {user} instead")
        p[idx[0] + 1] = user
        if user not in self.users:
            other = Side(f"{self.name} as {user}", "")
            other.prefix, other.floor_checked = p, self.floor_checked
            other.settings_checked, other.owner_side = self.settings_checked, True
            self.users[user] = other
        return self.users[user]

    def rel(self, db, t):
        """(oid, owner) of the table `t` names in `db`, looked up once."""
        if (db, t) not in self.rels:
            rows = self.q(db, f"SELECT c.oid::text, pg_get_userbyid(c.relowner) FROM pg_class c WHERE c.oid = to_regclass({lit(t)});")
            if not rows or len(rows[0]) < 2:
                raise RuntimeError(f"{self.name}: {db} {t}: no such table")
            self.rels[(db, t)] = (rows[0][0], rows[0][1])
        return self.rels[(db, t)]

    def check_settings(self, db):
        """GB-511 when `db` carries a database-wide role or session_authorization
        setting; read in the catalog, once per database."""
        if db in self.settings_checked:
            return
        rows = self._q("postgres", f"""SELECT u.c FROM pg_db_role_setting r CROSS JOIN LATERAL unnest(r.setconfig) AS u(c)
WHERE r.setdatabase = (SELECT d.oid FROM pg_database d WHERE d.datname = {lit(db)})
  AND (r.setrole = 0 OR r.setrole = (SELECT o.oid FROM pg_roles o WHERE o.rolname = session_user))
  AND (u.c LIKE 'role=%' OR u.c LIKE 'session_authorization=%') ORDER BY 1;""")
        found = [r[0] for r in rows if r and r[0]]
        if found:
            resets = "; ".join(f"ALTER DATABASE {qi(db)} RESET {n}" for n in sorted({c.split("=", 1)[0] for c in found}))
            raise Refused("GB-511", f"the database {db} at the {self.name} carries {', '.join(found)}, a role setting "
                                    "(pg_db_role_setting); goatcore never sets one. Check who set it, then, as the bootstrap "
                                    f"role, {resets}, and run again")
        self.settings_checked.add(db)

    def read(self, db, t, sql, prelude="", raw=False):
        """`sql` (reading `t`) in one transaction after `t`'s lock and READ_CHECK.
        With raw, psql's output as it is (the check's own line goes nowhere)."""
        self.check_settings(db)
        oid, owner = self.rel(db, t)
        check = READ_CHECK_OWNER if self.owner_side else READ_CHECK
        return self.q(db, check + prelude + f"""BEGIN;
LOCK TABLE ONLY {t} IN ACCESS SHARE MODE;
SELECT pg_temp.reseed_check({lit(t)}, {lit(oid)}::oid, {lit(owner)}) \\g /dev/null
{sql}
COMMIT;
""", raw=raw)

    def read_copy(self, db, t):
        """`t`'s rows as the lines of COPY's text format (one line per row; COPY
        reads the table alone), read as read() reads."""
        out = self.read(db, t, f"COPY {t} TO STDOUT;", raw=True)
        return out.split("\n")[:-1] if out else []

    def owner_read(self, db, t, sql, prelude=""):
        """read(), over the connection of `t`'s owner: its row expressions run
        as that owner. A table postgres owns is read as postgres."""
        oid, owner = self.rel(db, t)
        side = self.as_user(owner)
        side.rels.setdefault((db, t), (oid, owner))
        return side.read(db, t, sql, prelude)

    def path_line(self, db):
        """CATALOG_PATH for a database postgres does not own, else nothing."""
        if db not in self.owners:
            rows = self._q("postgres", CATALOG_PATH + f"SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname = {lit(db)};")
            self.owners[db] = rows[0][0] if rows and rows[0] else ""
        return "" if self.owners[db] == "postgres" else CATALOG_PATH

    def q(self, db, sql, raw=False):
        return self._q(db, self.path_line(db) + sql, raw=raw)

    def _q(self, db, sql, raw=False):
        self.check_floor()
        # -z separates fields with a zero byte: no argument that a shell on the
        # way (ssh) would split or interpret.
        r = subprocess.run(self.prefix + ["-d", db, "-tAXqz", "-v", "ON_ERROR_STOP=1"],
                           input=bind(SESSION + sql), capture_output=True, text=True, timeout=300)
        if r.returncode != 0:
            # psql's own error, without the SQL (it may carry a connection string).
            # psql's error lines, with any password in them removed.
            err = redact(" ".join(r.stderr.split()))[-600:]
            m = re.search(r"GB-499: (.*?)(?: CONTEXT:|$)", err)
            if m:
                raise Refused("GB-499", f"{db}: {m.group(1)}")
            raise RuntimeError(f"{self.name}: psql in {db} failed: {err or r.returncode}")
        if raw:
            return r.stdout
        return [line.split("\0") for line in r.stdout.splitlines() if line != ""]

    def run(self, db, script):
        """A script that may have statements refused (ON_ERROR_ROLLBACK): its
        error lines, without passwords. A side that cannot be reached is not
        a refused statement: psql's exit 2 raises."""
        self.check_floor()
        r = subprocess.run(self.prefix + ["-d", db, "-tAXq"], input=bind(SESSION + self.path_line(db) + script),
                           capture_output=True, text=True, timeout=600)
        if r.returncode == 2:
            err = redact(" ".join(r.stderr.split()))[-600:]
            raise RuntimeError(f"{self.name}: psql in {db} failed: {err}")
        return [redact(line.strip())
                for line in r.stderr.splitlines() if line.startswith(("ERROR:", "DETAIL:"))]

    def one(self, db, sql):
        rows = self.q(db, sql)
        return rows[0][0] if rows and rows[0] else ""


def local_node(side, db):
    return side.one(db, "SELECT n.node_name FROM spock.local_node l JOIN spock.node n ON n.node_id = l.node_id;")


def spock_dbs(side):
    dbs = [r[0] for r in side.q("postgres", "SELECT datname FROM pg_database WHERE datallowconn AND NOT datistemplate ORDER BY 1;")]
    return [d for d in dbs if side.one(d, "SELECT count(*) FROM pg_extension WHERE extname = 'spock';") == "1"
            and local_node(side, d)]


def subs_from(side, db, origin):
    """The subscriptions on `side` in `db` whose provider is the node `origin`."""
    rows = side.q(db, f"""SELECT s.sub_name, s.sub_slot_name, array_to_string(s.sub_replication_sets, ','),
                                 array_to_string(s.sub_forward_origins, ',')
                          FROM spock.subscription s JOIN spock.node o ON o.node_id = s.sub_origin
                          WHERE o.node_name = {lit(origin)} ORDER BY 1;""")
    return [{"db": db, "sub": r[0], "slot": r[1], "sets": [x for x in r[2].split(",") if x],
             "forward_origins": [x for x in r[3].split(",") if x]} for r in rows]


# A table's name as the rebuild reads it from the catalog: always with its
# schema. regclass::text leaves the schema out when it is on the session's
# search_path, which in a database postgres owns is the default path; the name
# then names nothing under the pg_catalog, pg_temp path READ_CHECK, LOCK and
# COPY run with (GB-499 on every table).
QUALIFIED = ("(SELECT pg_catalog.format('%I.%I', qn.nspname, qc.relname) FROM pg_catalog.pg_class qc "
             "JOIN pg_catalog.pg_namespace qn ON qn.oid = qc.relnamespace WHERE qc.oid = {})")


def name_sql(oid_expr):
    """SQL for the schema-qualified, quoted name of the relation `oid_expr`."""
    return QUALIFIED.format(oid_expr)


def tables_of(side, db, sets):
    return [r[0] for r in side.q(db, f"""SELECT DISTINCT {name_sql('t.set_reloid')}
                                         FROM spock.replication_set_table t
                                         JOIN spock.replication_set r ON r.set_id = t.set_id
                                         JOIN spock.local_node l ON l.node_id = r.set_nodeid
                                         WHERE r.set_name = ANY({arr(sets)}) ORDER BY 1;""")]


class Journal:
    def __init__(self, path):
        self.path = path
        self.doc = {"schema": SCHEMA, "steps": {}}
        if path and os.path.exists(path):
            with open(path) as f:
                self.doc = json.load(f)
            if self.doc.get("schema") != SCHEMA:
                raise RuntimeError(f"{path} was written by another version of this helper ({self.doc.get('schema')}): finish that re-seed with the helper it began with, or move the journal aside to start again at the lost step")

    def get(self, step):
        return self.doc["steps"].get(step, {})

    def put(self, step, **kw):
        self.doc["steps"][step] = {"at": now(), **kw}
        if self.path:
            # Mode 0600, as the export beside it.
            write_private(self.path, self.doc)


# ---- the steps -------------------------------------------------------------

def qi(name):
    """A SQL identifier, quoted."""
    return '"' + name.replace('"', '""') + '"'


def subs_all(side, db):
    """Every subscription on `side` in `db`, with its provider's node name."""
    rows = side.q(db, """SELECT s.sub_name, s.sub_slot_name, array_to_string(s.sub_replication_sets, ','),
                                array_to_string(s.sub_forward_origins, ','), o.node_name, s.sub_enabled::text
                         FROM spock.subscription s JOIN spock.node o ON o.node_id = s.sub_origin ORDER BY 1;""")
    return [{"db": db, "sub": r[0], "slot": r[1], "sets": [x for x in r[2].split(",") if x],
             "forward_origins": [x for x in r[3].split(",") if x], "provider": r[4],
             "enabled": r[5] == "true"} for r in rows]


def sub_status(side, db, sub):
    """The status Spock reports for subscription `sub` on `side`."""
    return side.one(db, f"SELECT status FROM spock.sub_show_status() WHERE subscription_name = {lit(sub)};") or "unknown"


def gone(st, status_of):
    """Whether a subscription's slot can never be read again: it reads lost
    (or conflicting), or it is absent while the subscription is past
    initializing, because it was invalidated and then dropped by hand. A
    subscription still initializing may not have made its slot yet.
    `status_of` gives the subscription's status; it is read only for an
    absent slot."""
    return st == "lost" or (st == "absent" and status_of() != "initializing")


def lost_dbs(j):
    return j.get("lost").get("dbs", [])


def severed_check(node, site, peers, step):
    """Refuse (GB-682) a node the hub has severed and not restored.

    A sever (ADR 1205 D4) disables the subscriptions from the node at the
    hub, and the node comes back only by a re-seed from the hub followed by a
    restore_site; what it wrote while severed is never replayed. The rebuild
    re-creates the founder's subscription from the node and replays the
    node's own rows, which would take the node back with no restore_site and
    replay exactly those writes. So, in each database that holds the hub's
    directives (goat_hub_authorized, hub-authority/netbird.sql), at each side
    given: a sever_site for the node that this side applied, with no
    restore_site applied after it (goat_hub_authorized reads false), refuses
    the step before it changes anything.
    """
    for label, side in [("the founder", site)] + [(n, p) for n, p in peers.items()] + [("the node", node)]:
        for db in spock_dbs(side):
            if not is_true(side.one(db, "SELECT to_regprocedure('public.goat_hub_authorized(text)') IS NOT NULL;")):
                continue
            me = local_node(node, db)
            if not me:
                continue
            if is_true(side.one(db, f"""SELECT EXISTS (SELECT 1 FROM public.goat_hub_directives d
                                                 JOIN public.goat_hub_directive_applied a ON a.id = d.id AND a.verdict = 'applied'
                                                WHERE d.subject = {lit(me)} AND d.kind = 'sever_site')
                                       AND NOT public.goat_hub_authorized({lit(me)});""")):
                raise Refused("GB-682", f"{db}: {label} applied the hub's sever_site for the node {me} and no restore_site after it "
                                        f"(goat_hub_authorized({me}) reads false there): a severed node comes back only by a re-seed "
                                        "from the hub and a restore_site, and its writes while severed are never replayed (ADR 1205 D4); "
                                        f"the {step} step changed nothing")


def step_lost(node, site, peers, j, a):
    severed_check(node, site, peers, "lost")
    dbs = []
    for db in spock_dbs(node):
        s_name = local_node(site, db)
        if not s_name:
            continue
        me = local_node(node, db)
        sides = {s_name: ("the founder", site)}
        for name, p in peers.items():
            n = local_node(p, db)
            if n:
                sides[n] = (name, p)
        founder_sub, lost_in, other_in = None, [], []
        for s in subs_all(node, db):
            prov = s["provider"]
            if prov not in sides:
                raise Refused("GB-390", f"{db}: the node subscribes to {prov} ({s['sub']}), which is not one of the sides given: name the site whose Spock node is {prov} with --peer, so its slot for the node is read")
            st, _ = slot_state(sides[prov][1], s["slot"])
            print(f"lost: {db} {s['sub']} from {prov}: its slot {s['slot']} there reads '{st}'"
                  + (" (gone: dropped after it was lost, or never made)" if st == "absent" else ""))
            s = {**s, "wal_status": st}
            if prov == s_name:
                founder_sub = s
            if gone(st, lambda sub=s["sub"]: sub_status(node, db, sub)):
                lost_in.append(s)
            elif prov != s_name:
                other_in.append(s)
        out_founder, out_peers = None, []
        for n, (name, side) in sides.items():
            for s in subs_from(side, db, me):
                st, _ = slot_state(node, s["slot"])
                print(f"lost: {db} {name}'s subscription {s['sub']} from the node: its slot {s['slot']} on the node reads '{st}'"
                      + (" (gone: dropped after it was lost, or never made)" if st == "absent" else ""))
                if gone(st, lambda side=side, sub=s["sub"]: sub_status(side, db, sub)):
                    if side is site:
                        out_founder = {**s, "subscriber": n}
                    else:
                        out_peers.append({**s, "subscriber": n, "site": name})
        if not lost_in and not out_founder:
            continue
        if founder_sub is None:
            raise Refused("GB-390", f"{db}: the node has no subscription from the founder {s_name}: the rebuild copies the node's tables from the founder, through that subscription")
        dbs.append({"db": db, "node_node": me, "site_node": s_name, "founder_sub": founder_sub,
                    "lost_in": lost_in, "other_in": other_in, "out_founder": out_founder, "out_peers": out_peers})
    # A copy role a reseed left is named here, before anything else is done:
    # the reseed step drops this node's, the synced step drops the one its
    # copy made.
    for label, side in (("node", node), ("founder", site)):
        for c in left_copy_roles(side):
            print("lost: " + copy_role_line(f"the {label}", c))
    # So is a copy marker a reseed left (the platform-admin guard trusts a copy
    # only while one names it), and deleted: in a database this rebuild
    # copies, the marker of its founder subscription stays while that copy is
    # under way, for its synced step to end.
    rebuilt = {d["db"]: d["founder_sub"]["sub"] for d in dbs}
    for db in spock_dbs(node):
        if has_marker(node, db):
            for line in clear_left_markers(node, db, "lost", rebuilt.get(db)):
                print(line)
    if not dbs:
        raise Refused("GB-345", "no slot the site keeps for the node's subscriptions reads wal_status = lost or is gone, and neither does the node's slot for the site's subscription from it: there is nothing to seed again, and copying a healthy node again only costs the copy")
    for d in dbs:
        for o in d["out_peers"]:
            print(f"lost: {d['db']}: {o['site']}'s subscription {o['sub']} from the node is lost too; this rebuild leaves it, and {o['site']} is rebuilt after this one, from the founder")
    return {"dbs": dbs}


def step_caught_up(node, site, peers, j, a):
    for d in lost_dbs(j):
        db = d["db"]
        if d["out_founder"]:
            print(f"caught-up: {db}: the founder's slot on the node ({d['out_founder']['slot']}) is lost or gone, so the founder cannot take the node's writes; the export step finds every row only the node holds")
            continue
        row = site.q(db, f"SELECT status, slot_name FROM spock.sub_show_status() WHERE provider_node = {lit(d['node_node'])};")
        if not row:
            raise Refused("GB-346", f"{db}: the site has no subscription from the node {d['node_node']}, so the node's own writes cannot be shown to have reached it")
        slot = row[0][1]
        target = node.one(db, "SELECT pg_current_wal_lsn();")
        deadline = time.time() + a.wait
        while True:
            status = site.one(db, f"SELECT status FROM spock.sub_show_status() WHERE provider_node = {lit(d['node_node'])};")
            behind = node.one(db, f"SELECT pg_wal_lsn_diff({lit(target)}::pg_lsn, confirmed_flush_lsn)::bigint FROM pg_replication_slots WHERE slot_name = {lit(slot)};")
            if status == "replicating" and behind != "" and int(behind) <= 0:
                break
            if time.time() > deadline:
                raise Refused("GB-346", f"{db}: the site's subscription from the node reads '{status}' and its slot on the node is {behind or 'unknown'} bytes behind the node's WAL position {target} after {a.wait}s: the node's own writes have not all reached the site, and the truncate would lose them")
            time.sleep(2)
        print(f"caught-up: {db}: the site's subscription from the node reads replicating and has confirmed {target}")
    return {}


def quiet(node, dbs):
    """Refuse while a client other than this run is connected to a database
    the rebuild truncates: a write it makes after the export would be lost."""
    rows = node.q("postgres", f"""SELECT datname, coalesce(usename, ''), coalesce(nullif(application_name, ''), '(no application name)'),
                                         coalesce(client_addr::text, 'local'), count(*)
                                  FROM pg_stat_activity
                                  WHERE backend_type = 'client backend' AND pid <> pg_backend_pid() AND datname = ANY({arr(dbs)})
                                  GROUP BY 1, 2, 3, 4 ORDER BY 1, 2, 3, 4;""")
    if rows:
        who = "; ".join(f"{r[0]}: {r[1]} {r[2]} from {r[3]} ({r[4]})" for r in rows)
        raise Refused("GB-389", f"clients are connected to the databases the rebuild truncates, and a write they make after the export would be lost: {who}")


def pk_cols(side, db, t):
    return [r[0] for r in side.q(db, f"""SELECT a.attname FROM pg_index i
                                         JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = ANY(i.indkey)
                                         WHERE i.indrelid = {lit(t)}::regclass AND i.indisprimary
                                         ORDER BY array_position(i.indkey::int2[], a.attnum);""")]


# The commit timestamp and origin of a row's last write. Spock records the
# origin node's id as the origin of a change it applies; 0 is a write made
# here. A transaction whose commit timestamp is no longer kept reads NULL.
CTS = """CREATE FUNCTION pg_temp.cts(x xid, OUT ts timestamptz, OUT roident oid) LANGUAGE plpgsql AS $f$
BEGIN SELECT c.timestamp, c.roident INTO ts, roident FROM pg_xact_commit_timestamp_origin(x) c;
EXCEPTION WHEN OTHERS THEN ts := NULL; roident := NULL; END $f$;
"""


def fk_edges(side, db):
    """Every foreign key in the database, as (referencing, referenced) tables."""
    return [(r[0], r[1]) for r in side.q(db, f"""SELECT {name_sql('conrelid')}, {name_sql('confrelid')}
                                               FROM pg_constraint WHERE contype = 'f' AND conrelid <> confrelid;""")]


def referrers(edges, start):
    """The tables in `start`, and every table whose foreign keys reach one of them."""
    out, changed = set(start), True
    while changed:
        changed = False
        for child, parent in edges:
            if parent in out and child not in out:
                out.add(child)
                changed = True
    return out


def plan_copy(node, site, d):
    """Which tables the copy takes. A table that already holds the same rows as
    the founder is left alone. A table that differs is copied again, and so is
    every replicated table whose foreign keys reach it, since its truncate
    cascades to them. A table that is not replicated and whose foreign keys
    reach one copied is emptied by that cascade and not copied: it is named,
    with its row count, so the operator accepts it first."""
    db = d["db"]
    tables = tables_of(node, db, d["founder_sub"]["sets"])
    differ = [t for t in tables if digest(node, db, t) != digest(site, db, t)]
    reach = referrers(fk_edges(node, db), differ)
    copy = sorted(t for t in reach if t in tables)
    emptied = {t: int(count_rows(node, db, t)) for t in sorted(reach - set(tables))}
    return {"copy": copy, "emptied": emptied, "same": sorted(set(tables) - set(copy))}


def classify(node, site, d):
    """The rows of each table of the founder's replication sets that only the
    node holds, or holds with other contents, against the founder, with each
    row's origin and whether it was written after the founder's last applied
    commit from the node (the sync point)."""
    db = d["db"]
    sync = site.one(db, f"""SELECT p.remote_commit_ts FROM spock.progress p
                            JOIN spock.node n ON n.node_id = p.remote_node_id
                            JOIN spock.local_node l ON l.node_id = p.node_id
                            WHERE n.node_name = {lit(d['node_node'])};""")
    origins = {r[0]: r[1] for r in node.q(db, "SELECT node_id::text, node_name FROM spock.node;")}
    newer = f"(c.ts > {lit(sync)}::timestamptz)" if sync else "true"
    out = {"sync_point": sync or None, "site_only": {}, "replaced": {}, "added": {}}
    for t in tables_of(node, db, d["founder_sub"]["sets"]):
        cols = pk_cols(node, db, t)
        if not cols:
            raise Refused("GB-390", f"{db} {t} has no primary key: the rebuild cannot tell which of its rows only the node holds, so it does not truncate it")
        key = row_key(cols)
        mine = {r[0]: r[1:] for r in node.owner_read(db, t, f"""SELECT {key}, {ROW_MD5}, coalesce(c.roident::text, ''),
                                                                coalesce({newer}, false)::text
                                                         FROM ONLY {t} x LEFT JOIN LATERAL pg_temp.cts(x.xmin) c ON true;""",
                                                    prelude=CTS)}
        theirs = {r[0]: r[1] for r in site.owner_read(db, t, f"SELECT {key}, {ROW_MD5} FROM ONLY {t} x;")}
        replay, review, replaced = [], [], []
        for k in sorted(mine):
            md5, ro, new = mine[k]
            local, new = ro == "0", new == "true"
            origin = "this node" if local else (origins.get(ro) or (f"origin {ro}" if ro else "an unknown origin"))
            if k not in theirs:
                if local and new:
                    replay.append({"key": k, "md5": md5})
                elif local:
                    review.append({"key": k, "md5": md5, "reason": "written here before the founder's last applied commit from this node, and absent at the founder: removed there since, or never applied there"})
                else:
                    review.append({"key": k, "md5": md5, "reason": f"came from {origin}, and absent at the founder"})
            elif theirs[k] != md5:
                if local and new:
                    review.append({"key": k, "md5": md5, "reason": "changed here after the founder's last applied commit from this node; the founder's version replaces it"})
                else:
                    replaced.append(k)
        added = sorted(k for k in theirs if k not in mine)
        keep = replay + review
        if keep:
            rows = {r[0]: json.loads(r[1]) for r in node.owner_read(db, t, f"SELECT {key}, row_to_json(x)::text FROM ONLY {t} x WHERE {key} = ANY({arr([r['key'] for r in keep])});")}
            for r in keep:
                r["row"] = rows.get(r["key"])
            out["site_only"][t] = {"key": cols, "replay": replay, "review": review}
        if replaced:
            out["replaced"][t] = replaced
        if added:
            out["added"][t] = {"count": len(added), "keys": added}
        print(f"export: {db} {t}: {len(replay)} to replay, {len(review)} for review, {len(replaced)} replaced by the founder's version, {len(added)} the copy adds")
    out["plan"] = plan_copy(node, site, d)
    pl = out["plan"]
    print(f"export: {db}: the copy takes {', '.join(pl['copy']) or 'no table'}; left alone, already the same as the founder's: {', '.join(pl['same']) or 'none'}")
    for t, n in pl["emptied"].items():
        print(f"export: {db}: {t} is not replicated and references a table the copy truncates: its {n} rows are emptied here and not copied")
    return out


def sha(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def rows_digest(exported):
    """sha256 of the rows only the node holds, every database. It leaves out
    the founder's own rows, which change as the founder takes writes."""
    return sha({db: e["site_only"] for db, e in sorted(exported.items()) if e["site_only"]})


def emptied_names(exported):
    """The tables that are not replicated and that the truncate empties, those
    holding rows: emptying an empty one loses nothing."""
    out = {}
    for db, e in sorted(exported.items()):
        names = sorted(t for t, n in e.get("plan", {}).get("emptied", {}).items() if n)
        if names:
            out[db] = names
    return out


def accept_digest(exported):
    """What the operator accepts: the rows only the node holds, and the names
    of the tables that are not replicated and that the truncate empties."""
    return sha({"rows": rows_digest(exported), "emptied": emptied_names(exported)})


def write_private(path, doc):
    # A new file of its own, mode 0600 (mkstemp), never one already there.
    # Flushed to disk before it replaces the old one, and the directory after:
    # the reseed step's truncate commits durably, so its journal entry must too.
    d = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(dir=d, prefix=os.path.basename(path) + ".")
    with os.fdopen(fd, "w") as f:
        json.dump(doc, f, indent=2, sort_keys=True)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    dfd = os.open(d, os.O_RDONLY)
    try:
        os.fsync(dfd)
    finally:
        os.close(dfd)


def keep_older_export(path, digest_):
    """Before an export is written over one with another digest, the older is
    kept beside it (<file>.<its digest, 12>.json): after a truncate it may be
    the only copy of the node's own rows. Its path, or None."""
    if not os.path.exists(path):
        return None
    try:
        with open(path) as f:
            old = json.load(f).get("digest", "")
    except (OSError, ValueError):
        old = "unreadable"
    if old == digest_:
        return None
    kept = re.sub(r"\.json$", "", path) + f".{(old or 'none')[:12]}.json"
    if not os.path.exists(kept):
        os.replace(path, kept)
        print(f"export: the export written before, digest {old or 'none'}, is kept as {kept}")
    return kept


def reopen_export(j, line):
    """Open the export step again with GB-388, keeping what it recorded: after
    a truncate, the file it names holds the node's own rows."""
    kept = {k: v for k, v in j.get("export").items() if k not in ("at", "ok", "code", "line")}
    j.put("export", **kept, ok=False, code="GB-388", line=line)


def side_file(a, suffix):
    if a.journal:
        return re.sub(r"\.json$", "", a.journal) + suffix
    raise RuntimeError(f"no --journal, so there is nowhere to write the {suffix} file")


def export_all(node, site, j):
    return {d["db"]: classify(node, site, d) for d in lost_dbs(j)}


def export_counts(exported):
    n = {c: sum(len(t[c]) for e in exported.values() for t in e["site_only"].values()) for c in ("replay", "review")}
    return {**n, "replaced": sum(len(v) for e in exported.values() for v in e["replaced"].values()),
            "added": sum(v["count"] for e in exported.values() for v in e["added"].values())}


def export_entry(path, digest_, exported):
    """What the export step records: the file, the digests (also per
    database) and the counts."""
    return {"export": path, "digest": digest_, "rows_digest": rows_digest(exported), "emptied": emptied_names(exported),
            "db_digests": {db: rows_digest({db: e}) for db, e in sorted(exported.items())}, **export_counts(exported)}


def step_export(node, site, peers, j, a):
    done = j.get("export")
    truncated = j.get("reseed").get("truncated")
    if truncated:
        # After the reseed step's truncate the node no longer holds its own
        # rows: the export written before it is the one the replay step needs,
        # the file the journal names or, when a refusal dropped the name, the
        # one beside the journal, if it is the export that was accepted.
        path = done.get("export") or side_file(a, ".export.json")
        if not os.path.exists(path):
            raise RuntimeError(f"the reseed step truncated {', '.join(truncated)}, and the export written before it ({path}) is not there: "
                               "the node's own rows are only in that file; put it back, or move the journal aside to rebuild without them")
        with open(path) as f:
            doc = json.load(f)
        accepted = done.get("digest") or a.accept
        if doc.get("digest") != accepted or accept_digest(doc.get("databases", {})) != accepted:
            raise RuntimeError(f"the reseed step truncated {', '.join(truncated)}, and {path} holds an export of digest {doc.get('digest')}, "
                               f"not the one accepted ({accepted or 'none recorded'}), or rows that no longer give the digest written in it: put back the export that was accepted, or run again with --accept <its digest>")
        print(f"export: {path}: kept; the reseed step truncated {', '.join(truncated)} after it was accepted (digest {accepted})")
        return export_entry(path, doc["digest"], doc["databases"])
    quiet(node, [d["db"] for d in lost_dbs(j)])
    exported = export_all(node, site, j)
    digest_ = accept_digest(exported)
    emptied = emptied_names(exported)
    path = side_file(a, ".export.json")
    keep_older_export(path, digest_)
    write_private(path, {"schema": EXPORT_SCHEMA, "at": now(), "digest": digest_, "databases": exported})
    counts = export_counts(exported)
    n, replaced, added = {c: counts[c] for c in ("replay", "review")}, counts["replaced"], counts["added"]
    lost_local = sum(n for e in exported.values() for n in e["plan"]["emptied"].values())
    print(f"export: {path}: {n['replay']} rows to replay after the copy, {n['review']} for review, {replaced} replaced by the founder's version, {added} the copy adds, {lost_local} rows of tables that are not replicated emptied; digest {digest_}")
    if (n["replay"] + n["review"] or emptied) and a.accept != digest_:
        also = ""
        if emptied:
            also = "; the truncate also empties " + ", ".join(f"{db} {t}" for db, ts in emptied.items() for t in ts) + f" ({lost_local} rows), which are not replicated"
        raise Refused("GB-388", f"{n['replay'] + n['review']} rows exist only at the node ({n['replay']} to replay after the copy, {n['review']} for review){also}: read {path}, then run again with --accept {digest_}")
    return export_entry(path, digest_, exported)


def step_size(node, site, peers, j, a):
    total = 0
    for d in lost_dbs(j):
        n = site.one(d["db"], f"""SELECT coalesce(sum(pg_total_relation_size(t.set_reloid)), 0)::bigint
                                  FROM spock.replication_set_table t
                                  JOIN spock.replication_set r ON r.set_id = t.set_id
                                  JOIN spock.local_node l ON l.node_id = r.set_nodeid
                                  WHERE r.set_name = ANY({arr(d['founder_sub']['sets'])});""")
        total += int(n or 0)
    cap = int(node.one("postgres", "SELECT pg_size_bytes(current_setting('max_slot_wal_keep_size'));"))
    if cap < 0:
        print(f"size: {total} bytes to copy; the node's slot cap is unlimited")
        return {"bytes": total, "cap": cap}
    limit = int(cap * a.size_fraction)
    print(f"size: {total} bytes to copy; the node's slot cap is {cap} bytes, and the copy may use {limit} ({a.size_fraction:g} of it)")
    if total > limit:
        raise Refused("GB-347", f"the tables to copy hold {total} bytes, more than {a.size_fraction:g} of the node's slot cap ({cap} bytes): the copy is written as WAL on the node, and one near its cap invalidates the site's slot there, so the node's next writes could not reach the site")
    return {"bytes": total, "cap": cap}


def recreate(sub_side, prov_side, db, s, label, before=None):
    """Drop a subscription whose slot at its provider is lost (which drops the
    slot) and create it again with the same provider, replication sets and
    forwarded origins and no initial copy. The provider's connection string is
    read from the subscription before the drop and held in this process; a run
    that stopped between the drop and the create reads the provider's own
    interface. True when it created the subscription. `before` is called
    just before the drop or the create, on the path that creates: a create
    that commits and is then lost to this run (a dropped connection) is
    known to the next."""
    sub = s["sub"]
    exists = sub_side.one(db, f"SELECT count(*) FROM spock.subscription WHERE sub_name = {lit(sub)};") == "1"
    slot_now, _ = slot_state(prov_side, s["slot"])
    dsn = None
    dead = exists and gone(slot_now, lambda: sub_status(sub_side, db, sub))
    if before and (not exists or dead):
        before()
    if dead:
        dsn = sub_side.one(db, f"""SELECT {DSN_LINE} FROM spock.subscription s
                                   JOIN spock.node_interface i ON i.if_id = s.sub_origin_if
                                   WHERE s.sub_name = {lit(sub)};""")
        sub_side.q(db, f"SELECT spock.sub_drop({lit(sub)});")
        print(f"reseed: {db} {label} {sub}: dropped (the lost slot with it)" if slot_now == "lost"
              else f"reseed: {db} {label} {sub}: dropped (its slot at the provider was already gone)")
        exists = False
    if not exists:
        if not dsn:
            dsn = prov_side.one(db, f"""SELECT {DSN_LINE} FROM spock.local_node l
                                       JOIN spock.node_interface i ON i.if_id = l.node_local_interface;""")
        sub_side.q(db, f"""SELECT spock.sub_create(
                subscription_name := {lit(sub)},
                provider_dsn      := {lit(dsn)},
                replication_sets  := {arr(s['sets'])},
                synchronize_data  := false,
                forward_origins   := {arr(s['forward_origins'])});""")
        print(f"reseed: {db} {label} {sub}: created again with replication sets {','.join(s['sets'])}, no initial copy")
        return True
    return False


# Spock's sync worker copies a table as the roles of the subscription's
# connection strings, not as a superuser: on the node, the role of its own
# interface, which sets up a replication origin and session_replication_role
# around the copy, writes the rows in with COPY FROM and records where the
# copy left off in spock.progress; at the founder, the role of the provider's
# interface, which reads the table with COPY. The replication role
# spock-mesh-peering creates holds none of these. For the copy, the reseed
# step makes, on each side, a role that cannot log in and holds exactly these
# privileges, and makes the connection string's role a member of it: the
# member uses them by inheritance and cannot SET ROLE to it. The member's own
# grants are never changed. The synced step drops the role once every table
# is copied. Its name carries the rebuilt node's name, hashed, and the
# database's oid, so a role a stopped run left is found without the journal.
COPY_ROLE = "spock_reseed_copy_"
ORIGIN_FUNCTIONS = (
    "pg_catalog.pg_replication_origin_session_setup(text)",
    "pg_catalog.pg_replication_origin_session_reset()",
    "pg_catalog.pg_replication_origin_xact_setup(pg_lsn, timestamp with time zone)",
    "pg_catalog.pg_replication_origin_xact_reset()",
)


def is_true(value):
    """psql -tA prints a boolean as t or f."""
    return value == "t"


# An interface's connection string, read as one line. Every read here keeps
# only the first line of a value, and a string written across lines (a folded
# YAML value in the role that made the node) would lose its user and password
# after the first: libpq reads a line break between parameters as a space, so
# one line is the same string to it.
DSN_LINE = "pg_catalog.translate(i.if_dsn, E'\\n\\r\\t', '   ')"


def dsn_user(dsn):
    """The user a libpq connection string names, in key=value or URI form;
    '' when it names none, None when a service file may name it (not read
    here). A later user= wins, as in libpq."""
    if re.match(r"postgres(?:ql)?://", dsn, re.I):
        u = urllib.parse.urlsplit(dsn)
        q = {}
        for part in u.query.split("&"):
            k, _, v = part.partition("=")
            q[urllib.parse.unquote(k)] = urllib.parse.unquote(v)
        if "service" in q:
            return None
        return q["user"] if "user" in q else urllib.parse.unquote(u.username or "")
    user, service, i, n = "", False, 0, len(dsn)
    key = re.compile(r"([^=\s]+)\s*=\s*")
    while True:
        while i < n and dsn[i].isspace():
            i += 1
        if i >= n:
            return None if service else user
        m = key.match(dsn, i)
        if not m:
            return ""
        i, val = m.end(), []
        quoted = i < n and dsn[i] == "'"
        i += quoted
        while i < n and (dsn[i] != "'" if quoted else not dsn[i].isspace()):
            if dsn[i] == "\\" and i + 1 < n:
                i += 1
            val.append(dsn[i])
            i += 1
        i += quoted
        if m[1] == "service":
            service = True
        if m[1] == "user":
            user = "".join(val)


def dsn_role(side, db, sub, interface):
    """The role a subscription's connection string names (`interface` is
    sub_target_if or sub_origin_if), or '' when it names none. Only the user
    is read out of it; the string is not kept or printed."""
    return dsn_user(side.one(db, f"""SELECT {DSN_LINE} FROM spock.subscription s
                                     JOIN spock.node_interface i ON i.if_id = s.{interface}
                                     WHERE s.sub_name = {lit(sub)};"""))


def copy_role_prefix(node_name):
    return f"{COPY_ROLE}{hashlib.sha256(node_name.encode()).hexdigest()[:12]}_"


def copy_role_name(side, db, node_name):
    oid = side.one(db, "SELECT oid FROM pg_database WHERE datname = current_database();")
    return f"{copy_role_prefix(node_name)}{oid}"


def copy_members(node, site, db, fsub, state=None):
    """The sides whose copy role a copy over `fsub` needs: (label, side, member)
    for each connection-string role that is not a superuser. A role that
    cannot be read here, or is not there, stops the step before anything in
    `db` is truncated: the copy would run as a role no one checked."""
    state = state or f"nothing was truncated in {db}"
    out = []
    for label, side, interface in (("node", node, "sub_target_if"), ("founder", site, "sub_origin_if")):
        member = dsn_role(node, db, fsub, interface)
        if not member:
            raise RuntimeError(f"{db}: {fsub}'s connection string for the {label} names no role this step can read "
                               f"(no user, an empty one, or a service file): {state}; name the role with user=")
        sup = side.one(db, f"SELECT rolsuper FROM pg_roles WHERE rolname = {lit(member)};")
        if sup == "":
            raise RuntimeError(f"{db}: {fsub}'s connection string for the {label} names the role {member}, which is not there at the {label}: {state}")
        if not is_true(sup):
            out.append((label, side, member))
    return out


def copy_privileges(label, tables):
    """What the copy role holds: on the node, the origin functions, SET on
    session_replication_role and INSERT on each copied table and on
    spock.progress (and UPDATE there); at the founder, SELECT on each copied
    table. `tables` are schema-qualified, quoted names."""
    if label == "founder":
        return [f"SELECT ON TABLE {t}" for t in tables]
    return ([f"EXECUTE ON FUNCTION {f}" for f in ORIGIN_FUNCTIONS]
            + ["SET ON PARAMETER session_replication_role"]
            + [f"INSERT ON TABLE {t}" for t in tables]
            + ["INSERT, UPDATE ON TABLE spock.progress"])


def copy_role_sql(role, member, privileges, comment):
    """One transaction: the role, its privileges and the membership, or none."""
    return "\n".join(["BEGIN;", f"CREATE ROLE {ident(role)} NOLOGIN;", f"COMMENT ON ROLE {ident(role)} IS {lit(comment)};"]
                     + [f"GRANT {p} TO {ident(role)};" for p in privileges]
                     + [f"GRANT {ident(role)} TO {ident(member)} WITH INHERIT TRUE, SET FALSE;", "COMMIT;"])


def drop_copy_role(side, role):
    """Drop a copy role and what it holds, in the database its name carries
    (postgres when that one is gone). It owns nothing: its member cannot SET
    ROLE to it. True when there was one."""
    if side.one("postgres", f"SELECT count(*) FROM pg_roles WHERE rolname = {lit(role)};") != "1":
        return False
    oid = role.rsplit("_", 1)[1]
    db = side.one("postgres", f"SELECT datname FROM pg_database WHERE oid = {lit(oid)}::oid;") or "postgres"
    side.q(db, f"BEGIN; DROP OWNED BY {ident(role)}; DROP ROLE {ident(role)}; COMMIT;")
    return True


def stale_copy_roles(side, prefix):
    return [r[0] for r in side.q("postgres", f"""SELECT rolname FROM pg_roles
                                                 WHERE rolname ~ {lit('^' + prefix + '[0-9]+$')} ORDER BY 1;""")]


def left_copy_roles(side):
    """Every copy role on `side`, any node's: [{role, db, comment}]. One is
    there only while a reseed's copy runs, or after a run stopped before its
    synced step passed."""
    rows = side.q("postgres", f"""SELECT r.rolname, coalesce(d.datname, 'postgres'),
                                         coalesce(shobj_description(r.oid, 'pg_authid'), '')
                                  FROM pg_roles r
                                  LEFT JOIN pg_database d ON d.oid::text = substring(r.rolname FROM '_([0-9]+)$')
                                  WHERE r.rolname ~ {lit('^' + COPY_ROLE + '[0-9a-f]{12}_[0-9]+$')} ORDER BY 1;""")
    return [{"role": r[0], "db": r[1], "comment": r[2]} for r in rows]


def copy_role_line(where, c):
    return (f"at {where}: a copy role a reseed left: {c['role']}"
            + (f" ({c['comment']})" if c["comment"] else "")
            + f"; the synced step drops it, or, when no rebuild of that node is running, in the database {c['db']}: DROP OWNED BY {qi(c['role'])}; DROP ROLE {qi(c['role'])};")


def qualified(side, db, tables):
    return [side.one(db, f"""SELECT quote_ident(n.nspname) || '.' || quote_ident(c.relname)
                             FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                             WHERE c.oid = {lit(t)}::regclass;""") for t in tables]


def copy_checks(node, site, db, members, tables, state=None):
    """Before the truncate, what makes the copy fail as its role. A trigger
    on a copied table that fires in replica mode, the mode the copy runs in
    (ENABLE ALWAYS or ENABLE REPLICA), runs inside the copy as the node's
    member, with only what the copy role holds; row-level security on a
    copied table, at either side, applies to a member that neither owns the
    table (without FORCE) nor bypasses it: the node's copy would write none
    of its rows, the founder's would read only those the policies show.
    Both are refused (GB-485); the role is not widened. A schema of a copied
    table, or spock, that the member may not use: stopped. Nothing in `db`
    is truncated either way; `state` says so, or, on a run after the
    truncate, what is true instead."""
    state = state or f"nothing was truncated in {db}"
    for label, side, member in members:
        nsps = sorted({r[0] for r in side.q(db, f"""SELECT DISTINCT n.nspname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                                                     WHERE c.oid = ANY(ARRAY[{','.join(lit(x) for x in tables)}]::regclass[]);""")}
                      | ({"spock"} if label == "node" else set()))
        for nsp in nsps:
            if not is_true(side.one(db, f"SELECT has_schema_privilege({lit(member)}, {lit(nsp)}, 'USAGE');")):
                raise RuntimeError(f"{db}: {member}, the copy's role at the {label}, may not use the schema {nsp}: {state}")
        rls = side.q(db, f"""SELECT {name_sql('c.oid')} FROM pg_class c JOIN pg_roles r ON r.rolname = {lit(member)}
                             WHERE c.oid = ANY(ARRAY[{','.join(lit(x) for x in tables)}]::regclass[]) AND c.relrowsecurity
                               AND NOT r.rolbypassrls AND (c.relforcerowsecurity OR NOT pg_has_role(r.oid, c.relowner, 'USAGE'))
                             ORDER BY 1;""")
        if rls:
            what = "write none of their rows" if label == "node" else "read only the rows the policies show it"
            raise Refused("GB-485", f"{db}: {', '.join(r[0] for r in rls)} at the {label} have row-level security, and {member}, the copy's role there, "
                          f"is neither their owner nor a role that bypasses it: the copy would {what}; {state}")
        if label != "node":
            continue
        fire = side.q(db, f"""SELECT {name_sql('t.tgrelid')}, t.tgname,
                                     CASE t.tgenabled WHEN 'A' THEN 'ENABLE ALWAYS' ELSE 'ENABLE REPLICA' END
                              FROM pg_trigger t
                              WHERE (t.tgrelid = ANY(ARRAY[{','.join(lit(x) for x in tables)}]::regclass[])
                                     -- pg_partition_tree lists nothing for a table that is not partitioned
                                     OR t.tgrelid IN (SELECT p.relid FROM unnest(ARRAY[{','.join(lit(x) for x in tables)}]::regclass[]) c,
                                                                         pg_partition_tree(c) p))
                                AND t.tgenabled IN ('A', 'R') AND NOT t.tgisinternal ORDER BY 1, 2;""")
        if fire:
            names = ", ".join(f"{r[0]} {r[1]} ({r[2]})" for r in fire)
            raise Refused("GB-485", f"{db}: the trigger(s) {names} fire in replica mode, the mode the copy runs in, and would run as "
                          f"{member}, which is not a superuser and holds only what the copy needs: {state}")


def copy_mode(node, site, db, fsub, tables, state, a):
    """How `db` is copied: (owner, members). With --copy-as owner, as the
    node's own superuser. Otherwise as the subscription's roles, unless
    copy_checks refuses (GB-485: a trigger that fires in replica mode, or
    row-level security, the copy's role cannot run under); then, when the
    node's psql runs as a superuser, as the node's owner instead, in one
    transaction inside the reseed marker, which the guards trust. No role is
    widened either way. GB-485 stands only when the node's psql is not a
    superuser, and then says so."""
    if getattr(a, "copy_as", "subscription") == "owner":
        return True, []
    members = copy_members(node, site, db, fsub, state)
    try:
        copy_checks(node, site, db, members, tables, state)
    except Refused as err:
        if err.code != "GB-485":
            raise
        if not is_true(node.one(db, "SELECT rolsuper FROM pg_roles WHERE rolname = session_user;")):
            raise Refused("GB-485", f"{err.line}; and the node's psql does not run as a superuser, so the copy cannot run as the node's "
                          "owner in its place: give --node-psql a command that connects as the node's superuser over its local socket") from None
        print(f"reseed: {db}: the copy runs as the node's owner in one transaction inside the reseed marker, not as the subscription's "
              f"roles, because {err.line.split(': ', 1)[1].rsplit(': ', 1)[0]}")
        return True, []
    return False, members


def make_copy_roles(node, site, db, members, node_name, founder, tables):
    """Before the truncate: the copy role on each side that needs one."""
    made = []
    names = qualified(node, db, tables)
    for label, side, member in members:
        role = copy_role_name(side, db, node_name)
        drop_copy_role(side, role)
        comment = f"spock-reseed: the table copy of {node_name} from {founder} in {db}; the synced step drops it"
        side.q(db, copy_role_sql(role, member, copy_privileges(label, names), comment))
        made.append({"side": label, "db": db, "role": role, "member": member})
        print(f"reseed: {db}: for the copy, at the {label}: role {role} made, {member} a member of it")
    return made


def emptied_by(node, db, d, copy):
    """The tables that are not replicated and that a truncate of `copy`
    empties by its cascade, with their row counts."""
    tables = tables_of(node, db, d["founder_sub"]["sets"])
    reach = referrers(fk_edges(node, db), copy)
    return {t: int(count_rows(node, db, t)) for t in sorted(reach - set(tables))}


def marked_for_copy(side, db, sub, table):
    """True when `table` waits for the copy over `sub` (a sync status other
    than 'r')."""
    return side.one(db, f"""SELECT count(*) FROM spock.local_sync_status ls JOIN spock.subscription s ON s.sub_id = ls.sync_subid
                            WHERE s.sub_name = {lit(sub)} AND ls.sync_relname IS NOT NULL AND ls.sync_status <> 'r'
                              AND format('%I.%I', ls.sync_nspname, ls.sync_relname)::regclass = {lit(table)}::regclass;""") != "0"


MARKER = "public.goat_reseed_copy"


def has_marker(side, db):
    """True where the platform-admin guard (hub-authority/kratos.sql) keeps
    its copy markers: a database whose identities it guards."""
    return is_true(side.one(db, f"SELECT to_regclass({lit(MARKER)}) IS NOT NULL;"))


def clear_left_markers(node, db, step, keep=None):
    """Delete each copy marker in `db` and name it, in one statement. The one
    kept is `keep`'s, the subscription from the founder a rebuild of `db`
    copies through, and only while that copy is under way (the subscription
    enabled, a table not yet copied): the synced step of that rebuild deletes
    it. The lines to print."""
    busy = "SELECT NULL::text WHERE false"
    if keep:
        busy = f"""SELECT {lit(keep)}::text WHERE EXISTS (
                       SELECT 1 FROM spock.local_sync_status ls
                       JOIN spock.subscription s ON s.sub_id = ls.sync_subid
                       WHERE s.sub_name = {lit(keep)} AND s.sub_enabled
                         AND ls.sync_relname IS NOT NULL AND ls.sync_status <> 'r')"""
    rows = node.q(db, f"""WITH busy(sub) AS ({busy}),
                         gone AS (DELETE FROM {MARKER} m WHERE m.sub_name NOT IN (SELECT sub FROM busy WHERE sub IS NOT NULL)
                                  RETURNING m.sub_name, m.copy_user, m.at::text)
                    SELECT 'deleted', sub_name, copy_user, at FROM gone
                    UNION ALL
                    SELECT 'kept', m.sub_name, m.copy_user, m.at::text FROM {MARKER} m WHERE m.sub_name IN (SELECT sub FROM busy)
                    ORDER BY 2;""")
    lines = []
    for what, sub, user, at in rows:
        if what == "kept":
            lines.append(f"{step}: {db}: the copy marker for {sub}, the subscription from the founder this rebuild copies through "
                         f"(role {user}, {at}): its copy is under way: kept; this rebuild's synced step deletes it")
        else:
            lines.append(f"{step}: {db}: a copy marker an earlier run left: {sub} (role {user}, {at}): deleted")
    return lines


def copy_name_fits(sub):
    """Whether the copy's application_name, <sub>_copy, fits the 63 bytes
    Postgres keeps of it, so the guard can tell this subscription's copy
    from another's."""
    return len((sub + "_copy").encode()) <= 63


def copy_name_check(node, d, state):
    """Refuse (GB-489) a copy from the hub whose session name the
    platform-admin guard cannot tell from another subscription's copy.
    `state` says what this run has changed in the database so far."""
    db, fsub = d["db"], d["founder_sub"]["sub"]
    if not copy_name_fits(fsub) and has_marker(node, db) and founder_is_hub(node, db, d["site_node"]):
        raise Refused("GB-489", f"{db}: the copy from the hub {d['site_node']} through {fsub} runs as '{fsub}_copy', longer than the 63 bytes "
                      "Postgres keeps of a session's name, so the platform-admin guard cannot tell it from another subscription's copy and would "
                      "strip the hub's platform admins: "
                      f"{state}; give the subscription a name of 58 bytes or fewer")


def ceiling_guard(side, db):
    """True where the platform-admin ceiling (hub-authority/kratos.sql) runs
    in `db`: an enabled goat_platform_admin_ceiling trigger."""
    return is_true(side.one(db, """SELECT EXISTS (SELECT 1 FROM pg_catalog.pg_trigger t
                                      JOIN pg_catalog.pg_proc p ON p.oid = t.tgfoid
                                      WHERE NOT t.tgisinternal AND t.tgenabled <> 'D'
                                        AND p.proname = 'goat_platform_admin_ceiling');"""))


MARKER_FIX = (f"install the current hub-authority SQL at the node first (the ory-narrow-repset role, which creates {MARKER}), "
              "then run this step again")


def marker_check(node, d, state):
    """Refuse (GB-603) a copy from the hub into a database whose platform-admin
    guard predates the copy marker: the guard runs (the ceiling trigger) but
    there is no public.goat_reseed_copy to name the copy, so it reads the copy's session as
    from no known site and strips every platform admin the copy carries.
    `state` says what this run has changed in the database so far."""
    db = d["db"]
    if ceiling_guard(node, db) and not has_marker(node, db) and founder_is_hub(node, db, d["site_node"]):
        raise Refused("GB-603", f"{db}: the node's platform-admin guard (goat_platform_admin_ceiling) runs, but the node has no {MARKER}, "
                      f"so it cannot tell the copy from the hub {d['site_node']} through {d['founder_sub']['sub']} and would strip "
                      f"every platform admin the copy carries: {state}; {MARKER_FIX}")


def identities_hint(node, db, d):
    """GB-349's hint for an identities table whose digests differ."""
    if ceiling_guard(node, db) and not has_marker(node, db) and founder_is_hub(node, db, d["site_node"]):
        return (f"; the node's platform-admin guard runs with no {MARKER}, so it removed PLATFORM-ADMIN from the rows the copy "
                f"brought from the hub (compare goat_ceiling_refused at the node); a copy again would remove them again: {MARKER_FIX}, "
                "then repair the rows from the hub")
    return ("; on identities a mismatch is most often the platform-admin guard removing PLATFORM-ADMIN from rows "
            "copied outside the reseed marker: compare goat_ceiling_refused at the node, and copy again with --copy-as owner")


def founder_is_hub(node, db, founder):
    """True when the node's guard takes `founder` to be the hub."""
    if not is_true(node.one(db, "SELECT to_regprocedure('goat_is_hub_node(text)') IS NOT NULL;")):
        return False
    return is_true(node.one(db, f"SELECT goat_is_hub_node({lit(founder)});"))


def admin_ids(side, db):
    return {r[0] for r in side.q(db, """SELECT id::text FROM public.identities
                                        WHERE coalesce(metadata_public -> 'groups', '[]'::jsonb) ? 'PLATFORM-ADMIN';""")}


def owner_copy_script_head(fsub, origin, marker, path):
    """The node session of an owner copy, up to its first COPY: `path`, the
    node's path_line for the database (CATALOG_PATH where a login owns it;
    nothing where postgres does, so the database keeps its own search_path
    and the guard triggers that fire in the copy resolve their functions,
    as they do for the subscription's copy and every other session here); the
    application_name and replication origin the platform-admin guard reads as
    the provider's table copy (with the marker row naming the subscription and
    this session's user), then one transaction in repair mode (not replicated)
    and replica role (no foreign-key triggers)."""
    app = (fsub + "_copy")[:63]
    lines = ["\\set ON_ERROR_STOP on"] + [x for x in path.splitlines() if x] + [
             f"SET application_name = {lit(app)};",
             f"SELECT pg_replication_origin_session_setup({lit(origin)});",
             "BEGIN;",
             "SELECT spock.repair_mode(true);",
             "SET LOCAL session_replication_role = replica;"]
    if marker:
        lines.append(f"INSERT INTO {MARKER} (sub_name, copy_user) VALUES ({lit(fsub)}, session_user) "
                     "ON CONFLICT (sub_name) DO UPDATE SET copy_user = EXCLUDED.copy_user, at = clock_timestamp();")
    return "\n".join(lines) + "\n"


def owner_copy_script_start(fsub, origin, marker, path):
    """The node session's script up to its first COPY, with the session
    options every session here starts with and each value bound."""
    return bind(SESSION + owner_copy_script_head(fsub, origin, marker, path))


def founder_copy_script(t):
    """The founder session that streams the rows of `t` (schema-qualified,
    quoted), with the session options every session here starts with."""
    return SESSION + "SET search_path = pg_catalog, pg_temp;\n" + f"COPY (SELECT * FROM {t}) TO STDOUT;\n"


def owner_copy_script_tail():
    return "COMMIT;\nSELECT pg_replication_origin_session_reset();\n"


def owner_copy(node, site, db, fsub, tables, marker):
    """Copy `tables` (schema-qualified, quoted, parents first) from the founder
    into the node as the node's own superuser, in ONE transaction: each table's
    rows are deleted and its founder rows streamed in from COPY ... TO STDOUT at
    the founder straight into COPY ... FROM STDIN here, never written to disk.
    Any error, or a transport that drops, ends the session without COMMIT, so
    nothing of the copy is kept and a run again copies every table again.
    The subscription from the founder must be disabled (its apply worker holds
    the origin); it is enabled by the caller after this returns."""
    if not is_true(node.one(db, "SELECT rolsuper FROM pg_roles WHERE rolname = session_user;")):
        raise RuntimeError(f"{db}: --copy-as owner needs the node's psql to run as a superuser")
    origin = node.one(db, f"SELECT sub_slot_name FROM spock.subscription WHERE sub_name = {lit(fsub)};")
    if not origin or not node.one(db, f"SELECT 1 FROM pg_replication_origin WHERE roname = {lit(origin)};"):
        raise RuntimeError(f"{db}: the subscription {fsub} has no replication origin here: nothing was copied")
    w = subprocess.Popen(node.prefix + ["-d", db, "-tAXq", "-v", "ON_ERROR_STOP=1"],
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        w.stdin.write(owner_copy_script_start(fsub, origin, marker, node.path_line(db)).encode())
        for t in tables:
            w.stdin.write(f"DELETE FROM {t};\nCOPY {t} FROM STDIN;\n".encode())
            r = subprocess.Popen(site.prefix + ["-d", db, "-tAXq", "-v", "ON_ERROR_STOP=1"],
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            r.stdin.write(founder_copy_script(t).encode())
            r.stdin.close()
            for chunk in iter(lambda: r.stdout.read(1 << 16), b""):
                w.stdin.write(chunk)
            r.stdout.close()
            if r.wait(timeout=600) != 0:
                raise RuntimeError(f"{site.name}: COPY of {t} in {db} failed: "
                                   f"{redact(' '.join(r.stderr.read().decode(errors='replace').split()))[-400:]}")
            w.stdin.write(b"\\.\n")
        w.stdin.write(owner_copy_script_tail().encode())
        w.stdin.close()
        _, err = w.communicate(timeout=600)
    except BaseException:
        # No COMMIT reached the node: closing the session rolls the copy back.
        w.kill()
        w.wait()
        raise
    if w.returncode != 0:
        raise RuntimeError(f"{node.name}: the copy in {db} was rolled back: "
                           f"{redact(' '.join(err.decode(errors='replace').split()))[-400:]}")
    return len(tables)


# ---- catch-up from the change journal (ADR 1290) -------------------------------
#
# Where the founder runs the change journal (ops/postgres/change-journal), the
# reseed step first applies the founder's journal on the node, by watermark,
# after the subscription from the founder is disabled and before it decides
# what to copy. The copy plan then compares each table with the founder as it
# always does, so a table the journal brought to the founder's rows is left
# alone and any other table is copied as before: a table the founder does not
# journal, one the node changed itself, or one whose delete markers the founder
# pruned. Nothing is truncated on the journal's word; the digests decide. The
# synced step applies the journal once more, after every copy is over and the
# subscription replicates, for the changes the founder made between the
# compare and the slot the subscription took. The node only reads the
# founder's journal; nothing is written at the founder but cj.settle().
JOURNAL_BATCH = 2000


def journal_missing(side, db, role):
    """Why `side` cannot take part in a journal catch-up in `db` as `role`
    ('source' serves batches, 'target' applies them), or '' when it can."""
    if role == "source":
        sql = """SELECT CASE WHEN pg_catalog.to_regnamespace('cj') IS NULL THEN 'no change journal'
                            WHEN pg_catalog.to_regprocedure('cj.batch_since(bigint,integer)') IS NULL
                              OR pg_catalog.to_regprocedure('cj.settle()') IS NULL THEN 'a change journal without cj.batch_since or cj.settle'
                            ELSE '' END;"""
    else:
        sql = """SELECT CASE WHEN pg_catalog.to_regnamespace('cj') IS NULL THEN 'no change journal'
                            WHEN pg_catalog.to_regprocedure('cj.apply(text,jsonb)') IS NULL THEN 'a change journal without cj.apply'
                            ELSE '' END;"""
    why = side.one(db, sql)
    if why == "" and role == "source" and side.one(db, "SELECT count(*) FROM cj.tracked;") == "0":
        why = "a change journal that tracks no table"
    return why


def journal_catch_up(node, site, db, source, label):
    """Apply `source`'s journal from the founder on the node in `db`, from the
    node's watermark for it, batch by batch, until a batch is empty. Returns
    (entries read, the seq reached)."""
    site.q(db, "BEGIN; SELECT pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtext('cj.settle')); SELECT cj.settle(); COMMIT;")
    have = node.one(db, f"SELECT coalesce((SELECT seq FROM cj.watermark WHERE source = {lit(source)}), 0);")
    cursor = int(have or 0)
    top = int(site.one(db, "SELECT coalesce(max(seq), 0) FROM cj.journal;") or 0)
    if top < cursor:
        # The founder's journal numbers below what the node applied: it was
        # installed again. Read it from the start; an entry the node already
        # holds is skipped by its commit time.
        print(f"{label}: {db}: the founder's journal ends at {top}, below the node's watermark {cursor} for {source}: read from the start")
        cursor = 0
    start, read = cursor, 0
    while True:
        batch = site.one(db, f"SELECT cj.batch_since({lit(cursor)}::bigint, {JOURNAL_BATCH})::text;")
        entries = json.loads(batch or "[]")
        if not entries:
            break
        last = max(int(e["seq"]) for e in entries)
        if last <= cursor:
            raise RuntimeError(f"{db}: the founder's journal served entries at or below {cursor} after it: nothing was applied from that batch")
        node.q(db, f"CALL cj.apply({lit(source)}, {lit(batch)}::jsonb);")
        read += len(entries)
        cursor = last
    print(f"{label}: {db}: the founder's journal applied from {start} to {cursor}: {read} entries (an entry older than the node's row is skipped)")
    return read, cursor


def journal_untracked(site, db, sets):
    """The tables of `sets` at the founder that its journal does not track."""
    return [r[0] for r in site.q(db, f"""SELECT DISTINCT {name_sql('t.set_reloid')}
                                         FROM spock.replication_set_table t
                                         JOIN spock.replication_set r ON r.set_id = t.set_id
                                         JOIN spock.local_node l ON l.node_id = r.set_nodeid
                                         WHERE r.set_name = ANY({arr(sets)})
                                           AND NOT EXISTS (SELECT 1 FROM cj.tracked c WHERE c.relid = t.set_reloid) ORDER BY 1;""")]


def journal_choice(catch_up, again, source_why, target_why):
    """'journal', or why the full copy is used, for one database of the reseed step."""
    if catch_up != "journal":
        return "--catch-up copy"
    if again:
        return "an earlier run of this step truncated it, and its copy stands"
    if source_why:
        return f"the founder has {source_why}"
    if target_why:
        return f"the node has {target_why}"
    return "journal"


def step_reseed(node, site, peers, j, a):
    severed_check(node, site, peers, "reseed")
    dbs = lost_dbs(j)
    quiet(node, [d["db"] for d in dbs])
    # The rows only the node holds must be the ones the operator accepted: a
    # change since means the export no longer covers them.
    paused = j.get("reseed").get("paused", [])
    roles = j.get("reseed").get("copy_roles", [])
    truncated = j.get("reseed").get("truncated", [])

    # The tables each database's truncate covered, journaled before it: a run
    # after the truncate copies exactly these, never a plan read again (a table
    # the founder changed since was not truncated, and its change comes
    # through the subscription).
    copied = j.get("reseed").get("copied", {})
    # The databases whose subscription from the founder a run creates again
    # after their truncate, journaled just before it is dropped or created
    # (recreate()'s hook): until the
    # tables to copy again are journaled, what the founder changed since the
    # truncate is in no slot, and a run that stopped in between must still
    # copy it.
    refreshed = j.get("reseed").get("refreshed", [])
    # The databases whose founder's journal was applied before the copy plan,
    # with how far: the synced step applies it once more from there.
    caught = j.get("reseed").get("caught", {})

    def save():
        j.put("reseed", ok=False, paused=paused, copy_roles=roles, truncated=truncated, copied=copied, refreshed=refreshed, caught=caught)
    if truncated:
        # The node's own rows went with an earlier run's truncate: they are in
        # the accepted export, which the replay step writes back. Compared
        # again now, they would read as changed.
        print(f"reseed: {', '.join(truncated)}: truncated by an earlier run of this step: the accepted export stands, and its rows are replayed after the copy")
    else:
        accepted = j.get("export").get("rows_digest", "")
        digest_ = rows_digest(export_all(node, site, j))
        if digest_ != accepted:
            reopen_export(j, "the rows only the node holds changed after the export step")
            raise Refused("GB-388", f"the rows only the node holds changed after the export step (digest {digest_}, accepted {accepted or 'none'}): nothing was truncated; run again, from the export step")
    # Before anything here is changed (a subscription disabled or created
    # again changes what the export reads), the copy's roles and the tables
    # the accepted export plans to copy are checked: a refusal here leaves the
    # node as it was, and a run again compares the same rows.
    planned = {}
    xp = j.get("export").get("export") or (side_file(a, ".export.json") if a.journal else "")
    if xp and os.path.exists(xp):
        with open(xp) as f:
            planned = {db: e.get("plan", {}).get("copy", []) for db, e in json.load(f).get("databases", {}).items()}
    elif j.get("export").get("digest"):
        raise RuntimeError(f"the export the export step wrote ({xp or 'none recorded'}) is not there: it holds the node's own rows "
                           "and what this step plans to copy; put it back, or run again from the export step; nothing was changed")
    for d in dbs:
        # A copy an earlier run of this step started is still under way: a
        # truncate now would empty what it has copied. The synced step waits
        # for it. When that run stopped before it enabled the subscription
        # from the founder, nothing copies: this run resumes it instead.
        if d["db"] in truncated:
            busy = node.q(d["db"], f"""SELECT ls.sync_nspname || '.' || ls.sync_relname FROM spock.local_sync_status ls
                                       JOIN spock.subscription s ON s.sub_id = ls.sync_subid
                                       WHERE s.sub_name = {lit(d['founder_sub']['sub'])} AND ls.sync_relname IS NOT NULL
                                         AND ls.sync_status <> 'r' ORDER BY 1;""")
            if busy and is_true(node.one(d["db"], f"SELECT sub_enabled FROM spock.subscription WHERE sub_name = {lit(d['founder_sub']['sub'])};")):
                raise RuntimeError(f"{d['db']}: the copy an earlier run of this step started is not over for {', '.join(r[0] for r in busy)}: "
                                   f"run the synced step, which waits for it; {d['db']} was truncated by an earlier run of this step and its copy is under way")
        gone = [t for t in j.get("reseed").get("copied", {}).get(d["db"], [])
                if d["db"] in truncated and is_true(node.one(d["db"], f"SELECT to_regclass({lit(t)}) IS NULL;"))]
        if gone:
            raise Refused("GB-488", f"{d['db']}: {', '.join(gone)}, which an earlier run of this step truncated and the journal records for the copy, "
                          f"is no longer there (dropped or renamed): {d['db']} was truncated by that run; put the table back under its name, "
                          "or move the journal aside and rebuild from the lost step, with the export kept")
        # The copy from the hub keeps the hub's platform admins only while the
        # guard can tell its session by name, <sub>_copy, which Postgres cuts
        # at 63 bytes. Whatever the export planned: what this step copies is
        # read after the subscription from the founder stops.
        copy_name_check(node, d, f"{d['db']} was truncated by an earlier run of this step" if d["db"] in truncated else f"nothing was changed in {d['db']}")
        marker_check(node, d, f"{d['db']} was truncated by an earlier run of this step" if d["db"] in truncated else f"nothing was changed in {d['db']}")
        if planned.get(d["db"]):
            st = f"{d['db']} was truncated by an earlier run of this step, and its copy waits for this one" if d["db"] in truncated else None
            tables = j.get("reseed").get("copied", {}).get(d["db"]) or planned[d["db"]]
            copy_mode(node, site, d["db"], d["founder_sub"]["sub"], tables, st, a)
    # A copy role this node's earlier run left (stopped before synced passed)
    # goes, once the checks above pass (a copy still under way keeps its
    # role): this run makes its own.
    for prefix in sorted({copy_role_prefix(local_node(node, d["db"])) for d in dbs}):
        for label, side in (("node", node), ("founder", site)):
            for r in stale_copy_roles(side, prefix):
                drop_copy_role(side, r)
                print(f"reseed: at the {label}: the copy role {r} an earlier run left was there: dropped")
    # So is a copy marker: this run writes its own, when its founder is the hub.
    for d in dbs:
        if has_marker(node, d["db"]):
            for line in clear_left_markers(node, d["db"], "reseed", d["founder_sub"]["sub"]):
                print(line)
    byname = {}
    for p in peers.values():
        for d in dbs:
            n = local_node(p, d["db"])
            if n:
                byname[(d["db"], n)] = p
    for d in dbs:
        db, fsub = d["db"], d["founder_sub"]["sub"]
        # The node's other subscriptions wait while its tables are copied: a
        # change they apply to a row not copied yet would be discarded.
        for s in d["other_in"]:
            key = f"{db}:{s['sub']}"
            if s["enabled"] and key not in paused:
                node.q(db, f"SELECT spock.sub_disable({lit(s['sub'])}, immediate := true);")
                paused.append(key)
                save()
                print(f"reseed: {db} {s['sub']}: disabled while the tables are copied (its slot at {s['provider']} is kept)")
        def refresh(db=db):
            if db not in refreshed:
                refreshed.append(db)
                save()
        for s in d["lost_in"]:
            prov = site if s["provider"] == d["site_node"] else byname[(db, s["provider"])]
            recreate(node, prov, db, s, "the node's", before=refresh if s["sub"] == fsub and db in truncated else None)
        fresh = db in refreshed
        if d["out_founder"]:
            recreate(site, node, db, d["out_founder"], "the founder's")
        # The subscription from the founder waits while the tables are copied:
        # a change it streamed between the truncate and a table's copy would
        # meet the rows the copy brings. What to copy is read after it stops:
        # a table that is the same as the founder's then stays the same, since
        # every later change reaches it through the subscription.
        node.q(db, f"SELECT spock.sub_disable({lit(fsub)}, immediate := true);")
        again = db in truncated and db in copied
        choice = journal_choice(getattr(a, "catch_up", "journal"), again,
                                journal_missing(site, db, "source") if not again else "",
                                journal_missing(node, db, "target") if not again else "")
        if choice == "journal":
            untracked = journal_untracked(site, db, d["founder_sub"]["sets"])
            if untracked:
                print(f"reseed: {db}: the founder's journal does not track {', '.join(untracked)}: copied if they differ")
            n, seq = journal_catch_up(node, site, db, d["site_node"], "reseed")
            caught[db] = {"source": d["site_node"], "entries": n, "seq": seq}
            save()
        else:
            print(f"reseed: {db}: the full copy plan, without the change journal: {choice}")
        plan = plan_copy(node, site, d)
        if again and fresh:
            # The subscription from the founder was created again in this run
            # (its slot was lost while the step was stopped): a change the
            # founder made since the earlier truncate is in no slot, so the
            # tables it changed are copied too, with those already truncated.
            copy = sorted(set(copied[db]) | set(plan["copy"]))
            print(f"reseed: {db}: the subscription from the founder was created again, so what the founder changed since the earlier truncate "
                  f"is copied too: {', '.join(copy)}")
        elif again:
            copy = copied[db]
        else:
            copy = plan["copy"]
        state = f"{db} was truncated by an earlier run of this step, and its copy waits for this one" if again else None
        # Parents first: Spock copies the tables one at a time in the order
        # they are marked, and a guard trigger that runs during the copy
        # (ENABLE ALWAYS) may drop a row whose parent is not there yet; the
        # revocation guard drops an identity's credential identifiers whose
        # credential is missing. A new subscription has nothing marked.
        order = fk_order(node, db, copy) if copy else []
        marked = [t for t in order if again and not fresh and marked_for_copy(node, db, fsub, t)]
        # What the truncate of `copy` empties, when it runs (not when the copy
        # is resumed): a table that is not replicated and holds rows, which the
        # accepted export does not name.
        emptied = plan["emptied"] if not again else emptied_by(node, db, d, copy)
        more = [] if marked or not copy else sorted(set(t for t, n in emptied.items() if n) - set(j.get("export").get("emptied", {}).get(db, [])))
        # The rows those tables hold are lost with the truncate (they are not
        # replicated), so what is accepted names each table with its count.
        added = {t: emptied[t] for t in more}
        named = ", ".join(f"{t} ({n} rows)" for t, n in added.items())
        if more and truncated and a.accept == sha({"db": db, "emptied": added}):
            e = {k: v for k, v in j.get("export").items() if k not in ("at",)}
            e["emptied"] = {**e.get("emptied", {}), db: sorted(set(e.get("emptied", {}).get(db, [])) | set(more))}
            j.put("export", **e)
            print(f"reseed: {db}: the truncate also empties {named}, which is not replicated: accepted")
        elif more:
            line = (f"{db}: the truncate would now also empty {named}, which is not replicated and which the accepted export does not name: {state or f'nothing was truncated in {db}'}")
            if truncated:
                # The export cannot be taken again: the node's own rows in the
                # databases truncated are only in the export file.
                raise Refused("GB-388", f"{line} ({', '.join(truncated)} already were, so the export is not taken again); "
                              f"to empty them too, losing those rows, run this step again with --accept {sha({'db': db, 'emptied': added})}")
            reopen_export(j, "the truncate would empty a table the accepted export does not name")
            raise Refused("GB-388", f"{line}; run again, from the export step")
        if copy:
            # The copy runs as the subscription's roles: each side's copy role
            # is made before the truncate, so a refusal here empties nothing.
            # The name check ran before any change; it runs again here, before
            # the roles, the marker and the truncate, as the last word.
            copy_name_check(node, d, state or f"in {db}, the subscription from the founder {fsub} and those this step pauses are disabled, "
                                              "and no table was truncated")
            marker_check(node, d, state or f"in {db}, the subscription from the founder {fsub} and those this step pauses are disabled, "
                                              "and no table was truncated")
            owner, members = copy_mode(node, site, db, fsub, copy, state, a)
            if not owner:
                roles += make_copy_roles(node, site, db, members, local_node(node, db), d["site_node"], copy)
            # Where the platform-admin guard runs, the copy's rows come from
            # the founder only while a marker names the subscription and its
            # role (hub-authority/kratos.sql), and only the hub's grants pass.
            if has_marker(node, db):
                if founder_is_hub(node, db, d["site_node"]):
                    user = node.one(db, "SELECT session_user;") if owner else dsn_role(node, db, fsub, "sub_target_if")
                    node.q(db, f"""INSERT INTO {MARKER} (sub_name, copy_user) VALUES ({lit(fsub)}, {lit(user)})
                                   ON CONFLICT (sub_name) DO UPDATE SET copy_user = EXCLUDED.copy_user, at = clock_timestamp();""")
                    print(f"reseed: {db}: the founder {d['site_node']} is the hub: the copy keeps the platform admins it holds (marker for {fsub}, role {user})")
                else:
                    print(f"reseed: {db}: the founder {d['site_node']} is not the hub: the copy carries no platform admin (the guard strips and logs each)")
            if marked:
                # An earlier run truncated and marked these, and stopped before
                # the subscription was enabled: they are not truncated again
                # (what is copied is not there yet), and the rest are marked.
                order = [t for t in order if t not in marked]
                print(f"reseed: {db}: the copy an earlier run of this step started is resumed: {', '.join(marked)} already marked for it"
                      + (f"; marked now: {', '.join(order)}" if order else ""))
            else:
                if db not in truncated:
                    truncated.append(db)
                copied[db] = copy
                if db in refreshed:
                    refreshed.remove(db)
                save()
                # One truncate, in repair mode so it is not replicated. It
                # cascades to the tables that reference these, as the export
                # named. spock.sub_resync_table's own truncate would cascade one
                # table at a time, emptying tables already copied.
                node.q(db, f"BEGIN; SELECT spock.repair_mode(true); TRUNCATE {', '.join(copy)} CASCADE; COMMIT;")
                print(f"reseed: {db}: truncated here in repair mode (not replicated): {', '.join(copy)}"
                      + (f"; emptied by the cascade, not replicated: {', '.join(emptied)}" if emptied else ""))
            if owner:
                # The copy as the node's own superuser, inside the marker (above):
                # one transaction, nothing on disk, nothing kept unless all of it is.
                n = owner_copy(node, site, db, fsub, order, has_marker(node, db) and founder_is_hub(node, db, d["site_node"]))
                print(f"reseed: {db}: {n} tables copied as the node's owner in one transaction")
            else:
                for t in order:
                    node.q(db, f"SELECT spock.sub_resync_table({lit(fsub)}, {lit(t)}::regclass, false);")
        node.q(db, f"SELECT spock.sub_enable({lit(fsub)}, immediate := true);")
        print(f"reseed: {db} {fsub}: {len(copy)} tables copied again from the founder"
              + ("" if again else f"; {len(plan['same'])} left alone, the same as the founder's: {', '.join(plan['same']) or 'none'}"))
    return {"paused": paused, "copy_roles": roles, "truncated": truncated, "copied": copied, "refreshed": refreshed, "caught": caught}


def step_synced(node, site, peers, j, a):
    deadline = time.time() + a.wait
    paused = j.get("reseed").get("paused", [])
    for d in lost_dbs(j):
        db, sub = d["db"], d["founder_sub"]["sub"]
        name = local_node(node, db)
        while True:
            status = node.one(db, f"SELECT status FROM spock.sub_show_status() WHERE subscription_name = {lit(sub)};")
            pending = node.q(db, f"""SELECT sync_nspname || '.' || sync_relname, sync_status FROM spock.local_sync_status ls
                                     JOIN spock.subscription s ON s.sub_id = ls.sync_subid
                                     WHERE s.sub_name = {lit(sub)} AND ls.sync_relname IS NOT NULL AND ls.sync_status <> 'r';""")
            lost = node.q("postgres", "SELECT slot_name FROM pg_replication_slots WHERE wal_status = 'lost';")
            lost = [r for r in lost if not any(o["slot"] == r[0] for o in d["out_peers"])]
            if lost:
                raise Refused("GB-348", f"{db}: a slot on the node reads lost during the copy ({', '.join(r[0] for r in lost)}): the site can no longer take the node's writes from it")
            if status == "replicating" and not pending:
                break
            if time.time() > deadline:
                left = ", ".join(f"{r[0]}={r[1]}" for r in pending) or "none"
                # A copy that cannot run as its role says why: the copy role
                # its member needs is not there (a run of this step that passed
                # dropped it, or it was dropped by hand); the reseed step makes it.
                try:
                    missing = [f"{copy_role_name(side, db, name)} at the {label} ({member} cannot copy without it; the reseed step makes it)"
                               for label, side, member in copy_members(node, site, db, sub)
                               if side.one("postgres", f"SELECT count(*) FROM pg_roles WHERE rolname = {lit(copy_role_name(side, db, name))};") != "1"]
                except RuntimeError as err:
                    missing = [str(err).replace(f"nothing was truncated in {db}", "the copy cannot run as it")]
                off = not is_true(node.one(db, f"SELECT sub_enabled FROM spock.subscription WHERE sub_name = {lit(sub)};"))
                raise Refused("GB-348", f"{db} {sub}: after {a.wait}s the subscription reads '{status}' and tables not yet copied: {left}"
                              + (f"; the copy role is not there: {'; '.join(missing)}" if missing else "")
                              + ("; the subscription from the founder is disabled, so nothing copies: run the reseed step again, which resumes the copy" if off else ""))
            time.sleep(2)
        print(f"synced: {db} {sub}: replicating, every table copied")
        # The founder's changes between the copy plan's compare and the slot
        # the subscription took are in its journal: applied once more, now
        # that no table is being copied.
        if db in j.get("reseed").get("caught", {}):
            journal_catch_up(node, site, db, j.get("reseed")["caught"][db]["source"], "synced")
        # The copy is over: each side's copy role is dropped, found by its
        # name, not the journal; a step run again after a stop drops the rest.
        for label, side in (("node", node), ("founder", site)):
            role = copy_role_name(side, db, name)
            if drop_copy_role(side, role):
                print(f"synced: {db}: the copy is over, at the {label}: role {role} dropped")
        # The copy is over: its marker goes.
        if has_marker(node, db) and node.q(db, f"DELETE FROM {MARKER} WHERE sub_name = {lit(sub)} RETURNING sub_name;"):
            print(f"synced: {db}: the copy is over: its marker for {sub} deleted")
    # Every copy is over, its marker and its roles gone: the node's platform
    # admins must be the hub's; one the hub does not hold is refused, not
    # stripped, before the node's other subscriptions send anything on.
    for d in lost_dbs(j):
        db = d["db"]
        if has_marker(node, db) and founder_is_hub(node, db, d["site_node"]):
            while True:
                extra = sorted(admin_ids(node, db) - admin_ids(site, db))
                if not extra:
                    break
                if time.time() > deadline:
                    raise Refused("GB-349", f"{db}: {len(extra)} identities hold PLATFORM-ADMIN at the node and not at the hub {d['site_node']}: {', '.join(extra)}; "
                                  "only the hub makes a platform admin: remove the group from each at the node, or grant it at the hub, then run this step again")
                time.sleep(2)
            print(f"synced: {db}: the node's platform admins are the hub's")
    for d in lost_dbs(j):
        db = d["db"]
        waits = [(node, s["sub"], "the node's") for s in d["other_in"] if f"{db}:{s['sub']}" in paused]
        for _, s, _ in waits:
            node.q(db, f"SELECT spock.sub_enable({lit(s)}, immediate := true);")
        if d["out_founder"]:
            waits.append((site, d["out_founder"]["sub"], "the founder's"))
        for side, s, label in waits:
            while True:
                status = side.one(db, f"SELECT status FROM spock.sub_show_status() WHERE subscription_name = {lit(s)};")
                if status == "replicating":
                    break
                if time.time() > deadline:
                    raise Refused("GB-348", f"{db} {label} {s}: after {a.wait}s the subscription reads '{status}', not replicating")
                time.sleep(2)
            print(f"synced: {db} {label} {s}: replicating")
    return {}


def fk_order(side, db, tables):
    """The tables, each after the tables its foreign keys reference."""
    edges = side.q(db, f"""SELECT {name_sql('conrelid')}, {name_sql('confrelid')} FROM pg_constraint
                           WHERE contype = 'f' AND conrelid <> confrelid
                             AND {name_sql('conrelid')} = ANY({arr(tables)}) AND {name_sql('confrelid')} = ANY({arr(tables)});""")
    needs = {t: {p for c, p in edges if c == t} for t in tables}
    out = []
    while needs:
        ready = sorted(t for t, n in needs.items() if not n - set(out))
        if not ready:
            out.extend(sorted(needs))
            break
        for t in ready:
            out.append(t)
            del needs[t]
    return out


def step_replay(node, site, peers, j, a):
    path = j.get("export").get("export", "")
    with open(path) as f:
        doc = json.load(f)
    if doc.get("digest") != j.get("export").get("digest") or accept_digest(doc.get("databases", {})) != doc.get("digest"):
        raise RuntimeError(f"{path} is not the export this journal accepted, or its rows no longer give the digest written in it")
    applied = arrived = 0
    not_applied, review = {}, {}
    for db, e in sorted(doc["databases"].items()):
        tables = fk_order(node, db, list(e["site_only"]))
        for t in tables:
            entry = e["site_only"][t]
            if entry["review"]:
                review.setdefault(db, {})[t] = entry["review"]
            rows = entry["replay"]
            if not rows:
                continue
            key = row_key(entry["key"])
            keys = [r["key"] for r in rows]

            def present():
                return {r[0]: r[1] for r in node.owner_read(db, t, f"SELECT {key}, {ROW_MD5} FROM ONLY {t} x WHERE {key} = ANY({arr(keys)});")}

            have = present()
            todo = [r for r in rows if r["key"] not in have]
            errors = []
            if todo:
                errors = replay_rows(node, db, t, todo)
                have = present()
            for r in rows:
                if have.get(r["key"]) == r["md5"]:
                    if r in todo:
                        applied += 1
                    else:
                        arrived += 1
                else:
                    why = ("present after the copy with other contents" if r not in todo and r["key"] in have
                           else "; ".join(errors) or "not present after the insert")
                    not_applied.setdefault(db, {}).setdefault(t, []).append({**r, "why": why})
            print(f"replay: {db} {t}: {len(rows)} rows: {sum(1 for r in rows if have.get(r['key']) == r['md5'])} present here as exported, {len(not_applied.get(db, {}).get(t, []))} handed back")
    digest_ = hashlib.sha256(json.dumps(not_applied, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    hb = side_file(a, ".handback.json")
    write_private(hb, {"schema": HANDBACK_SCHEMA, "at": now(), "digest": digest_, "not_applied": not_applied, "review": review})
    n_not = sum(len(v) for d in not_applied.values() for v in d.values())
    n_rev = sum(len(v) for d in review.values() for v in d.values())
    print(f"replay: {applied} rows written again here, {arrived} already here as exported, {n_not} not applied; {n_rev} rows for review are kept in {hb}")
    if n_not and a.accept != digest_:
        raise Refused("GB-391", f"{n_not} rows only the node held were not written again: read {hb} (each with the reason), apply or discard them by hand, then run again with --accept {digest_}")
    return {"handback": hb, "applied": applied, "arrived": arrived, "not_applied": n_not, "review": n_rev}


# A row's key and digest, from the columns' output functions alone (no cast).
ROW_MD5 = "md5(pg_catalog.format('%s', x))"


def row_key(cols):
    return "pg_catalog.format('%s', ROW(" + ",".join(f"x.{ident(c)}" for c in cols) + "))"


def count_rows(side, db, t):
    """The number of `t`'s rows: the lines of a COPY of it, counted here."""
    return len(side.read_copy(db, t))


def digest(side, db, t):
    """`t`'s row count and an md5 over its rows' COPY lines, each hashed and
    sorted here: equal on two sides when they hold the same rows."""
    lines = side.read_copy(db, t)
    each = sorted(hashlib.md5(line.encode()).hexdigest() for line in lines)
    return f"{len(lines)} {hashlib.md5(','.join(each).encode()).hexdigest() if each else ''}"


def replay_rows(node, db, t, rows):
    """Write `rows` (each with its exported 'row') into `t` again, each in its own
    statement (ON_ERROR_ROLLBACK keeps the rows that apply when one is refused,
    with its reason). The insert runs over the table owner's own connection, so
    its triggers and constraints run as that owner; a table postgres owns is
    written as postgres."""
    _, owner = node.rel(db, t)
    script = "\\set ON_ERROR_ROLLBACK on\nBEGIN;\n" + "".join(
        f"INSERT INTO {t} OVERRIDING SYSTEM VALUE SELECT * FROM json_populate_record(NULL::{t}, {lit(json.dumps(r['row']))}::json);\n"
        for r in rows) + "COMMIT;\n"
    return node.as_user(owner).run(db, script)


def step_converged(node, site, peers, j, a):
    checked = []
    for d in lost_dbs(j):
        db = d["db"]
        for t in tables_of(node, db, d["founder_sub"]["sets"]):
            deadline = time.time() + a.wait
            while True:
                dn, ds = digest(node, db, t), digest(site, db, t)
                if dn == ds:
                    break
                if time.time() > deadline:
                    hint = identities_hint(node, db, d) if t.split(".")[-1].strip('"') == "identities" else ""
                    raise Refused("GB-349", f"{db} {t}: the node holds '{dn}' and the site '{ds}' (count and digest) after {a.wait}s{hint}")
                time.sleep(2)
            print(f"converged: {db} {t}: {dn.split()[0]} rows, the same on both")
            checked.append(f"{db}:{t}")
    for d in lost_dbs(j):
        for o in d["out_peers"]:
            print(f"converged: next, rebuild {o['site']}: its subscription {o['sub']} from the node is lost")
    return {"tables": checked}


# ---- the detector -----------------------------------------------------------

def slot_state(side, slot):
    """(wal_status, active) of a slot on `side`, ("absent", "") when it has none.
    A slot Postgres invalidated for a conflict (`conflicting`, a logical slot
    on a standby) reads 'lost' too: neither can be read again."""
    rows = side.q("postgres", f"""SELECT coalesce(wal_status, ''), active::text, coalesce(conflicting, false)::text
                                 FROM pg_replication_slots WHERE slot_name = {lit(slot)};""")
    if not rows:
        return "absent", ""
    st, active, conflicting = rows[0][0], rows[0][1], rows[0][2]
    return ("lost" if conflicting == "true" else st or "unknown"), active


def detect(node, others):
    """Every subscription and slot of the node, in every database with a Spock
    node. `others` maps a side's name to its Side: the founder and any peers."""
    found = []
    for db in spock_dbs(node):
        me = local_node(node, db)
        names = {}
        for name, side in others.items():
            n = local_node(side, db)
            if n:
                names[n] = (name, side)
        for r in node.q(db, """SELECT s.sub_name, s.sub_slot_name, o.node_name, st.status
                               FROM spock.subscription s JOIN spock.node o ON o.node_id = s.sub_origin
                               LEFT JOIN spock.sub_show_status() st ON st.subscription_name = s.sub_name
                               ORDER BY 1;"""):
            sub, slot, provider, status = r[0], r[1], r[2], r[3] or "unknown"
            if provider in names:
                wal, _ = slot_state(names[provider][1], slot)
            else:
                wal = "not read"
            found.append({"db": db, "direction": "in", "subscription": sub, "provider": provider,
                          "subscriber": me, "slot": slot, "slot_at": provider, "status": status,
                          "wal_status": wal})
        fed = {}
        for n, (name, side) in names.items():
            for s in subs_from(side, db, me):
                st = side.one(db, f"SELECT status FROM spock.sub_show_status() WHERE subscription_name = {lit(s['sub'])};")
                fed[s["slot"]] = (n, s["sub"], st or "unknown")
        for r in node.q("postgres", f"""SELECT slot_name, coalesce(wal_status, ''), active::text, coalesce(conflicting, false)::text
                                       FROM pg_replication_slots WHERE database = {lit(db)} AND slot_type = 'logical'
                                       ORDER BY 1;"""):
            slot, wal, active, conflicting = r[0], r[1] or "unknown", r[2], r[3]
            if conflicting == "true":
                wal = "lost"
            subscriber, sub, status = fed.get(slot, ("", "", "not read"))
            found.append({"db": db, "direction": "out", "subscription": sub, "provider": me,
                          "subscriber": subscriber, "slot": slot, "slot_at": me, "status": status,
                          "wal_status": wal, "active": active})
    for f in found:
        f["verdict"] = verdict(f)
    return found


def verdict(f):
    """What a line of the detector means. 'unreserved' still recovers: the WAL
    is held until the next checkpoint removes it."""
    if f["wal_status"] in ("reserved", "extended", "unreserved"):
        return "can recover"
    if not gone(f["wal_status"], lambda: f.get("status", "unknown")):
        return "not read"
    if f["direction"] == "in":
        return f"cannot recover: {f['provider']} no longer holds this node's changes; rebuild this node (join-node --reseed)"
    return (f"cannot recover: {f['subscriber'] or 'its subscriber'} can no longer read this node's writes; "
            "the rebuild of this node re-creates its founder's subscription, and another peer's is rebuilt with that peer")


PENDING_COPY_SQL = """SELECT ls.sync_nspname || '.' || ls.sync_relname FROM spock.local_sync_status ls
                        JOIN spock.subscription s ON s.sub_id = ls.sync_subid
                       WHERE s.sub_enabled AND ls.sync_relname IS NOT NULL AND ls.sync_status <> 'r' ORDER BY 1;"""


def step_writers(node, a):
    """Read-only: may the site's services start again? Refused while any table
    an enabled subscription copies is not finished in any database with a
    Spock node, and, when a journal is given, until its synced step passed.
    A service started on a short table writes its own first rows there: an
    empty Hydra creates its own network and signing keys, and those replicate
    to every site."""
    why = "a service started now writes its own first rows to a table still being copied (an empty Hydra creates its own network and signing keys) and they replicate to every site"
    if a.journal and not Journal(a.journal).get("synced").get("ok"):
        raise Refused("GB-348", f"the synced step has not passed in this journal: keep the site's services stopped; {why}; run synced first")
    short = []
    for db in spock_dbs(node):
        short += [f"{db} {r[0]}" for r in node.q(db, PENDING_COPY_SQL)]
    if short:
        raise Refused("GB-348", f"tables still being copied: {', '.join(short)}: keep the site's services stopped; {why}; run synced, then this check again")
    print("writers: every table every enabled subscription copies is finished; the site's services may start")
    return 0


def step_slots(node, others, a):
    found = detect(node, others)
    lost = [f for f in found if f["verdict"].startswith("cannot recover")]
    where = {"site": "the founder"}
    left = [{"at": where.get(name, name), **c} for name, side in [("the node", node)] + sorted(others.items())
            for c in left_copy_roles(side)]
    if a.json:
        print(json.dumps({"schema": "goatbuilder.spock-slots/v1", "slots": found,
                          "lost": len(lost), "copy_roles": left}, indent=2, sort_keys=True))
    else:
        cols = ("db", "direction", "subscription", "provider", "subscriber", "slot", "status", "wal_status", "verdict")
        rows = [cols] + [tuple(str(f.get(c, "")) for c in cols) for f in found]
        widths = [max(len(r[i]) for r in rows) for i in range(len(cols) - 1)]
        for r in rows:
            print("  ".join(v.ljust(widths[i]) for i, v in enumerate(r[:-1])) + "  " + r[-1])
        print(f"slots: {len(found)} subscriptions and slots read, {len(lost)} cannot recover")
        for c in left:
            print("slots: " + copy_role_line(c["at"], c))
    if lost:
        names = ", ".join(f"{f['db']} {f['slot']} ({'at ' + f['slot_at']})" for f in lost)
        raise Refused("GB-387", f"{len(lost)} Spock slot(s) read wal_status = lost, or are gone, and can never be read again: {names}")
    return 0


RUN = {"lost": step_lost, "caught-up": step_caught_up, "export": step_export, "size": step_size,
       "reseed": step_reseed, "synced": step_synced, "replay": step_replay, "converged": step_converged}


def self_test():
    assert shown(lit("a'b")) == "'a''b'" and "a'b" not in lit("a'b")
    assert shown(arr(["default", "x'y"])) == "ARRAY['default','x''y']::text[]"
    # a bound value reaches psql as a \\set argument and is used as :'name' or :"name"
    b = bind(f"SELECT {lit(chr(92) + chr(39) + ' x' + chr(10))}, {ident('a"b')}, {lit(chr(92) + chr(39) + ' x' + chr(10))};")
    assert b == ("\\set reseed_v0 '\\\\'' x\\n'\n\\set reseed_v1 'a\"b'\n"
                 "SELECT :'reseed_v0', :\"reseed_v1\", :'reseed_v0';"), b
    # every session reads a backslash in a literal as itself and no non-system view
    assert "standard_conforming_strings = on" in SESSION and "restrict_nonsystem_relation_kind" in SESSION
    assert shown(row_key(["id", "x"])) == """pg_catalog.format('%s', ROW(x."id",x."x"))"""
    owner_side = Side("node", "ssh goat@100.127.0.20 sudo docker exec -i postgres-a psql -U postgres").as_user("store")
    assert owner_side.prefix[-2:] == ["-U", "store"], owner_side.prefix
    assert Side("node", "docker exec -i c psql -U postgres").as_user("postgres").prefix[-1] == "postgres"
    try:
        Side("node", "docker exec -i c psql").as_user("store")
        raise AssertionError("a connection command naming no user gave an owner connection")
    except RuntimeError:
        pass
    assert list(RUN) == list(STEPS)
    # Catch-up from the change journal: which path each database takes.
    assert journal_choice("journal", False, "", "") == "journal"
    assert journal_choice("copy", False, "", "") == "--catch-up copy"
    assert journal_choice("journal", True, "", "") .startswith("an earlier run of this step truncated it")
    assert journal_choice("journal", False, "no change journal", "") == "the founder has no change journal"
    assert journal_choice("journal", False, "", "a change journal without cj.apply") == "the node has a change journal without cj.apply"

    class JSide:
        """A founder serving journal batches, or a node applying them."""
        def __init__(self, entries=(), watermark=0, why="", tracked="3"):
            self.entries, self.watermark, self.why, self.tracked = list(entries), watermark, why, tracked
            self.applied, self.settled = [], 0

        def q(self, db, sql, raw=False):
            sql = shown(sql)
            if "cj.settle()" in sql:
                self.settled += 1
            m = re.match(r"CALL cj.apply\('([^']*)', '(.*)'::jsonb\);$", sql, re.S)
            if m:
                self.applied.append((m.group(1), json.loads(m.group(2).replace("''", "'"))))
            return []

        def one(self, db, sql):
            sql = shown(sql)
            if "to_regnamespace" in sql:
                return self.why
            if "count(*) FROM cj.tracked" in sql:
                return self.tracked
            if "FROM cj.watermark" in sql:
                return str(self.watermark)
            if "max(seq)" in sql:
                return str(max([e["seq"] for e in self.entries], default=0))
            m = re.search(r"cj.batch_since\('(\d+)'::bigint, (\d+)\)", sql)
            if m:
                after, lim = int(m.group(1)), int(m.group(2))
                return json.dumps([e for e in self.entries if e["seq"] > after][:lim])
            raise AssertionError(sql)
    entries = [{"seq": i, "relname": "public.peers", "key": {"id": str(i)}} for i in range(1, 2 * JOURNAL_BATCH + 2)]
    founder, target = JSide(entries), JSide(watermark=5)
    assert journal_catch_up(target, founder, "netbird", "zagros_a", "t") == (2 * JOURNAL_BATCH + 1 - 5, 2 * JOURNAL_BATCH + 1)
    assert founder.settled == 1 and [src for src, _ in target.applied] == ["zagros_a"] * 2
    assert target.applied[0][1][0]["seq"] == 6 and len(target.applied[0][1]) == JOURNAL_BATCH
    # A founder whose journal numbers below the node's watermark was installed again: read from the start.
    founder, target = JSide(entries[:3]), JSide(watermark=900)
    assert journal_catch_up(target, founder, "netbird", "zagros_a", "t") == (3, 3)
    # An empty journal applies nothing; a batch that does not move forward stops the run.
    assert journal_catch_up(JSide(), JSide(), "netbird", "zagros_a", "t") == (0, 0)
    stuck = JSide(entries[:2])
    stuck.one = lambda db, sql, s0=stuck.one: '[{"seq": 1}]' if "batch_since" in shown(sql) else s0(db, sql)
    try:
        journal_catch_up(JSide(watermark=1), stuck, "netbird", "zagros_a", "t")
        raise AssertionError("a batch at or below the watermark was applied")
    except RuntimeError as err:
        assert "at or below 1" in str(err)
    # Whether a side can take part.
    assert journal_missing(JSide(why="no change journal"), "netbird", "source") == "no change journal"
    assert journal_missing(JSide(tracked="0"), "netbird", "source") == "a change journal that tracks no table"
    assert journal_missing(JSide(tracked="0"), "netbird", "target") == ""
    j = Journal(None)
    j.put("lost", ok=True, dbs=[{"db": "netbird"}])
    assert lost_dbs(j)[0]["db"] == "netbird" and j.get("size") == {}
    assert verdict({"direction": "in", "provider": "site_a", "wal_status": "lost"}).startswith("cannot recover: site_a")
    assert verdict({"direction": "out", "subscriber": "", "wal_status": "lost"}).startswith("cannot recover: its subscriber")
    assert verdict({"direction": "out", "wal_status": "unreserved"}) == "can recover"
    assert verdict({"direction": "in", "wal_status": "not read"}) == "not read"
    e = Refused("GB-345", "x")
    assert str(e) == "GB-345: x"
    # A database carrying role and session_authorization settings: the refusal
    # names both and the RESET for each.
    gs = Side("node", "psql -U postgres")
    gs._q = lambda db, sql, raw=False: [["role=l"], ["session_authorization=l"]]
    try:
        gs.check_settings("d")
        raise AssertionError("no GB-511")
    except Refused as err:
        assert err.code == "GB-511" and "carries role=l, session_authorization=l," in err.line, err.line
        assert 'ALTER DATABASE "d" RESET role; ALTER DATABASE "d" RESET session_authorization, and run again' in err.line, err.line

    class Fake:
        """A side whose only answer is the foreign keys of fk_order's query."""
        def __init__(self, edges):
            self.edges = edges

        def q(self, db, sql):
            return [list(x) for x in self.edges]

    # child -> parent, grandchild -> child: parents first, whatever the order given.
    order = fk_order(Fake([("grandchild", "child"), ("child", "parent")]), "db", ["grandchild", "child", "parent", "other"])
    assert order.index("parent") < order.index("child") < order.index("grandchild"), order
    assert set(order) == {"grandchild", "child", "parent", "other"}
    # A cycle is not dropped: its tables come last, in name order.
    order = fk_order(Fake([("a", "b"), ("b", "a")]), "db", ["a", "b", "c"])
    assert order == ["c", "a", "b"], order
    # The digest is over the rows only the node holds, not the founder's.
    one = {"netbird": {"site_only": {"t": {"key": ["id"], "replay": [{"key": "(1)"}], "review": []}},
                       "replaced": {}, "added": {"t": {"count": 1, "keys": ["(2)"]}}}}
    two = json.loads(json.dumps(one))
    two["netbird"]["added"]["t"] = {"count": 5, "keys": ["(2)", "(3)", "(4)", "(5)", "(6)"]}
    assert rows_digest(one) == rows_digest(two) and accept_digest(one) == accept_digest(two)
    two["netbird"]["site_only"]["t"]["replay"].append({"key": "(7)"})
    assert rows_digest(one) != rows_digest(two)
    assert rows_digest({"netbird": {"site_only": {}}}) == rows_digest({})
    # A table the truncate empties is part of what is accepted, by name, not count.
    three = json.loads(json.dumps(one))
    three["netbird"]["plan"] = {"copy": ["t"], "same": [], "emptied": {"public.sessions": 4}}
    assert accept_digest(three) != accept_digest(one) and rows_digest(three) == rows_digest(one)
    nine = json.loads(json.dumps(three))
    nine["netbird"]["plan"]["emptied"]["public.sessions"] = 9
    assert accept_digest(three) == accept_digest(nine)
    assert emptied_names(three) == {"netbird": ["public.sessions"]}
    three["netbird"]["plan"]["emptied"]["public.sessions"] = 0
    assert emptied_names(three) == {} and accept_digest(three) == accept_digest(one)
    # The tables a truncate reaches: referrers, transitively.
    edges = [("identity_credentials", "identities"), ("sessions", "identities"), ("identities", "networks"),
             ("session_devices", "sessions"), ("courier_messages", "networks")]
    assert referrers(edges, ["identities"]) == {"identities", "identity_credentials", "sessions", "session_devices"}
    assert referrers(edges, []) == set()
    # The table copy runs as the roles of the subscription's connection
    # strings. The role is read as libpq reads it.
    assert dsn_user("host=node dbname=netbird user=replicator password=secret") == "replicator"
    assert dsn_user("user = 'a b' host=x") == "a b"
    assert dsn_user(r"user='it\'s' host=x") == "it's"
    assert dsn_user("user=first user=second") == "second"
    assert dsn_user("host=x dbname=netbird") == ""
    assert dsn_user("postgresql://replicator:pw@host/netbird") == "replicator"
    assert dsn_user("postgres://host/netbird?user=rep%20l&sslmode=require") == "rep l"
    assert dsn_user("postgresql://host/netbird") == ""
    # A service file names the user elsewhere: not read here (None); an empty
    # user= is empty. The URI scheme is matched in any case, + is not a space,
    # and an empty ?user= wins over the userinfo, as in libpq.
    assert dsn_user("service=rep") is None and dsn_user("host=x user=rep service=x") is None
    assert dsn_user("host=x user=") == ""
    assert dsn_user("POSTGRESQL://u@h/db") == "u"
    assert dsn_user("postgresql://h/db?user=a+b") == "a+b"
    assert dsn_user("postgresql://u@h/db?user=") == ""
    # psql -tA prints a boolean as t or f, never true or false.
    assert is_true("t") and not is_true("f") and not is_true("true") and not is_true("")

    class Roles:
        """A side as psql answers it: rolsuper is t, f or no row."""
        def __init__(self, roles, target="host=node dbname=netbird user=replicator password=secret"):
            self.roles, self.target = roles, target

        def one(self, db, sql):
            sql = shown(sql)
            if "sub_target_if" in sql:
                return self.target
            if "sub_origin_if" in sql:
                return "host=site dbname=netbird user='replicator' password=secret"
            if "rolsuper" in sql:
                return self.roles.get("replicator", "")
            raise AssertionError(sql)

    m = copy_members(Roles({"replicator": "f"}), Roles({"replicator": "f"}), "netbird", "sub_a_to_b")
    assert [(x[0], x[2]) for x in m] == [("node", "replicator"), ("founder", "replicator")], m
    # A superuser gets no copy role, on either side.
    assert copy_members(Roles({"replicator": "t"}), Roles({"replicator": "t"}), "netbird", "s") == []
    m = copy_members(Roles({"replicator": "f"}), Roles({"replicator": "t"}), "netbird", "s")
    assert [x[0] for x in m] == ["node"], m
    # A role the string names that is not there stops the step, before the truncate.
    try:
        copy_members(Roles({}), Roles({"replicator": "f"}), "netbird", "s")
        raise AssertionError("a missing role was not refused")
    except RuntimeError as err:
        assert "nothing was truncated" in str(err) and "secret" not in str(err)
    # Run again after its truncate, the step says so instead.
    try:
        copy_members(Roles({}), Roles({"replicator": "f"}), "netbird", "s", state="netbird was truncated by an earlier run")
        raise AssertionError("a missing role was not refused")
    except RuntimeError as err:
        assert "netbird was truncated by an earlier run" in str(err) and "nothing was truncated" not in str(err), err
    # A connection string whose role cannot be read here stops the step before
    # the truncate: the copy would run as a role no one checked.
    for dsn in ("host=node service=rep", "host=node user=", "host=node dbname=netbird", "postgresql://node/netbird?service=rep"):
        try:
            copy_members(Roles({"replicator": "f"}, target=dsn), Roles({"replicator": "f"}), "netbird", "s")
            raise AssertionError(f"{dsn}: a connection string naming no role was not refused")
        except RuntimeError as err:
            assert "nothing was truncated" in str(err), err
    assert copy_privileges("founder", ['public."a TO b"']) == ['SELECT ON TABLE public."a TO b"']
    assert copy_privileges("node", ["public.parent"]) == [
        "EXECUTE ON FUNCTION pg_catalog.pg_replication_origin_session_setup(text)",
        "EXECUTE ON FUNCTION pg_catalog.pg_replication_origin_session_reset()",
        "EXECUTE ON FUNCTION pg_catalog.pg_replication_origin_xact_setup(pg_lsn, timestamp with time zone)",
        "EXECUTE ON FUNCTION pg_catalog.pg_replication_origin_xact_reset()",
        "SET ON PARAMETER session_replication_role",
        "INSERT ON TABLE public.parent",
        "INSERT, UPDATE ON TABLE spock.progress"]
    # The role, what it holds and the membership go in one transaction; the
    # member inherits, and cannot SET ROLE to it.
    sql = shown(copy_role_sql("spock_reseed_copy_x_1", "replicator", ["SELECT ON TABLE public.parent"], "it's for the copy")).splitlines()
    assert sql == ["BEGIN;", 'CREATE ROLE "spock_reseed_copy_x_1" NOLOGIN;',
                   'COMMENT ON ROLE "spock_reseed_copy_x_1" IS \'it\'\'s for the copy\';',
                   'GRANT SELECT ON TABLE public.parent TO "spock_reseed_copy_x_1";',
                   'GRANT "spock_reseed_copy_x_1" TO "replicator" WITH INHERIT TRUE, SET FALSE;', "COMMIT;"], sql
    # A left copy role is named with how to drop it, in the database its oid names.
    assert copy_role_line("the node", {"role": "spock_reseed_copy_ab_5", "db": "kratos", "comment": "x"}) == (
        'at the node: a copy role a reseed left: spock_reseed_copy_ab_5 (x); the synced step drops it, or, when no '
        'rebuild of that node is running, in the database kratos: DROP OWNED BY "spock_reseed_copy_ab_5"; DROP ROLE "spock_reseed_copy_ab_5";')
    p = copy_role_prefix("site_b")
    assert p.startswith(COPY_ROLE) and len(p) == len(COPY_ROLE) + 13 and p == copy_role_prefix("site_b") != copy_role_prefix("site_c")
    # A journal another version wrote is refused, not resumed.
    with tempfile.TemporaryDirectory() as d:
        old = os.path.join(d, "j.json")
        with open(old, "w") as f:
            json.dump({"schema": "goatbuilder.spock-reseed/v1", "steps": {"lost": {"ok": True}}}, f)
        try:
            Journal(old)
            raise AssertionError("a v1 journal was resumed")
        except RuntimeError as err:
            assert "another version" in str(err)

        class A:
            journal = os.path.join(d, "join-node-x-reseed.json")
        assert side_file(A, ".export.json").endswith("join-node-x-reseed.export.json")
        write_private(os.path.join(d, "e.json"), {"x": 1})
        assert os.stat(os.path.join(d, "e.json")).st_mode & 0o777 == 0o600
        # A temporary file a stopped run left at the same name does not pass
        # its mode on.
        stale = os.path.join(d, "s.json")
        with open(f"{stale}.{os.getpid()}.tmp", "w") as f:
            f.write("{}")
        os.chmod(f"{stale}.{os.getpid()}.tmp", 0o700)
        write_private(stale, {"x": 1})
        assert os.stat(stale).st_mode & 0o777 == 0o600
        # The journal is written 0600 too.
        jp = os.path.join(d, "journal.json")
        Journal(jp).put("lost", ok=True)
        assert os.stat(jp).st_mode & 0o777 == 0o600
        # A refusal that opens the export step again keeps what the export
        # step recorded: after a truncate, that file holds the node's rows.
        jr = Journal(os.path.join(d, "r.json"))
        jr.put("export", ok=True, export=os.path.join(d, "r.export.json"), digest="d1", rows_digest="r1",
               emptied={"kratos": ["public.sessions"]}, db_digests={"kratos": "k1"})
        reopen_export(jr, "the rows only the node holds changed after the export step")
        e = jr.get("export")
        assert (e["ok"], e["code"], e["export"], e["digest"], e["rows_digest"], e["emptied"], e["db_digests"]) == (
            False, "GB-388", os.path.join(d, "r.export.json"), "d1", "r1", {"kratos": ["public.sessions"]}, {"kratos": "k1"}), e

        # After a truncate, the export step keeps the file on disk beside the
        # journal, even when the journal no longer names it, when its digest
        # is the one accepted; another digest is refused.
        class B:
            journal = os.path.join(d, "t.json")
            accept = ""
        exported = {"kratos": {"site_only": {"t": {"key": ["id"], "replay": [{"key": "(1)"}], "review": []}},
                               "replaced": {}, "added": {}, "plan": {"copy": ["t"], "same": [], "emptied": {}}}}
        write_private(side_file(B, ".export.json"), {"schema": EXPORT_SCHEMA, "at": now(), "digest": accept_digest(exported),
                                                     "databases": exported})
        jt = Journal(B.journal)
        jt.put("reseed", ok=False, truncated=["kratos"])
        jt.put("export", ok=False, code="GB-388", line="x", digest=accept_digest(exported))
        out = step_export(None, None, {}, jt, B)
        assert out["export"] == side_file(B, ".export.json") and out["digest"] == accept_digest(exported), out
        assert out["rows_digest"] == rows_digest(exported) and out["db_digests"] == {"kratos": rows_digest({"kratos": exported["kratos"]})}, out
        # A file whose rows no longer give the digest written in it is not kept.
        with open(side_file(B, ".export.json")) as f:
            doc = json.load(f)
        doc["databases"]["kratos"]["site_only"]["t"]["replay"].append({"key": "(9)"})
        write_private(side_file(B, ".export.json"), doc)
        try:
            step_export(None, None, {}, jt, B)
            raise AssertionError("an export file whose rows do not give its digest was kept")
        except RuntimeError as err:
            assert "digest" in str(err), err
        # So does the replay step.
        jt.put("export", ok=True, export=side_file(B, ".export.json"), digest=accept_digest(exported))
        try:
            step_replay(None, None, {}, jt, B)
            raise AssertionError("the replay step wrote back an export whose rows do not give its digest")
        except RuntimeError as err:
            assert "digest" in str(err) or "not the export" in str(err), err
        # An export file written again over one with another digest keeps the
        # older beside it: after a truncate it may be the only copy of the
        # node's rows.
        older = keep_older_export(side_file(B, ".export.json"), "new-digest")
        assert older and os.path.exists(older) and older != side_file(B, ".export.json"), older
        with open(older) as f:
            assert json.load(f)["databases"]["kratos"]["site_only"]["t"]["replay"][-1] == {"key": "(9)"}
        assert keep_older_export(side_file(B, ".export.json"), "x") is None
        os.replace(older, side_file(B, ".export.json"))
        jt.put("export", ok=False, code="GB-388", line="x", digest="another")
        try:
            step_export(None, None, {}, jt, B)
            raise AssertionError("an export file with another digest was kept")
        except RuntimeError as err:
            assert "digest" in str(err), err
    # Passwords are removed from psql's error lines in every form a
    # connection string takes.
    assert redact("dsn was: host=x password=s3cret user=r") == "dsn was: host=x password=<removed> user=r"
    assert redact("dsn was: host=x password='a b' user=r") == "dsn was: host=x password=<removed> user=r"
    assert redact("dsn was: postgresql://rep:s3cret@host/db") == "dsn was: postgresql://rep:<removed>@host/db"
    assert "s3cret" not in redact("postgres://rep:s3cret@h1,h2/db password = s3cret")
    # What a truncate of a resumed copy empties is read from the tables it
    # truncates, not from a plan: audit, not replicated, references only x.
    class FakeSide:
        def q(self, db, sql):
            sql = shown(sql)
            if "replication_set_table" in sql:
                return [["a"], ["b"], ["x"]]
            if "pg_constraint" in sql:
                return [["b", "a"], ["audit", "x"], ["sess", "a"]]
            raise AssertionError(sql)

        def read_copy(self, db, t):
            return ["row"] * {"audit": 5, "sess": 2}[t]
    fd = {"founder_sub": {"sets": ["default"]}}
    assert emptied_by(FakeSide(), "kratos", fd, ["a", "b"]) == {"sess": 2}
    assert emptied_by(FakeSide(), "kratos", fd, ["a", "b", "x"]) == {"audit": 5, "sess": 2}
    # A run that creates a subscription again says so before it drops or
    # creates it: a create that commits and is then lost to the run (a
    # dropped connection) must not leave the next run without it.
    class SubSide:
        def __init__(self):
            self.sql = []

        def q(self, db, sql):
            sql = shown(sql)
            self.sql.append(sql)
            if "pg_replication_slots" in sql:
                return [["lost", "false", "false"]]
            if "sub_create" in sql:
                raise RuntimeError("psql in kratos failed: the connection to the server was lost")
            return []

        def one(self, db, sql):
            sql = shown(sql)
            self.sql.append(sql)
            return "1" if "count(*)" in sql else "host=founder dbname=kratos"
    told = []
    side = SubSide()
    try:
        recreate(side, side, "kratos", {"sub": "sub_a_to_b", "slot": "spk_a_b", "sets": ["default"], "forward_origins": []},
                 "the node's", before=lambda: told.append(len([x for x in side.sql if "sub_drop" in x or "sub_create" in x])))
        raise AssertionError("the create did not fail")
    except RuntimeError as err:
        assert "connection" in str(err), err
    assert told == [0], told
    # The guard tells the copy by its application_name, <sub>_copy, which
    # Postgres cuts at 63 bytes: a longer one could match another
    # subscription's copy.
    assert copy_name_fits("s" * 58) and not copy_name_fits("s" * 59)
    assert not copy_name_fits("\u00e9" * 29 + "s")
    # The reseed step refuses a founder subscription from the hub whose copy
    # name Postgres would cut (GB-489) before it changes anything, whatever
    # the export planned: here no export plan, and the plan read at this step
    # copies a and b.
    class RecSide:
        def __init__(self):
            self.sql = []

        def q(self, db, sql):
            sql = shown(sql)
            self.sql.append(sql)
            return []

        def one(self, db, sql):
            sql = shown(sql)
            self.sql.append(sql)
            return ""
    stubs = {"quiet": lambda n, dbs: None, "stale_copy_roles": lambda side, prefix: [], "local_node": lambda side, db: "zagros_b",
             "has_marker": lambda side, db: True, "founder_is_hub": lambda side, db, f: True, "recreate": lambda *x, **k: False,
             "plan_copy": lambda n, st, d: {"copy": ["a", "b"], "emptied": {}, "same": []}, "export_all": lambda *x: {},
             "rows_digest": lambda x: "r", "copy_members": lambda *x: [], "copy_checks": lambda *x: None,
             "make_copy_roles": lambda *x: [], "fk_order": lambda side, db, t: list(t), "dsn_role": lambda *x: "replicator",
             "emptied_by": lambda *x: {}, "marked_for_copy": lambda *x: False}
    saved = {k: globals()[k] for k in stubs}
    globals().update(stubs)
    try:
        for long_name, want in (("s" * 60, "GB-489"), ("sub_a_to_b", None)):
            jd = Journal(None)
            jd.put("lost", ok=True, dbs=[{"db": "kratos", "founder_sub": {"sub": long_name, "sets": ["default"]}, "site_node": "zagros_a",
                                          "other_in": [], "lost_in": [], "out_founder": None, "out_peers": []}])
            jd.put("export", ok=True, rows_digest="r")
            n_side, s_side = RecSide(), RecSide()
            got = None
            try:
                step_reseed(n_side, s_side, {}, jd, argparse.Namespace(accept=None, journal=None))
            except Refused as err:
                got = err.code
            assert got == want, (long_name, got)
            truncates = [x for x in n_side.sql if "TRUNCATE" in x]
            assert bool(truncates) == (want is None), (long_name, truncates)
            if want:
                assert not n_side.sql or all(x.lstrip().startswith("SELECT") and "sub_" not in x for x in n_side.sql), n_side.sql
            else:
                # The reseed step's sweep keeps only its own founder
                # subscription's marker while that copy is under way.
                swept = [" ".join(x.split()) for x in n_side.sql if "DELETE FROM public.goat_reseed_copy" in x]
                assert len(swept) == 1, n_side.sql
                assert all(f"s.sub_name = {shown(lit(long_name))}" in x and "s.sub_enabled" in x for x in swept), swept
    finally:
        globals().update(saved)
    # A node that guards platform admins with no copy marker is refused at
    # the reseed step (GB-603) before it pauses, marks or truncates anything.
    stubs603 = dict(stubs, has_marker=lambda side, db: False, ceiling_guard=lambda side, db: True)
    saved = {k: globals()[k] for k in stubs603}
    globals().update(stubs603)
    try:
        jd = Journal(None)
        jd.put("lost", ok=True, dbs=[{"db": "kratos", "founder_sub": {"sub": "sub_a_to_b", "sets": ["default"]}, "site_node": "zagros_a",
                                      "other_in": [], "lost_in": [], "out_founder": None, "out_peers": []}])
        jd.put("export", ok=True, rows_digest="r")
        n_side, s_side = RecSide(), RecSide()
        try:
            step_reseed(n_side, s_side, {}, jd, argparse.Namespace(accept=None, journal=None))
            raise AssertionError("a node guarding platform admins with no copy marker was copied")
        except Refused as err:
            assert err.code == "GB-603", err
        assert all(x.lstrip().startswith("SELECT") and "TRUNCATE" not in x and "sub_" not in x for x in n_side.sql), n_side.sql
    finally:
        globals().update(saved)
    # A node the hub severed and has not restored is refused (GB-682) at the
    # lost step and at the reseed step, before either changes or pauses
    # anything, whichever side given applied the sever: the founder, a peer
    # or the node. A restore_site after the sever (goat_hub_authorized true),
    # no sever at all, a database without the hub's directives, and a
    # database where the node has no Spock node pass.
    class HubSide:
        def __init__(self, installed=True, severed=False):
            self.installed, self.severed, self.sql = installed, severed, []

        def q(self, db, sql):
            self.sql.append(shown(sql))
            return []

        def one(self, db, sql):
            sql = shown(sql)
            self.sql.append(sql)
            if "to_regprocedure('public.goat_hub_authorized(text)')" in sql:
                return "t" if self.installed and db == "netbird" else "f"
            if "public.goat_hub_directives" in sql:
                assert "d.subject = 'beta'" in sql and "public.goat_hub_authorized('beta')" in sql, sql
                assert "a.verdict = 'applied'" in sql and "d.kind = 'sever_site'" in sql, sql
                return "t" if self.severed else "f"
            return ""
    hub_stubs = {"spock_dbs": lambda side: ["kratos", "netbird", "other"], "quiet": lambda n, dbs: None,
                 "local_node": lambda side, db: None if db == "other" else ("beta" if db == "netbird" else "beta_kratos")}
    saved = {k: globals()[k] for k in hub_stubs}
    globals().update(hub_stubs)
    try:
        for where in ("founder", "peer", "node"):
            for step in (step_lost, step_reseed):
                ns, fs, ps = HubSide(severed=where == "node"), HubSide(severed=where == "founder"), HubSide(severed=where == "peer")
                jd = Journal(None)
                jd.put("lost", ok=True, dbs=[{"db": "netbird", "founder_sub": {"sub": "sub_a_to_b", "sets": ["default"]}, "site_node": "zagros",
                                              "other_in": [], "lost_in": [], "out_founder": None, "out_peers": []}])
                try:
                    step(ns, fs, {"gamma": ps}, jd, argparse.Namespace(accept=None, journal=None))
                    raise AssertionError(f"a node severed at the {where} passed {step.__name__}")
                except Refused as err:
                    assert err.code == "GB-682" and "netbird" in str(err) and "beta" in str(err), err
                for side in (ns, fs, ps):
                    assert all(x.lstrip().startswith("SELECT") for x in side.sql), side.sql
                    assert not any("TRUNCATE" in x or "sub_" in x for x in side.sql), side.sql
        for ns, fs in ((HubSide(), HubSide()), (HubSide(installed=False, severed=True), HubSide(installed=False, severed=True))):
            assert severed_check(ns, fs, {"gamma": HubSide()}, "lost") is None
    finally:
        globals().update(saved)
    # A copy marker is kept only for the subscription from the founder this
    # rebuild copies through, in a database it rebuilds, while that copy is
    # under way (enabled, a table not yet copied); every other marker is
    # deleted and named, in one statement per database.
    class MarkSide:
        def __init__(self, rows=()):
            self.sql, self.rows = [], list(rows)

        def q(self, db, sql):
            sql = shown(sql)
            self.sql.append((db, sql))
            return self.rows if "goat_reseed_copy" in sql else []

        def one(self, db, sql):
            sql = shown(sql)
            self.sql.append((db, sql))
            return ""
    ms = MarkSide([["deleted", "sub_gone", "replicator", "2026-12-03 14:01:01+00"],
                   ["kept", "sub_a_to_b", "replicator", "2026-12-03 14:02:02+00"]])
    lines = clear_left_markers(ms, "kratos", "lost", "sub_a_to_b")
    assert lines == ["lost: kratos: a copy marker an earlier run left: sub_gone (role replicator, 2026-12-03 14:01:01+00): deleted",
                     ("lost: kratos: the copy marker for sub_a_to_b, the subscription from the founder this rebuild copies through "
                      "(role replicator, 2026-12-03 14:02:02+00): its copy is under way: kept; this rebuild's synced step deletes it")], lines
    marker_sql = [x for _, x in ms.sql if "goat_reseed_copy" in x]
    assert len(ms.sql) == 1 and len(marker_sql) == 1, ms.sql
    one = " ".join(marker_sql[0].split())
    assert one.startswith("WITH ") and "DELETE FROM public.goat_reseed_copy" in one and "RETURNING" in one, one
    assert "s.sub_name = 'sub_a_to_b'" in one and "s.sub_enabled" in one and "ls.sync_status <> 'r'" in one, one
    # With no subscription to keep, every marker goes.
    ms = MarkSide()
    clear_left_markers(ms, "other", "lost", None)
    one = " ".join(ms.sql[0][1].split())
    assert "DELETE FROM public.goat_reseed_copy" in one and "sub_enabled" not in one, one
    # The lost step sweeps every Spock database, keeping nothing in one it
    # does not rebuild.
    lost_stubs = {"spock_dbs": lambda side: ["kratos", "other"], "local_node": lambda side, db: None,
                  "has_marker": lambda side, db: True, "left_copy_roles": lambda side: []}
    saved = {k: globals()[k] for k in lost_stubs}
    globals().update(lost_stubs)
    try:
        ns = MarkSide()
        try:
            step_lost(ns, MarkSide(), {}, Journal(None), argparse.Namespace())
            raise AssertionError("the lost step found something to rebuild")
        except Refused as err:
            assert err.code == "GB-345", err
        swept = [(db, " ".join(x.split())) for db, x in ns.sql if "goat_reseed_copy" in x]
        assert [db for db, _ in swept] == ["kratos", "other"], ns.sql
        assert all("DELETE FROM public.goat_reseed_copy" in x and "sub_enabled" not in x for _, x in swept), swept
    finally:
        globals().update(saved)
    # In a database the lost step finds to rebuild, its sweep keeps the
    # marker of that database's subscription from the founder while its copy
    # is under way; in one it does not, nothing.
    lost_stubs = {"spock_dbs": lambda side: ["kratos", "other"], "has_marker": lambda side, db: True,
                  "left_copy_roles": lambda side: [],
                  "local_node": lambda side, db: None if db == "other" else ("zagros_a" if side is fs else "zagros_b"),
                  "subs_all": lambda side, db: [{"sub": "sub_a_to_b", "provider": "zagros_a", "slot": "spk_a_b"}],
                  "subs_from": lambda side, db, origin: [], "slot_state": lambda side, slot: ("lost", "")}
    saved = {k: globals()[k] for k in lost_stubs}
    ns, fs = MarkSide(), MarkSide()
    globals().update(lost_stubs)
    try:
        out = step_lost(ns, fs, {}, Journal(None), argparse.Namespace())
        assert [d["db"] for d in out["dbs"]] == ["kratos"], out
        swept = {db: " ".join(x.split()) for db, x in ns.sql if "goat_reseed_copy" in x}
        assert "s.sub_name = 'sub_a_to_b'" in swept["kratos"] and "s.sub_enabled" in swept["kratos"], swept
        assert "sub_enabled" not in swept["other"], swept
    finally:
        globals().update(saved)
    # A slot that went lost and was then dropped by hand is gone, not healthy:
    # its subscription can never be read again either, in both directions. A
    # subscription still initializing may have no slot yet, and is left.
    class StatusSide(MarkSide):
        def __init__(self, status):
            super().__init__()
            self.status = status

        def one(self, db, sql):
            sql = shown(sql)
            self.sql.append((db, sql))
            return self.status if "sub_show_status" in sql else ""
    for status, found in (("down", True), ("initializing", False)):
        lost_stubs = {"spock_dbs": lambda side: ["kratos"], "has_marker": lambda side, db: False,
                      "left_copy_roles": lambda side: [],
                      "local_node": lambda side, db: "zagros_a" if side is fs else "zagros_b",
                      "subs_all": lambda side, db: [{"sub": "sub_a_to_b", "provider": "zagros_a", "slot": "spk_a_b"}],
                      "subs_from": lambda side, db, origin: [], "slot_state": lambda side, slot: ("absent", "")}
        saved = {k: globals()[k] for k in lost_stubs}
        ns, fs = StatusSide(status), StatusSide(status)
        globals().update(lost_stubs)
        try:
            try:
                out = step_lost(ns, fs, {}, Journal(None), argparse.Namespace())
                assert found and [s["sub"] for s in out["dbs"][0]["lost_in"]] == ["sub_a_to_b"], (status, out)
            except Refused as err:
                assert not found and err.code == "GB-345", (status, err)
        finally:
            globals().update(saved)
    # The site's subscription from the node whose slot on the node is gone is
    # the founder's to create again.
    lost_stubs = {"spock_dbs": lambda side: ["kratos"], "has_marker": lambda side, db: False,
                  "left_copy_roles": lambda side: [],
                  "local_node": lambda side, db: "zagros_a" if side is fs else "zagros_b",
                  "subs_all": lambda side, db: [{"sub": "sub_a_to_b", "provider": "zagros_a", "slot": "spk_a_b"}],
                  "subs_from": lambda side, db, origin: [{"db": db, "sub": "sub_b_to_a", "slot": "spk_b_a", "sets": ["default"],
                                                          "forward_origins": []}],
                  "slot_state": lambda side, slot: ("absent", "") if slot == "spk_b_a" else ("reserved", "t")}
    saved = {k: globals()[k] for k in lost_stubs}
    ns, fs = StatusSide("down"), StatusSide("down")
    globals().update(lost_stubs)
    try:
        out = step_lost(ns, fs, {}, Journal(None), argparse.Namespace())
        assert out["dbs"][0]["out_founder"]["sub"] == "sub_b_to_a" and out["dbs"][0]["lost_in"] == [], out
    finally:
        globals().update(saved)
    # recreate drops and creates again a subscription whose slot is gone.
    class GoneSide(SubSide):
        def q(self, db, sql):
            sql = shown(sql)
            self.sql.append(sql)
            return [] if "pg_replication_slots" in sql else []

        def one(self, db, sql):
            sql = shown(sql)
            self.sql.append(sql)
            if "count(*)" in sql:
                return "1"
            return "down" if "sub_show_status" in sql else "host=founder dbname=kratos"
    gside = GoneSide()
    assert recreate(gside, gside, "kratos", {"sub": "sub_a_to_b", "slot": "spk_a_b", "sets": ["default"], "forward_origins": []},
                    "the node's") is True
    assert any("sub_drop" in x for x in gside.sql) and any("sub_create" in x for x in gside.sql), gside.sql
    # The detector says a subscription whose slot at its provider is gone cannot recover.
    assert verdict({"direction": "in", "provider": "site_a", "wal_status": "absent", "status": "down"}).startswith("cannot recover: site_a")
    assert verdict({"direction": "in", "provider": "site_a", "wal_status": "absent", "status": "initializing"}) == "not read"
    # A table's name reaches READ_CHECK, LOCK and COPY, which run with
    # search_path = pg_catalog, pg_temp; in a database postgres owns the
    # session keeps the default path, where regclass::text leaves out a
    # visible schema ('hydra_client'), which then names nothing. Every name the
    # rebuild reads from the catalog carries its schema.
    class NameSide:
        def __init__(self):
            self.sql = []

        def q(self, db, sql):
            self.sql.append(shown(sql))
            return []
    names = NameSide()
    tables_of(names, "hydra", ["default"])
    fk_edges(names, "hydra")
    fk_order(names, "hydra", ["public.a", "public.b"])
    assert names.sql and all("regclass::text" not in x for x in names.sql), names.sql
    assert all(QUALIFIED.split("{")[0] in x for x in names.sql), names.sql
    # copy_mode: a GB-485 from the copy checks (a replica-mode trigger or
    # row-level security) takes the owner copy when the node's psql is a
    # superuser, and stands, naming what is needed, when it is not; checks
    # that pass keep the subscription's roles; --copy-as owner skips them.
    class SupSide:
        def __init__(self, sup):
            self.sup = sup

        def one(self, db, sql):
            return self.sup if "rolsuper" in sql else ""

        def q(self, db, sql):
            return []

    def refuse(*x):
        raise Refused("GB-485", "kratos: the trigger(s) public.t g (ENABLE ALWAYS) fire in replica mode, the mode the copy runs in, "
                      "and would run as replicator, which is not a superuser: nothing was truncated in kratos")
    saved_cm = {k: globals()[k] for k in ("copy_members", "copy_checks")}
    globals().update(copy_members=lambda *x: ["replicator"], copy_checks=refuse)
    try:
        sub = argparse.Namespace(copy_as="subscription")
        assert copy_mode(SupSide("t"), None, "kratos", "s", ["public.t"], None, sub) == (True, [])
        try:
            copy_mode(SupSide("f"), None, "kratos", "s", ["public.t"], None, sub)
            raise AssertionError("copy_mode: no GB-485 when the node's psql is not a superuser")
        except Refused as err:
            assert err.code == "GB-485" and "--node-psql" in err.line and "nothing was truncated in kratos" in err.line, err.line
        globals()["copy_checks"] = lambda *x: None
        assert copy_mode(SupSide("t"), None, "kratos", "s", ["public.t"], None, sub) == (False, ["replicator"])
        assert copy_mode(SupSide("f"), None, "kratos", "s", ["public.t"], None, argparse.Namespace(copy_as="owner")) == (True, [])
    finally:
        globals().update(saved_cm)
    # Every read of an interface's connection string takes it as one line
    # (DSN_LINE): a string stored across lines kept only its host and dbname,
    # and the subscription made again from it had no user or password.
    for f in (recreate, dsn_role):
        src = inspect.getsource(f)
        assert "i.if_dsn FROM" not in src and "{DSN_LINE} FROM" in src, f.__name__
    assert DSN_LINE == "pg_catalog.translate(i.if_dsn, E'\\n\\r\\t', '   ')", DSN_LINE
    assert "regclass::text" not in inspect.getsource(copy_checks), "copy_checks names a table without its schema"
    start = owner_copy_script_start("sub_a_to_b", "spk_origin", True, CATALOG_PATH)
    assert "\x01" not in start and start.index("SET ROLE NONE;") < start.index("SET application_name"), start
    assert "\\set reseed_v0 'sub_a_to_b_copy'" in start and "SET application_name = :'reseed_v0';" in start, start
    fcs = founder_copy_script('"public"."t"')
    assert fcs.startswith(SESSION) and fcs.endswith('COPY (SELECT * FROM "public"."t") TO STDOUT;\n'), fcs
    head = shown(owner_copy_script_head("sub_a_to_b", "spk_origin", True, CATALOG_PATH))
    assert head.startswith("\\set ON_ERROR_STOP on\nSET search_path = pg_catalog, pg_temp;\n"), head
    # A database postgres owns keeps its own search_path in the owner copy, as
    # in every other session (path_line): its guard triggers call their
    # functions unqualified (the revocation guard's goat_revoked).
    own = shown(owner_copy_script_head("sub_a_to_b", "spk_origin", True, ""))
    assert "search_path" not in own and own.startswith("\\set ON_ERROR_STOP on\nSET application_name"), own
    assert "path_line(db)" in inspect.getsource(owner_copy), "owner_copy does not take the database's path_line"
    assert "SET application_name = 'sub_a_to_b_copy';" in head, head
    assert "pg_replication_origin_session_setup('spk_origin')" in head, head
    assert head.index("BEGIN;") < head.index("spock.repair_mode(true)") < head.index("session_replication_role = replica"), head
    assert "INSERT INTO public.goat_reseed_copy (sub_name, copy_user) VALUES ('sub_a_to_b', session_user)" in head, head
    assert "goat_reseed_copy" not in shown(owner_copy_script_head("sub_a_to_b", "spk_origin", False, CATALOG_PATH))
    long_sub = "s" * 70
    assert f"SET application_name = '{(long_sub + '_copy')[:63]}';" in shown(owner_copy_script_head(long_sub, "o", False, CATALOG_PATH))
    assert owner_copy_script_tail() == "COMMIT;\nSELECT pg_replication_origin_session_reset();\n"
    class WritersSide:
        def __init__(self, pending):
            self.pending = pending
        def q(self, db, sql):
            if "pg_database" in sql:
                return [["hydra"], ["postgres"]]
            if "local_sync_status" in sql:
                return [[t] for t in self.pending] if db == "hydra" else []
            return []
        def one(self, db, sql):
            if "pg_extension" in sql:
                return "1" if db == "hydra" else "0"
            if "spock.local_node" in sql or "local_node" in sql:
                return "site_b_hydra" if db == "hydra" else ""
            return ""
    try:
        step_writers(WritersSide(["public.networks", "public.hydra_jwk"]), argparse.Namespace(journal=None))
        raise AssertionError("writers passed while hydra tables were still being copied")
    except Refused as e:
        assert e.code == "GB-348" and "hydra public.networks" in e.line and "network and signing keys" in e.line, e.line
    assert step_writers(WritersSide([]), argparse.Namespace(journal=None)) == 0
    with tempfile.TemporaryDirectory() as d:
        jp = os.path.join(d, "w.json")
        Journal(jp).put("lost", ok=True)
        try:
            step_writers(WritersSide([]), argparse.Namespace(journal=jp))
            raise AssertionError("writers passed before synced")
        except Refused as e:
            assert "synced step has not passed" in e.line, e.line
        Journal(jp).put("synced", ok=True)
        assert step_writers(WritersSide([]), argparse.Namespace(journal=jp)) == 0
    # A node whose platform-admin guard predates the copy marker (it has the
    # ceiling trigger and no goat_reseed_copy) strips every platform admin a
    # copy from the hub carries: refused (GB-603) before anything changes,
    # naming the install that adds the marker. A marker, or a founder that is
    # not the hub, passes.
    d603 = {"db": "kratos", "site_node": "zagros_a", "founder_sub": {"sub": "sub_a_to_b"}}
    for guard, marker, hub, want in ((True, False, True, "GB-603"), (True, True, True, None), (True, False, False, None),
                                     (False, False, True, None)):
        stubs603 = {"ceiling_guard": lambda side, db, g=guard: g, "has_marker": lambda side, db, m=marker: m,
                    "founder_is_hub": lambda side, db, f, h=hub: h}
        saved = {k: globals()[k] for k in stubs603}
        globals().update(stubs603)
        try:
            got = None
            try:
                marker_check(None, d603, "nothing was changed in kratos")
            except Refused as err:
                got = err.code
                assert "ory-narrow-repset" in err.line and MARKER in err.line and "nothing was changed in kratos" in err.line, err.line
            assert got == want, (guard, marker, hub, got)
            hint = identities_hint(None, "kratos", d603)
            if want:
                assert "ory-narrow-repset" in hint and "--copy-as owner" not in hint, hint
            else:
                assert "--copy-as owner" in hint, hint
        finally:
            globals().update(saved)
    print("spock-reseed: self-test ok")
    return 0


def main():
    if sys.argv[1:] == ["--self-test"]:
        return self_test()
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("step", choices=STEPS + ("slots", "writers"))
    ap.add_argument("--node-psql", required=True)
    ap.add_argument("--site-psql")
    ap.add_argument("--peer-psql", action="append", default=[], metavar="NAME=CMD")
    ap.add_argument("--journal")
    ap.add_argument("--wait", type=int, default=600)
    ap.add_argument("--size-fraction", type=float, default=0.25)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--accept", default="", metavar="DIGEST")
    ap.add_argument("--catch-up", dest="catch_up", choices=("journal", "copy"), default="journal",
                    help="reseed: apply the founder's change journal (ADR 1290) before deciding what to copy, where both sides run it (journal, the default); or the copy plan alone (copy)")
    ap.add_argument("--copy-as", dest="copy_as", choices=("subscription", "owner"), default="subscription",
                    help="reseed step: copy as the subscription's roles through Spock's table copy (default), or as the "
                         "node's own superuser in one transaction, for a site whose replication login is not a superuser")
    a = ap.parse_args()
    node = Side("node", a.node_psql)
    peers = {}
    for p in a.peer_psql:
        name, sep, cmd = p.partition("=")
        if not sep or not name or not cmd:
            print(f"spock-reseed: --peer-psql takes NAME=CMD, not {p!r}", file=sys.stderr)
            return 2
        peers[name] = Side(name, cmd)
    if a.step == "writers":
        try:
            return step_writers(node, a)
        except Refused as e:
            print(f"{e.code}: {e.line}", file=sys.stderr)
            return 1
        except RuntimeError as e:
            print(f"spock-reseed: writers: {e}", file=sys.stderr)
            return 2
    if a.step == "slots":
        others = dict(peers)
        if a.site_psql:
            others["site"] = Side("site", a.site_psql)
        try:
            return step_slots(node, others, a)
        except Refused as e:
            print(f"{e.code}: {e.line}", file=sys.stderr)
            return 1
        except (RuntimeError, subprocess.TimeoutExpired, OSError) as e:
            print(f"spock-reseed: slots: {e}", file=sys.stderr)
            return 2
    if not a.site_psql:
        print(f"spock-reseed: {a.step} needs --site-psql", file=sys.stderr)
        return 2
    site = Side("site", a.site_psql)
    try:
        j = Journal(a.journal)
    except (RuntimeError, ValueError, OSError) as e:
        print(f"spock-reseed: {e}", file=sys.stderr)
        return 2
    if a.step != "lost" and not j.get("lost").get("ok"):
        print("GB-345: the lost step has not passed in this journal; run it first", file=sys.stderr)
        return 1
    # What a step recorded before it stopped (the subscriptions the reseed
    # step paused) stays in its entry when it stops again.
    kept = {k: v for k, v in j.get(a.step).items() if k not in ("at", "ok", "code", "line")}
    try:
        out = RUN[a.step](node, site, peers, j, a)
    except Refused as e:
        kept.update({k: v for k, v in j.get(a.step).items() if k not in ("at", "ok", "code", "line")})
        j.put(a.step, ok=False, code=e.code, line=e.line, **kept)
        print(f"{e.code}: {e.line}", file=sys.stderr)
        return 1
    except (RuntimeError, subprocess.TimeoutExpired, OSError, KeyError, ValueError) as e:
        # Not a refusal: a side could not be reached or a statement failed.
        kept.update({k: v for k, v in j.get(a.step).items() if k not in ("at", "ok", "code", "line")})
        j.put(a.step, ok=False, code="", line=str(e), **kept)
        print(f"spock-reseed: {a.step}: {e}", file=sys.stderr)
        return 2
    j.put(a.step, ok=True, **out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
