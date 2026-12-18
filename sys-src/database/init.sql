CREATE TABLE enriched_pull_requests (
    pr_id                 BIGINT PRIMARY KEY,
    repo_id               BIGINT NULL,
    pr_api                TEXT NOT NULL,
    user_api              TEXT NULL,
    title                 TEXT NULL,
    description           TEXT NULL,
    user_created_at       TIMESTAMPTZ NULL,
    user_followers        BIGINT NULL,
    user_following        BIGINT NULL,
    user_public_repos     BIGINT NULL,
    user_public_gists     BIGINT NULL,
    user_has_bio          BOOLEAN NULL,
    user_has_public_email BOOLEAN NULL,
    merged                BOOLEAN NULL,
    opened_at             TIMESTAMPTZ NOT NULL,
    closed_at             TIMESTAMPTZ NOT NULL,
    terminal_action       TEXT NOT NULL CHECK (terminal_action IN ('closed', 'merged')),
    resolved_by_author    BOOLEAN NULL
);

CREATE TABLE preprocessed_pull_requests (
    pr_id                 BIGINT PRIMARY KEY
                          REFERENCES enriched_pull_requests(pr_id),
    title                 TEXT NULL,
    description           TEXT NULL,
    user_followers        BIGINT NULL,
    user_following        BIGINT NULL,
    user_public_repos     BIGINT NULL,
    user_public_gists     BIGINT NULL,
    user_has_bio          BOOLEAN NULL,
    user_has_public_email BOOLEAN NULL,
    account_age_days      INTEGER NULL
                          CHECK (account_age_days >= 0),
    merged                BOOLEAN NOT NULL,
    dataset_split         TEXT NOT NULL
                          CHECK (dataset_split IN (
                              'train',
                              'validation',
                              'test'
                          ))
);

CREATE INDEX idx_preprocessed_dataset_split
    ON preprocessed_pull_requests(dataset_split);