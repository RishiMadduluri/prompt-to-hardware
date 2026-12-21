"""GRPO pilot on spec writing, rewarded by p2h's gates (train/rewards.py). UNTESTED here (no GPU).
Physics (level 3) is expensive, so the reward function runs it only for the best `--physics-top`
completions of each group; the rest stop at level 2.
"""
import argparse, glob, json, os
from concurrent.futures import ProcessPoolExecutor
from datasets import Dataset
from peft import LoraConfig
from trl import GRPOConfig, GRPOTrainer
from train.rewards import score
from p2h.datagen import sample_prompt
import random

def briefs(n, seed=123):
    rng = random.Random(seed)
    return Dataset.from_list([{"prompt": [{"role": "user", "content": sample_prompt(rng)}]} for _ in range(n)])

def make_reward(physics_top, workers):
    pool = ProcessPoolExecutor(workers)
    def reward(prompts, completions, **kw):
        texts = [c[0]["content"] if isinstance(c, list) else c for c in completions]
        brs = [p[-1]["content"] if isinstance(p, list) else p for p in prompts]
        fast = list(pool.map(score, texts, brs))                         # levels 0-2 for every sample
        out = [s for _, s, _ in fast]
        if physics_top:
            top = sorted(range(len(out)), key=lambda i: -out[i])[:physics_top]
            top = [i for i in top if fast[i][0] >= 3]
            for i, r in zip(top, pool.map(score, [texts[i] for i in top], [brs[i] for i in top], [True] * len(top))):
                out[i] = r[1]
        return out
    return reward

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--init"); ap.add_argument("--out"); ap.add_argument("--group", type=int, default=8)
    ap.add_argument("--steps", type=int, default=300); ap.add_argument("--physics-top", type=int, default=2)
    ap.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 4) - 2)); ap.add_argument("--resume", action="store_true")
    a = ap.parse_args()
    cfg = GRPOConfig(output_dir=a.out, num_generations=a.group, per_device_train_batch_size=a.group, max_steps=a.steps,
                     learning_rate=5e-6, beta=0.02, max_completion_length=512, logging_steps=5, save_steps=25, fp16=True)
    tr = GRPOTrainer(model=os.path.join(a.init, "final"), reward_funcs=make_reward(a.physics_top, a.workers), args=cfg,
                     train_dataset=briefs(4000), peft_config=LoraConfig(r=16, lora_alpha=32, target_modules="all-linear"))
    last = sorted(glob.glob(os.path.join(a.out, "checkpoint-*")), key=lambda p: int(p.split("-")[-1]))
    tr.train(resume_from_checkpoint=last[-1] if (a.resume and last) else None)
    tr.save_model(os.path.join(a.out, "final"))
