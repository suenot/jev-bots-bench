#!/bin/bash
# Jev models on the layered inputs (demo window, 455 decisions). One model at a time, low priority: server1 is shared with production services.
cd /mnt/second/jev-bots-bench
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 TOKENIZERS_PARALLELISM=false OMP_NUM_THREADS=2 MKL_NUM_THREADS=2
M=/mnt/second/jev-bots-bench/models
run() { model=$1; V=$2; shift 2
  echo "$(date -u +%FT%TZ) start $model $V" >> v2/queue.log
  nice -n 19 python3 benchmark/run.py invoke --events v2/events-$V.jsonl --output v2/$model-$V.responses.jsonl --resume -- "$@" >> v2/$model.log 2>&1
  echo "$(date -u +%FT%TZ) done $model $V rows=$(wc -l < v2/$model-$V.responses.jsonl)" >> v2/queue.log
}
for V in V1 V2; do run laya $V env LAYA_MODEL_PATH=$M/laya .venv-laya/bin/python adapters/laya_decide.py; done
for V in V1 V2; do run nico_open_jev $V env NICO_OPEN_JEV_SOURCE_DIR=/mnt/second/jev-bots-bench/.runtime-nico-open-jev/source NICO_OPEN_JEV_MODEL_PATH=$M/nico-open-jev .runtime-nico-open-jev/node-v22.16.0-linux-x64/bin/node adapters/nico_open_jev_decide.mjs; done
for V in V1 V2; do run gliner25 $V env GLINER_MODEL_PATH=$M/gliner25 .venv-gliner/bin/python adapters/gliner_decide.py; done
echo "$(date -u +%FT%TZ) queue finished" >> v2/queue.log
