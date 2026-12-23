import { useState } from 'react';
import type { PullRequestRecord } from '../types/pr';
import { GITHUB_REST_API_VERSION, GITHUB_SOURCE_ENDPOINTS } from '../services/githubApi';
import {
  buildPullRequestKey,
  computeTextMetrics,
  formatCount,
  formatShortDate,
} from '../utils/formatters';

const DESCRIPTION_COLLAPSE_LINES = 12;

export function PrDescription({ description }: { description: string }) {
  const [expanded, setExpanded] = useState(false);
  if (!description.trim()) {
    return <p className="muted-text">No description provided.</p>;
  }
  const lineCount = description.split(/\r?\n/).length;
  const isCollapsible = lineCount > DESCRIPTION_COLLAPSE_LINES || description.length > 1200;
  const collapsed = isCollapsible && !expanded;
  return (
    <>
      <pre
        className={`description-text ${collapsed ? 'description-text--collapsed' : ''}`}
        data-testid="pr-description"
      >
        {description}
      </pre>
      {isCollapsible && (
        <button
          type="button"
          className="btn-link description-toggle"
          aria-expanded={expanded}
          onClick={() => setExpanded((prev) => !prev)}
        >
          {expanded ? 'Show less' : 'Show more'}
        </button>
      )}
    </>
  );
}

interface PrPreviewCardProps {
  pr: PullRequestRecord | null;
  isEvaluating: boolean;
  includeContributorMetadata: boolean;
  onEvaluate: () => Promise<void>;
}

export function PrPreviewCard({
  pr,
  isEvaluating,
  includeContributorMetadata,
  onEvaluate,
}: PrPreviewCardProps) {
  const [viewMode, setViewMode] = useState<'description' | 'payload'>('description');

  if (!pr) {
    return (
      <section className="card empty-card" aria-label="Pull request preview">
        <h2 className="card-title">2. Pull Request Overview</h2>
        <p className="empty-state-text">
          Load a pull request above to inspect its title and description before requesting an
          evaluation.
        </p>
      </section>
    );
  }

  const metrics = computeTextMetrics(pr.title, pr.description);
  const prKey = buildPullRequestKey(pr);
  const metadata = includeContributorMetadata ? pr.contributorMetadata : null;
  const exactModelPayload = JSON.stringify({
    title: pr.title.trim(),
    description: pr.description.trim(),
    ...(metadata
      ? {
          user_followers: metadata.followers,
          user_following: metadata.following,
          user_public_repos: metadata.publicRepos,
          user_public_gists: metadata.publicGists,
          user_has_bio: metadata.hasBio,
          user_has_public_email: metadata.hasPublicEmail,
          account_age_days: metadata.accountAgeDays,
        }
      : {}),
  }, null, 2);

  return (
    <section className="card pr-preview-card" aria-label="Pull request preview">
      <div className="card-header">
        <div>
          <div className="pr-eyebrow">
            <a
              href={pr.htmlUrl}
              target="_blank"
              rel="noreferrer"
              className="pr-link"
            >
              {prKey}
            </a>
            <span className={`state-badge state-badge--${pr.state}`}>
              {pr.draft ? 'Draft' : pr.state}
            </span>
          </div>
          <h2 className="pr-title">{pr.title}</h2>
          <p className="pr-meta">
            Opened by <strong>@{pr.authorLogin}</strong> on {formatShortDate(pr.createdAt)}
            {pr.mergedAt && <> &middot; merged {formatShortDate(pr.mergedAt)}</>} &middot;{' '}
            {metrics.wordCount} words sent to classifier
          </p>
          {pr.baseRef && (
            <p className="pr-branches" aria-label="Branches">
              <code>{pr.baseRef}</code> <span aria-hidden="true">&larr;</span>{' '}
              <code>{pr.headLabel || 'unknown'}</code>
            </p>
          )}
        </div>

        <button
          type="button"
          className="btn btn-primary btn-evaluate"
          onClick={() => void onEvaluate()}
          disabled={isEvaluating}
        >
          {isEvaluating ? 'Evaluating...' : 'Evaluate PR'}
        </button>
      </div>

      <dl className="pr-diff-stats" aria-label="Diff statistics">
        <div>
          <dt>Additions</dt>
          <dd className="diff-add">+{formatCount(pr.additions)}</dd>
        </div>
        <div>
          <dt>Deletions</dt>
          <dd className="diff-del">&minus;{formatCount(pr.deletions)}</dd>
        </div>
        <div>
          <dt>Files</dt>
          <dd>{formatCount(pr.changedFiles)}</dd>
        </div>
        <div>
          <dt>Commits</dt>
          <dd>{formatCount(pr.commits)}</dd>
        </div>
        <div>
          <dt>Comments</dt>
          <dd>
            {pr.comments === null && pr.reviewComments === null
              ? '—'
              : formatCount((pr.comments ?? 0) + (pr.reviewComments ?? 0))}
          </dd>
        </div>
      </dl>

      {pr.labels.length > 0 && (
        <div className="label-list" aria-label="Pull request labels">
          {pr.labels.map((label) => (
            <span key={label} className="pr-label">
              {label}
            </span>
          ))}
        </div>
      )}

      {pr.state !== 'open' && (
        <div className="alert alert-info" role="note">
          <strong>Historical PR note:</strong> This PR is already <code>{pr.state}</code>. The
          GitHub REST API returns the current text, which may include edits made after initial submission; MergeLens sends only the title
          and description.
        </div>
      )}

      {!metrics.hasDescription && (
        <div className="alert alert-warning" role="note">
          <strong>Empty description:</strong> This PR has no description body. The model will
          evaluate the title alone.
        </div>
      )}

      <div className="scope-banner">
        <strong>Model input scope:</strong> The PR <em>title</em> and <em>description</em> are always
        sent to <code>POST /predict</code>.{' '}
        {includeContributorMetadata
          ? metadata
            ? 'Available contributor metadata is included as optional Phase 2 input.'
            : 'Phase 2 metadata is enabled, but GET /users/{login} returned no usable contributor metadata.'
          : 'Optional contributor metadata is disabled; the text-only baseline is active.'}{' '}
        Code diffs and repository files are never sent.
      </div>

      <div className="description-box">
        <div className="description-toolbar">
          <h3 className="section-label">
            {viewMode === 'description' ? 'Pull Request Description' : 'Exact POST /predict Payload'}
          </h3>
          <div className="segmented-control" role="tablist" aria-label="Inspection view">
            <button
              type="button"
              role="tab"
              aria-selected={viewMode === 'description'}
              className={`segment-btn ${viewMode === 'description' ? 'segment-btn--active' : ''}`}
              onClick={() => setViewMode('description')}
            >
              Description
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={viewMode === 'payload'}
              className={`segment-btn ${viewMode === 'payload' ? 'segment-btn--active' : ''}`}
              onClick={() => setViewMode('payload')}
            >
              Model JSON
            </button>
          </div>
        </div>

        {viewMode === 'payload' ? (
          <pre className="description-text payload-json">{exactModelPayload}</pre>
        ) : (
          <PrDescription description={pr.description} />
        )}
      </div>

      <p className="source-line">
        Source: GitHub REST API v{GITHUB_REST_API_VERSION} &middot;{' '}
        {GITHUB_SOURCE_ENDPOINTS.map((endpoint, index) => (
          <span key={endpoint}>
            {index > 0 && ' · '}
            <code>{endpoint}</code>
          </span>
        ))}
      </p>
    </section>
  );
}
