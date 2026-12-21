# Cloud option (rates from the KB price sheet read 2026-12-21; re-check before renting)

| Job | GPU | Hours (estimate) | Cost |
|---|---|---|---|
| Data engine, 20k fast samples | none (CPU) | ~60 CPU-hours | Modal CPU or HPC3 free; a few $ on Modal |
| Spec SFT, 1.5-3B LoRA | L40S ($1.09/h RunPod) | 1-2 | ~$2 (or Modal's $30/month credit) |
| Trajectory SFT, 7B LoRA, 16k ctx | L40S | 10-20 | $11-22 |
| GRPO pilot, 1.5B, gates 0-3 | L40S + 16 vCPU | 6-10 | ~$7-11 + CPU |
| GRPO 7B with physics | A100 80 GB ($2.09/h) | 60-100 | $125-210 **[> $25: ask first]** |
| Continued pretraining 1.5B, 1B tokens | A100 | ~20 | ~$45 **[> $25: ask first]** |
| Computer-use stage A (screen reading SFT) | L40S | 5-10 | $5-11 |

Modal: base rates are preemptible and the Starter plan includes $30/month of credit, which covers
the spec SFT and the GRPO pilot. RunPod bills per second with no spot tier.
`cloud/modal_datagen.py` runs the data engine as parallel CPU containers.
