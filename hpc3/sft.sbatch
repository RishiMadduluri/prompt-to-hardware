#!/bin/bash
# Spec / trajectory SFT with LoRA on a free GPU (A30 24 GB seen in Rishi's earlier run; RTX 6000 / L40S
# may also appear). Preemptible: checkpoints every 200 steps and resumes. UNTESTED on HPC3.
#SBATCH --job-name=p2h-sft
#SBATCH -p free-gpu
#SBATCH --gres=gpu:1
#SBATCH --cpus-per-task=8
#SBATCH --mem=48G
#SBATCH --time=24:00:00
#SBATCH --requeue
#SBATCH --output=/pub/%u/logs/%x-%j.out
set -euo pipefail
module load miniconda3/23.5.2
source ~/.mycondainit-23.5.2
conda activate p2h-train          # torch + transformers + peft + trl + datasets, created once in /pub
export HF_HOME=/pub/$USER/hf
cd /pub/$USER/prompt-to-hardware
python train/sft_spec.py --data /pub/$USER/p2h/data --model ${MODEL:-Qwen/Qwen2.5-Coder-1.5B-Instruct} \
    --out /pub/$USER/p2h/ckpt/spec_sft --resume
