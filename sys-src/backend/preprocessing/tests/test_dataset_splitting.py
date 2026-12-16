import unittest

import polars as pl

from dataset_splitting import balance_and_split


def fixture(positive=53, negative=43):
    size = positive + negative
    return pl.DataFrame({'pr_id': list(range(1, size + 1)),
                         'merged': [True] * positive + [False] * negative,
                         'duplicate_group_id': list(range(1, size + 1)),
                         'title': ['example'] * size},
                        schema_overrides={'pr_id': pl.Int64,
                                          'duplicate_group_id': pl.Int64})


class DatasetSplittingTests(unittest.TestCase):
    def test_exact_balance_and_ratios(self):
        result, stats = balance_and_split(fixture())
        self.assertEqual(result.height, 80)
        for split, count in [('train', 32), ('validation', 4), ('test', 4)]:
            rows = result.filter(pl.col('dataset_split') == split)
            self.assertEqual(rows.height, count * 2)
            self.assertEqual(rows['merged'].sum(), count)
        self.assertEqual(stats['excluded_total'], 16)
        self.assertEqual(stats['excluded_class_imbalance'], 10)
        self.assertEqual(stats['excluded_rounding'], 6)

    def test_reproducibility(self):
        data = fixture()
        first, stats = balance_and_split(data)
        second, other = balance_and_split(data.reverse())
        self.assertTrue(first.equals(second))
        self.assertEqual(stats, other)

    def test_seed_changes_selection(self):
        first, _ = balance_and_split(fixture(), seed=42)
        second, _ = balance_and_split(fixture(), seed=43)
        self.assertFalse(first.equals(second))

    def test_duplicate_group_isolation(self):
        data = fixture().with_columns(pl.when(pl.col('pr_id').is_in([1, 2, 54]))
            .then(1).otherwise(pl.col('duplicate_group_id')).alias('duplicate_group_id'))
        result, _ = balance_and_split(data)
        self.assertEqual(result.height, 80)
        counts = result.group_by('duplicate_group_id').agg(pl.col('dataset_split').n_unique())
        self.assertEqual(counts['dataset_split'].max(), 1)

    def test_preserve_columns_and_identity(self):
        data = fixture()
        result, _ = balance_and_split(data)
        self.assertEqual(result.columns, data.columns + ['dataset_split'])
        self.assertEqual(result['pr_id'].n_unique(), result.height)
        expected = data.filter(pl.col('pr_id').is_in(result['pr_id'].to_list())).sort('pr_id')
        self.assertTrue(result.drop('dataset_split').equals(expected))
        self.assertNotIn('dataset_split', data.columns)

    def test_minimum_size(self):
        result, _ = balance_and_split(fixture(10, 10))
        self.assertEqual(result.height, 20)

    def test_insufficient_class(self):
        with self.assertRaisesRegex(ValueError, 'ten records'):
            balance_and_split(fixture(9, 20))

    def test_missing_column(self):
        with self.assertRaisesRegex(ValueError, 'duplicate_group_id'):
            balance_and_split(fixture().drop('duplicate_group_id'))

    def test_invalid_label_type(self):
        with self.assertRaisesRegex(ValueError, 'merged'):
            balance_and_split(fixture().with_columns(pl.col('merged').cast(pl.Int64)))

    def test_null_label(self):
        data = fixture().with_columns(pl.when(pl.col('pr_id') == 1)
            .then(None).otherwise(pl.col('merged')).alias('merged'))
        with self.assertRaisesRegex(ValueError, 'null'):
            balance_and_split(data)

    def test_duplicate_id(self):
        data = fixture()
        with self.assertRaisesRegex(ValueError, 'unique'):
            balance_and_split(pl.concat([data, data.head(1)]))

    def test_infeasible_groups(self):
        data = fixture(20, 20).with_columns(pl.lit(1, dtype=pl.Int64).alias('duplicate_group_id'))
        with self.assertRaisesRegex(ValueError, 'search budget'):
            balance_and_split(data, attempts=2)

    def test_invalid_configuration(self):
        for kwargs in ({'seed': -1}, {'attempts': 0}, {'max_reductions': -1}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                balance_and_split(fixture(), **kwargs)


if __name__ == '__main__':
    unittest.main()
