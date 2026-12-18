import unittest
import polars as pl
from duplicate_detection import detect_duplicates, DuplicateDetectionConfig, jaccard


def frame(rows):
    return pl.DataFrame(rows, schema={'pr_id': pl.Int64, 'title': pl.String,
        'description': pl.String, 'merged': pl.Boolean}, orient='row')


LONG = ' '.join(f'word{i}' for i in range(100))


class DuplicateDetectionTests(unittest.TestCase):
    def test_repeated_id(self):
        out, stats = detect_duplicates(frame([(1,'fix','',True)]*2))
        self.assertEqual(out.height, 1)
        self.assertEqual(stats['duplicate_id_records'], 1)

    def test_conflicting_id(self):
        out, stats = detect_duplicates(frame([(1,'fix','',True),(1,'fix','',False)]))
        self.assertEqual(out.height, 0)
        self.assertEqual(stats['conflicting_id_records'], 2)

    def test_exact_long(self):
        out, stats = detect_duplicates(frame([(2,'Fix',LONG,True),(1,'fix',LONG,True)]))
        self.assertEqual(out['pr_id'].to_list(), [1])
        self.assertEqual(stats['exact_duplicate_records'], 1)

    def test_short_group(self):
        out, stats = detect_duplicates(frame([(2,'Fix','',True),(1,' fix ',None,False)]))
        self.assertEqual(out['duplicate_group_id'].to_list(), [1,1])
        self.assertEqual(stats['short_duplicate_groups'], 1)

    def test_empty_group(self):
        out, _ = detect_duplicates(frame([(1,None,None,True),(2,'','',False)]))
        self.assertEqual(out['duplicate_group_id'].to_list(), [1,1])

    def test_conflicting_long(self):
        out, stats = detect_duplicates(frame([(1,'fix',LONG,True),(2,'fix',LONG,False)]))
        self.assertEqual(out.height, 0)
        self.assertEqual(stats['conflicting_text_records'], 2)

    def test_near_duplicate(self):
        out, stats = detect_duplicates(frame([(1,'fix',LONG,True),(2,'fix',LONG+' extra',True)]))
        self.assertEqual(out.height, 1)
        self.assertEqual(stats['near_duplicate_records'], 1)

    def test_unrelated(self):
        out, _ = detect_duplicates(frame([(1,'fix',LONG,True),(2,'other',' '.join(f'other{i}' for i in range(100)),True)]))
        self.assertEqual(out.height, 2)

    def test_empty(self):
        out, stats = detect_duplicates(frame([]))
        self.assertEqual(out.height, 0)
        self.assertEqual(out.schema['duplicate_group_id'], pl.Int64)
        self.assertEqual(stats['remaining_records'], 0)

    def test_invalid_input(self):
        with self.assertRaises(ValueError):
            detect_duplicates(frame([(1,'fix','',None)]))
        with self.assertRaises(ValueError):
            detect_duplicates(frame([]).drop('title'))

    def test_preservation(self):
        data = frame([(1,'fix','',True)]).with_columns(pl.lit(42).alias('metadata'))
        out, _ = detect_duplicates(data)
        self.assertEqual(out['metadata'].to_list(), [42])
        self.assertNotIn('duplicate_group_id', data.columns)

    def test_jaccard(self):
        self.assertAlmostEqual(jaccard({1,2},{2,3}), 1/3)

    def test_config(self):
        with self.assertRaises(ValueError):
            DuplicateDetectionConfig(shingle_size=11)


if __name__ == '__main__':
    unittest.main()
