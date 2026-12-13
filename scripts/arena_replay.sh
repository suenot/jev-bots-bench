#!/bin/bash
# Replay rounds of the arena on server1, one model at a time (the host is shared with production services).
# Usage: [MODELS="laya nico_open_jev"] scripts/arena_replay.sh STATE_DIR ROUND_ID... (e.g. /mnt/second/jev-arena/state 2026-W07 2026-W08)
# The rounds must be prepared first (python3 -m arena prepare). Resumable: invoke continues an exact prefix of each model's answers.
# Run it as a unit with limits, e.g.: systemd-run --unit jev-arena-replay --nice 5 -p CPUQuota=800% scripts/arena_replay.sh ...
set -u
state="$1"; shift
cd "$(dirname "$0")/.." || exit 1
for round in "$@"; do
  for model in ${MODELS:-laya nico_open_jev gliner25}; do
    python3 -m arena invoke --out "$state/$round" --models "$model" >> "$state/$round/invoke-$model.log" 2>&1
  done
done
echo done > "$state/replay.$(echo "${MODELS:-all}" | tr ' ' '-').done"
