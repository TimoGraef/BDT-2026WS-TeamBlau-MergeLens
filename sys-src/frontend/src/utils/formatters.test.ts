import { describe, expect, it } from 'vitest';
import {
  buildPullRequestKey,
  computeTextMetrics,
  describeInferenceInputs,
  describeModelVersion,
  formatAccountAge,
  formatLatency,
  formatPredictionLabel,
  formatProbability,
  formatShortDate,
} from './formatters';

describe('formatters', () => {
  it('computes text metrics for populated and empty descriptions', () => {
    expect(computeTextMetrics('Fix bug', 'Adds unit test coverage')).toEqual({
      titleLength: 7,
      descriptionLength: 23,
      wordCount: 6,
      hasDescription: true,
    });

    expect(computeTextMetrics('  Only title  ', '   ')).toEqual({
      titleLength: 10,
      descriptionLength: 0,
      wordCount: 2,
      hasDescription: false,
    });

    expect(computeTextMetrics('', '')).toEqual({
      titleLength: 0,
      descriptionLength: 0,
      wordCount: 0,
      hasDescription: false,
    });
  });

  it('formats and clamps probability scores', () => {
    expect(formatProbability(0.8426)).toBe('84.3%');
    expect(formatProbability(-0.2)).toBe('0.0%');
    expect(formatProbability(1.5)).toBe('100.0%');
  });

  it('formats prediction labels', () => {
    expect(formatPredictionLabel('merged')).toBe('Likely Merged');
    expect(formatPredictionLabel('closed_without_merge')).toBe('Likely Closed Without Merge');
  });

  it('formats valid and invalid dates gracefully', () => {
    expect(formatShortDate('2026-11-20T12:00:00Z')).toContain('2026');
    expect(formatShortDate('not-a-date')).toBe('not-a-date');
  });

  it('builds stable pull request keys and formats latencies', () => {
    expect(buildPullRequestKey({ owner: 'octocat', repo: 'hello', number: 42 })).toBe(
      'octocat/hello#42',
    );
    expect(formatLatency(42.4)).toBe('42 ms');
    expect(formatLatency(1450)).toBe('1.45 s');
  });
});

describe('model version labelling', () => {
  it('maps served model versions to human-readable labels', () => {
    expect(describeModelVersion('modernbert-phase2-af7aeda6')).toEqual({
      kind: 'phase2',
      label: 'Text + author features (Phase 2)',
    });
    expect(describeModelVersion('modernbert-phase1-af7aeda6')).toEqual({
      kind: 'phase1',
      label: 'Text only (Phase 1)',
    });
    expect(describeModelVersion('dummy-v0').kind).toBe('placeholder');
    expect(describeModelVersion('local-demo-heuristic-v0 (placeholder)').kind).toBe('placeholder');
    expect(describeModelVersion('something-else').kind).toBe('unknown');
  });

  it('derives the inputs actually sent from the payload', () => {
    expect(describeInferenceInputs(undefined)).toBe('Not recorded');
    expect(describeInferenceInputs({ title: 't', description: 'd' })).toBe(
      'Text only (title + description)',
    );
    expect(
      describeInferenceInputs({
        title: 't',
        description: 'd',
        user_followers: 1,
        user_following: 2,
        user_public_repos: 3,
        user_public_gists: 4,
        user_has_bio: true,
        user_has_public_email: false,
        account_age_days: 100,
      }),
    ).toBe('Text + 7 author features');
  });

  it('formats account age in days or years', () => {
    expect(formatAccountAge(null)).toBe('unknown');
    expect(formatAccountAge(30)).toBe('30 days');
    expect(formatAccountAge(2666)).toBe('7.3 years');
  });
});
