"""Serve real train.py checkpoints through the HTTP contract (requires the model runtime).

Run from sys-src/backend/inference with sys-src/backend/pr-classifier on PYTHONPATH.
"""
import importlib
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

try:
    import polars as pl
    import torch
    from fastapi.testclient import TestClient
    from tokenizers import Tokenizer, models
    from transformers import ModernBertConfig, ModernBertForSequenceClassification, PreTrainedTokenizerFast
except ImportError as error:  # The core backend job installs no torch.
    raise unittest.SkipTest(f"Model runtime not installed: {error}")

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[1] / "pr-classifier"),
                str(HERE.parents[1] / "preprocessing")]

import train  # noqa: E402
from model_serving import ModelServer, tokenize_pair  # noqa: E402
from tokenization import TokenizationConfig, tokenize_pair as preprocessing_tokenize_pair  # noqa: E402

VOCAB = {"[PAD]": 0, "[CLS]": 1, "[SEP]": 2, "fix": 3, "bug": 4, "add": 5, "docs": 6, "[UNK]": 7}
FEATURES = {
    "user_followers": 12, "user_following": 3, "user_public_repos": 40, "user_public_gists": 1,
    "user_has_bio": True, "user_has_public_email": False, "account_age_days": 2000,
}


def tiny_pretrained(path):
    config = ModernBertConfig(
        vocab_size=len(VOCAB), hidden_size=768, intermediate_size=24, num_hidden_layers=3,
        num_attention_heads=12, max_position_embeddings=64, pad_token_id=0, cls_token_id=1,
        sep_token_id=2, classifier_pooling="mean", reference_compile=False, attn_implementation="sdpa",
    )
    torch.manual_seed(0)
    ModernBertForSequenceClassification(config).save_pretrained(path)
    word_level = Tokenizer(models.WordLevel(VOCAB, unk_token="[UNK]"))
    from tokenizers.pre_tokenizers import Whitespace
    word_level.pre_tokenizer = Whitespace()
    PreTrainedTokenizerFast(tokenizer_object=word_level, pad_token="[PAD]", cls_token="[CLS]",
                            sep_token="[SEP]", unk_token="[UNK]").save_pretrained(path)


def dataset(path):
    rows = []
    for index in range(12):
        label = index % 2
        tokens = [1, 3, 4, 2, 6, 2] if label else [1, 5, 2, 6, 6, 2]
        rows.append({"pr_id": index, "dataset_split": ("train", "validation", "test")[index % 3],
                     "merged": label, "input_ids": tokens, "attention_mask": [1] * len(tokens),
                     **{**FEATURES, "user_followers": index}})
    pl.DataFrame(rows).write_parquet(path)


class ModelServingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory()
        root = Path(cls.directory.name)
        tiny_pretrained(root / "pretrained")
        dataset(root / "prepared.parquet")
        common = ["--dataset", str(root / "prepared.parquet"), "--batch-size", "2", "--device", "cpu", "--epochs", "1"]
        cls.models = root / "models"
        train.main(["phase1", *common, "--output", str(cls.models / "phase1"), "--model-id", str(root / "pretrained")])
        train.main(["phase2", *common, "--output", str(cls.models / "phase2"), "--phase1", str(cls.models / "phase1")])

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def client(self, model_dir):
        os.environ["MERGELENS_MODEL_DIR"] = str(model_dir)
        self.addCleanup(os.environ.pop, "MERGELENS_MODEL_DIR", None)
        main = importlib.reload(importlib.import_module("main"))
        client = TestClient(main.app)
        client.__enter__()  # Runs the lifespan, i.e. loads the checkpoint.
        self.addCleanup(client.__exit__, None, None, None)
        return client

    def test_tokenization_mirrors_training_layout(self):
        server = ModelServer(self.models)
        self.assertIs(tokenize_pair, preprocessing_tokenize_pair)
        record = tokenize_pair("fix bug", "docs", server.tokenizer, server.tokenization_config)
        self.assertEqual(record["input_ids"], [1, 3, 4, 2, 6, 2])
        long = tokenize_pair("fix " * 10, "docs " * 100, server.tokenizer, TokenizationConfig(max_length=16))
        self.assertEqual(len(long["input_ids"]), 16)
        self.assertEqual(long["input_ids"][:11], [1] + [3] * 10)  # Title survives truncation.

    def test_health_reports_served_checkpoints(self):
        sha = train.file_sha256(Path(self.directory.name) / "prepared.parquet")[:8]
        health = self.client(self.models).get("/health").json()
        self.assertEqual(health, {"status": "ok", "model_version": f"modernbert-phase2-{sha}",
                                  "phases": ["phase1", "phase2"]})

    def test_phase_selection_and_determinism(self):
        client = self.client(self.models)
        text_only = {"title": "fix bug", "description": "docs"}
        first = client.post("/predict", json=text_only).json()
        second = client.post("/predict", json=text_only).json()
        self.assertTrue(first["model_version"].startswith("modernbert-phase1-"))
        self.assertEqual(first["merge_probability"], second["merge_probability"])
        self.assertEqual(first["predicted_class"],
                         "merged" if first["merge_probability"] >= 0.5 else "closed_without_merge")
        partial = client.post("/predict", json={**text_only, "user_followers": 3}).json()
        self.assertTrue(partial["model_version"].startswith("modernbert-phase1-"))
        fused = client.post("/predict", json={**text_only, **FEATURES}).json()
        self.assertTrue(fused["model_version"].startswith("modernbert-phase2-"))
        self.assertTrue(0 <= fused["merge_probability"] <= 1)

    def test_matches_offline_predictor(self):
        from pr_classifier import Predictor
        server = ModelServer(self.models)
        record = tokenize_pair("add docs", "", server.tokenizer, server.tokenization_config)
        offline = Predictor(self.models / "phase1").predict([record])[0]["probabilities"][1]
        served, _, _ = server.predict("add docs", "", {})
        self.assertAlmostEqual(served, offline, places=6)

    def test_normalizes_text_before_tokenization_and_language_detection(self):
        client = self.client(self.models)
        with patch("model_serving.tokenize_pair", wraps=tokenize_pair) as tokenize, \
                patch("model_serving.detect_pr_language", return_value="insufficient_text") as detect:
            response = client.post("/predict", json={"title": "fix<!-- template -->bug",
                                                     "description": "docs\r\n\r\n\r\n"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(tokenize.call_args.args[:2], ("fix bug", "docs"))
        self.assertTrue(tokenize.call_args.kwargs["drop_literal_padding"])
        detect.assert_called_once_with("fix bug", "docs")

    def test_prediction_with_literal_padding_token(self):
        client = self.client(self.models)
        original = client.post("/predict", json={"title": "fix bug", "description": "docs"})
        padded = client.post("/predict", json={"title": "fix [PAD] bug", "description": "docs [PAD]"})
        self.assertEqual(padded.status_code, 200)
        self.assertEqual(padded.json()["merge_probability"], original.json()["merge_probability"])

    def test_non_english_prediction_returns_warning(self):
        client = self.client(self.models)
        text = {"title": "Fehler bei der Anmeldung beheben",
                "description": "Diese Änderung behebt einen Fehler, der die Anmeldung der Benutzer verhindert."}
        for metadata, phase in (({}, "phase1"), (FEATURES, "phase2")):
            with self.subTest(phase=phase):
                response = client.post("/predict", json={**text, **metadata})
                self.assertEqual(response.status_code, 200)
                result = response.json()
                self.assertTrue(result["model_version"].startswith(f"modernbert-{phase}-"))
                self.assertTrue(0 <= result["merge_probability"] <= 1)
                self.assertEqual(result["warning"], {
                    "code": "non_english",
                    "message": "The model was fine-tuned on predominantly English pull requests. "
                               "The detected language differs from the training data, which may affect prediction reliability.",
                })

    def test_other_language_results_do_not_warn(self):
        client = self.client(self.models)
        for language in ("english", "uncertain", "insufficient_text"):
            with self.subTest(language=language), patch("model_serving.detect_pr_language", return_value=language):
                response = client.post("/predict", json={"title": "fix bug", "description": "docs"})
                self.assertEqual(response.status_code, 200)
                self.assertIsNone(response.json()["warning"])

    def test_phase1_only_and_invalid_directory(self):
        import shutil
        with tempfile.TemporaryDirectory() as only:
            shutil.copytree(self.models / "phase1", Path(only) / "phase1")
            client = self.client(only)
            self.assertEqual(client.get("/health").json()["phases"], ["phase1"])
            fused = client.post("/predict", json={"title": "fix", "description": "", **FEATURES}).json()
            self.assertTrue(fused["model_version"].startswith("modernbert-phase1-"))
            client.__exit__(None, None, None)
        with tempfile.TemporaryDirectory() as empty:
            os.environ["MERGELENS_MODEL_DIR"] = empty
            main = importlib.reload(importlib.import_module("main"))
            with self.assertRaises(ValueError):
                with TestClient(main.app):
                    pass
            os.environ.pop("MERGELENS_MODEL_DIR")


if __name__ == "__main__":
    unittest.main()
