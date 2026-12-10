#!/bin/bash
# rpmrebuild --change-spec-files filter: keep a %files line only when its path
# is on disk. The base image installs without some %lang and doc files, which
# rpm -V passes over and rpmbuild would stop on.
while IFS= read -r line; do
  path=$(printf '%s' "$line" | sed -n 's/.*"\(\/[^"]*\)".*/\1/p')
  if [ -n "$path" ] && [ ! -e "$path" ] && [ ! -L "$path" ]; then
    continue
  fi
  printf '%s\n' "$line"
done
