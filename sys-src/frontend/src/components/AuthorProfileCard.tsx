import type { AuthorProfile } from '../types/pr';
import { formatAccountAge, formatCount, formatShortDate } from '../utils/formatters';

interface AuthorProfileCardProps {
  login: string;
  profile: AuthorProfile | null | undefined;
}

function normalizeBlogUrl(blog: string): string {
  return /^https?:\/\//i.test(blog) ? blog : `https://${blog}`;
}

export function AuthorProfileCard({ login, profile }: AuthorProfileCardProps) {
  if (!profile) {
    return (
      <section className="card author-card" aria-label="Pull request author">
        <h2 className="card-title">Author</h2>
        <div className="author-card-head">
          <span className="author-card-avatar author-avatar-fallback" aria-hidden="true">
            {login.slice(0, 1).toUpperCase()}
          </span>
          <div className="author-card-identity">
            <a
              href={`https://github.com/${encodeURIComponent(login)}`}
              target="_blank"
              rel="noreferrer"
              className="pr-link"
            >
              @{login}
            </a>
          </div>
        </div>
        <p className="muted-text" role="note">
          Profile unavailable — <code>GET /users/{login}</code> failed or was rate-limited. The PR
          can still be evaluated on its text.
        </p>
      </section>
    );
  }

  const stats: Array<{ label: string; value: string }> = [
    { label: 'Followers', value: formatCount(profile.followers) },
    { label: 'Following', value: formatCount(profile.following) },
    { label: 'Public repos', value: formatCount(profile.publicRepos) },
    { label: 'Public gists', value: formatCount(profile.publicGists) },
  ];

  return (
    <section className="card author-card" aria-label="Pull request author">
      <h2 className="card-title">Author</h2>
      <div className="author-card-head">
        {profile.avatarUrl ? (
          <img
            src={profile.avatarUrl}
            alt={`Avatar of ${profile.login}`}
            className="author-card-avatar"
            width="56"
            height="56"
            referrerPolicy="no-referrer"
          />
        ) : (
          <span className="author-card-avatar author-avatar-fallback" aria-hidden="true">
            {profile.login.slice(0, 1).toUpperCase()}
          </span>
        )}
        <div className="author-card-identity">
          {profile.name && <span className="author-card-name">{profile.name}</span>}
          <span className="author-card-login-row">
            <a href={profile.htmlUrl} target="_blank" rel="noreferrer" className="pr-link">
              @{profile.login}
            </a>
            {profile.type !== 'User' && (
              <span className="author-type-badge">{profile.type}</span>
            )}
          </span>
        </div>
      </div>

      {profile.bio && <p className="author-card-bio">{profile.bio}</p>}

      {(profile.company || profile.location || profile.blog) && (
        <ul className="author-card-facts">
          {profile.company && (
            <li>
              <span className="author-fact-label">Company</span> {profile.company}
            </li>
          )}
          {profile.location && (
            <li>
              <span className="author-fact-label">Location</span> {profile.location}
            </li>
          )}
          {profile.blog && (
            <li>
              <span className="author-fact-label">Website</span>{' '}
              <a href={normalizeBlogUrl(profile.blog)} target="_blank" rel="noreferrer nofollow">
                {profile.blog}
              </a>
            </li>
          )}
        </ul>
      )}

      <dl className="author-stat-grid">
        {stats.map((stat) => (
          <div key={stat.label} className="author-stat">
            <dt>{stat.label}</dt>
            <dd>{stat.value}</dd>
          </div>
        ))}
        <div className="author-stat author-stat--wide">
          <dt>Account age</dt>
          <dd data-testid="author-account-age">
            {formatAccountAge(profile.accountAgeDays)} at PR opening
          </dd>
        </div>
      </dl>
      <p className="source-line">Joined GitHub {formatShortDate(profile.createdAt)}</p>
    </section>
  );
}
