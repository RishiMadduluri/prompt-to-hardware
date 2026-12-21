#!/bin/bash
# Synthetic data on HPC3's free CPU partition (preemptible, 3-day max, one-time 1,000 core-hour
# personal allocation per the KB: 100 tasks x 1 core x ~2 h = ~200 core-hours). UNTESTED on HPC3:
# check partition names with `sinfo` first.
#SBATCH --job-name=p2h-datagen
#SBATCH -p free
#SBATCH --array=0-99
#SBATCH --cpus-per-task=1
#SBATCH --mem=4G
#SBATCH --time=04:00:00
#SBATCH --requeue
#SBATCH --output=/pub/%u/logs/%x-%A_%a.out
set -euo pipefail
cd /pub/$USER/prompt-to-hardware
OUT=/pub/$USER/p2h/data
mkdir -p "$OUT"
N=${N:-200}                 # per task; 100 tasks -> 20k fast samples
PHYS=${PHYS:-}              # set PHYS=--physics for the physics shard (use N=20)
apptainer exec /pub/$USER/p2h.sif python -m p2h.datagen --n "$N" --seed "$SLURM_ARRAY_TASK_ID" $PHYS \
    --out "$OUT/shard_${SLURM_ARRAY_TASK_ID}${PHYS:+_phys}.jsonl"
# datagen appends, so a requeued task continues its shard; dedupe by (seed, id) when merging.
