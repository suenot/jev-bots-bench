#!/bin/bash
# Jev models on the news-event week (2026-02-09..16). One model at a time at the lowest priority: server1 is shared.
cd /mnt/second/jev-bots-bench
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 TOKENIZERS_PARALLELISM=false OMP_NUM_THREADS=2 MKL_NUM_THREADS=2
M=/mnt/second/jev-bots-bench/models
run() { model=$1; V=$2; shift 2
  echo "$(date -u +%FT%TZ) start $model $V" >> news-v3/queue.log
  nice -n 19 python3 benchmark/run.py invoke --events news-v3/events-$V.jsonl --output news-v3/$model-$V.responses.jsonl --resume -- "$@" >> news-v3/$model.log 2>&1
  echo "$(date -u +%FT%TZ) done $model $V rows=$(wc -l < news-v3/$model-$V.responses.jsonl)" >> news-v3/queue.log
}
for V in N0 N2 N1; do run laya $V env LAYA_MODEL_PATH=$M/laya .venv-laya/bin/python news-v3/laya_news_decide.py; done
echo "$(date -u +%FT%TZ) queue finished" >> news-v3/queue.log
