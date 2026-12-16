import json
from pathlib import Path

import torch
from safetensors.torch import load_file
from torch import nn
from transformers import ModernBertForSequenceClassification

from classifier_data import METADATA_FIELDS, collate_examples, prepare_example


MODEL_ID = "answerdotai/ModernBERT-base"
MODEL_REVISION = "8949b909ec900327062f0ebf497f51aef5e6f0c8"
MODEL_OPTIONS = {"attn_implementation": "sdpa", "reference_compile": False, "use_safetensors": True}
REPRESENTATION = "masked-mean-modernbert-head"


def validate_text_config(config):
    if (config.model_type != "modernbert" or config.hidden_size != 768
            or config.num_labels != 2 or config.classifier_pooling != "mean"):
        raise ValueError("Expected ModernBERT with 768 hidden units, mean pooling and two labels")
    special_ids = (config.cls_token_id, config.sep_token_id, config.pad_token_id)
    if (any(type(token) is not int or not 0 <= token < config.vocab_size for token in special_ids)
            or len(set(special_ids)) != len(special_ids)):
        raise ValueError("ModernBERT must define distinct CLS, SEP and PAD tokens")


def configure_text_training(model, unfrozen_layers=2):
    validate_text_config(model.config)
    layers = model.model.layers
    if not 0 <= unfrozen_layers < len(layers):
        raise ValueError(f"unfrozen_layers must be between 0 and {len(layers) - 1}")
    model.model.requires_grad_(False)
    for layer in layers[len(layers) - unfrozen_layers:]:
        layer.requires_grad_(True)
    model.head.requires_grad_(True)
    model.classifier.requires_grad_(True)


class FusionClassifier(nn.Module):
    def __init__(self, text_model, hidden_sizes=(128, 32), dropout=0.2):
        super().__init__()
        validate_text_config(text_model.config)
        self.text_model = text_model.requires_grad_(False).eval()
        self.head = nn.Sequential(
            nn.Linear(text_model.config.hidden_size + len(METADATA_FIELDS), hidden_sizes[0]),
            nn.GELU(),
            nn.Dropout(dropout),
            nn.Linear(hidden_sizes[0], hidden_sizes[1]),
            nn.GELU(),
            nn.Linear(hidden_sizes[1], 2),
        )

    def train(self, mode=True):
        super().train(mode)
        self.text_model.eval()
        return self

    @torch.no_grad()
    def text_representation(self, input_ids, attention_mask):
        hidden = self.text_model.model(input_ids=input_ids, attention_mask=attention_mask).last_hidden_state
        # Match the official sequence classifier up to the input of its final linear layer.
        pooled = (hidden * attention_mask.unsqueeze(-1)).sum(dim=1) / attention_mask.sum(dim=1, keepdim=True)
        return self.text_model.drop(self.text_model.head(pooled))

    def forward(self, input_ids, attention_mask, metadata):
        representation = self.text_representation(input_ids, attention_mask)
        return self.head(torch.cat((representation, metadata), dim=-1))


def forward_logits(model, inputs):
    result = model(**inputs)
    return result if isinstance(model, FusionClassifier) else result.logits


def read_run(checkpoint, expected_phase=None):
    checkpoint = Path(checkpoint)
    try:
        run = json.loads((checkpoint / "run.json").read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise ValueError(f"No completed classifier checkpoint at {checkpoint}") from error
    if (run.get("format_version") != 1 or run.get("phase") not in {"phase1", "phase2"}
            or run.get("representation") != REPRESENTATION):
        raise ValueError(f"Unsupported classifier checkpoint at {checkpoint}")
    if expected_phase and run["phase"] != expected_phase:
        raise ValueError(f"Expected a {expected_phase} checkpoint at {checkpoint}")
    if run["phase"] == "phase2" and run.get("metadata", {}).get("fields") != list(METADATA_FIELDS):
        raise ValueError(f"Invalid fusion metadata fields at {checkpoint}")
    return run


def load_text_model(checkpoint):
    model, loading = ModernBertForSequenceClassification.from_pretrained(
        Path(checkpoint) / "text", local_files_only=True, output_loading_info=True, **MODEL_OPTIONS
    )
    if any(loading[key] for key in ("missing_keys", "unexpected_keys", "mismatched_keys", "error_msgs")):
        raise ValueError(f"Incomplete ModernBERT text model at {checkpoint}: {loading}")
    validate_text_config(model.config)
    return model


def load_model(checkpoint, run):
    model = load_text_model(checkpoint)
    if run["phase"] == "phase2":
        model = FusionClassifier(model, run["training"]["hidden_sizes"], run["training"]["dropout"])
        model.head.load_state_dict(load_file(Path(checkpoint) / "fusion.safetensors"))
    return model


class Predictor:
    """Load a completed local checkpoint and classify batches of pre-tokenized PR records."""

    def __init__(self, checkpoint, device="cpu"):
        run = read_run(checkpoint)
        self.model = load_model(checkpoint, run).to(device).eval()
        self.config = self.model.text_model.config if isinstance(self.model, FusionClassifier) else self.model.config
        self.scaling = run.get("metadata")
        self.device = device

    @torch.inference_mode()
    def predict(self, records):
        examples = [prepare_example(record, self.config, self.scaling) for record in records]
        if not examples:
            return []
        inputs, _ = collate_examples(examples, pad_token_id=self.config.pad_token_id)
        probabilities = forward_logits(self.model, {key: value.to(self.device) for key, value in inputs.items()})
        probabilities = probabilities.softmax(dim=-1).cpu()
        return [
            {"prediction": int(row.argmax()), "probabilities": row.tolist()}
            for row in probabilities
        ]
