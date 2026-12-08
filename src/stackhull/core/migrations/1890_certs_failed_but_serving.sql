-- WP-189: a failed issue no longer demotes a certificate that still serves a valid version.
--
-- Before WP-189, `certs/jobs.py` `_record_failure` set `status='failed'` even when the row referenced a
-- version that was valid and served (for example, a v1 certificate a migration imported, whose first
-- renewal failed its preflight), and every "is a certificate active" check then refused. A row that
-- references a production version (`version > 0`, `staging = 0`) whose `not_after` is still in the
-- future goes back to `active` (a staging certificate is trusted by no client, so it stays `failed`);
-- `last_error` and `last_attempt_at` stay, so the failure stays visible and the 24 h backoff holds.
-- `not_after` is always written as `YYYY-MM-DDTHH:MM:SSZ` (certs/store.py `parse_bundle`), so the text
-- comparison is a time comparison. Data-only, forward-only and idempotent: no other row or column changes.
UPDATE certs
SET status = 'active'
WHERE status = 'failed'
  AND version > 0
  AND staging = 0
  AND not_after IS NOT NULL
  AND not_after > strftime('%Y-%m-%dT%H:%M:%SZ', 'now');
