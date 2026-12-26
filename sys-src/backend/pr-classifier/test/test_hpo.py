import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import polars as pl
import torch
from safetensors.torch import load_file
from tokenizers import Tokenizer, models
from transformers import ModernBertForSequenceClassification, PreTrainedTokenizerFast

import train
from pr_classifier import FusionClassifier, Predictor, read_run
from test_pr_classifier import record, small_config


class Phase2SearchTests(unittest.TestCase):
    def test_resumed_head_matches_continuous_adamw_dropout_and_shuffling(self):
        from hpo import BASELINE, advance

        model = FusionClassifier(ModernBertForSequenceClassification(small_config()))
        samples = torch.utils.data.TensorDataset(torch.randn(19, 775), torch.arange(19) % 2)
        validation = torch.utils.data.DataLoader(samples, batch_size=8)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            runs = []
            for name, targets in (("continuous", [4]), ("resumed", [3, 4])):
                config = {"id": name, "params": BASELINE, "history": []}
                for target in targets:
                    torch.manual_seed(1234)
                    advance(config, root / name, model.text_model, samples, validation, torch.device("cpu"),
                            42, train.run_epoch, target)
                runs.append(config["history"])
            self.assertEqual(runs[0], runs[1])
            continuous, resumed = (torch.load(root / name / "last.pt", weights_only=True)
                                   for name in ("continuous", "resumed"))
            torch.testing.assert_close(continuous["head"], resumed["head"], rtol=0, atol=0)

    def test_halving_uses_best_so_far_and_continues_last_state(self):
        from hpo import search

        model = FusionClassifier(ModernBertForSequenceClassification(small_config()))
        accuracy = iter([.5, .95, .4, .8, .8, .8, .7, .7, .7, .6, .6, .6, .3, .9, .2, .2])
        steps = []
        snapshots = []

        def epoch(head, batches, device, optimizer=None):
            if optimizer is None:
                return {"accuracy": next(accuracy), "loss": .5}
            weight = next(head.parameters())
            steps.append(int(optimizer.state[weight].get("step", 0)))
            optimizer.zero_grad()
            weight.sum().backward()
            optimizer.step()
            snapshots.append(weight.detach().clone())
            return {"loss": .6}

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            samples = torch.utils.data.TensorDataset(torch.zeros(2, 775), torch.tensor([0, 1]))
            import optuna
            ask = optuna.study.Study.ask
            feedback = []

            def propose(study, **kwargs):
                feedback.append([trial.value for trial in study.trials if trial.value is not None])
                return ask(study, **kwargs)

            with patch.object(optuna.study.Study, "ask", propose):
                results, summary = search(model, samples, samples, root, torch.device("cpu"), 4, 42, epoch)
            self.assertEqual(feedback, [[], [.95], [.95, .8], [.95, .8, .7]])
            self.assertEqual(summary["winner"], "c001")
            self.assertEqual([row["id"] for row in summary["leaderboard"]], ["c001", "c002", "c003", "c004"])
            self.assertEqual(summary["leaderboard"][0]["best_validation_accuracy"], .95)
            self.assertEqual(summary["leaderboard"][0]["source"], "baseline")
            self.assertEqual(summary["leaderboard"][1]["source"], "TPE")
            self.assertEqual([len(r["ranking"]) for r in summary["rounds"]], [4, 2])
            self.assertEqual([len(c["history"]) for c in summary["configs"]], [4, 4, 3, 3])
            self.assertEqual(steps, [0, 1, 2] * 4 + [3, 3])
            self.assertEqual(results["best_epoch"], 2)
            self.assertEqual(summary["configs"][0]["tpe_score"], .95)
            self.assertEqual(list(root.iterdir()), [root / "fusion.safetensors"])
            torch.testing.assert_close(load_file(root / "fusion.safetensors")["0.weight"], snapshots[1],
                                       rtol=0, atol=0)

    def test_odd_trials_export_one_compatible_checkpoint_with_cached_features(self):
        torch.set_num_threads(1)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            pretrained = root / "base"
            ModernBertForSequenceClassification(small_config()).save_pretrained(pretrained)
            PreTrainedTokenizerFast(
                tokenizer_object=Tokenizer(models.WordLevel({"[PAD]": 0, "[CLS]": 1, "[SEP]": 2})),
                pad_token="[PAD]", cls_token="[CLS]", sep_token="[SEP]",
            ).save_pretrained(pretrained)
            dataset = root / "records.parquet"
            rows = [record(i, split, i % 2, followers=i)
                    for i, split in enumerate(["train"] * 8 + ["validation"] * 4 + ["test"] * 2)]
            rows[0]["user_followers"] = None
            rows[-1]["merged"] = None  # The search must never consume the test labels.
            pl.DataFrame(rows).write_parquet(dataset)
            common = ["--dataset", str(dataset), "--device", "cpu"]
            train.main(["phase1", *common, "--model-id", str(pretrained), "--epochs", "1",
                        "--output", str(root / "phase1")])
            output = root / "phase2"
            with patch.object(FusionClassifier, "text_representation", autospec=True,
                              side_effect=FusionClassifier.text_representation) as encode:
                train.main(["tune-phase2", *common, "--phase1", str(root / "phase1"),
                            "--output", str(output), "--trials", "9"])
            self.assertEqual(encode.call_count, 2)
            summary = json.loads((output / "summary.json").read_text())
            self.assertEqual([len(r["ranking"]) for r in summary["rounds"]], [9, 4, 2])
            self.assertEqual([len(r["survivors"]) for r in summary["rounds"]], [4, 2, 1])
            self.assertEqual(summary["configs"][0]["params"],
                             {"learning_rate": .001, "batch_size": 8, "weight_decay": .01, "dropout": .2})
            run = read_run(output, "phase2")
            winner = next(c for c in summary["configs"] if c["id"] == summary["winner"])
            for key, value in winner["params"].items():
                self.assertEqual(run["training"][key], value)
            self.assertEqual(run["training"]["best_epoch"], winner["best_epoch"])
            self.assertEqual(run["training"]["epochs"], 5)
            self.assertEqual(sum(len(c["history"]) for c in summary["configs"]), 33)
            self.assertEqual(run["phase1_model_sha256"], summary["phase1_model_sha256"])
            self.assertEqual(run["rows"], {"train": 7, "validation": 4})
            self.assertEqual(run["training"]["hidden_sizes"], [128, 32])
            predictions = Predictor(output).predict(rows[8:12])
            correct = sum(pred["prediction"] == row["merged"] for pred, row in zip(predictions, rows[8:12], strict=True))
            self.assertEqual(correct / 4, winner["best_accuracy"])
            self.assertEqual(winner["best_loss"], run["training"]["history"][winner["best_epoch"] - 1]["validation"]["loss"])
            self.assertEqual({p.name for p in output.iterdir()},
                             {"text", "tokenizer", "fusion.safetensors", "run.json", "summary.json"})
