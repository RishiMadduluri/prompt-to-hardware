#!/bin/bash
# GRPO pilot: 1 GPU for the policy, 8 CPU cores for the p2h gates (CAD + MuJoCo are CPU work).
# UNTESTED on HPC3. Rewards in train/rewards.py.
#SBATCH --job-name=p2h-grpo
#SBATCH -p free-gpu
#SBATCH --gres=gpu:1
#SBATCH --cpus-per-task=16
#SBATCH --mem=64G
#SBATCH --time=48:00:00
#SBATCH --requeue
#SBATCH --output=/pub/%u/logs/%x-%j.out
set -euo pipefail
module load miniconda3/23.5.2
source ~/.mycondainit-23.5.2
conda activate p2h-train
export HF_HOME=/pub/$USER/hf MUJOCO_GL=egl
cd /pub/$USER/prompt-to-hardware
python train/grpo_spec.py --init /pub/$USER/p2h/ckpt/spec_sft --out /pub/$USER/p2h/ckpt/spec_grpo \
    --group 8 --steps 300 --physics-top 2 --resume
