"""Serve the trained MergeLens checkpoints behind the inference contract.

The classifier code is shared with the offline training path (``pr_classifier``),
so the served model applies exactly the same representation, metadata scaling
and checkpoint validation that produced the reported offline results.
"""
from pathlib import Path

import torch
from transformers import AutoTokenizer

from classifier_data import METADATA_FIELDS, collate_examples, file_sha256, prepare_example
from language_detection import detect_pr_language
from pr_classifier import forward_logits, load_model, read_run
from text_cleaning import clean_text

MAX_TOKENS = 1024  # Same budget as the preprocessing tokenization step.
MERGED = 1  # Label index of the positive class in the training data.


def tokenize_pair(title, description, tokenizer, max_length):
    """Mirror preprocessing: [CLS] title [SEP] description [SEP], title kept first."""
    cls, sep, pad = tokenizer.cls_token_id, tokenizer.sep_token_id, tokenizer.pad_token_id
    budget = max_length - 3
    title_ids = tokenizer.encode(title, add_special_tokens=False, truncation=False)[:budget]
    description_ids = tokenizer.encode(description, add_special_tokens=False, truncation=False)
    description_ids = description_ids[:budget - len(title_ids)]
    # A literal padding token would be masked as padding; drop it instead of failing the request.
    title_ids = [token for token in title_ids if token != pad]
    description_ids = [token for token in description_ids if token != pad]
    input_ids = [cls, *title_ids, sep, *description_ids, sep]
    return {"input_ids": input_ids, "attention_mask": [1] * len(input_ids)}


class ModelServer:
    """Load phase-1 and optional phase-2 checkpoints from one artifact directory.

    ``model_dir`` contains ``phase1/`` and/or ``phase2/`` exactly as written by
    ``train.py``. Phase 2 embeds the frozen phase-1 text model, so when both are
    present only one copy of the text model is kept in memory.
    """

    def __init__(self, model_dir, device="cpu"):
        model_dir = Path(model_dir)
        self.device = device
        self.text_model = self.fusion = self.scaling = None
        phase1, phase2 = model_dir / "phase1", model_dir / "phase2"
        if (phase2 / "run.json").exists():
            run = read_run(phase2, "phase2")
            self.fusion = load_model(phase2, run).to(device).eval()
            self.text_model = self.fusion.text_model
            self.scaling = run["metadata"]
            self.tokenizer = AutoTokenizer.from_pretrained(phase2 / "tokenizer", local_files_only=True)
            if (phase1 / "run.json").exists() and run.get("phase1_model_sha256") != file_sha256(
                    phase1 / "text" / "model.safetensors"):
                raise ValueError("phase2 was not trained on the provided phase1 checkpoint")
            self.dataset_sha256 = run["dataset_sha256"]
        elif (phase1 / "run.json").exists():
            run = read_run(phase1, "phase1")
            self.text_model = load_model(phase1, run).to(device).eval()
            self.tokenizer = AutoTokenizer.from_pretrained(phase1 / "tokenizer", local_files_only=True)
            self.dataset_sha256 = run["dataset_sha256"]
        else:
            raise ValueError(f"No phase1/ or phase2/ checkpoint found in {model_dir}")
        self.config = self.text_model.config
        self.max_length = min(MAX_TOKENS, self.config.max_position_embeddings)

    def version(self, phase):
        return f"modernbert-{phase}-{self.dataset_sha256[:8]}"

    @property
    def phases(self):
        return ["phase1"] + (["phase2"] if self.fusion is not None else [])

    @torch.inference_mode()
    def predict(self, title, description, metadata):
        title, description = clean_text(title), clean_text(description)
        language = detect_pr_language(title, description)
        record = tokenize_pair(title, description, self.tokenizer, self.max_length)
        use_fusion = self.fusion is not None and all(metadata.get(field) is not None for field in METADATA_FIELDS)
        if use_fusion:
            record.update(metadata)
            example = prepare_example(record, self.config, self.scaling)
            model, phase = self.fusion, "phase2"
        else:
            example = prepare_example(record, self.config)
            model, phase = self.text_model, "phase1"
        inputs, _ = collate_examples([example], pad_token_id=self.config.pad_token_id)
        logits = forward_logits(model, {key: value.to(self.device) for key, value in inputs.items()})
        probability = float(logits.softmax(dim=-1)[0, MERGED].cpu())
        return probability, self.version(phase), language
