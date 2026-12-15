"""Reproducible, class-balanced, duplicate-group-aware dataset splitting."""
from collections import defaultdict
from random import Random

import polars as pl

SPLITS = ('train', 'validation', 'test')


def validate_input(data: pl.DataFrame) -> None:
    required = {'pr_id': pl.Int64, 'merged': pl.Boolean,
                'duplicate_group_id': pl.Int64}
    for name, dtype in required.items():
        if data.schema.get(name) != dtype:
            raise ValueError(f'{name} must have type {dtype}')
        if data[name].null_count():
            raise ValueError(f'{name} must not contain null values')
    if data['pr_id'].n_unique() != data.height:
        raise ValueError('PR IDs must be unique before splitting')
    if any(pid <= 0 for pid in data['pr_id']):
        raise ValueError('PR IDs must be positive')
    if 'dataset_split' in data.columns:
        raise ValueError('Input already contains dataset_split')


def collect_groups(data):
    groups = defaultdict(lambda: [[], []])
    for pid, label, group in data.select(
            'pr_id', 'merged', 'duplicate_group_id').sort('pr_id').iter_rows():
        groups[group][int(label)].append(pid)
    return [groups[key] for key in sorted(groups)]


def allocate(groups, per_class, rng):
    """Try assigning groups to partitions, retaining only rows that fit."""
    capacities = [[per_class * ratio // 10] * 2 for ratio in (8, 1, 1)]
    assignments = {}
    order = list(groups)
    rng.shuffle(order)
    # Allocate constrained groups first; singleton groups fill remaining slots.
    order.sort(key=lambda group: sum(map(len, group)), reverse=True)
    for group in order:
        candidates = list(range(3))
        rng.shuffle(candidates)
        def score(index):
            return sum(min(len(group[label]), capacities[index][label])
                       for label in (0, 1))
        index = max(candidates, key=score)
        for label in (0, 1):
            count = min(len(group[label]), capacities[index][label])
            for pid in rng.sample(group[label], count):
                assignments[pid] = SPLITS[index]
            capacities[index][label] -= count
    return assignments if not any(map(sum, capacities)) else None


def balance_and_split(data: pl.DataFrame, *, seed: int = 42,
                      attempts: int = 32, max_reductions: int = 10):
    """Return balanced records and statistics; never split a duplicate group.

    Try the largest arithmetically possible dataset first. A bounded randomized
    search may reduce the target by ten records per class on each retry level.
    Failure means no solution was found within the search budget, not proof
    that no feasible allocation exists.
    """
    validate_input(data)
    if type(seed) is not int or not 0 <= seed < 2**32:
        raise ValueError('seed must be an unsigned 32-bit integer')
    if type(attempts) is not int or attempts < 1:
        raise ValueError('attempts must be a positive integer')
    if type(max_reductions) is not int or max_reductions < 0:
        raise ValueError('max_reductions must be a nonnegative integer')
    positive = int(data['merged'].sum() or 0)
    negative = data.height - positive
    maximum = min(positive, negative) // 10 * 10
    if maximum < 10:
        raise ValueError('At least ten records per class are required')
    groups = collect_groups(data)
    rng = Random(seed)
    for reduction in range(min(max_reductions, maximum // 10 - 1) + 1):
        target = maximum - 10 * reduction
        for _ in range(attempts):
            assignments = allocate(groups, target, rng)
            if assignments is not None:
                break
        else:
            continue
        break
    else:
        raise ValueError('No valid group-aware split found within search budget')
    result = data.filter(pl.col('pr_id').is_in(list(assignments))).sort('pr_id')
    result = result.with_columns(pl.Series('dataset_split',
        [assignments[pid] for pid in result['pr_id']], dtype=pl.String))
    stats = {'seed': seed, 'input_records': data.height,
             'input_merged': positive, 'input_non_merged': negative,
             'excluded_class_imbalance': abs(positive - negative),
             'excluded_rounding': 2 * (min(positive, negative) - maximum),
             'excluded_group_constraints': 2 * (maximum - target),
             'excluded_total': data.height - result.height,
             'remaining_records': result.height, 'partitions': {}}
    for split, ratio in zip(SPLITS, (8, 1, 1)):
        count = target * ratio // 10
        stats['partitions'][split] = {'merged': count, 'non_merged': count,
                                      'total': 2 * count}
    return result, stats
