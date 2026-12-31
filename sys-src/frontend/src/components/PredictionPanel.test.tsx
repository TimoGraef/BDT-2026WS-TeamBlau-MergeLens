import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import type { InferenceResult } from '../types/pr';
import { PredictionPanel } from './PredictionPanel';

const baseResult: InferenceResult = {
  predictedClass: 'closed_without_merge',
  mergeProbability: 0.31,
  closedProbability: 0.69,
  modelVersion: 'mergelens-phase1',
  latencyMs: 12,
  mode: 'live',
  evaluatedAt: '2026-12-31T12:00:00.000Z',
};

describe('PredictionPanel', () => {
  it('shows the language warning returned by the inference API', () => {
    render(
      <PredictionPanel
        result={{ ...baseResult, warning: { code: 'non_english', message: 'Language differs.' } }}
        errorMessage={null}
        isEvaluating={false}
      />,
    );
    expect(screen.getByTestId('language-warning')).toHaveTextContent('Language differs.');
  });

  it('shows no language warning for English input', () => {
    render(<PredictionPanel result={baseResult} errorMessage={null} isEvaluating={false} />);
    expect(screen.queryByTestId('language-warning')).not.toBeInTheDocument();
  });
});
