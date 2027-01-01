# Model checkpoints (not versioned here)

Copy `phase1/` and `phase2/` from a single run in `Classifier/` in
[MergeLens-Artifacts](https://github.com/TimoGraef/MergeLens-Artifacts) here:

```
models/
  phase1/   run.json, text/, tokenizer/
  phase2/   run.json, text/, tokenizer/, fusion.safetensors
```

Docker Compose mounts this directory read-only at `/models` and loads the
checkpoints by default. For download and startup
instructions, see the [Inference User Guide](../../../../sys-doc/backend/inference/user-guide.md).
