
"""Run model-independent preprocessing on Parquet or PostgreSQL data."""

import argparse
import hashlib
import json
import sys
from pathlib import Path
from datetime import datetime, timezone

import polars as pl

# Support both direct script execution and module execution.
if __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from preprocessing_pipeline import PipelineConfig, preprocess_dataset


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)

    # Select exactly one data source.
    source = parser.add_mutually_exclusive_group(required=True)

    source.add_argument(
        '--input',
        type=Path,
        help='Read an enriched Parquet snapshot'
    )

    source.add_argument(
        '--database',
        action='store_true',
        help='Read and store PostgreSQL data'
    )

    parser.add_argument(
        '--replace',
        action='store_true',
        help='Replace the entire preprocessed database table'
    )

    parser.add_argument(
        '--output-dir',
        type=Path,
        help='Generate timestamped Parquet, CSV and JSON files in this directory'
    )

    parser.add_argument('--output', type=Path)

    parser.add_argument(
        '--output-csv',
        type=Path,
        help='Optional CSV export of the final dataset'
    )

    parser.add_argument('--statistics', type=Path)
    parser.add_argument('--seed', type=int, default=42)
    parser.add_argument('--no-progress', action='store_true')

    args = parser.parse_args(argv)

    if args.replace and not args.database:
        parser.error('--replace requires --database')

    if args.output_dir is not None:
        if any(
            p is not None
            for p in (args.output, args.output_csv, args.statistics)
        ):
            parser.error(
                '--output-dir cannot be combined with explicit output paths'
            )

        stamp = datetime.now(timezone.utc).strftime(
            '%Y%m%d_%H%M%S_%f'
        )

        args.output = (
            args.output_dir / f'preprocessed_{stamp}.parquet'
        )

        args.output_csv = (
            args.output_dir / f'preprocessed_{stamp}.csv'
        )

        args.statistics = (
            args.output_dir / f'preprocessing_statistics_{stamp}.json'
        )

    elif args.statistics is None or (
        not args.database and args.output is None
    ):
        parser.error(
            'Use --output-dir or specify --statistics '
            'plus --output in file mode'
        )

    # Database mode does not require an input or Parquet output file.
    outputs = [
        path
        for path in (
            args.output,
            args.output_csv,
            args.statistics
        )
        if path is not None
    ]

    paths = [
        p.resolve()
        for p in [args.input, *outputs]
        if p is not None
    ]

    if len(set(paths)) != len(paths):
        parser.error(
            'Input and all output paths must be different files'
        )

    if any(p.exists() for p in outputs):
        parser.error(
            'Output files already exist; choose new paths'
        )

    if not 0 <= args.seed < 2**32:
        parser.error(
            'Seed must be an unsigned 32-bit integer'
        )

    # PostgreSQL-based preprocessing.
    if args.database:
        run_database(args)
        return

    # Existing file-based preprocessing.
    with args.input.open('rb') as source:
        digest = hashlib.file_digest(
            source, 'sha256'
        ).hexdigest()

    print(f'Reading {args.input}', flush=True)

    data = pl.read_parquet(args.input)

    print(
        f'Preprocessing {data.height} records...',
        flush=True
    )

    result, report = preprocess_dataset(
        data,
        PipelineConfig(seed=args.seed),
        progress=not args.no_progress
    )

    report['source'] = {
        'path': str(args.input.resolve()),
        'sha256': digest
    }

    for path in outputs:
        path.parent.mkdir(
            parents=True,
            exist_ok=True
        )

    with args.output.open('xb') as destination:
        result.write_parquet(destination)

    with args.statistics.open(
        'x', encoding='utf-8'
    ) as destination:
        json.dump(
            report,
            destination,
            indent=2,
            allow_nan=False
        )
        destination.write('\n')

    if args.output_csv is not None:
        with args.output_csv.open('xb') as destination:
            result.write_csv(
                destination,
                include_bom=True
            )

        print(f'CSV: {args.output_csv}')

    print(
        f'Retained {result.height} records in {args.output}'
    )

    print(f'Statistics: {args.statistics}')


def run_database(args):
    """Keep SQL changes atomic and remove new exports if the run fails."""

    if not __package__:
        sys.path.insert(
            0,
            str(Path(__file__).resolve().parents[2])
        )

    from database import connection
    from database import database_access as repository

    created = []

    try:
        with connection.get_connection() as db, db.transaction():

            db.execute(
                'SET TRANSACTION ISOLATION LEVEL REPEATABLE READ'
            )

            db.execute(
                'LOCK TABLE preprocessed_pull_requests '
                'IN SHARE ROW EXCLUSIVE MODE'
            )

            existing = db.execute(
                'SELECT EXISTS '
                '(SELECT 1 FROM preprocessed_pull_requests)'
            ).fetchone()[0]

            if existing and not args.replace:
                raise ValueError(
                    'Prepared rows exist. '
                    'Use --replace to replace the entire prepared table.'
                )

            # Load original enriched records from PostgreSQL.
            data = repository.load_enriched_pull_requests(
                db=db
            )

            if data.is_empty():
                raise ValueError(
                    'No enriched rows. '
                    'Import a Phase 2 export first.'
                )

            print(
                f'Preprocessing {data.height} database records...',
                flush=True
            )

            # Calculate a reproducible fingerprint of the source data.
            digest = hashlib.sha256()

            for row in data.iter_rows():
                digest.update(
                    json.dumps(
                        row,
                        default=str,
                        separators=(',', ':')
                    ).encode('utf-8')
                )
                digest.update(b'\n')

            # Execute the existing preprocessing pipeline.
            result, report = preprocess_dataset(
                data,
                PipelineConfig(seed=args.seed),
                progress=not args.no_progress
            )

            report['source'] = {
                'table': 'enriched_pull_requests',
                'rows': data.height,
                'sha256': digest.hexdigest(),
                'order': 'pr_id'
            }

            # Store the processed dataset in PostgreSQL.
            repository.save_preprocessed_pull_requests(
                result,
                db=db,
                replace=args.replace
            )

            # Generate optional dataset exports and statistics.
            for path in (
                args.output,
                args.output_csv,
                args.statistics
            ):
                if path is None:
                    continue

                path.parent.mkdir(
                    parents=True,
                    exist_ok=True
                )

                with path.open('xb') as handle:
                    created.append(path)

                    if path == args.statistics:
                        handle.write(
                            (
                                json.dumps(
                                    report,
                                    indent=2,
                                    allow_nan=False
                                ) + '\n'
                            ).encode('utf-8')
                        )

                    elif path == args.output:
                        result.write_parquet(handle)

                    else:
                        result.write_csv(
                            handle,
                            include_bom=True
                        )

    except BaseException:
        # Database changes are rolled back by the transaction.
        # Remove newly created exports from the failed run.
        for path in created:
            path.unlink(missing_ok=True)

        raise

    print(
        f'Stored {result.height} rows '
        'in preprocessed_pull_requests'
    )

    if args.output is not None:
        print(f'Parquet: {args.output}')

    if args.output_csv is not None:
        print(f'CSV: {args.output_csv}')

    print(f'Statistics: {args.statistics}')


if __name__ == '__main__':
    main()
