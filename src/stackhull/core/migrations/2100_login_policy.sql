-- WP-261i (Phase STACKS): the login-default policy's per-app state, so it runs once per app and never fights a
-- later operator choice. Forward-only, additive: one new table, no existing row is touched.
--   state: 'pending' (to verify), 'switched' (now on its own login), 'kept' (left alone: the operator's mode, or it
--     is not running every time we asked), 'unconfirmed' (the login check did not pass: StackHull sign-in stays on and the
--     doctor and the checklist say so). The presence of a row is the "done" flag of the upgrade sweep; a policy app
--     with no row has not been judged yet (a new install, or a host upgrading from before this release).
--   detail: why (a check answer, "not running", the stored mode that was left alone), never a credential.
CREATE TABLE IF NOT EXISTS login_policy (
    app_id     TEXT PRIMARY KEY,
    state      TEXT NOT NULL,
    detail     TEXT,
    updated_at TEXT NOT NULL
);
