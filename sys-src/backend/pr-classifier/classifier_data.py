import hashlib
import math
from dataclasses import dataclass
from numbers import Integral, Real
from statistics import fmean, pstdev

import polars as pl
import torch
from torch.nn.utils.rnn import pad_sequence


SPLITS = ("train", "validation", "test")
METADATA_FIELDS = (
    "user_followers",
    "user_following",
    "user_public_repos",
    "user_public_gists",
    "user_has_bio",
    "user_has_public_email",
    "account_age_days",
)
NUMERIC_FIELDS = METADATA_FIELDS[:4] + (METADATA_FIELDS[-1],)


def file_sha256(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def binary(value):
    return isinstance(value, Integral) and value in (0, 1)


def token_values(input_ids, attention_mask, config):
    if isinstance(input_ids, torch.Tensor):
        input_ids = input_ids.tolist()
    if isinstance(attention_mask, torch.Tensor):
        attention_mask = attention_mask.tolist()
    if not isinstance(input_ids, (list, tuple)) or not isinstance(attention_mask, (list, tuple)):
        raise ValueError("input_ids and attention_mask must be one-dimensional sequences")
    if len(input_ids) != len(attention_mask) or not 3 <= len(input_ids) <= config.max_position_embeddings:
        raise ValueError("Token and mask lengths must agree and fit ModernBERT's context")
    if any(type(token) is bool or not isinstance(token, Integral) or not 0 <= token < config.vocab_size
           for token in input_ids):
        raise ValueError("input_ids must contain integers in the ModernBERT vocabulary range")
    if not all(map(binary, attention_mask)):
        raise ValueError("attention_mask must contain only 0 and 1")
    length = sum(attention_mask)
    if not all(attention_mask[:length]) or any(token != config.pad_token_id for token in input_ids[length:]):
        raise ValueError("The mask must describe right padding with the ModernBERT pad token")
    tokens = input_ids[:length]
    if (len(tokens) < 3 or tokens[0] != config.cls_token_id or tokens[-1] != config.sep_token_id
            or config.sep_token_id not in tokens[1:-1] or config.pad_token_id in tokens):
        raise ValueError("Expected an unmasked [CLS] title [SEP] description [SEP] token pair")
    return tokens


def metadata_value(record, field):
    value = record.get(field)
    if value is None:
        raise ValueError(f"{field} is missing; supply the prepared author metadata value")
    if field not in NUMERIC_FIELDS:
        if not binary(value):
            raise ValueError(f"{field} must be Boolean or 0/1")
        return float(value)
    if isinstance(value, bool) or not isinstance(value, Real) or not math.isfinite(value) or value < 0:
        raise ValueError(f"{field} must be a finite, nonnegative number")
    return math.log1p(value)


def complete_metadata_rows(records, split):
    complete = [record for record in records if all(record[field] is not None for field in METADATA_FIELDS)]
    if not complete:
        raise ValueError(f"No {split} records have complete author metadata for Phase 2")
    return complete, len(records) - len(complete)


def fit_metadata(train_records):
    numbers = {field: [] for field in NUMERIC_FIELDS}
    for record in train_records:
        try:
            for field in NUMERIC_FIELDS:
                numbers[field].append(metadata_value(record, field))
        except ValueError as error:
            raise ValueError(f"PR {record['pr_id']!r}: {error}") from error
    return {
        "kind": "log1p-standardization",
        "fields": list(METADATA_FIELDS),
        "numeric": {
            field: {"mean": fmean(values), "scale": pstdev(values) or 1.0}
            for field, values in numbers.items()
        },
        "missing_values": "error",
    }


@dataclass(frozen=True)
class Example:
    tokens: list | tuple
    label: int | None
    metadata: list[float] | None


def prepare_example(record, config, scaling=None, *, labeled=False):
    try:
        tokens = token_values(record.get("input_ids"), record.get("attention_mask"), config)
        label = record.get("merged") if labeled else None
        if labeled and not binary(label):
            raise ValueError("merged must be a known terminal outcome (Boolean or 0/1)")
        metadata = None
        if scaling is not None:
            metadata = []
            for field in METADATA_FIELDS:
                value = metadata_value(record, field)
                if field in NUMERIC_FIELDS:
                    stats = scaling["numeric"][field]
                    value = (value - stats["mean"]) / stats["scale"]
                metadata.append(value)
        return Example(tokens, int(label) if labeled else None, metadata)
    except ValueError as error:
        identity = f"PR {record['pr_id']!r}: " if labeled else ""
        raise ValueError(f"{identity}{error}") from error


def collate_examples(examples, *, pad_token_id):
    tokens = [torch.tensor(example.tokens, dtype=torch.long) for example in examples]
    inputs = {
        "input_ids": pad_sequence(tokens, batch_first=True, padding_value=pad_token_id),
        "attention_mask": pad_sequence([torch.ones_like(row) for row in tokens], batch_first=True),
    }
    if examples[0].metadata is not None:
        inputs["metadata"] = torch.tensor([example.metadata for example in examples], dtype=torch.float32)
    labels = None
    if examples[0].label is not None:
        labels = torch.tensor([example.label for example in examples], dtype=torch.long)
    return inputs, labels


def read_partitions(path, requested, *, fusion=False):
    columns = ["pr_id", "dataset_split", "input_ids", "attention_mask", "merged"]
    if fusion:
        columns.extend(METADATA_FIELDS)
    source = pl.scan_parquet(path)
    missing = set(columns) - set(source.collect_schema().names())
    if missing:
        raise ValueError(f"Prepared dataset is missing columns: {', '.join(sorted(missing))}")
    identities = {}
    available = set()
    for pr_id, split in source.select("pr_id", "dataset_split").collect().iter_rows():
        if type(pr_id) not in (str, int) or (isinstance(pr_id, str) and not pr_id.strip()):
            raise ValueError("Every prepared record must have a valid pr_id")
        if split not in SPLITS:
            raise ValueError(f"PR {pr_id!r} has an invalid dataset_split: {split!r}")
        if identities.setdefault(pr_id, split) != split:
            raise ValueError(f"PR {pr_id!r} appears in multiple dataset partitions")
        available.add(split)
    missing_splits = set(SPLITS) - available
    if missing_splits:
        raise ValueError(f"Prepared dataset is missing splits: {', '.join(sorted(missing_splits))}")
    rows = source.filter(pl.col("dataset_split").is_in(requested)).select(columns).collect()
    return {
        split: frame.to_dicts()
        for (split,), frame in rows.partition_by("dataset_split", as_dict=True).items()
    }
