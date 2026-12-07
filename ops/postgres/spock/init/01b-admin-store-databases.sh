#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
#
# The admin stores' own databases on a host born with
# admin_stores_shared_database false: portal_registry, id_console_onboard and
# id_console_orgs, empty and owned by postgres until the store roles
# (goat-zenoh-portal-store, id-admin-console-store) hand each to its owner and
# install it, as on every host before ADR 1296. A host born with the flag true
# (GOAT_ADMIN_STORES_SHARED=true in the container's environment, rendered into
# .env from the goatnet's group_vars) gets none of them: its stores are schemas
# of goat_admin (01-databases.sql), so it never has a database to migrate.
#
# The postgres entrypoint sources this file on an empty PGDATA only, after
# 01-databases.sql, over the local socket.
case "${GOAT_ADMIN_STORES_SHARED:-false}" in
  true)
    echo "01b-admin-store-databases: admin_stores_shared_database is true; the admin stores live in goat_admin"
    ;;
  false)
    for goat_admin_store_db in id_console_onboard id_console_orgs portal_registry; do
      psql -v ON_ERROR_STOP=1 --username postgres --no-password --dbname postgres \
        -c "CREATE DATABASE $goat_admin_store_db"
    done
    ;;
  *)
    echo "01b-admin-store-databases: GOAT_ADMIN_STORES_SHARED is '${GOAT_ADMIN_STORES_SHARED}', not true or false" >&2
    false
    ;;
esac
