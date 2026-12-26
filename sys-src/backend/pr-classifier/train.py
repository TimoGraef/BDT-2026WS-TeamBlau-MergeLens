import argparse
import json
import math
import os
import random
import shutil
from functools import partial
from pathlib import Path

import numpy as np
import polars as pl
import sklearn
import torch
import transformers
from safetensors.torch import save_file
from sklearn.metrics import accuracy_score, confusion_matrix, precision_recall_fscore_support, roc_auc_score
from torch import nn
from torch.utils.data import DataLoader, TensorDataset
from transformers import AutoTokenizer, ModernBertForSequenceClassification

from classifier_data import (
    collate_examples, complete_metadata_rows, file_sha256, fit_metadata, prepare_example, read_partitions,
)
from pr_classifier import (
    MODEL_ID,
    MODEL_OPTIONS,
    MODEL_REVISION,
    REPRESENTATION,
    FusionClassifier,
    configure_text_training,
    forward_logits,
    load_model,
    load_text_model,
    read_run,
)


def loader(records, config, batch_size, *, scaling=None, seed=None):
    examples = [prepare_example(row, config, scaling, labeled=True) for row in records]
    return DataLoader(
        examples,
        batch_size=batch_size,
        collate_fn=partial(collate_examples, pad_token_id=config.pad_token_id),
        shuffle=seed is not None,
        generator=torch.Generator().manual_seed(seed) if seed is not None else None,
    )


def run_epoch(model, batches, device, optimizer=None):
    model.train(optimizer is not None)
    criterion = nn.CrossEntropyLoss()
    total_loss = 0.0
    labels_seen, logits_seen = [], []
    with torch.set_grad_enabled(optimizer is not None):
        for inputs, labels in batches:
            if optimizer is not None:
                optimizer.zero_grad(set_to_none=True)
            if isinstance(inputs, torch.Tensor):
                logits = model(inputs.to(device))  # Cached Phase-2 inputs for the fusion head.
            else:
                logits = forward_logits(model, {key: value.to(device) for key, value in inputs.items()})
            loss = criterion(logits, labels.to(device))
            if not torch.isfinite(loss):
                raise ValueError("Non-finite cross-entropy loss")
            if optimizer is not None:
                loss.backward()
                optimizer.step()
            else:
                labels_seen.extend(labels.tolist())
                logits_seen.append(logits.cpu())
            total_loss += loss.item() * len(labels)
    mean_loss = total_loss / len(batches.dataset)
    if optimizer is not None:
        return {"loss": mean_loss}
    return {"loss": mean_loss, **classification_metrics(labels_seen, torch.cat(logits_seen))}


def classification_metrics(labels, logits):
    predictions = logits.argmax(dim=-1).tolist()
    precision, recall, f1, support = precision_recall_fscore_support(
        labels, predictions, labels=[0, 1], zero_division=0
    )
    probabilities = logits.softmax(dim=-1)[:, 1].tolist()
    return {
        "accuracy": float(accuracy_score(labels, predictions)),
        "macro_f1": float(f1.mean()),
        "roc_auc": float(roc_auc_score(labels, probabilities)) if len(set(labels)) == 2 else None,
        "confusion_matrix": confusion_matrix(labels, predictions, labels=[0, 1]).tolist(),
        "per_class": {
            str(label): {
                "precision": float(precision[label]),
                "recall": float(recall[label]),
                "f1": float(f1[label]),
                "support": int(support[label]),
            }
            for label in (0, 1)
        },
    }


def cache_features(model, batches, device):
    features, labels = [], []
    for inputs, target in batches:
        text = model.text_representation(inputs["input_ids"].to(device), inputs["attention_mask"].to(device))
        features.append(torch.cat((text.cpu(), inputs["metadata"]), dim=1))
        labels.append(target)
    return TensorDataset(torch.cat(features), torch.cat(labels))


def train_best(model, training, validation, args, device, save_best):
    model.to(device)
    parameters = [parameter for parameter in model.parameters() if parameter.requires_grad]
    optimizer = torch.optim.AdamW(parameters, lr=args.learning_rate, weight_decay=args.weight_decay)
    history = []
    best_key = (-math.inf, -math.inf)
    best_epoch = 0
    for epoch in range(1, args.epochs + 1):
        train_metrics = run_epoch(model, training, device, optimizer)
        validation_metrics = run_epoch(model, validation, device)
        history.append({"epoch": epoch, "train": train_metrics, "validation": validation_metrics})
        print(f"Epoch {epoch}: train loss {train_metrics['loss']:.4f}, "
              f"validation accuracy {validation_metrics['accuracy']:.4f}, "
              f"macro-F1 {validation_metrics['macro_f1']:.4f}")
        key = (validation_metrics["accuracy"], -validation_metrics["loss"])
        if key > best_key:
            save_best()
            best_key = key
            best_epoch = epoch
    return training_results(model, best_epoch, history)


def training_results(model, best_epoch, history):
    return {
        "selection": "max validation accuracy, then min validation loss, then earliest epoch",
        "best_epoch": best_epoch,
        "history": history,
        "trainable_parameters": sum(p.numel() for p in model.parameters() if p.requires_grad),
        "optimizer": "AdamW",
        "loss": "CrossEntropyLoss",
    }


def write_json(path, value):
    with path.open("x", encoding="utf-8") as destination:
        json.dump(value, destination, indent=2, allow_nan=False)
        destination.write("\n")


def train(args, device):
    if args.output.exists():
        raise ValueError(f"Checkpoint directory already exists: {args.output}")
    tuning = args.command == "tune-phase2"
    fusion = args.command in ("phase2", "tune-phase2")
    if fusion:
        output_path, source_path = args.output.resolve(), args.phase1.resolve()
        if output_path.is_relative_to(source_path) or source_path.is_relative_to(output_path):
            raise ValueError("Phase 1 and Phase 2 require separate, non-nested checkpoint directories")
        baseline = read_run(args.phase1, expected_phase="phase1")
    dataset_hash = file_sha256(args.dataset)
    if fusion and dataset_hash != baseline["dataset_sha256"]:
        raise ValueError("Phase 2 requires the same prepared dataset snapshot as Phase 1")
    records = read_partitions(args.dataset, ("train", "validation"), fusion=fusion)
    scaling = None
    if fusion:
        excluded_rows = {}
        for split, split_records in records.items():
            records[split], excluded_rows[split] = complete_metadata_rows(split_records, split)
        text_model = load_text_model(args.phase1)
        config = text_model.config
        scaling = fit_metadata(records["train"])
        model = FusionClassifier(text_model, args.hidden_sizes, args.dropout)
    else:
        revision = args.model_revision
        if revision is None and args.model_id == MODEL_ID:
            revision = MODEL_REVISION
        model = ModernBertForSequenceClassification.from_pretrained(
            args.model_id,
            revision=revision,
            num_labels=2,
            id2label={0: "closed_without_merge", 1: "merged"},
            label2id={"closed_without_merge": 0, "merged": 1},
            **MODEL_OPTIONS,
        )
        config = model.config
        configure_text_training(model, args.unfrozen_layers)
        resolved_revision = config._commit_hash or revision
        tokenizer = AutoTokenizer.from_pretrained(args.model_id, revision=resolved_revision)
        for field in ("cls_token_id", "sep_token_id", "pad_token_id"):
            if getattr(tokenizer, field) != getattr(config, field):
                raise ValueError(f"Tokenizer and model disagree on {field}")
        if len(tokenizer) > config.vocab_size:
            raise ValueError("Tokenizer vocabulary exceeds the model embedding table")

    training = loader(records["train"], config, args.batch_size, scaling=scaling, seed=None if tuning else args.seed)
    validation = loader(records["validation"], config, args.batch_size, scaling=scaling)
    if tuning:
        from hpo import search

        model.to(device).eval()
        train_features = cache_features(model, training, device)
        validation_features = cache_features(model, validation, device)
        model.cpu()
    args.output.mkdir(parents=True, exist_ok=False)
    if fusion:
        shutil.copytree(args.phase1 / "text", args.output / "text")
        shutil.copytree(args.phase1 / "tokenizer", args.output / "tokenizer")

        def save_best():
            state = {key: value.cpu() for key, value in model.head.state_dict().items()}
            save_file(state, args.output / "fusion.safetensors")
    else:
        tokenizer.save_pretrained(args.output / "tokenizer")

        def save_best():
            model.save_pretrained(args.output / "text", safe_serialization=True)

    if tuning:
        winner, summary = search(model, train_features, validation_features, args.output, device,
                                 args.trials, args.seed, run_epoch)
        results = training_results(model.head, winner["best_epoch"], winner["history"])
        args = argparse.Namespace(command="phase2", phase1=args.phase1, dataset=args.dataset, output=args.output,
                                  device=args.device, seed=args.seed, hidden_sizes=args.hidden_sizes,
                                  epochs=len(results["history"]), **winner["params"])
    else:
        results = train_best(model, training, validation, args, device, save_best)
    training_args = {key: str(value) if isinstance(value, Path) else value for key, value in vars(args).items()}
    run = {
        "format_version": 1,
        "phase": args.command,
        "representation": REPRESENTATION,
        "dataset_sha256": dataset_hash,
        "rows": {split: len(rows) for split, rows in records.items()},
        "device": str(device),
        "versions": {"torch": torch.__version__, "transformers": transformers.__version__,
                     "polars": pl.__version__, "scikit-learn": sklearn.__version__},
        "training": {**training_args, **results},
    }
    if fusion:
        run["rows_excluded_missing_metadata"] = excluded_rows
        run["metadata"] = scaling
        run["phase1_model_sha256"] = file_sha256(args.output / "text" / "model.safetensors")
        run["pretrained_model"] = baseline["pretrained_model"]
        if tuning:
            summary["encode_batch_size"] = args.batch_size
            summary["dataset_sha256"] = dataset_hash
            summary["phase1_model_sha256"] = run["phase1_model_sha256"]
            write_json(args.output / "summary.json", summary)
    else:
        run["pretrained_model"] = {"id": args.model_id, "revision": resolved_revision}
    temporary = args.output / "run.json.tmp"
    write_json(temporary, run)
    temporary.replace(args.output / "run.json")
    print(f"Saved {args.command} checkpoint to {args.output}")


def evaluate(args, device):
    if args.output.exists():
        raise ValueError(f"Evaluation output already exists: {args.output}")
    baseline = read_run(args.phase1, expected_phase="phase1")
    fusion = read_run(args.phase2, expected_phase="phase2")
    dataset_hash = file_sha256(args.dataset)
    if any(run["dataset_sha256"] != dataset_hash for run in (baseline, fusion)):
        raise ValueError("Evaluation requires the same prepared dataset snapshot used for both training phases")
    baseline_hash = file_sha256(args.phase1 / "text" / "model.safetensors")
    fusion_hash = file_sha256(args.phase2 / "text" / "model.safetensors")
    if baseline_hash != fusion_hash or baseline_hash != fusion["phase1_model_sha256"]:
        raise ValueError("Phase 2 must use the supplied Phase-1 weights")
    test_records = read_partitions(args.dataset, ("test",), fusion=True)["test"]
    test, excluded_rows = complete_metadata_rows(test_records, "test")
    report = {
        "dataset_sha256": dataset_hash,
        "test_rows": len(test),
        "test_rows_excluded_missing_metadata": excluded_rows,
        "phase1_model_sha256": baseline_hash,
    }
    for checkpoint, run in ((args.phase1, baseline), (args.phase2, fusion)):
        model = load_model(checkpoint, run).to(device)
        config = model.text_model.config if run["phase"] == "phase2" else model.config
        test_loader = loader(test, config, args.batch_size, scaling=run.get("metadata"))
        report[run["phase"]] = {"checkpoint": str(checkpoint), **run_epoch(model, test_loader, device)}
        del model
    report["macro_f1_delta"] = report["phase2"]["macro_f1"] - report["phase1"]["macro_f1"]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    write_json(args.output, report)
    print(f"Saved held-out comparison to {args.output}")


def cli_parser():
    parser = argparse.ArgumentParser(description="Train or evaluate the MergeLens PR classifiers")
    commands = parser.add_subparsers(dest="command", required=True)
    phase1 = commands.add_parser("phase1", help="Fine-tune ModernBERT on PR text")
    phase2 = commands.add_parser("phase2", help="Train the author-metadata fusion head")
    tuning = commands.add_parser("tune-phase2", help="Optimize Phase 2 with sequential TPE and synchronous halving")
    comparison = commands.add_parser("evaluate", help="Compare final checkpoints on the held-out test split")
    for command in (phase1, phase2, tuning, comparison):
        command.add_argument("--dataset", type=Path, required=True, help="Prepared Parquet snapshot")
        command.add_argument("--output", type=Path, required=True, help="New checkpoint directory or report file")
        command.add_argument("--device", default="auto", choices=("auto", "cpu", "cuda"))
        command.add_argument("--encode-batch-size" if command is tuning else "--batch-size",
                             dest="batch_size", type=int, default=8)
    for command, learning_rate in ((phase1, 2e-5), (phase2, 1e-3)):
        command.add_argument("--epochs", type=int, default=3)
        command.add_argument("--learning-rate", type=float, default=learning_rate)
        command.add_argument("--weight-decay", type=float, default=0.01)
        command.add_argument("--seed", type=int, default=42)
    phase1.add_argument("--model-id", default=MODEL_ID)
    phase1.add_argument("--model-revision")
    phase1.add_argument("--unfrozen-layers", type=int, default=2)
    phase2.add_argument("--phase1", type=Path, required=True)
    phase2.add_argument("--hidden-sizes", type=int, nargs=2, default=(128, 32))
    phase2.add_argument("--dropout", type=float, default=0.2)
    tuning.add_argument("--phase1", type=Path, required=True)
    tuning.add_argument("--trials", type=int, default=32)
    tuning.add_argument("--seed", type=int, default=42)
    tuning.set_defaults(hidden_sizes=(128, 32), dropout=0.2)
    comparison.add_argument("--phase1", type=Path, required=True)
    comparison.add_argument("--phase2", type=Path, required=True)
    return parser


def main(argv=None):
    parser = cli_parser()
    args = parser.parse_args(argv)
    if args.batch_size < 1:
        parser.error("Batch size must be positive")
    if args.command != "evaluate":
        if not 0 <= args.seed < 2**32:
            parser.error("Use a 32-bit unsigned seed")
        if args.command == "tune-phase2":
            if args.trials < 1:
                parser.error("--trials must be positive")
        elif (args.epochs < 1 or not math.isfinite(args.learning_rate) or args.learning_rate <= 0
              or not math.isfinite(args.weight_decay) or args.weight_decay < 0):
            parser.error("Use positive epochs and learning rate and nonnegative weight decay")
        if args.command == "tune-phase2":
            os.environ.setdefault("CUBLAS_WORKSPACE_CONFIG", ":4096:8")
        random.seed(args.seed)
        np.random.seed(args.seed)
        torch.manual_seed(args.seed)
        torch.use_deterministic_algorithms(True, warn_only=True)
    if args.command == "phase2" and (min(args.hidden_sizes) < 1 or not 0 <= args.dropout < 1):
        parser.error("Use positive fusion hidden sizes and dropout in [0, 1)")
    device = args.device
    if device == "auto":
        device = "cuda" if torch.cuda.is_available() else "cpu"
    if device == "cuda" and not torch.cuda.is_available():
        parser.error("CUDA was requested but is unavailable")
    try:
        action = evaluate if args.command == "evaluate" else train
        action(args, torch.device(device))
    except (ValueError, OSError, pl.exceptions.PolarsError) as error:
        parser.exit(1, f"Error: {error}\n")


if __name__ == "__main__":
    main()
