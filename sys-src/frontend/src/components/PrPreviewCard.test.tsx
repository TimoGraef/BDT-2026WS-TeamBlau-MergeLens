import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { PrDescription } from './PrPreviewCard';

describe('PrDescription', () => {
  it('shows an explicit empty state', () => {
    render(<PrDescription description={'  \n '} />);
    expect(screen.getByText('No description provided.')).toBeInTheDocument();
  });

  it('renders markup as plain text and does not collapse short bodies', () => {
    render(<PrDescription description={'<img src=x onerror=alert(1)> **bold**'} />);
    expect(screen.getByTestId('pr-description')).toHaveTextContent('<img src=x onerror=alert(1)>');
    expect(document.querySelector('img')).toBeNull();
    expect(screen.queryByRole('button', { name: /Show more/i })).not.toBeInTheDocument();
  });

  it('collapses long descriptions behind a Show more toggle', async () => {
    const user = userEvent.setup();
    const body = Array.from({ length: 20 }, (_, i) => `line ${i + 1}`).join('\n');
    render(<PrDescription description={body} />);

    const pre = screen.getByTestId('pr-description');
    expect(pre).toHaveClass('description-text--collapsed');
    await user.click(screen.getByRole('button', { name: /Show more/i }));
    expect(pre).not.toHaveClass('description-text--collapsed');
    expect(screen.getByRole('button', { name: /Show less/i })).toHaveAttribute(
      'aria-expanded',
      'true',
    );
  });
});
