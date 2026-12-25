# MergeLens PR classifier

Phase 1 predicts historical merge outcomes from pre-tokenized PR titles and
descriptions. Phase 2 tests whether seven author features improve the baseline.
Classes are `0` (closed without merging) and `1` (merged).

## Prepared input

Standalone runs use one prepared Parquet snapshot. This local adapter supports
development while the shared interface is coordinated with the preprocessing
and database branches. Tests use synthetic tokenized records.

Shared tokenized snapshots are available under `Tokenization/` in
[MergeLens-Artifacts](https://github.com/TimoGraef/MergeLens-Artifacts) (private
repository, Git LFS required). Use a tokenized Parquet snapshot from this directory
as the training input.

| Column | Prepared value |
|---|---|
| `pr_id` | Stable, non-null PR identifier |
| `dataset_split` | `train`, `validation`, or `test` |
| `merged` | Known terminal outcome, Boolean or integer 0/1. Handle unknown outcomes upstream. |
| `input_ids` | Integer token IDs for `[CLS] title [SEP] description [SEP]` |
| `attention_mask` | Matching Boolean or integer 0/1 list |

Use the tokenizer for the selected ModernBERT-base revision. The module checks
token IDs, special tokens, masks, and context length. It accepts unpadded or
right-padded rows and pads each batch to its longest sequence.

Include all three splits in the same immutable snapshot for training and
evaluation. The module checks its hash and rejects PRs that cross splits.
Record when text and metadata were captured. Later GitHub API values can differ
from the values when the PR opened.

**Phase 2 feature order**

`user_followers`, `user_following`, `user_public_repos`, `user_public_gists`,
`user_has_bio`, `user_has_public_email`, `account_age_days`.

The five numerical fields must be finite and nonnegative. The module applies
`log1p` and standardizes using the training split’s mean and population standard
deviation (scale 1 for constant fields). It keeps the Boolean fields as 0/1.
Phase 2 skips PRs with a null in any author field before fitting the scaling
parameters or building batches. `run.json` records the number excluded per
split. For the model comparison, both models use the same test rows with
complete author metadata. `comparison.json` records any test exclusions.

## Train and evaluate with Docker

Save the snapshot as `sys-src/backend/pr-classifier/input/prepared.parquet` and
run from `sys-src/`. Set `POSTGRES_PASSWORD` in the local `.env` file as required
by Compose.

```sh
docker compose build pr-classifier
docker compose run --rm pr-classifier phase1 --dataset input/prepared.parquet --output output/run-name/phase1
docker compose run --rm pr-classifier phase2 --dataset input/prepared.parquet --phase1 output/run-name/phase1 --output output/run-name/phase2
docker compose run --rm pr-classifier evaluate --dataset input/prepared.parquet --phase1 output/run-name/phase1 --phase2 output/run-name/phase2 --output output/run-name/comparison.json
docker compose run --rm --entrypoint python pr-classifier -m unittest discover -s test -v
```

Phase 1 downloads the weights and tokenizer into the Compose cache on first
use. Replace `run-name` with a descriptive, unique run name. Checkpoints and
reports go to the corresponding directory under the host's `output/`.

For local development with Python 3.12, install `requirements.txt` in the
module directory. Use `python train.py` with the same subcommands and
`python -m unittest discover -s test -v` for tests. See `--help` for batch size,
learning rate, weight decay, epochs, seed, and device. Phase 1 also accepts
the model ID, revision, and `--unfrozen-layers`. Phase 2 accepts hidden sizes and
dropout.

Compose defaults to CPU. Native runs use CUDA automatically when PyTorch and
the hardware support it. For an NVIDIA container, run from `sys-src/` in a
POSIX shell.

```sh
docker build --build-arg TORCH_INDEX_URL=https://download.pytorch.org/whl/cu128 -t mergelens-pr-classifier:cuda backend/pr-classifier
docker run --rm --gpus all -e HF_HOME=/model-cache \
  -v "$PWD/backend/pr-classifier/input:/app/input:ro" \
  -v "$PWD/backend/pr-classifier/output:/app/output" \
  -v sys-src_classifier-model-cache:/model-cache \
  mergelens-pr-classifier:cuda phase1 --device cuda --dataset input/prepared.parquet --output output/run-name/phase1
```

## Training and checkpoints

- **Phase 1** trains the last two Transformer layers, classification projection,
  and final linear layer by default. The official ModernBERT sequence classifier
  keeps the embeddings, first 20 layers, and final encoder normalization frozen.
- **Phase 2** freezes the entire Phase-1 model in evaluation mode with gradients
  disabled. It uses the 768 values after masked mean pooling and the learned
  projection, immediately before the final linear layer. Only the fusion head
  trains (775 → 128 → 32 → 2, GELU, 0.2 dropout after the first GELU).

Both phases use AdamW and cross-entropy on raw logits. Checkpoint selection
maximizes validation accuracy. Ties go to the lowest validation loss, then
to the earliest epoch. The validation history also records macro-F1.

Checkpoints contain `text/` (configuration and weights), `tokenizer/`, and
`run.json` (settings, validation history, and dataset hash). Phase 2 copies the
Phase-1 text model and tokenizer, then adds `fusion.safetensors` and the fitted
author transforms in `run.json`. The resulting checkpoint is self-contained.
The saved tokenizer is the unchanged pretrained tokenizer downloaded in Phase 1.

`evaluate` verifies checkpoint provenance and compares both models on the same
test rows. Its JSON reports accuracy, macro-F1, ROC-AUC, per-class precision,
recall and F1, and confusion matrices in class order 0, 1. ROC-AUC is null when
the test split contains a single class.

## Tune Phase 2

Run `tune-phase2` **instead of** `phase2` with a completed Phase-1 checkpoint
and a fresh output directory. The regular training and evaluation commands
remain available.

```sh
docker compose run --rm pr-classifier tune-phase2 --dataset input/prepared.parquet --phase1 output/run-name/phase1 --output output/run-name/phase2 --trials 32 --seed 42
```

The frozen encoder runs once over eligible training and validation rows.
`--encode-batch-size` (default 8) controls this step. The search keeps the
resulting features in RAM and trains one 128 → 32 fusion head at a time with
AdamW, a constant learning rate and the same initialization seed.

| Parameter | Search space | Baseline |
|---|---|---|
| Learning rate | 0.0001–0.003, log scale | 0.001 |
| Batch size | 4, 8, 16 | 8 |
| Weight decay | 0.00001–0.1, log scale | 0.01 |
| Dropout | 0–0.5, linear | 0.2 |

The first trial uses the baseline. Each trial reports its best validation
accuracy after three epochs before Optuna proposes the next configuration.
The startup budget includes the baseline and equals one third of the trials
rounded down, bounded to 1–10. Subsequent proposals use seeded TPE.

After all initial trials, retain the top half (rounded down), train each
survivor for one more epoch and repeat until one remains. Rank by the best
validation accuracy seen so far, then lowest loss and earliest epoch. For
32 trials the active counts are 32 → 16 → 8 → 4 → 2 → 1 (126 head epochs).
Training continues from the latest weights and optimizer state. Only the
best weights of the winner are exported in the usual Phase-2 format.

`summary.json` records configurations (`c001`, `c002`, ...), validation
histories, rankings, eliminations and the winner. Temporary head states are
discarded during pruning and at exit. Run `evaluate` separately after selection.

## Share Run Artifacts

The local `input/` and `output/` directories are excluded from Git. Share a
completed run through the `Classifier/` directory in MergeLens-Artifacts, keeping
both checkpoint directories together and using Git LFS for model weights:

```text
Classifier/
  run-name/
    phase1/
    phase2/
    comparison.json
```

The comparison report supports evaluation. Preserve each complete checkpoint
directory, including its `run.json`, for inference. For deployment, follow the
[Inference User Guide](../inference/user-guide.md).

## Offline prediction

Load either checkpoint once with `Predictor(checkpoint_dir, device="cpu")`
from `pr_classifier.py`. Call `predict(records)` with a batch of mappings
containing `input_ids` and `attention_mask`. The caller tokenizes raw PR text
using the tokenizer saved with the checkpoint and the same conventions as the
training data. For fusion, add the seven raw author fields to each record.
Results contain `prediction` and `probabilities` in class order 0, 1.
