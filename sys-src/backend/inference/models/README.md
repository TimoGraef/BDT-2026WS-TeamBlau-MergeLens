# Model checkpoints (not versioned here)

Place the trained checkpoints from the MergeLens-Artifacts repository here:

```
models/
  phase1/   run.json, text/, tokenizer/
  phase2/   run.json, text/, tokenizer/, fusion.safetensors
```

`docker compose up` mounts this directory read-only at `/models`. The service
serves Phase 2 when all seven author features are present and falls back to
Phase 1 otherwise. Set `MERGELENS_MODEL_DIR=` (empty) to run the placeholder.
