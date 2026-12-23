import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import type { AuthorProfile } from '../types/pr';
import { AuthorProfileCard } from './AuthorProfileCard';

const profile: AuthorProfile = {
  login: 'alice',
  name: 'Alice Doe',
  avatarUrl: 'https://avatars.example.com/alice.png',
  htmlUrl: 'https://github.com/alice',
  bio: 'Maintainer of things',
  company: '@team',
  location: 'Berlin',
  blog: 'alice.dev',
  email: null,
  type: 'User',
  followers: 1234,
  following: 7,
  publicRepos: 12,
  publicGists: 2,
  createdAt: '2019-07-01T00:00:00Z',
  accountAgeDays: 2666,
};

describe('AuthorProfileCard', () => {
  it('renders avatar, identity, facts and stats', () => {
    render(<AuthorProfileCard login="alice" profile={profile} />);

    const avatar = screen.getByRole('img', { name: /Avatar of alice/i });
    expect(avatar).toHaveAttribute('referrerpolicy', 'no-referrer');
    expect(screen.getByText('Alice Doe')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: '@alice' })).toHaveAttribute(
      'href',
      'https://github.com/alice',
    );
    expect(screen.getByText('Maintainer of things')).toBeInTheDocument();
    expect(screen.getByText('Berlin')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'alice.dev' })).toHaveAttribute(
      'href',
      'https://alice.dev',
    );
    expect(screen.getByText('1,234')).toBeInTheDocument();
    expect(screen.getByTestId('author-account-age')).toHaveTextContent(
      '7.3 years at PR opening',
    );
    expect(screen.queryByText('Bot')).not.toBeInTheDocument();
  });

  it('shows a bot badge and omits absent optional fields', () => {
    render(
      <AuthorProfileCard
        login="renovate[bot]"
        profile={{
          ...profile,
          login: 'renovate[bot]',
          name: null,
          bio: null,
          company: null,
          location: null,
          blog: null,
          type: 'Bot',
        }}
      />,
    );
    expect(screen.getByText('Bot')).toBeInTheDocument();
    expect(screen.queryByText(/Company/)).not.toBeInTheDocument();
  });

  it('renders a graceful state when the profile is unavailable', () => {
    render(<AuthorProfileCard login="ghost" profile={null} />);
    expect(screen.getByText(/Profile unavailable/i)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: '@ghost' })).toBeInTheDocument();
  });
});
