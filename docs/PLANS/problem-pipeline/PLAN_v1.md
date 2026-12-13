# PLAN_v1 — Problem pipeline API (bundle import, verification submit, organization contests)

Date drafted: 2026-12-13. Status: **implemented on branch `problem-pipeline`; decisions agreed except Q7 (§8)**. No database
migration.

## 1. Purpose and scope

### 1.1. What the feature is

A problem setter works in Claude Code (or any shell) on their own machine:

1. From a sketch, Claude Code writes the statement, a model solution, a brute-force solution, a generator and a
   validator, runs them locally, stress-tests the model solution against the brute force, and writes a **problem
   bundle** (§4). Nothing of this runs on our site.
2. The bundle is uploaded to an organization with **one API call**. The site creates the problem, its test data and its
   (hidden) editorial.
3. The model solution is submitted through the API and the verdict is fetched until it is final. This checks limits
   on the real judges.
4. A contest is created in the organization (or an existing one is extended) with the new problems, and assigned to
   the whole organization or to listed students. This is how "teaching material" is organized: problems grouped into
   contests and assigned.

Everything the API creates is **hidden**. The setter reviews it on the site and publishes it by hand.

### 1.2. Out of scope (do not do in v1)

- An MCP server. The REST endpoints and service layer are designed so an MCP layer can be added later as a thin wrapper.
- Problems outside an organization (site-wide problem creation).
- Custom checkers (`bridged`; planned for v2), custom graders, interactive / signature / output-only problems, server-side generators.
- Polygon packages through the API (the existing web import and `import_polygon_package` command stay as they are).
- Making problems or editorials public. It stays manual. (Publishing a **contest** is in scope: D5.)
- Field-by-field problem editing through the API (re-import with `update=true` instead).
- Course structure (lessons, ordering, progress). Contests are the grouping unit.
- Fixing `add_admin_to_group` when its group is missing (Q6).
- Translations (`locale/`): wrap new strings in `_()` but do not run `makemessages`.

## 2. Decisions

| # | Decision |
|---|---|
| D1 | REST API under `/api/v1/`, JSON in and out (multipart only for the bundle upload). Authentication is the existing `Authorization: Bearer <token>` handled by `APIMiddleware`. `/api/v1/` endpoints reject requests without a token (no session auth, so no CSRF handling). |
| D2 | **Tokens are for site admins only.** A user may generate and use a token only if `user.is_superuser`. Organization admins who are not superusers, students and every other user never get one. Checked in `generate_api_token` (403 otherwise) **and** in `APIMiddleware` on every request (401 otherwise), so removing someone's superuser status disables their token at once. Before this change the profile page had no token button (its markup was removed in `eb7621f3`; its JavaScript and the `api/token/generate/` route were not), yet any logged-in user could get a token by posting to that route: this check closes that. The button is restored on the profile page for superusers only; the `generate_api_token` management command stays. Removing one's own token stays open to everyone. No shared or public key; every call acts as one named user. Tokens have no scopes: a token has the full rights of its user, as today. **No database migration.** |
| D3 | **Service layer.** The bodies of the web views that create problems, save test data, create/edit contests and create submissions move into `judge/services/`. The web views call those functions; their behaviour stays identical. The API views are thin: parse input → call service → serialize. |
| D4 | v1 is **organization-only**: problem and contest creation endpoints live under `/api/v1/orgs/<slug>/`. They still run the same permission checks as the web pages (admin of that organization or `judge.edit_all_organization`, plus `judge.create_organization_problem` / `judge.create_private_contest`), which superusers always pass. |
| D5 | **Created hidden; contests can be published.** Problems are created `is_organization_private=True`, `is_public=False`; editorials `Solution.is_public=False`; contests `is_visible=False`. `PATCH /api/v1/contests/<key>` with `is_visible: true` publishes a contest, as the site's contest form already allows anyone who can edit it. Once published and started, organization members can join at once (§3.3) and open the hidden problems while they are in the contest. After the contest ends, students practise through **virtual participation** (allowed unless the contest sets `disallow_virtual`, default `False`; the API never sets it), which opens the hidden problems the same way. The API never makes problems or editorials public in v1. |
| D6 | **No silent overwrite.** Import fails with 409 if the problem code exists, unless `update=true` is passed **and** the user can edit that problem (`Problem.is_editable_by`). Update replaces statement, limits, test data, cases and editorial; it keeps submissions. |
| D7 | Validation reuses the existing forms and limits: `ProblemEditForm(org_pk=…, user=…)` for problem fields (code prefix, time-limit cap `VNOJ_PROBLEM_TIMELIMIT_LIMIT`), the test-case hard limit `VNOJ_TESTCASE_HARD_LIMIT` unless `judge.create_mass_testcases`, the organization problem and storage quotas, `ContestForm(org_pk=…, user=…)` and `ProposeContestProblemFormSet` for contests. Superusers hold every permission, so the time-limit cap and the test-case limit do not stop API users; the quotas do when `VNOJ_QUOTA_ENFORCEMENT_ENABLED` is on. |
| D8 | `dry_run=true` on import and contest creation runs every check (bundle, forms, quotas, limits) and returns before anything is written, so no rows or files are created. The response is `200` with `dry_run: true` (and `url: null` on import). |
| D9 | The verification submit runs the site's checks (`check_submission_allowed`, shared with `ProblemSubmitMixin.handle_submission_post`): allowed languages, problem bans, the pending-submission limit `DMOJ_SUBMISSION_LIMIT` and organization credit. As on the site, superusers are exempt from the pending limit and from bans. API submissions never count in a contest, so contest submission limits do not apply. Only languages with a judge online are accepted. Remote-judge problems are rejected. If organization credit limitation is on, verification submissions cost credit like any other. |
| D10 | Contest assignment: organization contests are already `is_organization_private` (only members see them). Optional `private_contestants` (usernames) narrows it further, as on the web form. |
| D11 | Bundle size is capped by a new setting `VNOJ_API_BUNDLE_MAX_SIZE` (default 64 MB). |

## 3. Facts the implementer needs (verified 2026-12-13, base commit `5b19f77b`)

### 3.1. Code moved into the service layer

Line numbers are at the base commit.

| Before | What it does | Service function |
|---|---|---|
| `ProblemCreateOrganization.form_valid` (`judge/views/organization.py:979`) | Quota check; `form.save()`; add author; set allowed languages to `Language.objects.filter(include_in_problem=True)`; org private; `date`; statement file; revision; `on_new_problem.delay(code)` | `services/problems.py: create_org_problem(user, organization, form, statement_file=None)` |
| `ProblemDataView.check_valid` + `post` (`judge/views/problem_data.py:283`, `:312`) | Test-case hard limit; org storage quota; `ProblemDataCompiler.generate(problem, data, cases, valid_files)`. Saving `ProblemData` and the case rows stays in the view. | `services/problems.py: check_problem_data_limits(user, problem, case_count)`, `compile_problem_data(problem, data, files)` |
| `CreateContest.post` / `ContestCreateOrganization.save_contest_form` (`judge/views/contests.py:1462`, `judge/views/organization.py:1037`) | `ContestForm` + `ProposeContestProblemFormSet`; add author; org private; revision; `on_new_contest.delay(key)` | `services/contests.py: create_contest(user, form, problem_formset, organization=None)` |
| `EditContest.post` (`judge/views/contests.py:1526`) | Same form + formset, delete removed problems | `services/contests.py: update_contest(user, contest, form, problem_formset)` |
| `ProblemSubmitMixin.handle_submission_post` (`judge/views/problem.py:350`) | Pending limit, allowed language, ban, contest submission limit, organization credit; save the submission, its source and the contest submission; `judge()` | `services/submissions.py: check_submission_allowed(user, problem, language, contest_problem=None, remaining_submission_count=None)`, `create_submission(profile, submission, source, contest_problem=None, judge_id=None, source_url='')` |
| (new) | Bundle import: checks, create or update the problem, tags, hidden editorial, test data, case rows, `init.yml` | `services/bundles.py: import_problem_bundle(user, organization, bundle, update=False, dry_run=False)` |

Bug fixed while moving: `CreateContest.post` built `ContestForm(request.POST or None)` without `user=`, so
`ContestForm.clean` (`judge/forms.py:865`) never saw `judge.long_contest_duration` on create. It now uses `get_form()`,
which passes `user`, and `org_pk` for organization contests, so the contest key prefix is also checked on create.

### 3.2. Models and limits

- `ProblemData` (`judge/models/problem_data.py:55`): `zipfile`, `checker` (choices `CHECKERS`: `standard`, `floats`,
  `floatsabs`, `floatsrel`, `identical`, `linecount`; `bridged` is out of scope), `checker_args`, `output_limit`,
  `output_prefix`, `zipfile_size`.
- `ProblemTestCase` (`judge/models/problem_data.py:143`): `order`, `type` (`C` case, `S` batch start, `E` batch end),
  `input_file`, `output_file`, `points`, `is_pretest`.
- `Solution` (`judge/models/problem.py:737`): editorial, `is_public`, `publish_on`.
- `OrganizationProblemTag` (`judge/models/problem.py:63`): `(organization, name)` unique.
- `ContestProblem` fields used by the web form: `problem`, `points`, `order`, `max_submissions`.
- Settings: `VNOJ_TESTCASE_HARD_LIMIT = 100`, `VNOJ_PROBLEM_TIMELIMIT_LIMIT = 5`, `VNOJ_CONTEST_DURATION_LIMIT = 14`,
  `VNOJ_QUOTA_ENFORCEMENT_ENABLED`, `MAX_CONTEST_PROBLEMS_COUNT`.
- The organization prefix for problem codes and contest keys is the organization slug, lowercased, alphanumerics only,
  plus `_`. Both forms already check it when given `org_pk`.

### 3.3. End-to-end flow (checked in the code)

1. **Create a problem in an organization.** Needs admin of that organization (or `judge.edit_all_organization`) plus
   `judge.create_organization_problem`. Saving test data needs `Problem.is_editable_by`: `judge.edit_own_problem` and
   author or curator. `ProblemEditForm` enforces the code prefix.
2. **Add the problems to a contest.** `ProposeContestProblemForm` offers `Problem.get_visible_problems(user)`, which
   includes hidden problems the user authors, curates or tests. Editing a contest needs `Contest.is_editable_by`:
   `judge.edit_own_contest` and author or curator. At most `MAX_CONTEST_PROBLEMS_COUNT` problems.
3. **Publish; students join at once.** With `is_visible=True` and `is_organization_private=True`,
   `Contest.access_check` admits members of the contest's organization (and, when `is_private=True`, only those also in
   `private_contestants`). `ContestJoin.join_contest` then needs `start_time <= now`, the user not banned, the access
   code if set, and registration only if a registration window is set. While a student is in the contest,
   `Problem.is_accessible_by` opens every contest problem even though it is hidden; after they leave or the contest
   ends, hidden problems close again.

Prerequisites outside the API: students must already be **members** of the organization. API users are superusers
(D2), so they pass every permission check above.

## 4. Bundle format v1

A zip file whose root contains `problem.yml`:

```yaml
format: 1
code: myorg_sum2           # must start with the organization prefix
name: Sum of two numbers
time_limit: 1.0            # seconds
memory_limit: 262144       # KB
points: 1
partial: true
checker: standard          # one of the built-in CHECKERS
checker_args: {}           # optional, e.g. {precision: 6} for floats
statement: statement.md    # site Markdown with LaTeX
editorial: editorial.md    # optional; saved hidden
tags: [loops, math]        # OrganizationProblemTag names; missing ones are created
tests:                     # order = order in this list
  - {in: tests/01.in, out: tests/01.out, points: 0, pretest: true}
  - batch: {points: 40}
    cases:
      - {in: tests/02.in, out: tests/02.out}
      - {in: tests/03.in, out: tests/03.out}
  - {in: tests/04.in, out: tests/04.out, points: 60}
solutions:                 # optional; not stored, returned for the client's convenience
  main: {file: solutions/main.cpp, language: CPP17}
```

Rules:
- Every `in`/`out` file must exist in the zip; no other files are required. Paths must be relative, no `..`.
- The test files are repacked into the stored `ProblemData.zipfile` (only the files listed in `tests`), so generator
  sources and solutions are never stored.
- `points` is required per case outside a batch, and per batch; cases inside a batch have no points.
- Unknown keys are an error (catches typos).

## 5. API

All responses: `{"api_version": "1.0", "data": …}` or `{"api_version": "1.0", "error": {"code": …, "message": …,
"fields": {…}}}`. Field errors are the form errors, keyed by field name or bundle path.

| Method, path | Body | Result |
|---|---|---|
| `GET /api/v1/me` | — | username, organizations (slug, prefix, quotas) |
| `POST /api/v1/orgs/<slug>/problems/import` | multipart: `bundle`, `dry_run`, `update` | 201 created, 200 dry run or update: `{code, url, created, dry_run, cases, warnings, solutions}`; 400 errors; 403; 409 code exists |
| `GET /api/v1/problems/<code>` | — | name, limits, languages with a judge online, case count; only if visible to the user |
| `POST /api/v1/problems/<code>/submissions` | `{language, source}` | 201 `{id, url}` |
| `GET /api/v1/submissions/<id>` | — | status, result, points, time, memory, per-case results; only if `can_see_detail` |
| `POST /api/v1/orgs/<slug>/contests` | `{key, name, start_time, end_time, format_name, description, is_private, private_contestants: [usernames], problems: [{code, points, order, max_submissions}], dry_run}` | 201 the contest (as `GET`); 200 `{key, dry_run}` on a dry run |
| `GET /api/v1/contests/<key>` | — | fields above plus problem list; only if the user can edit it |
| `PATCH /api/v1/contests/<key>` | `{add_problems: […], remove_problems: [codes], private_contestants, start_time, end_time, name, description, is_visible, is_private}` | 200 updated contest; 409 `contest_started` when removing after the start |

## 6. Tasks

| Task | Files | Content |
|---|---|---|
| T1 | `judge/services/{__init__,problems,contests,submissions}.py`, the views in §3.1 | Move the logic; views call the services; fix the `CreateContest` `user=` bug. No behaviour change otherwise. |
| T2 | `judge/middleware.py`, `judge/views/user.py`, `templates/user/edit-profile.html` | Eligibility check (D2) in token generation and in `APIMiddleware`; restore the token button markup for eligible users only. No model change, no migration. |
| T3 | `judge/utils/problem_bundle.py` | Parse and validate `problem.yml` + zip (§4) into plain data for the services; repack test files. |
| T4 | `judge/views/api/api_v1.py`, `dmoj/urls.py`, `dmoj/settings.py` | Endpoints of §5, response envelope, `VNOJ_API_BUNDLE_MAX_SIZE`. |
| T5 | `judge/tests/test_api_v1.py`, `judge/tests/test_api_token.py`, `judge/utils/tests/test_problem_bundle.py` | Tests (§7). |
| T6 | `.claude/skills/oj-problem/SKILL.md` | The client-side skill: sketch → files → local stress test → bundle → `dry_run` → import → submit `main` and wait for AC → create/extend the contest → publish it when the teacher says so. Uses `curl` only. |
| T7 | `docs/api_v1.md` | Endpoint reference and bundle format for users. |

## 7. Tests

- Services: web views behave as before (existing tests pass), plus the long-contest create fix.
- Tokens (D2): a normal user and an organization admin who is not a superuser both get 403 when generating and nothing
  is stored; a superuser can generate; a token whose user lost superuser status → 401 on every path; removing a token
  works for anyone; no token on `/api/v1/` → 401; session-only request to `/api/v1/` → 401.
- Bundle: missing file, `..` path, unknown key, batch without points, over the case limit, over the size cap.
- Import: wrong organization prefix, missing rights, quota exceeded, code exists (409), `update=true` without edit
  rights (403), `dry_run` leaves no rows and no files, created problem is hidden and has an organization, tags created.
- Submit: remote problem rejected, language not allowed, pending limit, invisible problem → 404.
- Contest: key prefix, duration limit with and without `judge.long_contest_duration`, problem not visible to the user,
  contest hidden, `PATCH` adds and removes problems, `remove_problems` refused once the contest has started.
- End to end (§3.3): import a problem, create a contest with it starting now, `PATCH` `is_visible: true`; a member
  joins, opens and submits to the hidden problem; a non-member gets 404 on the contest; after leaving, the member can
  no longer open the hidden problem.

Planned above but not covered by the tests on the branch: the long-contest create fix; an organization admin who is
not a superuser (only a plain user is tested); import over the case limit, with the quota exceeded, or `update=true`
without edit rights; submit to a remote problem, a disallowed language, over the pending limit, or to a problem the
user cannot see (only a missing problem is tested); the contest duration limit; a problem the user cannot see in a
contest; submitting to the hidden problem while in the contest; a non-member opening the contest page (checked only
through `Contest.is_accessible_by`). Real judging is not tested: `Submission.judge` is mocked.

## 8. Questions

- **Q1.** Decided: tokens are for superusers only, with no scopes and no migration (D2); existing tokens of everyone
  else stop working.
- **Q2.** Decided: the skill lives in this repo, `.claude/skills/oj-problem/`.
- **Q3.** Decided: custom checkers (testlib `checker.cpp`, `bridged`) are deferred to v2.
- **Q4.** Decided: on a contest that has started, `PATCH` may add problems but not remove them.
- **Q5.** Decided: practice after a contest is virtual participation (D5); the API does not make problems public.
- **Q6.** Deferred: the site's create/edit organization pages call `add_admin_to_group`, which raises
  `Group.DoesNotExist` when the `GROUP_PERMISSION_FOR_ORG_ADMIN` group is missing. Not fixed in this plan.
- **Q7.** Open (team decision): build this API, or only post to the existing web forms for now.
