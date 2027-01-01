"""Offline CLI tests using a deterministic tokenizer fixture."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import polars as pl

from run_tokenization import main


class FakeTokenizer:
    cls_token_id, sep_token_id, pad_token_id = 1, 2, 0

    def encode(self, text, **kwargs):
        return [3] * len(text.split())


class CLITests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / 'source.parquet'
        self.output = self.root / 'output'
        self.frame = pl.DataFrame({'pr_id': [1, 2], 'title': ['fix', 'update'],
                                  'description': ['one two three four', ''],
                                  'merged': [True, False],
                                  'dataset_split': ['train', 'test']})
        self.frame.write_parquet(self.source)
        self.args = ['--input', str(self.source), '--output-dir', str(self.output), '--no-progress']
        self.loader = patch('run_tokenization.load_tokenizer', return_value=FakeTokenizer())
        self.loader.start()
        self.addCleanup(self.loader.stop)

    def test_export_preserves_records(self):
        main(self.args)
        result = pl.read_parquet(next(self.output.glob('tokenized_*.parquet')))
        self.assertTrue(result.select(self.frame.columns).equals(self.frame))
        self.assertEqual(result.schema['input_ids'], pl.List(pl.Int64))
        self.assertEqual(result['input_ids'].to_list(), [[1,3,2,3,3,3,3,2],[1,3,2,2]])
        self.assertEqual(result['attention_mask'].to_list(), [[1]*8,[1]*4])

    def test_statistics_and_shared_timestamp(self):
        original = self.source.read_bytes()
        main(self.args + ['--max-length', '5'])
        parquet = next(self.output.glob('tokenized_*.parquet'))
        report_path = next(self.output.glob('tokenization_statistics_*.json'))
        self.assertEqual(parquet.stem.removeprefix('tokenized_'), report_path.stem.removeprefix('tokenization_statistics_'))
        report = json.loads(report_path.read_text(encoding='utf-8'))
        self.assertEqual(report['max_length'], 5)
        self.assertEqual(report['records'], 2)
        self.assertEqual(report['sequence_lengths']['max'], 5)
        self.assertEqual(report['source']['sha256'], hashlib.sha256(original).hexdigest())
        self.assertEqual(self.source.read_bytes(), original)

    def test_invalid_length(self):
        with self.assertRaises(SystemExit):
            main(self.args + ['--max-length', '2'])
        self.assertFalse(self.output.exists())

    def test_missing_input(self):
        self.source.unlink()
        with self.assertRaises(SystemExit):
            main(self.args)
        self.assertFalse(self.output.exists())

    def test_no_overwrite(self):
        with patch('run_tokenization.timestamp', return_value='fixed'):
            main(self.args)
            before = (self.output / 'tokenized_fixed.parquet').read_bytes()
            with self.assertRaises(SystemExit):
                main(self.args)
            self.assertEqual((self.output / 'tokenized_fixed.parquet').read_bytes(), before)

    def test_invalid_dataset(self):
        self.frame.drop('description').write_parquet(self.source)
        with self.assertRaises(ValueError):
            main(self.args)
        self.assertFalse(self.output.exists())


if __name__ == '__main__':
    unittest.main()
