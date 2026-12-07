# VALIDATION_PLAN_v1 — Remote-judge problems

Date: 2026-12-07. Branch `remote-judge`, based on `a7e9b5e2`.

## Environment

Tests ran against MySQL 8 with the CI configuration (`.github/workflows/build.yml`, `.ci.settings.py`) and
`python manage.py compilejsi18n` run once.

## Results

| Check | Command | Result |
|---|---|---|
| Full suite | `python manage.py test judge urlshortener --noinput` | `Ran 343 tests`, **1 failure**: `judge.jinja2.markdown.test_markdown.TestMarkdown.test_bleach` (see the last section) |
| Same failing test on the base commit | `python manage.py test judge.jinja2.markdown.test_markdown` | `Ran 6 tests`, same `test_bleach` failure → pre-existing, not caused by this work |
| Remote-judge tests only | `test judge.tests.test_remote_judge_{sites,machine,service,web,accounts}` | 134 tests, OK (after the review fixes below) |
| Lint | `flake8` (whole repo) | exit 0 |
| Migration matches models | `makemigrations judge --check --dry-run` | only `0244_alter_profile_timezone` (timezone choices of the local tz database; pre-existing drift, unrelated) |

Test counts per module: sites 23, machine 43, service 15, web 30, accounts 23.

## Fixes made in review

1. `service._process_group` fetched with the lower-cased grouping key; VNOJ resolves usernames case-sensitively, so
   handles with capitals would never be found. Now fetches with the stored handle.
2. Events (`grading-begin`, `compile-error`, `internal-error`, `remote-abandoned`) and the whole final step
   (`finalize_graded_submission` + live update) were posted inside the row transaction. They now run in
   `transaction.on_commit`. Service tests wrap `tick()` in `captureOnCommitCallbacks(execute=True)`.
3. `problem.html` inline JS embedded translated strings in JS string literals without escaping; now uses `|htmltojs`.

## Deviations from PLAN_v1 (accepted)

- `ProblemRemoteSubmit` also mixes in `SingleObjectMixin` and restricts `http_method_names` to POST/OPTIONS.
- `remote_site` is in the problem-page context for anonymous users too (renders "Log in to submit").
- Accounts page: `start` validates handle length and refuses while verified (unlink first); `verify` refuses before
  `start`.
- Admin recheck action filters to `state=STALE` before calling `service.recheck`; `recheck` also posts a live update.
- Tests re-create the `REMOTE` language in `setUp`: the `language_all.json` fixture used by `CommonDataMixin` reuses its
  primary key. A real database is unaffected (the migration row gets the next free id).

## Not verified

- Live behaviour against Codeforces/AtCoder Problems/VNOJ (all tests mock HTTP). Parsers were built from real responses
  captured 2026-12-07. (Checked manually afterwards, see below.)
- Admin `ProblemForm.clean` and the admin recheck action have no automated tests.

## Follow-ups after manual testing (2026-12-07)

- Linked-accounts page shows the view's messages (a failed Verify was silent); remote problem page drops the local
  Submit Solution tab, languages and judges.
- Remote submission status page uses the stock DMOJ layout (verdict box, Resources, Final score); it showed nothing
  once a remote submission was judged.
- Profile sidebar lists verified handles with their current rating (Codeforces `user.info` in batches, AtCoder
  `users/{handle}/history/json`, VNOJ profile page). Stored on `RemoteAccount` (migration 0244) and refreshed by
  `remote_judge_refresh_ratings` (Celery beat, hourly at :17; at most 20 accounts per site per run, each at most once
  a day) and right after a verification. Profile views never call the remote sites.
- Manual check on a running site: real Codeforces and VNOJ submissions were matched end to end (AC and CE), the
  Codeforces submit page preselects the problem, Celery beat runs the tick; ratings fetched live for all three sites. Full suite 366 tests, only `test_bleach` fails (pre-existing); flake8 clean.
- Profile rows show the site logo (official favicons, bundled in `resources/remote_judge/`; AtCoder resized to
  32x32), the handle (ellipsised, full handle on hover) and the rating.

## Hardening review (2026-12-07)

Fixed:
- An unreadable response (changed page/API, error page with status 200, non-JSON) raised a non-FetchError that
  aborted the tick; the same rows came first again, so it would have blocked all remote judging. Now any such error
  is logged, puts the site into cooldown and counts as a failed fetch (`RemoteJudge.guarded` / `fetch_checked`).
- A VNOJ page without `#submissions-table` (maintenance, challenge) parsed as "no submissions" and would have
  discarded real clicks. It is now an error. Fixture corrected to the real page structure.
- After-commit callbacks (events, final step, Celery task) could raise into the caller: with the event daemon down a
  click returned 500 after being recorded, so the page told the user it was not. Now `on_commit(..., robust=True)`.
- One failing row no longer stops the others in a tick; it is retried after 30 s.
- Request slots held for `ceil(min_interval) + 1` s: memcached may expire a key up to a second early, which could
  exceed Codeforces' one call per 2 s.
- The pending-submission limit is checked under the profile lock (two concurrent clicks could both pass).
- Ratings refresh has a 2-minute budget, stops on cooldown, and one failing site does not stop the others.
- `REMOTE` is no longer offered as a default language in profile settings.

Added: `REMOTE_JUDGE_PAUSED` emergency switch; admin warning when a site is paused or cooling down;
`DEPLOY_v1.md`; `REMOTE_JUDGE_PROXIES` (per-site HTTP proxy). Tests: `test_remote_judge_safeguards.py` (20). Full suite 386 tests, only `test_bleach` fails
(pre-existing); flake8 clean; migrations rehearsed forward / back / forward on MySQL 8.

## test_bleach (2026-12-07)

The one failure reported above is not caused by this branch: `requirements.txt` installed the HEAD of
`VNOI-Admin/python-markdown2`, now 2.5.6, whose `latex` extra is a different (MathML) implementation. With 2.4.13
(`bee39a80`, branch `old-version`) the whole suite passes, without `latex2mathml`. `requirements.txt` now pins that
commit (merged separately).
