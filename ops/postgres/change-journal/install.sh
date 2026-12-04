#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Install change-journal into one database. Idempotent: safe to run again to
# upgrade the functions in place.
#
#   install.sh <psql connection args...>     e.g.  install.sh -h db1 -U postgres -d app
#
# Then, once per database:  SELECT cj.start('<this node name>');
#                           SELECT cj.track('public.some_table');
# Needs: wal_level = logical, track_commit_timestamp = on, a free replication
# slot, and a role that may create slots and replication origins.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
exec psql -v ON_ERROR_STOP=1 -X -q "$@" -f "$here/sql/change_journal.sql"
