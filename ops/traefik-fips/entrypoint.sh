#!/bin/sh
# The upstream traefik image's entry point, kept so the image runs the same
# commands: options alone (`--providers.file...`) and Traefik subcommands
# (`version`, `healthcheck`) run through traefik; anything else runs as given.
set -e

if [ "${1#-}" != "$1" ]; then
    set -- traefik "$@"
fi

if traefik "$1" --help >/dev/null 2>&1; then
    set -- traefik "$@"
else
    echo "= '$1' is not a Traefik command: assuming shell execution." 1>&2
fi

exec "$@"
