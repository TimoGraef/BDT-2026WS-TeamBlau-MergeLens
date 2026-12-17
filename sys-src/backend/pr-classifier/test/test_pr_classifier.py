import io
import json
import math
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import polars as pl
import torch
from tokenizers import Tokenizer, models
from torch import nn
from transformers import ModernBertConfig, ModernBertForSequenceClassification, PreTrainedTokenizerFast

import train
from classifier_data import (
    METADATA_FIELDS, collate_examples, complete_metadata_rows, file_sha256, fit_metadata, prepare_example,
    read_partitions,
)
from pr_classifier import FusionClassifier, Predictor, configure_text_training, load_model, read_run


def small_config(layers=3):
    return ModernBertConfig(
        vocab_size=32, hidden_size=768, intermediate_size=24, num_hidden_layers=layers,
        num_attention_heads=12, max_position_embeddings=32, pad_token_id=0,
        cls_token_id=1, sep_token_id=2, classifier_dropout=0.25,
        classifier_pooling="mean", reference_compile=False, attn_implementation="sdpa",
    )


def record(pr_id=1, split="train", label=0, followers=0):
    tokens = [1, 3, 2, 4, 2] if label else [1, 4, 2, 3, 4, 2]
    return {
        "pr_id": pr_id,
        "dataset_split": split,
        "merged": label,
        "input_ids": tokens,
        "attention_mask": [1] * len(tokens),
        "user_followers": followers,
        "user_following": 1,
        "user_public_repos": 2,
        "user_public_gists": 3,
        "user_has_bio": True,
        "user_has_public_email": False,
        "account_age_days": 10,
    }


def setUpModule():
    torch.set_num_threads(1)


class PreparedDataTests(unittest.TestCase):
    def test_padding_and_labels(self):
        config = small_config()
        short = record(label=True)
        short["input_ids"].append(0)
        short["attention_mask"].append(0)
        examples = [prepare_example(row, config, labeled=True) for row in (short, record())]
        inputs, labels = collate_examples(examples, pad_token_id=config.pad_token_id)
        self.assertEqual(inputs["input_ids"].tolist(), [short["input_ids"], record()["input_ids"]])
        self.assertEqual(inputs["attention_mask"].tolist(), [short["attention_mask"], [1] * 6])
        self.assertEqual(labels.tolist(), [1, 0])
        self.assertEqual(labels.dtype, torch.long)
        self.assertNotIn("metadata", inputs)

    def test_invalid_tokens_masks_and_outcomes(self):
        for update in (
            {"input_ids": [1, 32, 2], "attention_mask": [1, 1, 1]},
            {"input_ids": [1, 3, 4, 2], "attention_mask": [1, 1, 1, 1]},
            {"input_ids": [1, 2, 2] + [0] * 30, "attention_mask": [1, 1, 1] + [0] * 30},
            {"attention_mask": [0, 0, 0, 0, 0, 0]},
            {"attention_mask": [1, 1, 0, 1, 1, 0]},
            {"attention_mask": [1, 1, 1, 1, 1, 0]},
            {"attention_mask": [1, 1, 1, 1, 1, 2]},
            {"attention_mask": [1]},
            {"merged": None},
            {"merged": "false"},
            {"merged": 2},
        ):
            with self.subTest(update=update), self.assertRaisesRegex(ValueError, "PR 1"):
                prepare_example({**record(), **update}, small_config(), labeled=True)

    def test_preserves_partitions_and_rejects_leakage(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "prepared.parquet"
            rows = [record(7, "test", None), record(4, "validation", 0), record(5, "train", 1)]
            pl.DataFrame(rows).write_parquet(path)
            partitions = read_partitions(path, ("train", "validation"))
            self.assertEqual(set(partitions), {"train", "validation"})
            self.assertEqual(partitions["train"][0]["pr_id"], 5)
            self.assertEqual(partitions["validation"][0]["merged"], 0)
            self.assertIsNone(read_partitions(path, ("test",))["test"][0]["merged"])
            rows[0]["pr_id"] = 5
            pl.DataFrame(rows).write_parquet(path)
            with self.assertRaisesRegex(ValueError, "multiple dataset partitions"):
                read_partitions(path, ("train", "validation"))

    def test_metadata_fitted_on_training_rows_and_reused(self):
        scaling = fit_metadata([record(followers=0), record(followers=3)])
        self.assertEqual(scaling["fields"], list(METADATA_FIELDS))
        self.assertAlmostEqual(scaling["numeric"]["user_followers"]["mean"], math.log(2))
        example = prepare_example(record(followers=7), small_config(), scaling)
        torch.testing.assert_close(torch.tensor(example.metadata), torch.tensor([2., 0., 0., 0., 1., 0., 0.]))
        for field in ("user_followers", "user_has_bio"):
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, f"{field} is missing"):
                prepare_example({**record(), field: None}, small_config(), scaling)
        with self.assertRaisesRegex(ValueError, "PR 1: user_followers is missing"):
            fit_metadata([{**record(), "user_followers": None}])

    def test_complete_metadata_filter_rejects_empty_split(self):
        incomplete = {**record(split="validation"), "account_age_days": None}
        with self.assertRaisesRegex(ValueError, "No validation records have complete author metadata"):
            complete_metadata_rows([incomplete], "validation")


class ClassifierTests(unittest.TestCase):
    def test_default_phase1_trainable_layers(self):
        with torch.device("meta"):
            model = ModernBertForSequenceClassification(small_config(layers=22))
        configure_text_training(model)
        actual = {name for name, parameter in model.named_parameters() if parameter.requires_grad}
        expected = {name for name, _ in model.named_parameters()
                    if name.startswith(("model.layers.20.", "model.layers.21.", "head.", "classifier."))}
        self.assertEqual(actual, expected)
        self.assertTrue(any(name.startswith("model.layers.21.") for name in actual))
        configure_text_training(model, 0)
        self.assertTrue(all(not parameter.requires_grad for parameter in model.model.parameters()))
        with self.assertRaisesRegex(ValueError, "unfrozen_layers"):
            configure_text_training(model, 22)

    def test_phase1_cross_entropy_and_optimization(self):
        model = ModernBertForSequenceClassification(small_config())
        configure_text_training(model)
        batches = train.loader([record(), record(label=1)], model.config, 2)
        inputs, labels = next(iter(batches))
        model.eval()
        with torch.no_grad():
            outputs = model(**inputs, labels=labels)
            expected = nn.functional.cross_entropy(outputs.logits, labels)
        torch.testing.assert_close(outputs.loss, expected)
        self.assertAlmostEqual(train.run_epoch(model, batches, "cpu")["loss"], expected.item(), places=6)
        head_before = model.classifier.weight.detach().clone()
        last_layer = next(model.model.layers[-1].parameters())
        last_before = last_layer.detach().clone()
        frozen_layer = next(model.model.layers[0].parameters())
        frozen_before = frozen_layer.detach().clone()
        optimizer = torch.optim.AdamW((p for p in model.parameters() if p.requires_grad), lr=0.001)
        train.run_epoch(model, batches, "cpu", optimizer)
        self.assertFalse(torch.equal(head_before, model.classifier.weight))
        self.assertFalse(torch.equal(last_before, last_layer))
        self.assertTrue(torch.equal(frozen_before, frozen_layer))
        self.assertIsNone(frozen_layer.grad)

    def test_phase2_uses_exact_pre_logit_representation_and_only_trains_fusion(self):
        baseline = ModernBertForSequenceClassification(small_config()).eval()
        rows = [record(), record(label=1, followers=3)]
        batches = train.loader(rows, baseline.config, 2, scaling=fit_metadata(rows))
        inputs, labels = next(iter(batches))
        text_inputs = {key: inputs[key] for key in ("input_ids", "attention_mask")}
        with torch.no_grad():
            expected_logits = baseline(**text_inputs).logits
        fusion = FusionClassifier(baseline)
        fusion.train()
        self.assertFalse(any(module.training for module in fusion.text_model.modules()))
        representation = fusion.text_representation(**text_inputs)
        self.assertEqual(representation.shape, (2, 768))
        self.assertFalse(representation.requires_grad)
        torch.testing.assert_close(fusion.text_model.classifier(representation), expected_logits)
        self.assertEqual(fusion.head[0].in_features, 775)
        self.assertEqual(fusion(**inputs).shape, (2, 2))
        with torch.no_grad():
            fusion.eval()
            loss = nn.functional.cross_entropy(fusion(**inputs), labels)
        self.assertAlmostEqual(train.run_epoch(fusion, batches, "cpu")["loss"], loss.item(), places=6)
        text_before = {key: value.clone() for key, value in fusion.text_model.state_dict().items()}
        head_before = fusion.head[0].weight.detach().clone()
        optimizer = torch.optim.AdamW(fusion.head.parameters(), lr=0.001)
        train.run_epoch(fusion, batches, "cpu", optimizer)
        self.assertFalse(torch.equal(head_before, fusion.head[0].weight))
        for name, value in fusion.text_model.state_dict().items():
            self.assertTrue(torch.equal(value, text_before[name]), name)
        self.assertTrue(all(p.grad is None and not p.requires_grad for p in fusion.text_model.parameters()))

    def test_metrics_keep_both_labels_when_auc_is_undefined(self):
        metrics = train.classification_metrics([0, 0], torch.tensor([[2., 0.], [0., 1.]]))
        self.assertEqual(metrics["confusion_matrix"], [[1, 1], [0, 0]])
        self.assertEqual(metrics["per_class"]["1"]["support"], 0)
        self.assertIsNone(metrics["roc_auc"])

    def test_selects_checkpoint_by_accuracy_then_loss_then_earliest_epoch(self):
        validation = [
            {"accuracy": 0.68, "macro_f1": 0.68, "loss": 0.4},
            {"accuracy": 0.70, "macro_f1": 0.67, "loss": 0.6},
            {"accuracy": 0.70, "macro_f1": 0.67, "loss": 0.5},
            {"accuracy": 0.70, "macro_f1": 0.67, "loss": 0.5},
        ]
        epoch_metrics = [metrics for result in validation for metrics in ({"loss": 0.7}, result)]
        args = SimpleNamespace(epochs=len(validation), learning_rate=0.001, weight_decay=0.01)
        saved_epochs = []
        with patch.object(train, "run_epoch", side_effect=epoch_metrics) as run_epoch:
            result = train.train_best(
                nn.Linear(1, 2), None, None, args, "cpu",
                lambda: saved_epochs.append(run_epoch.call_count // 2),
            )
        self.assertEqual(result["best_epoch"], 3)
        self.assertEqual(saved_epochs, [1, 2, 3])
        self.assertEqual(result["history"][-1]["epoch"], 4)


class WorkflowTests(unittest.TestCase):
    def test_cli_checkpoints_evaluation_and_offline_inference(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            pretrained, phase1, phase2 = (root / name for name in ("local-model", "phase1", "phase2"))
            model = ModernBertForSequenceClassification(small_config())
            model.save_pretrained(pretrained)
            tokenizer = PreTrainedTokenizerFast(
                tokenizer_object=Tokenizer(models.WordLevel({"[PAD]": 0, "[CLS]": 1, "[SEP]": 2, "a": 3, "b": 4})),
                pad_token="[PAD]", cls_token="[CLS]", sep_token="[SEP]",
            )
            tokenizer.save_pretrained(pretrained)
            dataset = root / "prepared.parquet"
            rows = [
                record(index, split, label, followers=index)
                for index, (split, label) in enumerate(
                    (("train", 0), ("train", 1), ("validation", 0), ("validation", 1), ("test", 0), ("test", 1))
                )
            ]
            rows.extend([
                {**record(6, "train", 0, followers=100), "account_age_days": None},
                {**record(7, "validation", 1), "user_has_bio": None},
                {**record(8, "test", 0), "user_public_gists": None},
            ])
            pl.DataFrame(rows).write_parquet(dataset)
            common = ["--dataset", str(dataset), "--batch-size", "2", "--device", "cpu"]
            options1 = ["phase1", *common, "--epochs", "2", "--output", str(phase1), "--model-id", str(pretrained)]
            options2 = ["phase2", *common, "--epochs", "1", "--output", str(phase2), "--phase1", str(phase1)]
            report_path = root / "comparison.json"
            options_eval = ["evaluate", *common, "--phase1", str(phase1), "--phase2", str(phase2),
                            "--output", str(report_path)]
            expected_probabilities = {}
            train_best = train.train_best

            def observe_checkpoint(model, training, validation, args, device, save_best):
                def save_and_observe():
                    save_best()
                    inputs, _ = next(iter(validation))
                    with torch.no_grad():
                        expected_probabilities[args.command] = train.forward_logits(model, inputs).softmax(dim=-1)

                return train_best(model, training, validation, args, device, save_and_observe)

            with redirect_stderr(io.StringIO()) as error, self.assertRaises(SystemExit) as missing_checkpoint:
                train.main(options2)
            self.assertEqual(missing_checkpoint.exception.code, 1)
            self.assertIn("No completed classifier checkpoint", error.getvalue())
            self.assertFalse(phase2.exists())
            with patch.object(train, "train_best", side_effect=observe_checkpoint):
                train.main(options1)
                with redirect_stderr(io.StringIO()) as error, self.assertRaises(SystemExit) as existing:
                    train.main(options1)
                self.assertEqual(existing.exception.code, 1)
                self.assertIn("Checkpoint directory already exists", error.getvalue())
                changed_dataset = root / "changed.parquet"
                pl.DataFrame(rows[::-1]).write_parquet(changed_dataset)
                with redirect_stderr(io.StringIO()) as error, self.assertRaises(SystemExit) as changed:
                    train.main([*options2, "--dataset", str(changed_dataset)])
                self.assertEqual(changed.exception.code, 1)
                self.assertIn("same prepared dataset snapshot", error.getvalue())
                self.assertFalse(phase2.exists())
                train.main(options2)
            train.main(options_eval)
            run1, run2 = read_run(phase1), read_run(phase2)
            report = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertEqual(report["test_rows"], 2)
            self.assertEqual(report["test_rows_excluded_missing_metadata"], 1)
            self.assertEqual(run1["dataset_sha256"], run2["dataset_sha256"])
            self.assertEqual(run1["rows"], {"train": 3, "validation": 3})
            self.assertEqual(run2["rows"], {"train": 2, "validation": 2})
            self.assertEqual(run2["rows_excluded_missing_metadata"], {"train": 1, "validation": 1})
            self.assertAlmostEqual(run2["metadata"]["numeric"]["user_followers"]["mean"], math.log(2) / 2)
            selected = max(
                run1["training"]["history"],
                key=lambda epoch: (epoch["validation"]["accuracy"], -epoch["validation"]["loss"]),
            )
            self.assertEqual(run1["training"]["best_epoch"], selected["epoch"])
            for name in ("phase1", "phase2"):
                self.assertEqual(sum(sum(row) for row in report[name]["confusion_matrix"]), 2)
                self.assertIsNotNone(report[name]["roc_auc"])
            self.assertEqual(run2["phase1_model_sha256"], file_sha256(phase1 / "text" / "model.safetensors"))
            self.assertEqual(run2["phase1_model_sha256"], file_sha256(phase2 / "text" / "model.safetensors"))
            baseline = load_model(phase1, run1)
            self.assertFalse(torch.equal(baseline.classifier.weight, model.classifier.weight))
            for checkpoint in (phase1, phase2):
                self.assertTrue((checkpoint / "tokenizer" / "tokenizer.json").exists())
            for checkpoint, phase in ((phase1, "phase1"), (phase2, "phase2")):
                if phase == "phase2":
                    phase1.rename(root / "relocated-phase1")
                predictor = Predictor(checkpoint)
                results = predictor.predict(rows[2:4])
                actual = torch.tensor([result["probabilities"] for result in results])
                torch.testing.assert_close(actual, expected_probabilities[phase])
                self.assertEqual([result["prediction"] for result in results], actual.argmax(dim=-1).tolist())
                self.assertEqual(predictor.predict([]), [])


if __name__ == "__main__":
    unittest.main()
