import type {
  AuthorAccountType,
  AuthorProfile,
  ContributorMetadata,
  OpenPullRequestSummary,
  PullRequestRecord,
  PullRequestReference,
  PullRequestState,
} from '../types/pr';

const DEFAULT_GITHUB_API_URL =
  import.meta.env.VITE_GITHUB_API_URL?.replace(/\/+$/, '') || 'https://api.github.com';

const PR_URL_PATTERN =
  /^https?:\/\/(?:www\.)?github\.com\/([A-Za-z0-9_.-]+)\/([A-Za-z0-9_.-]+)\/pull\/(\d+)(?:\/.*)?$/;
const PR_SHORTHAND_PATTERN = /^([A-Za-z0-9_.-]+)\/([A-Za-z0-9_.-]+)#(\d+)$/;
const REPO_PATTERN = /^(?:https?:\/\/(?:www\.)?github\.com\/)?([A-Za-z0-9_.-]+)\/([A-Za-z0-9_.-]+?)(?:\.git)?\/?$/;

export const GITHUB_REST_API_VERSION = '2022-11-28';
export const GITHUB_SOURCE_ENDPOINTS = [
  'GET /repos/{owner}/{repo}/pulls/{number}',
  'GET /users/{login}',
] as const;

export class GitHubApiError extends Error {
  readonly status?: number;
  readonly isRateLimit: boolean;

  constructor(message: string, status?: number, isRateLimit = false) {
    super(message);
    this.name = 'GitHubApiError';
    this.status = status;
    this.isRateLimit = isRateLimit;
  }
}

interface GitHubPullResponse {
  id: number;
  number: number;
  title: string;
  body: string | null;
  state: 'open' | 'closed';
  draft?: boolean;
  merged?: boolean;
  merged_at?: string | null;
  html_url: string;
  created_at: string;
  updated_at: string;
  user?: {
    login?: string;
    avatar_url?: string;
  } | null;
  labels?: Array<{ name?: string }>;
  additions?: number;
  deletions?: number;
  changed_files?: number;
  commits?: number;
  comments?: number;
  review_comments?: number;
  base?: { ref?: string; repo?: { full_name?: string } | null } | null;
  head?: { ref?: string; label?: string } | null;
}

export interface GitHubUserResponse {
  login: string;
  name?: string | null;
  avatar_url?: string | null;
  html_url?: string;
  type?: string;
  bio?: string | null;
  company?: string | null;
  location?: string | null;
  blog?: string | null;
  email?: string | null;
  followers?: number;
  following?: number;
  public_repos?: number;
  public_gists?: number;
  created_at: string;
}

function emptyToNull(value: string | null | undefined): string | null {
  const trimmed = value?.trim();
  return trimmed ? trimmed : null;
}

function toCount(value: number | undefined): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null;
}

function mapAccountType(raw: string | undefined): AuthorAccountType {
  if (raw === 'Bot' || raw === 'Organization') return raw;
  return 'User';
}

/** Maps the GitHub Users response; account age is measured at PR opening time. */
export function mapAuthorProfile(user: GitHubUserResponse, prCreatedAt: string): AuthorProfile {
  const ageMs = Date.parse(prCreatedAt) - Date.parse(user.created_at);
  return {
    login: user.login,
    name: emptyToNull(user.name),
    avatarUrl: user.avatar_url || null,
    htmlUrl: user.html_url || `https://github.com/${encodeURIComponent(user.login)}`,
    bio: emptyToNull(user.bio),
    company: emptyToNull(user.company),
    location: emptyToNull(user.location),
    blog: emptyToNull(user.blog),
    email: emptyToNull(user.email),
    type: mapAccountType(user.type),
    followers: user.followers ?? 0,
    following: user.following ?? 0,
    publicRepos: user.public_repos ?? 0,
    publicGists: user.public_gists ?? 0,
    createdAt: user.created_at,
    accountAgeDays: Number.isFinite(ageMs) && ageMs >= 0 ? Math.floor(ageMs / 86_400_000) : null,
  };
}

/** The 7 author features of the Phase 2 model, derived from the full profile. */
export function deriveContributorMetadata(profile: AuthorProfile): ContributorMetadata {
  return {
    followers: profile.followers,
    following: profile.following,
    publicRepos: profile.publicRepos,
    publicGists: profile.publicGists,
    hasBio: Boolean(profile.bio),
    hasPublicEmail: Boolean(profile.email),
    accountAgeDays: profile.accountAgeDays,
  };
}

async function fetchAuthorProfile(
  login: string,
  prCreatedAt: string,
  baseUrl: string,
  headers: HeadersInit,
  fetchFn: typeof fetch,
): Promise<AuthorProfile | null> {
  try {
    const response = await fetchFn(`${baseUrl}/users/${encodeURIComponent(login)}`, { headers });
    if (!response.ok) return null;
    const user = (await response.json()) as GitHubUserResponse;
    return mapAuthorProfile({ ...user, login: user.login || login }, prCreatedAt);
  } catch {
    return null;
  }
}

export function parsePullRequestInput(input: string): PullRequestReference {
  const cleaned = input.trim();
  const urlMatch = cleaned.match(PR_URL_PATTERN);
  if (urlMatch) {
    return {
      owner: urlMatch[1],
      repo: urlMatch[2],
      number: Number.parseInt(urlMatch[3], 10),
    };
  }

  const shorthandMatch = cleaned.match(PR_SHORTHAND_PATTERN);
  if (shorthandMatch) {
    return {
      owner: shorthandMatch[1],
      repo: shorthandMatch[2],
      number: Number.parseInt(shorthandMatch[3], 10),
    };
  }

  throw new GitHubApiError(
    'Invalid pull request reference. Use a GitHub URL (https://github.com/owner/repo/pull/123) or shorthand (owner/repo#123).',
  );
}

export function parseRepositoryInput(input: string): { owner: string; repo: string } {
  const cleaned = input.trim();
  const match = cleaned.match(REPO_PATTERN);
  if (!match) {
    throw new GitHubApiError(
      'Invalid repository format. Use "owner/repo" or a GitHub repository URL.',
    );
  }
  return { owner: match[1], repo: match[2] };
}

function buildHeaders(token?: string): HeadersInit {
  const headers: Record<string, string> = {
    Accept: 'application/vnd.github+json',
    'X-GitHub-Api-Version': GITHUB_REST_API_VERSION,
  };
  if (token && token.trim().length > 0) {
    headers.Authorization = `Bearer ${token.trim()}`;
  }
  return headers;
}

async function handleGitHubError(response: Response, contextLabel: string): Promise<never> {
  const remaining = response.headers.get('x-ratelimit-remaining');
  if (response.status === 403 && remaining === '0') {
    throw new GitHubApiError(
      'GitHub REST API rate limit reached (60 unauthenticated requests/hour). Provide a session GitHub token in settings or retry later.',
      403,
      true,
    );
  }
  if (response.status === 429) {
    throw new GitHubApiError(
      'GitHub REST API rate limit exceeded. Wait a moment or provide a session GitHub token.',
      429,
      true,
    );
  }
  if (response.status === 404) {
    throw new GitHubApiError(
      `${contextLabel} not found or private. Verify the owner, repository, and PR number.`,
      404,
    );
  }
  if (response.status === 401) {
    throw new GitHubApiError(
      'GitHub authentication failed. Check the provided session token.',
      401,
    );
  }

  throw new GitHubApiError(
    `GitHub REST API request failed (HTTP ${response.status}). Please retry.`,
    response.status,
  );
}

function mapPullState(raw: GitHubPullResponse): PullRequestState {
  if (raw.merged || raw.merged_at) {
    return 'merged';
  }
  return raw.state === 'open' ? 'open' : 'closed';
}

export async function fetchPullRequest(
  ref: PullRequestReference,
  options?: { token?: string; apiBaseUrl?: string; fetchImpl?: typeof fetch },
): Promise<PullRequestRecord> {
  const baseUrl = (options?.apiBaseUrl || DEFAULT_GITHUB_API_URL).replace(/\/+$/, '');
  const fetchFn = options?.fetchImpl || fetch;
  const endpoint = `${baseUrl}/repos/${encodeURIComponent(ref.owner)}/${encodeURIComponent(ref.repo)}/pulls/${ref.number}`;

  let response: Response;
  try {
    response = await fetchFn(endpoint, { headers: buildHeaders(options?.token) });
  } catch {
    throw new GitHubApiError(
      'Network error while contacting GitHub REST API. Check your connection and try again.',
    );
  }

  if (!response.ok) {
    await handleGitHubError(response, `Pull request ${ref.owner}/${ref.repo}#${ref.number}`);
  }

  const data = (await response.json()) as GitHubPullResponse;
  const authorLogin = data.user?.login;
  const authorProfile = authorLogin
    ? await fetchAuthorProfile(
        authorLogin,
        data.created_at,
        baseUrl,
        buildHeaders(options?.token),
        fetchFn,
      )
    : null;
  return {
    id: data.id,
    owner: ref.owner,
    repo: ref.repo,
    number: data.number,
    title: data.title ?? '',
    description: data.body ?? '',
    state: mapPullState(data),
    draft: Boolean(data.draft),
    authorLogin: authorLogin ?? 'unknown',
    authorAvatarUrl: data.user?.avatar_url ?? null,
    authorProfile,
    contributorMetadata: authorProfile ? deriveContributorMetadata(authorProfile) : null,
    htmlUrl: data.html_url,
    repoFullName: data.base?.repo?.full_name || `${ref.owner}/${ref.repo}`,
    baseRef: data.base?.ref ?? '',
    headLabel: data.head?.label || data.head?.ref || '',
    additions: toCount(data.additions),
    deletions: toCount(data.deletions),
    changedFiles: toCount(data.changed_files),
    commits: toCount(data.commits),
    comments: toCount(data.comments),
    reviewComments: toCount(data.review_comments),
    createdAt: data.created_at,
    updatedAt: data.updated_at,
    mergedAt: data.merged_at ?? null,
    labels: (data.labels ?? [])
      .map((label) => label.name)
      .filter((name): name is string => Boolean(name)),
  };
}

export async function fetchOpenPullRequests(
  owner: string,
  repo: string,
  options?: { token?: string; perPage?: number; apiBaseUrl?: string; fetchImpl?: typeof fetch },
): Promise<OpenPullRequestSummary[]> {
  const baseUrl = (options?.apiBaseUrl || DEFAULT_GITHUB_API_URL).replace(/\/+$/, '');
  const fetchFn = options?.fetchImpl || fetch;
  const perPage = options?.perPage ?? 8;
  const endpoint = `${baseUrl}/repos/${encodeURIComponent(owner)}/${encodeURIComponent(repo)}/pulls?state=open&per_page=${perPage}&sort=updated&direction=desc`;

  let response: Response;
  try {
    response = await fetchFn(endpoint, { headers: buildHeaders(options?.token) });
  } catch {
    throw new GitHubApiError(
      'Network error while listing open pull requests from GitHub REST API.',
    );
  }

  if (!response.ok) {
    await handleGitHubError(response, `Repository ${owner}/${repo}`);
  }

  const items = (await response.json()) as GitHubPullResponse[];
  return items.map((item) => ({
    id: item.id,
    number: item.number,
    title: item.title ?? '',
    authorLogin: item.user?.login ?? 'unknown',
    createdAt: item.created_at,
    draft: Boolean(item.draft),
    htmlUrl: item.html_url,
  }));
}
