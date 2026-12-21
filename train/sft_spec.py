"""Spec SFT: brief -> DesignSpec JSON, LoRA on a small coder. UNTESTED in the build sandbox (no GPU).
Needs: torch, transformers, peft, trl, datasets (pin versions on first install and record them here).
Data: JSONL shards from p2h.datagen; only records whose design passed are used as targets.
"""
import argparse, glob, json, os
from datasets import Dataset
from peft import LoraConfig
from trl import SFTConfig, SFTTrainer

SYSTEM = open(os.path.join(os.path.dirname(__file__), "..", "prompts", "spec_prompt.md")).read().split("Brief:")[0]

def load(data_dir):
    rows = []
    for f in glob.glob(os.path.join(data_dir, "*.jsonl")):
        for line in open(f):
            r = json.loads(line)
            if r.get("passed") and "spec" in r:
                spec = {k: v for k, v in r["spec"].items() if k != "notes"}
                rows.append({"messages": [{"role": "system", "content": SYSTEM},
                                          {"role": "user", "content": r["prompt"]},
                                          {"role": "assistant", "content": json.dumps(spec)}]})
    return Dataset.from_list(rows)

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--data"); ap.add_argument("--model"); ap.add_argument("--out"); ap.add_argument("--resume", action="store_true")
    a = ap.parse_args()
    ds = load(a.data).train_test_split(test_size=0.02, seed=0)
    cfg = SFTConfig(output_dir=a.out, num_train_epochs=2, per_device_train_batch_size=4, gradient_accumulation_steps=4,
                    learning_rate=2e-4, lr_scheduler_type="cosine", warmup_ratio=0.03, logging_steps=20,
                    save_steps=200, save_total_limit=3, fp16=True, gradient_checkpointing=True, max_length=4096)
    trainer = SFTTrainer(model=a.model, args=cfg, train_dataset=ds["train"], eval_dataset=ds["test"],
                         peft_config=LoraConfig(r=16, lora_alpha=32, lora_dropout=0.05, target_modules="all-linear"))
    last = sorted(glob.glob(os.path.join(a.out, "checkpoint-*")), key=lambda p: int(p.split("-")[-1]))
    trainer.train(resume_from_checkpoint=last[-1] if (a.resume and last) else None)
    trainer.save_model(os.path.join(a.out, "final"))
