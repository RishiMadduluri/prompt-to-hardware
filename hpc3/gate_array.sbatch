#!/bin/bash
# Gate-outcome data for the surrogate and the cascade cost model (CPU only; ~12 s per sample today).
# 50 tasks x 40 samples x ~12 s ≈ 7 core-hours. UNTESTED on HPC3: check `sinfo` partition names.
#SBATCH --job-name=p2h-gates
#SBATCH -p free
#SBATCH --array=0-49
#SBATCH --cpus-per-task=1
#SBATCH --mem=4G
#SBATCH --time=02:00:00
#SBATCH --requeue
#SBATCH --output=/pub/%u/logs/%x-%A_%a.out
set -euo pipefail
cd /pub/$USER/prompt-to-hardware
apptainer exec /pub/$USER/p2h.sif python -m train.gate_data --n 40 --seed "$SLURM_ARRAY_TASK_ID" \
    --out /pub/$USER/p2h/data/gates_${SLURM_ARRAY_TASK_ID}.jsonl
