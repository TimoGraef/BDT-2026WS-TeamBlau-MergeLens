"""Unit tests defining the model-specific preprocessing contract."""
import unittest
from unittest.mock import patch

import polars as pl
from tokenizers import Tokenizer, models, pre_tokenizers, processors
from transformers import PreTrainedTokenizerFast

from tokenization import (
    MODEL_ID, MODEL_REVISION, TokenizationConfig, load_tokenizer,
    tokenize_pair, tokenize_dataset,
)


def local_tokenizer():
    backend = Tokenizer(models.WordLevel({
        '[PAD]': 0, '[CLS]': 1, '[SEP]': 2, '[UNK]': 3,
        'fix': 4, 'parser': 5, 'error': 6, 'handle': 7, 'input': 8,
    }, unk_token='[UNK]'))
    backend.pre_tokenizer = pre_tokenizers.Whitespace()
    backend.post_processor = processors.TemplateProcessing(
        single='[CLS] $A [SEP]', pair='[CLS] $A [SEP] $B [SEP]',
        special_tokens=[('[CLS]', 1), ('[SEP]', 2)],
    )
    return PreTrainedTokenizerFast(
        tokenizer_object=backend, cls_token='[CLS]', sep_token='[SEP]',
        pad_token='[PAD]', unk_token='[UNK]', model_max_length=8192,
    )


class ConfigurationTests(unittest.TestCase):
    def test_defaults(self):
        self.assertEqual(MODEL_ID, 'answerdotai/ModernBERT-base')
        self.assertEqual(MODEL_REVISION, '8949b909ec900327062f0ebf497f51aef5e6f0c8')
        self.assertEqual(TokenizationConfig().max_length, 1024)

    def test_invalid_maximum_lengths(self):
        for value in (0, 2, -1, 8193, 3.5, True, '1024'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                TokenizationConfig(max_length=value)

    @patch('tokenization.AutoTokenizer.from_pretrained')
    def test_loads_pinned_tokenizer(self, load):
        load.return_value = local_tokenizer()
        self.assertIs(load_tokenizer(), load.return_value)
        self.assertEqual(load.call_args.args[0], MODEL_ID)
        self.assertEqual(load.call_args.kwargs['revision'], MODEL_REVISION)


class PairTests(unittest.TestCase):
    def setUp(self):
        self.tokenizer = local_tokenizer()

    def check_pair(self, title, description, expected, limit=1024):
        result = tokenize_pair(title, description, self.tokenizer,
                               TokenizationConfig(max_length=limit))
        self.assertEqual(result['input_ids'], expected)
        self.assertEqual(result['attention_mask'], [1] * len(expected))
        self.assertLessEqual(len(expected), limit)
        return result

    def test_normal_pair(self):
        self.check_pair('fix parser error', 'handle input', [1, 4, 5, 6, 2, 7, 8, 2])

    def test_empty_description(self):
        self.check_pair('fix', '', [1, 4, 2, 2])

    def test_empty_title(self):
        self.check_pair('', 'input', [1, 2, 8, 2])

    def test_both_empty(self):
        self.check_pair('', '', [1, 2, 2])

    def test_description_truncated_first(self):
        self.check_pair('fix parser', 'handle input error', [1, 4, 5, 2, 7, 2], 6)

    def test_title_truncated_when_necessary(self):
        self.check_pair('fix parser error', 'input', [1, 4, 5, 2, 2], 5)

    def test_minimum_budget(self):
        self.check_pair('fix', 'input', [1, 2, 2], 3)

    def test_exact_limit(self):
        self.check_pair('fix parser', 'input', [1, 4, 5, 2, 8, 2], 6)

    def test_determinism(self):
        args = ('fix parser', 'handle input', self.tokenizer, TokenizationConfig())
        self.assertEqual(tokenize_pair(*args), tokenize_pair(*args))

    def test_invalid_text(self):
        for title, description in ((None, ''), ('fix', None), (123, ''), ('fix', 123)):
            with self.subTest(title=title, description=description), self.assertRaises(ValueError):
                tokenize_pair(title, description, self.tokenizer, TokenizationConfig())

    def test_literal_padding_is_rejected_by_default_but_can_be_dropped(self):
        with self.assertRaises(ValueError):
            tokenize_pair('fix [PAD] parser', 'handle [PAD] input', self.tokenizer)
        result = tokenize_pair('fix [PAD] parser', 'handle [PAD] input', self.tokenizer,
                               drop_literal_padding=True)
        self.assertEqual(result['input_ids'], [1, 4, 5, 2, 7, 8, 2])
        self.assertEqual(result['attention_mask'], [1] * 7)


class DatasetTests(unittest.TestCase):
    def setUp(self):
        self.tokenizer = local_tokenizer()
        self.config = TokenizationConfig(max_length=6)
        self.frame = pl.DataFrame({
            'pr_id': [3, 1, 2], 'title': ['fix', 'parser', 'error'],
            'description': ['handle input', '', 'input'],
            'merged': [True, False, True],
            'user_followers': [1, 2, 3], 'user_following': [0, 1, 2],
            'user_public_repos': [3, 4, 5], 'user_public_gists': [0, 0, 1],
            'user_has_bio': [True, False, True],
            'user_has_public_email': [False, True, False],
            'account_age_days': pl.Series([10, None, 20], dtype=pl.Int32),
            'dataset_split': ['train', 'validation', 'test'],
        })

    def test_preserves_all_original_data(self):
        original = self.frame.clone()
        result = tokenize_dataset(self.frame, self.tokenizer, self.config)
        self.assertEqual(result.columns, original.columns + ['input_ids', 'attention_mask'])
        self.assertTrue(result.select(original.columns).equals(original))
        self.assertEqual(result.select(original.columns).schema, original.schema)
        self.assertTrue(self.frame.equals(original))

    def test_token_columns(self):
        result = tokenize_dataset(self.frame, self.tokenizer, self.config)
        for name in ('input_ids', 'attention_mask'):
            self.assertEqual(result.schema[name], pl.List(pl.Int64))
        for row in result.iter_rows(named=True):
            expected = tokenize_pair(row['title'], row['description'], self.tokenizer, self.config)
            self.assertEqual(row['input_ids'], expected['input_ids'])
            self.assertEqual(row['attention_mask'], expected['attention_mask'])

    def test_missing_text_column(self):
        with self.assertRaises(ValueError):
            tokenize_dataset(self.frame.drop('description'), self.tokenizer, self.config)

    def test_existing_token_columns_rejected(self):
        for name in ('input_ids', 'attention_mask'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                tokenize_dataset(self.frame.with_columns(pl.lit([1, 2, 2]).alias(name)),
                                 self.tokenizer, self.config)

    def test_empty_dataset(self):
        result = tokenize_dataset(self.frame.head(0), self.tokenizer, self.config)
        self.assertEqual(result.height, 0)
        self.assertEqual(result.schema['input_ids'], pl.List(pl.Int64))
        self.assertEqual(result.schema['attention_mask'], pl.List(pl.Int64))


if __name__ == '__main__':
    unittest.main()
