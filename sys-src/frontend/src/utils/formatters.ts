import type { InferenceRequest, PredictionClass, PullRequestRecord } from '../types/pr';

export interface TextMetrics {
  titleLength: number;
  descriptionLength: number;
  wordCount: number;
  hasDescription: boolean;
}

export function computeTextMetrics(title: string, description: string): TextMetrics {
  const trimmedTitle = title.trim();
  const trimmedDescription = description.trim();
  const combined = `${trimmedTitle} ${trimmedDescription}`.trim();
  const wordCount = combined.length === 0 ? 0 : combined.split(/\s+/).length;

  return {
    titleLength: trimmedTitle.length,
    descriptionLength: trimmedDescription.length,
    wordCount,
    hasDescription: trimmedDescription.length > 0,
  };
}

export function formatProbability(probability: number): string {
  const clamped = Math.min(1, Math.max(0, probability));
  return `${(clamped * 100).toFixed(1)}%`;
}

export function formatPredictionLabel(predictedClass: PredictionClass): string {
  return predictedClass === 'merged' ? 'Likely Merged' : 'Likely Closed Without Merge';
}

export function formatShortDate(isoDate: string): string {
  const parsed = new Date(isoDate);
  if (Number.isNaN(parsed.getTime())) {
    return isoDate;
  }

  return new Intl.DateTimeFormat('en-US', {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
  }).format(parsed);
}

export function buildPullRequestKey(pr: Pick<PullRequestRecord, 'owner' | 'repo' | 'number'>): string {
  return `${pr.owner}/${pr.repo}#${pr.number}`;
}

export function formatLatency(latencyMs: number): string {
  if (latencyMs < 1000) {
    return `${Math.round(latencyMs)} ms`;
  }
  return `${(latencyMs / 1000).toFixed(2)} s`;
}

export type ModelVersionKind = 'phase2' | 'phase1' | 'placeholder' | 'unknown';

export interface ModelVersionInfo {
  kind: ModelVersionKind;
  label: string;
}

export function describeModelVersion(modelVersion: string): ModelVersionInfo {
  const normalized = modelVersion.trim().toLowerCase();
  if (normalized.startsWith('modernbert-phase2')) {
    return { kind: 'phase2', label: 'Text + author features (Phase 2)' };
  }
  if (normalized.startsWith('modernbert-phase1')) {
    return { kind: 'phase1', label: 'Text only (Phase 1)' };
  }
  if (normalized.startsWith('dummy') || normalized.startsWith('local-demo')) {
    return { kind: 'placeholder', label: 'Placeholder model — not a trained classifier' };
  }
  return { kind: 'unknown', label: 'Unrecognised model version' };
}

export const AUTHOR_FEATURE_KEYS = [
  'user_followers',
  'user_following',
  'user_public_repos',
  'user_public_gists',
  'user_has_bio',
  'user_has_public_email',
  'account_age_days',
] as const satisfies ReadonlyArray<keyof InferenceRequest>;

/** Summarises which inputs a POST /predict payload actually carried. */
export function describeInferenceInputs(request: InferenceRequest | undefined): string {
  if (!request) {
    return 'Not recorded';
  }
  const sent = AUTHOR_FEATURE_KEYS.filter(
    (key) => request[key] !== undefined && request[key] !== null,
  ).length;
  if (sent === 0) {
    return 'Text only (title + description)';
  }
  return `Text + ${sent} author feature${sent === 1 ? '' : 's'}`;
}

export function formatAccountAge(days: number | null): string {
  if (days === null) {
    return 'unknown';
  }
  if (days < 365) {
    return `${days} day${days === 1 ? '' : 's'}`;
  }
  return `${(days / 365.25).toFixed(1)} years`;
}

export function formatCount(value: number | null): string {
  return value === null ? '—' : new Intl.NumberFormat('en-US').format(value);
}
