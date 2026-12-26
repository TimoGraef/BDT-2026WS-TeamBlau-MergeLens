"""Model-specific preprocessing for the pinned ModernBERT classifier."""
from dataclasses import dataclass

import polars as pl
from transformers import AutoTokenizer

MODEL_ID = 'answerdotai/ModernBERT-base'
MODEL_REVISION = '8949b909ec900327062f0ebf497f51aef5e6f0c8'
MODEL_MAX_LENGTH = 8192


@dataclass(frozen=True)
class TokenizationConfig:
    max_length: int = 1024

    def __post_init__(self):
        if type(self.max_length) is not int or not 3 <= self.max_length <= MODEL_MAX_LENGTH:
            raise ValueError('max_length must be an integer between 3 and 8192')


def load_tokenizer():
    """Load tokenizer files without downloading model weights."""
    return AutoTokenizer.from_pretrained(MODEL_ID, revision=MODEL_REVISION)


def tokenize_pair(title, description, tokenizer, config=TokenizationConfig(), *, drop_literal_padding=False):
    """Preserve the title first and truncate content from the right. Live inference may drop literal PAD tokens."""
    if not isinstance(title, str) or not isinstance(description, str):
        raise ValueError('title and description must be strings')

    cls, sep, pad = tokenizer.cls_token_id, tokenizer.sep_token_id, tokenizer.pad_token_id
    if None in (cls, sep, pad) or len({cls, sep, pad}) != 3:
        raise ValueError('Tokenizer must define distinct CLS, SEP and PAD tokens')

    budget = config.max_length - 3
    title_ids = tokenizer.encode(title, add_special_tokens=False, truncation=False)
    description_ids = tokenizer.encode(description, add_special_tokens=False, truncation=False)
    title_ids = title_ids[:budget]
    description_ids = description_ids[:budget - len(title_ids)]
    if pad in title_ids or pad in description_ids:
        if not drop_literal_padding:
            raise ValueError('Text contains a literal padding token; unmasked PAD is not supported')
        title_ids = [token for token in title_ids if token != pad]
        description_ids = [token for token in description_ids if token != pad]

    input_ids = [cls, *title_ids, sep, *description_ids, sep]
    return {'input_ids': input_ids, 'attention_mask': [1] * len(input_ids)}


def tokenize_dataset(frame, tokenizer, config=TokenizationConfig()):
    """Append variable-length token columns while preserving the input frame."""
    if not {'title', 'description'}.issubset(frame.columns):
        raise ValueError('Dataset must contain title and description columns')
    if {'input_ids', 'attention_mask'}.intersection(frame.columns):
        raise ValueError('Dataset already contains token columns')

    input_ids, attention_masks = [], []
    for title, description in frame.select('title', 'description').iter_rows():
        result = tokenize_pair(title, description, tokenizer, config)
        input_ids.append(result['input_ids'])
        attention_masks.append(result['attention_mask'])

    return frame.with_columns(
        pl.Series('input_ids', input_ids, dtype=pl.List(pl.Int64)),
        pl.Series('attention_mask', attention_masks, dtype=pl.List(pl.Int64)),
    )
