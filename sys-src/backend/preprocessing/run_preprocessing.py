"""Run model-independent preprocessing on a local Parquet snapshot."""
import argparse
import hashlib
import json
from pathlib import Path

import polars as pl

from preprocessing_pipeline import PipelineConfig, preprocess_dataset


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--statistics', type=Path, required=True)
    parser.add_argument('--seed', type=int, default=42)
    parser.add_argument('--no-progress', action='store_true')
    args = parser.parse_args(argv)
    paths = [p.resolve() for p in (args.input, args.output, args.statistics)]
    if len(set(paths)) != 3:
        parser.error('Input, output and statistics must be different files')
    if args.output.exists() or args.statistics.exists():
        parser.error('Output files already exist; choose new paths')
    if not 0 <= args.seed < 2**32:
        parser.error('Seed must be an unsigned 32-bit integer')
    with args.input.open('rb') as source:
        digest = hashlib.file_digest(source, 'sha256').hexdigest()
    print(f'Reading {args.input}', flush=True)
    data = pl.read_parquet(args.input)
    print(f'Preprocessing {data.height} records...', flush=True)
    result, report = preprocess_dataset(data, PipelineConfig(seed=args.seed), progress=not args.no_progress)
    report['source'] = {'path': str(args.input.resolve()), 'sha256': digest}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.statistics.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open('xb') as destination:
        result.write_parquet(destination)
    with args.statistics.open('x', encoding='utf-8') as destination:
        json.dump(report, destination, indent=2, allow_nan=False)
        destination.write('\n')
    print(f'Retained {result.height} records in {args.output}')
    print(f'Statistics: {args.statistics}')


if __name__ == '__main__':
    main()
