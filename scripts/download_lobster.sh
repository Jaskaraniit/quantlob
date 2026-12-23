#!/usr/bin/env bash
# LOBSTER's public sample day (2012-06-21, NASDAQ, 10 levels): what is needed, what is there, what is missing.
#
# The files belong to LOBSTER (lobsterdata.com) and are not part of this project. Get them from LOBSTER and read the terms there.
# If you are allowed to use a copy on another server, name it: LOBSTER_MIRROR=https://... ./scripts/download_lobster.sh
# The address has to hold LOBSTER_SampleFile_<TICKER>_2012-06-21_10/<file>.
set -euo pipefail
OUT="${1:-data/raw/lobster}"; mkdir -p "$OUT"
pids=(); missing=0
for S in AAPL AMZN GOOG INTC MSFT; do
  for K in message orderbook; do
    F="${S}_2012-06-21_34200000_57600000_${K}_10.csv"
    [ -s "$OUT/$F" ] && continue
    if [ -n "${LOBSTER_MIRROR:-}" ]; then
      ( curl -sSfL --retry 4 -o "$OUT/$F.part" "$LOBSTER_MIRROR/LOBSTER_SampleFile_${S}_2012-06-21_10/$F" && mv "$OUT/$F.part" "$OUT/$F" ) &
      pids+=($!)
    else
      echo "missing: $OUT/$F"; missing=1
    fi
  done
done
for p in "${pids[@]:-}"; do [ -n "$p" ] && wait "$p"; done
if [ "$missing" = 1 ]; then
  echo
  echo "Download the samples with ten levels at https://lobsterdata.com (Data Samples), unpack them, and put the CSV files into $OUT."
  exit 1
fi
ls -la "$OUT"
