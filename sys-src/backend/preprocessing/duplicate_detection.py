"""Detect duplicate PRs and assign leakage-safe groups for dataset splitting."""
from collections import defaultdict
from dataclasses import dataclass
import re
import unicodedata

import polars as pl
from tqdm import tqdm
from datasketch import MinHash, MinHashLSH


@dataclass(frozen=True)
class DuplicateDetectionConfig:
    shingle_size: int = 3
    similarity_threshold: float = 0.85
    min_words: int = 10
    num_perm: int = 128
    seed: int = 42

    def __post_init__(self):
        if not (1 <= self.shingle_size <= self.min_words):
            raise ValueError('Require 1 <= shingle_size <= min_words')
        if not 0 < self.similarity_threshold < 1:
            raise ValueError('Similarity threshold must be between 0 and 1')
        if self.num_perm < 16 or not 0 <= self.seed < 2**32:
            raise ValueError('Invalid MinHash parameters')


def normalize(text):
    return ' '.join(unicodedata.normalize('NFC', text or '').casefold().split())


def text_key(row):
    return normalize(row['title']), normalize(row['description'])


def words(key):
    return re.findall(r'\w+', ' '.join(key))


def shingles(tokens, size):
    return {tuple(tokens[i:i + size]) for i in range(len(tokens) - size + 1)}


def jaccard(left, right):
    return len(left & right) / len(left | right) if left or right else 1.0


def detect_duplicates(data: pl.DataFrame, config=DuplicateDetectionConfig(), *, progress=False):
    """Return prepared records and counts; group IDs must not be model features.

    Input must already be filtered and text-cleaned. Short exact matches are
    retained in one group, including mixed labels. Long conflicting groups
    are excluded. Near-duplicate search is approximate, not exhaustive.
    """
    required = {'pr_id': pl.Int64, 'title': pl.String,
                'description': pl.String, 'merged': pl.Boolean}
    for name, dtype in required.items():
        if data.schema.get(name) != dtype:
            raise ValueError(f'Expected column {name} with type {dtype}')
    if data.filter(pl.col('pr_id').is_null() | (pl.col('pr_id') <= 0)
                   | pl.col('merged').is_null()).height:
        raise ValueError('Filter invalid IDs and unknown outcomes first')
    stats = dict(input_records=data.height, conflicting_id_records=0,
                 duplicate_id_records=0, exact_duplicate_records=0,
                 near_duplicate_records=0, conflicting_text_records=0,
                 short_duplicate_groups=0, verified_near_duplicate_pairs=0)
    by_id = defaultdict(list)
    for row in data.select(list(required)).iter_rows(named=True):
        by_id[row['pr_id']].append(row)
    ids = []
    for pid, rows in sorted(by_id.items()):
        if len({r['merged'] for r in rows}) > 1:
            stats['conflicting_id_records'] += len(rows)
        else:
            ids.append(pid)
            stats['duplicate_id_records'] += len(rows) - 1
    # For repeated IDs with consistent labels, retain first input occurrence.
    unique = data.filter(pl.col('pr_id').is_in(ids)).unique(
        subset=['pr_id'], keep='first', maintain_order=True).sort('pr_id')
    groups = defaultdict(list)
    labels = {}
    for row in unique.select(list(required)).iter_rows(named=True):
        pid = row['pr_id']
        groups[text_key(row)].append(pid)
        labels[pid] = row['merged']
    keys = list(groups)
    parent = list(range(len(keys)))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    index = MinHashLSH(threshold=config.similarity_threshold,
                       num_perm=config.num_perm)
    sets = {}
    for i, key in enumerate(tqdm(keys, desc="Near-duplicate search", unit="text", disable=not progress, leave=False)):
        tokens = words(key)
        if len(tokens) < config.min_words:
            continue
        s = shingles(tokens, config.shingle_size)
        signature = MinHash(num_perm=config.num_perm, seed=config.seed)
        for shingle in sorted(s):
            signature.update(' '.join(shingle).encode('utf-8'))
        for candidate in sorted(index.query(signature)):
            if jaccard(s, sets[candidate]) >= config.similarity_threshold:
                stats['verified_near_duplicate_pairs'] += 1
                a, b = root(i), root(candidate)
                parent[max(a, b)] = min(a, b)
        index.insert(i, signature)
        sets[i] = s
    components = defaultdict(list)
    for i in range(len(keys)):
        components[root(i)].append(i)
    keep = {}
    for members in components.values():
        pids = sorted(pid for i in members for pid in groups[keys[i]])
        if len(members) == 1 and members[0] not in sets:
            if len(pids) > 1:
                stats['short_duplicate_groups'] += 1
            keep.update({pid: pids[0] for pid in pids})
        elif len({labels[pid] for pid in pids}) > 1:
            stats['conflicting_text_records'] += len(pids)
        else:
            keep[pids[0]] = pids[0]
            stats['exact_duplicate_records'] += len(pids) - len(members)
            stats['near_duplicate_records'] += len(members) - 1
    result = unique.filter(pl.col('pr_id').is_in(list(keep)))
    result = result.with_columns(pl.Series('duplicate_group_id',
        [keep[pid] for pid in result['pr_id']], dtype=pl.Int64))
    stats['remaining_records'] = result.height
    return result, stats
