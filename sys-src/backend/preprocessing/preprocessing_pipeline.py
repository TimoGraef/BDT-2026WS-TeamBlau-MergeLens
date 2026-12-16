"""Model-independent preprocessing orchestration, without storage dependencies."""
from dataclasses import asdict, dataclass, field
from time import perf_counter

import polars as pl
from tqdm import tqdm

from data_filtering import filter_records
from text_cleaning import clean_text
from language_detection import LanguageDetectionConfig, filter_by_language
from metadata_preparation import prepare_metadata
from duplicate_detection import DuplicateDetectionConfig, detect_duplicates
from dataset_splitting import balance_and_split

OUTPUT_SCHEMA = {
    'pr_id': pl.Int64, 'title': pl.String, 'description': pl.String,
    'merged': pl.Boolean, 'user_followers': pl.Int64,
    'user_following': pl.Int64, 'user_public_repos': pl.Int64,
    'user_public_gists': pl.Int64, 'user_has_bio': pl.Boolean,
    'user_has_public_email': pl.Boolean, 'account_age_days': pl.Int32,
    'dataset_split': pl.String,
}


@dataclass(frozen=True)
class PipelineConfig:
    language: LanguageDetectionConfig = field(default_factory=LanguageDetectionConfig)
    duplicates: DuplicateDetectionConfig = field(default_factory=DuplicateDetectionConfig)
    seed: int = 42
    attempts: int = 32
    max_reductions: int = 10


def class_counts(data):
    return {'merged': data.filter(pl.col('merged') == True).height,
            'non_merged': data.filter(pl.col('merged') == False).height,
            'unknown': data['merged'].null_count()}


def normalize_text(data, *, progress=False):
    stats = {'input_records': data.height}
    for name in ('title', 'description'):
        if data.schema.get(name) != pl.String:
            raise ValueError(f'{name} must have type String')
        original = data[name].to_list()
        cleaned = [clean_text(value) for value in tqdm(original, desc=f"Cleaning {name}", unit="PR", disable=not progress, leave=False)]
        stats[f'missing_{name}'] = data[name].null_count()
        stats[f'modified_{name}'] = sum(a != b for a, b in zip(original, cleaned))
        data = data.with_columns(pl.Series(name, cleaned, dtype=pl.String))
    stats['remaining_records'] = data.height
    return data, stats


def validate_output(data):
    if dict(data.schema) != OUTPUT_SCHEMA or data.columns != list(OUTPUT_SCHEMA):
        raise ValueError('Unexpected final output schema')
    if data['pr_id'].n_unique() != data.height or data['pr_id'].null_count():
        raise ValueError('Final PR IDs must be unique and non-null')
    if data['merged'].null_count() or data['dataset_split'].null_count():
        raise ValueError('Missing labels or split assignments')
    if not data.height or data.height % 20:
        raise ValueError('Invalid balanced dataset size')
    if set(data['dataset_split']) != {'train', 'validation', 'test'}:
        raise ValueError('Unexpected split assignments')
    for split, ratio in (('train', 8), ('validation', 1), ('test', 1)):
        counts = class_counts(data.filter(pl.col('dataset_split') == split))
        expected = data.height * ratio // 20
        if counts['merged'] != expected or counts['non_merged'] != expected:
            raise ValueError(f'Incorrect class balance in {split}')


def preprocess_dataset(raw_data, config=PipelineConfig(), *, progress=False):
    """Return the final 12-column dataset and JSON-compatible stage statistics."""
    started = perf_counter()
    report = {'parameters': asdict(config), 'input_records': raw_data.height,
              'stages': {}}
    data = raw_data
    stages = (
        ('pr_filtering', filter_records),
        ('text_normalization', lambda d: normalize_text(d, progress=progress)),
        ('language_detection', lambda d: filter_by_language(d, config.language, progress=progress)),
        ('metadata_preparation', prepare_metadata),
        ('duplicate_detection', lambda d: detect_duplicates(d, config.duplicates, progress=progress)),
        ('balancing_and_splitting', lambda d: balance_and_split(
            d, seed=config.seed, attempts=config.attempts,
            max_reductions=config.max_reductions)),
    )
    with tqdm(total=7, desc="Preprocessing", unit="stage", disable=not progress) as bar:
        for name, operation in stages:
            bar.set_description(name.replace("_", " "))
            tick = perf_counter()
            data, stats = operation(data)
            report['stages'][name] = {**stats, 'class_counts': class_counts(data),
                                      'seconds': perf_counter() - tick}
            if not data.height:
                raise ValueError(f'No records remaining after {name}')
            bar.update(1)
        bar.set_description('output validation')
        if data.group_by('duplicate_group_id').agg(
                pl.col('dataset_split').n_unique().alias('split_count')
        ).filter(pl.col('split_count') > 1).height:
            raise ValueError('Duplicate group crosses dataset partitions')
        result = data.select(list(OUTPUT_SCHEMA))
        validate_output(result)
        bar.update(1)
    report.update(output_records=result.height,
                  excluded_records=raw_data.height - result.height,
                  output_class_counts=class_counts(result),
                  output_missing_values=dict(zip(result.columns, result.null_count().row(0))),
                  total_seconds=perf_counter() - started)
    return result, report
