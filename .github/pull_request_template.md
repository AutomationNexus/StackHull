<!--
Pre-submission checklist. Tick what applies.
-->

## Summary

<!-- 1-3 bullets describing what changed and why -->

## Checklist

- [ ] This PR targets `main` from a feature branch (never a direct push to `main`)
- [ ] `ruff check src tests` passes
- [ ] `python -m pytest tests/unit tests/contract tests/golden -q` passes
- [ ] `git diff --check` is clean
- [ ] Frontend changes: `npm run lint`, `npm run typecheck`, `npm test` pass in `frontend/`
- [ ] No secrets or credentials in committed files (`.env` stays gitignored)
- [ ] If an `apps/<id>/` definition or rendered output changed: goldens updated in this PR
- [ ] Documentation updated where relevant (README, docs/, in-file comments)

## Notes

<!-- Anything reviewers should know — gotchas, follow-ups, intentional gaps -->
