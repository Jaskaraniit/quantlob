#!/bin/sh
# Turns the few settings of the container into command-line options. See docs/deployment.md.
set -eu
on() { case "$1" in 1 | true | TRUE | yes | on) return 0 ;; *) return 1 ;; esac; }

if on "${DEMO_MODE:-true}"; then
  set -- serve --public --host 0.0.0.0 --port "${PORT:-8080}" --site build/site
  if on "${LIVE_ENABLED:-false}"; then
    set -- "$@" --live
    if on "${PAPER_ENABLED:-false}"; then set -- "$@" --paper; fi
  elif on "${PAPER_ENABLED:-false}"; then
    echo "PAPER_ENABLED needs LIVE_ENABLED: paper strategies trade on a live book. Starting without them." >&2
  fi
else
  set -- serve --port "${PORT:-8080}"
fi
exec python -m quantlob "$@"
