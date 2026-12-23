"""Tokenize a preprocessed Parquet snapshot for ModernBERT."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

import polars as pl
from tqdm import tqdm
import transformers

from tokenization import (MODEL_ID, MODEL_REVISION, TokenizationConfig,
                          load_tokenizer, tokenize_dataset)


def timestamp():
    return datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S_%f')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', required=True, type=Path)
    parser.add_argument('--output-dir', required=True, type=Path)
    parser.add_argument('--max-length', type=int, default=TokenizationConfig().max_length)
    parser.add_argument('--no-progress', action='store_true')
    args = parser.parse_args(argv)
    try:
        config = TokenizationConfig(max_length=args.max_length)
    except ValueError as exc:
        parser.error(str(exc))
    if not args.input.is_file():
        parser.error('Input must be an existing file')
    stamp = timestamp()
    output = args.output_dir / f'tokenized_{stamp}.parquet'
    statistics = args.output_dir / f'tokenization_statistics_{stamp}.json'
    if output.exists() or statistics.exists():
        parser.error('Output files already exist')
    with args.input.open('rb') as source:
        digest = hashlib.file_digest(source, 'sha256').hexdigest()
    frame = pl.read_parquet(args.input)
    tokenizer = load_tokenizer()
    # Chunking provides progress without changing the reusable core API.
    chunks = [tokenize_dataset(chunk, tokenizer, config)
              for chunk in tqdm(frame.iter_slices(128), total=(frame.height + 127)//128,
                                unit='batch', desc='Tokenizing', disable=args.no_progress)]
    result = pl.concat(chunks) if chunks else tokenize_dataset(frame, tokenizer, config)
    lengths = result['input_ids'].list.len()
    report = {
        'source': {'path': str(args.input.resolve()), 'sha256': digest},
        'model_id': MODEL_ID, 'model_revision': MODEL_REVISION,
        'transformers_version': transformers.__version__,
        'max_length': config.max_length, 'padding': 'none',
        'truncation': 'right, description first',
        'records': result.height, 'columns': result.width,
        'sequence_lengths': {'min': lengths.min(), 'max': lengths.max(),
                             'mean': lengths.mean(), 'median': lengths.median(),
                             'at_limit': int((lengths == config.max_length).sum())},
    }
    args.output_dir.mkdir(parents=True, exist_ok=True)
    with output.open('xb') as destination:
        result.write_parquet(destination)
    with statistics.open('x', encoding='utf-8') as destination:
        json.dump(report, destination, indent=2, allow_nan=False)
        destination.write('\n')
    print(f'Tokenized {result.height} records: {output}')
    print(f'Statistics: {statistics}')


if __name__ == '__main__':
    main()
