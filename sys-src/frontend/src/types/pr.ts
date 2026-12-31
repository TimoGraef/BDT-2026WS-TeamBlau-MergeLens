export type PullRequestState = 'open' | 'closed' | 'merged';

export interface PullRequestReference {
  owner: string;
  repo: string;
  number: number;
}

export interface ContributorMetadata {
  followers: number;
  following: number;
  publicRepos: number;
  publicGists: number;
  hasBio: boolean;
  hasPublicEmail: boolean;
  accountAgeDays: number | null;
}

export type AuthorAccountType = 'User' | 'Bot' | 'Organization';

export interface AuthorProfile {
  login: string;
  name: string | null;
  avatarUrl: string | null;
  htmlUrl: string;
  bio: string | null;
  company: string | null;
  location: string | null;
  blog: string | null;
  email: string | null;
  type: AuthorAccountType;
  followers: number;
  following: number;
  publicRepos: number;
  publicGists: number;
  createdAt: string;
  /** Account age in whole days at the moment the PR was opened. */
  accountAgeDays: number | null;
}

export interface PullRequestRecord {
  id: number;
  owner: string;
  repo: string;
  number: number;
  title: string;
  description: string;
  state: PullRequestState;
  draft: boolean;
  authorLogin: string;
  authorAvatarUrl: string | null;
  authorProfile?: AuthorProfile | null;
  contributorMetadata?: ContributorMetadata | null;
  htmlUrl: string;
  repoFullName: string;
  baseRef: string;
  headLabel: string;
  additions: number | null;
  deletions: number | null;
  changedFiles: number | null;
  commits: number | null;
  comments: number | null;
  reviewComments: number | null;
  createdAt: string;
  updatedAt: string;
  mergedAt: string | null;
  labels: string[];
}

export interface OpenPullRequestSummary {
  id: number;
  number: number;
  title: string;
  authorLogin: string;
  createdAt: string;
  draft: boolean;
  htmlUrl: string;
}

export type PredictionClass = 'merged' | 'closed_without_merge';

export type InferenceMode = 'live' | 'mock';

export interface InferenceRequest {
  title: string;
  description: string;
  user_followers?: number | null;
  user_following?: number | null;
  user_public_repos?: number | null;
  user_public_gists?: number | null;
  user_has_bio?: boolean | null;
  user_has_public_email?: boolean | null;
  account_age_days?: number | null;
}

export interface InferenceWarning {
  code: 'non_english';
  message: string;
}

export interface InferenceResult {
  predictedClass: PredictionClass;
  mergeProbability: number;
  closedProbability: number;
  modelVersion: string;
  latencyMs: number;
  mode: InferenceMode;
  evaluatedAt: string;
  /** Reliability warning returned by the inference API, e.g. for non-English input. */
  warning?: InferenceWarning;
  /** Exact payload sent to POST /predict (attached by the app for transparency). */
  request?: InferenceRequest;
}

export interface EvaluationHistoryEntry {
  key: string;
  pr: PullRequestRecord;
  result: InferenceResult;
}
