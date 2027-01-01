"""Integration tests using the real preprocessing modules."""
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

import polars as pl
from polars.testing import assert_frame_equal

from preprocessing_pipeline import OUTPUT_SCHEMA, preprocess_dataset
from run_preprocessing import main


def fixture():
    n = 44
    opened = datetime(2026, 1, 1, tzinfo=timezone.utc)
    created = datetime(2025, 1, 1, tzinfo=timezone.utc)
    return pl.DataFrame({
        'pr_id': list(range(1, n + 1)),
        'title': [f'Fix item {i}  ' for i in range(n)],
        'description': [None] * n,
        'merged': [i % 2 == 0 for i in range(n)],
        'resolved_by_author': [False] * 42 + [True, None],
        'user_followers': [None] + [1] * (n - 1),
        'user_following': [2] * n,
        'user_public_repos': [3] * n,
        'user_public_gists': [0] * n,
        'user_has_bio': [True] * n,
        'user_has_public_email': [False] * n,
        'opened_at': [opened] * n,
        'user_created_at': [created] * n,
        'terminal_action': ['closed'] * n,
    }, schema_overrides={'description': pl.String})


class PipelineTests(unittest.TestCase):
    def test_end_to_end(self):
        raw = fixture()
        original = raw.clone()
        result, report = preprocess_dataset(raw)
        assert_frame_equal(raw, original)
        self.assertEqual(result.columns, list(OUTPUT_SCHEMA))
        self.assertEqual(dict(result.schema), OUTPUT_SCHEMA)
        self.assertEqual(result.height, 40)
        self.assertEqual(result['merged'].sum(), 20)
        self.assertEqual(result['description'].unique().to_list(), [''])
        self.assertEqual(result['account_age_days'].unique().to_list(), [365])
        self.assertTrue(all(t == t.strip() for t in result['title']))
        self.assertFalse(set(result['pr_id']) & {43, 44})
        self.assertEqual(report['excluded_records'], 4)
        self.assertEqual(report['stages']['pr_filtering']['excluded_self_resolved'], 1)
        self.assertEqual(report['stages']['pr_filtering']['excluded_unknown_resolver'], 1)
        for split, count in [('train', 32), ('validation', 4), ('test', 4)]:
            part = result.filter(pl.col('dataset_split') == split)
            self.assertEqual(part.height, count)
            self.assertEqual(part['merged'].sum(), count // 2)
        json.dumps(report, allow_nan=False)

    def test_reproducibility(self):
        first, _ = preprocess_dataset(fixture())
        second, _ = preprocess_dataset(fixture())
        assert_frame_equal(first, second)

    def test_invalid_schema(self):
        with self.assertRaises(ValueError):
            preprocess_dataset(fixture().drop('description'))

    def test_empty_after_filtering(self):
        with self.assertRaisesRegex(ValueError, 'No records remaining'):
            preprocess_dataset(fixture().with_columns(pl.lit(True).alias('resolved_by_author')))

    def test_duplicate_group_isolation(self):
        raw = fixture().with_columns(pl.when(pl.col('pr_id').is_in([1, 2]))
                                     .then(pl.lit('Same fix')).otherwise(pl.col('title')).alias('title'))
        result, _ = preprocess_dataset(raw)
        group = result.filter(pl.col('pr_id').is_in([1, 2]))
        self.assertLessEqual(group['dataset_split'].n_unique(), 1)

    def test_cli_round_trip_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as directory:
            source, output, stats = [Path(directory) / name for name in
                                     ('raw.parquet', 'processed.parquet', 'stats.json')]
            fixture().write_parquet(source)
            args = ['--input', str(source), '--output', str(output), '--statistics', str(stats)]
            main(args)
            self.assertEqual(pl.read_parquet(output).height, 40)
            self.assertEqual(json.loads(stats.read_text())['output_records'], 40)
            with self.assertRaises(SystemExit):
                main(args)
            assert_frame_equal(pl.read_parquet(source), fixture())


    def test_cli_csv_export(self):
        with tempfile.TemporaryDirectory() as directory:
            source, output, stats, csv = [Path(directory) / name for name in
                ('raw.parquet', 'processed.parquet', 'stats.json', 'csv/processed.csv')]
            fixture().write_parquet(source)
            main(['--input', str(source), '--output', str(output),
                  '--statistics', str(stats), '--output-csv', str(csv), '--no-progress'])
            assert_frame_equal(pl.read_csv(csv, schema=OUTPUT_SCHEMA), pl.read_parquet(output))

    def test_cli_csv_no_overwrite(self):
        with tempfile.TemporaryDirectory() as directory:
            source, output, stats, csv = [Path(directory) / name for name in
                ('raw.parquet', 'processed.parquet', 'stats.json', 'processed.csv')]
            fixture().write_parquet(source)
            csv.write_text('existing content', encoding='utf-8')
            with self.assertRaises(SystemExit) as error:
                main(['--input', str(source), '--output', str(output),
                      '--statistics', str(stats), '--output-csv', str(csv)])
            self.assertEqual(error.exception.code, 2)
            self.assertEqual(csv.read_text(encoding='utf-8'), 'existing content')
            self.assertFalse(output.exists())
            self.assertFalse(stats.exists())

    def test_cli_csv_path_collision(self):
        with tempfile.TemporaryDirectory() as directory:
            source, output, stats = [Path(directory) / name for name in
                ('raw.parquet', 'processed.parquet', 'stats.json')]
            fixture().write_parquet(source)
            for collision in (source, output, stats):
                with self.subTest(collision=collision), self.assertRaises(SystemExit):
                    main(['--input', str(source), '--output', str(output),
                          '--statistics', str(stats), '--output-csv', str(collision)])
                self.assertFalse(output.exists())
                self.assertFalse(stats.exists())
            assert_frame_equal(pl.read_parquet(source), fixture())

    def test_cli_timestamped_output(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'raw.parquet'
            output_dir = Path(directory) / 'results'
            fixture().write_parquet(source)
            args = ['--input', str(source), '--output-dir', str(output_dir),
                    '--no-progress']
            main(args)
            main(args)
            parquet_files = sorted(output_dir.glob('preprocessed_*.parquet'))
            self.assertEqual(len(parquet_files), 2)
            self.assertEqual(len(list(output_dir.iterdir())), 6)
            for parquet in parquet_files:
                stamp = parquet.stem.removeprefix('preprocessed_')
                self.assertRegex(stamp, r'^\d{8}_\d{6}_\d{6}$')
                csv = output_dir / f'preprocessed_{stamp}.csv'
                stats = output_dir / f'preprocessing_statistics_{stamp}.json'
                assert_frame_equal(pl.read_csv(csv, schema=OUTPUT_SCHEMA),
                                   pl.read_parquet(parquet))
                self.assertEqual(json.loads(stats.read_text())['output_records'], 40)

    def test_cli_output_dir_conflicts_with_explicit_paths(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'raw.parquet'
            output_dir = Path(directory) / 'results'
            fixture().write_parquet(source)
            for option in ('--output', '--output-csv', '--statistics'):
                with self.subTest(option=option), self.assertRaises(SystemExit):
                    main(['--input', str(source), '--output-dir', str(output_dir),
                          option, str(Path(directory) / 'explicit')])
                self.assertFalse(output_dir.exists())


if __name__ == '__main__':
    unittest.main()
