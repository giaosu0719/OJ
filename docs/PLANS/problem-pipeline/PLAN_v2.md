# PLAN_v2 — Problem pipeline: remote problems, custom checkers, interactive problems, organization members, fixes

Date drafted: 2026-12-13. Status: **implemented on branch `problem-pipeline-v2`; validated in [VALIDATION_PLAN_v2](VALIDATION_PLAN_v2.md)**. Builds on
[PLAN_v1](PLAN_v1.md) (bundle import, verification submit, organization contests). No database migration.

## 1. Purpose and scope

### 1.1. What v2 adds

1. **Remote problems through the API.** A bundle can describe a problem judged on Codeforces, AtCoder or VNOJ
   (the remote-judge feature, [remote-judge PLAN_v1](../remote-judge/PLAN_v1.md)). Today only Django admin can set
   `remote_judge` / `remote_code`, so a setter who wants to reuse an existing remote problem in a contest has to leave
   the pipeline.
2. **Custom checkers** (`bridged`: testlib and the other checker types the web data page offers) and **interactive
   problems** (testlib interactor) in the bundle.
3. **Adding members to an organization** from the site (organization admins) and from the API. Today the only way to
   put a student into a private organization is a join request, or adding them as an organization admin in Django
   admin (the `organization_admin_update` signal makes admins members) and then removing the admin status.
4. **Bug fixes**: creating or editing an organization on the site crashes; organizations created on the site get no
   admin; `PATCH` blocked by some reverse proxies; v1 tests that were planned but not written.
5. **Default values when creating a problem** — points, problem type, problem group, time limit and memory limit are
   prefilled on the Django admin add page and on the site's create pages (site-wide and organization), and are optional
   in a format-2 bundle.

### 1.2. Out of scope

- An MCP server (still deferred; the service layer stays the seam).
- Signature (IOI function) graders, output-only problems, custom graders other than the testlib interactor, server-side
  generators.
- Importing statements from remote sites: the setter writes the statement, as in admin today.
- Creating user accounts for students (Q1).
- Making problems or editorials public through the API (unchanged from v1 D5).
- A judge in CI. A local judge (judge-tier1 built from judge-server source) is run to validate v2 (T10); after that, checkers and
  interactors are verified per problem by the verification submit on real judges (§8.1).

## 2. Decisions

| # | Decision |
|---|---|
| E1 | **One bundle format, version 2.** `format: 2` adds the keys of §4; `format: 1` bundles keep working unchanged and keep rejecting the new keys. One import endpoint for all kinds of problem. |
| E2 | **Problem kind is fixed by the bundle**: *local* (tests, optional custom checker), *interactive* (tests + interactor) or *remote* (no tests). `update=true` may not change a problem's kind between local/interactive and remote: 409 `kind_mismatch`. Switching between local and interactive is allowed (both replace the test data). |
| E3 | **Remote problems**: the code is validated with `get_remote_judge(key).parse_code`, as `ProblemForm.clean` does in admin. No `ProblemData`, no test cases, no checker. Allowed languages are set as for any organization problem (they are ignored for remote problems). A paused judge (`REMOTE_JUDGE_PAUSED`) is a warning, not an error. The verification submit keeps rejecting remote problems (v1 D9). |
| E4 | **Custom checker** mirrors the web data form exactly: `ProblemData.checker = 'bridged'`, the file stored in `ProblemData.custom_checker`, `checker_args` = `{"files": <file name>, "lang": <CPP20 / PAS / JAVA8 by extension>, "type": <one of CUSTOM_CHECKERS>}` plus `treat_checker_points_as_percentage` for testlib. Extensions `cpp`, `pas`, `java`, as the model validator allows. Per-case checkers are not supported. |
| E5 | **Interactive** mirrors the web data form: `ProblemData.grader = 'interactive'`, interactor in `ProblemData.custom_grader` (`.cpp` only, testlib, compiled as CPP20 by `ProblemDataCompiler`). Every case still needs `in` and `out` (the answer file is passed to the interactor). A bundle may not have both `interactive` and a non-default `checker`: the interactor gives the verdict. |
| E5b | A built-in checker without arguments is stored with `checker_args = ''`, as the web data page does, so `init.yml` gets `checker: standard`. With `{name: standard, args: {}}` the judge runs that checker after an accepting interactor and turns AC into WA (found by T10, see VALIDATION_PLAN_v2 §3). |
| E6 | Checker and interactor files are stored next to the test zip and count towards the organization storage quota (`ProblemData.update_zipfile_size` already sums every file field). On `update=true`, a bundle without a custom checker / interactor clears the old file fields (django-cleanup removes the files). |
| E7 | **Expected verdicts for extra solutions.** `solutions` entries may carry `expect` (default `AC` for `main`, no default for others). The API still only returns solutions; the skill submits each one with `expect` and compares the final result, so a wrong solution checks that the custom checker or interactor rejects it. |
| E8 | **Adding members** is a service, `judge/services/organizations.py: add_members(organization, usernames, dry_run=False)`, used by a new site form and a new API endpoint; the callers check permission (`can_manage_members`, or `AdminOrganizationMixin` on the site). Allowed for whoever can edit the organization (`Organization.is_admin(profile)` or `judge.edit_all_organization`), so organization admins who are not superusers can use the site form. It adds existing accounts only, respects `Organization.slots` (all or nothing, like the request approval page) and, for open organizations, `DMOJ_USER_MAX_ORGANIZATION_COUNT` (per user, those users are skipped and reported). Users already in the organization are reported, not an error. |
| E9 | **Removing members** on the site stays the existing kick button. The API removes through `POST /api/v1/orgs/<slug>/members/remove` (a POST, not `DELETE`, for the same proxy reason as E12); admins are never removed, as with the kick. |
| E10 | **`add_admin_to_group` never crashes.** When `GROUP_PERMISSION_FOR_ORG_ADMIN` is missing it logs a warning and skips the group; it does not create the group (creating it empty would hide the misconfiguration and grant nothing). It moves to `judge/services/organizations.py`. |
| E11 | **The creator of an organization is always one of its admins.** When `OrganizationForm` drops the `admins` field (user without `judge.organization_admin`), `CreateOrganization` adds the creator, as it did before `0990a317` removed `org.admins.add(...)`. |
| E12 | **POST aliases for the API's `PATCH`.** `POST /api/v1/contests/<key>/update` does exactly what `PATCH /api/v1/contests/<key>` does. Some proxies and web application firewalls reject `PATCH`; the alias needs no change to them. `PATCH` stays. |
| E13 | **One source of problem defaults.** New settings `DMOJ_PROBLEM_DEFAULT_TIME_LIMIT = 1.0`, `DMOJ_PROBLEM_DEFAULT_MEMORY_LIMIT = 262144` (KB), `DMOJ_PROBLEM_DEFAULT_POINTS = 0`, `DMOJ_PROBLEM_DEFAULT_PARTIAL = False`, `DMOJ_PROBLEM_DEFAULT_GROUP = 'Uncategorized'`, `DMOJ_PROBLEM_DEFAULT_TYPE = 'uncategorized'` (group and type by `name`; when missing, the one with the lowest id; when the table is empty, no initial value instead of a crash). One helper, `judge/utils/problem_defaults.py: problem_initial()`, returns the initial dict; `ProblemCreate.get_initial`, `ProblemAdmin.get_changeform_initial_data` and the bundle importer use it. The defaults are **form initial values**, not model `default=`, so no migration; the fields stay required, they are just filled in. Editing an existing problem is unaffected. Points default to 0 (allowed: `DMOJ_PROBLEM_MIN_PROBLEM_POINTS = 0`): a problem gives no site points until someone sets them, and contests set their own points per problem. The site create page today prefills `partial = True`; that becomes `False`. |
| E14 | In a format-2 bundle, `time_limit`, `memory_limit`, `points` and `partial` are optional and fall back to the E13 defaults (`format: 1` keeps requiring them). |
| E15 | On the Django admin **add** page, allowed languages are also preselected with `Language.objects.filter(include_in_problem=True)`, as the site's create pages already do; a problem added in admin with no language cannot be submitted to. |

## 3. Facts the implementer needs (verified 2026-12-13, base commit `06bad158`)

### 3.1. Organization create / edit

- `CreateOrganization.form_valid` (`judge/views/organization.py:466`) saves with `commit=False`, sets `short_name`
  and `free_credit`, then calls `add_admin_to_group(form)` (`judge/utils/organization.py:58`), which calls
  `form.save()` again and then `Group.objects.get(name=settings.GROUP_PERMISSION_FOR_ORG_ADMIN)`. When the group does
  not exist this raises `Group.DoesNotExist` inside `revisions.create_revision(atomic=True)`: the organization is rolled
  back and the user gets a 500. `EditOrganization.form_valid` (`:516`) calls the same function: editing crashes too.
- `OrganizationForm.__init__` (`judge/forms.py:509`) removes `admins`, `paid_credit` and `monthly_free_credit_limit`
  unless the user has `judge.organization_admin`. Then nobody is added as admin: the creator cannot open the edit page
  of the organization they just created. Commit `0990a317` replaced `org.admins.add(self.request.user.profile)` with
  the admins field and did not handle the case where the field is hidden.
- With `DEBUG = False` and no `LOGGING` in `dmoj/settings.py`, Django sends `django.request` errors only to
  `mail_admins`; with `ADMINS` empty a 500 leaves no traceback anywhere. The "segmentation fault" seen when creating an
  organization has not been reproduced: first reproduce with T1 in place and logging on (T8), and only then look
  further (uwsgi workers killed by a signal show `DAMN ! worker N (pid: …) died, killed by signal 11` in the uwsgi log).

### 3.2. Membership

- Members are `Profile.organizations` (`judge/models/profile.py:381`, `SortedManyToManyField`, reverse
  `Organization.members`).
- `JoinOrganization.handle` (`judge/views/organization.py:279`) checks `is_open` and
  `DMOJ_USER_MAX_ORGANIZATION_COUNT` (open organizations only).
- `OrganizationRequestView.post` (`:404`) checks `slots` for the whole batch before approving.
- `KickUserWidgetView` (`:628`) refuses to remove admins.
- `organization_admin_update` (`judge/signals.py:151`) adds new admins to the members.
- The users page is `OrganizationUsers` (`:222`, `templates/organization/users.html`, `users-table.html`); it already
  shows the kick button to admins via `kick_url`.

### 3.3. Checkers and graders

- `ProblemData` (`judge/models/problem_data.py:55`): `checker` (choices include `bridged`), `custom_checker`
  (`cpp`/`pas`/`java`), `checker_args` (JSON text), `grader` (`standard`, `interactive`, `signature`, `output_only`),
  `custom_grader` (`cpp`), `custom_header`, `grader_args`. `CUSTOM_CHECKERS`: `themis`, `testlib`, `cms`, `coci`,
  `peg`, `default`.
- `ProblemDataCompiler.make_init` (`judge/utils/problem_data.py:88`): `make_checker` (`:106`) requires `checker_args`
  for `bridged` and returns `{name: bridged, args: …}`; `make_grader` (`:138`) writes
  `interactive: {files, type: testlib, lang: CPP20}` from `custom_grader`.
- The web data page builds the custom checker arguments in JavaScript (`templates/problem/data.html:119-145`): `files`
  = file name, `lang` = extension upper-cased with `CPP` → `CPP20` and `JAVA` → `JAVA8`, `type` = the selected checker
  type, plus `treat_checker_points_as_percentage` for testlib. The bundle importer builds the same object in Python.
- v1 bundle code: `judge/utils/problem_bundle.py` (`CHECKERS` excludes `bridged`; `TOP_LEVEL_KEYS`), importer
  `judge/services/bundles.py: import_problem_bundle`.

### 3.4. Remote problems

- `Problem.remote_judge` (choices `REMOTE_JUDGE_CHOICES`: `codeforces`, `atcoder`, `vnoj`) and `Problem.remote_code`
  (`judge/models/problem.py:270`). `Problem.is_remote`. Code normalisation: `RemoteJudge.parse_code`
  (`judge/remote_judge/base.py:63`); admin validation: `ProblemForm.clean` (`judge/admin/problem.py:49`).
- `ProblemEditForm` (the organization problem form) does not expose these fields, so the importer sets them on the
  instance after the form is valid.
- The problem page shows the remote submit button and handles paused judges (`judge/views/problem.py:466`, `:873`).

### 3.5. Problem defaults today

- `ProblemCreate.get_initial` (`judge/views/problem.py:1012`, also used by `ProblemCreateOrganization`) already sets
  `memory_limit = 262144`, `partial = True`, `group` (`Uncategorized`, else the first by id) and `types`
  (`uncategorized`, else the first by id). It sets **no time limit and no points**, and crashes with `AttributeError`
  when there is no `ProblemGroup` or `ProblemType` at all (`.first().pk` on `None`).
- `ProblemEditForm` with `org_pk` hides `group` (`HiddenInput`, so the initial value is what gets saved) and drops
  `types`.
- `ProblemAdmin` (`judge/admin/problem.py`) has no `get_changeform_initial_data`: every field of the add page starts
  empty, and `types` and `allowed_languages` are required many-to-many fields.
- The bundle importer has its own `_default_group` (`judge/services/bundles.py:57`); `judge/utils/codeforces_polygon.py:854`
  uses the first group by id. Both should use the helper (E13).
- Model validators bound the values: `DMOJ_PROBLEM_MIN/MAX_TIME_LIMIT`, `DMOJ_PROBLEM_MIN/MAX_MEMORY_LIMIT`,
  `DMOJ_PROBLEM_MIN_PROBLEM_POINTS`, and `VNOJ_PROBLEM_TIMELIMIT_LIMIT` on the site form. The defaults must be within
  them (checked by a test).

### 3.6. Judging in development

Since `15dc95b5` the bridge rejects judges whose handshake has protocol version 1
(`judge/bridge/judge_handler.py: on_handshake`) and routes work by the `storages` the judge announces. The judge side
of that change is VNOI judge-server `a4c2d4a0` (2026-09-09, "report supported storages instead of problem lists"), so a
judge image works only if it was built from judge-server source at or after that commit. Judge images built before
it (the 2024 `judge-tier2` / `judge-tiervnoj` images, for example) are rejected; that is why v1 was never judged locally.

A judge image is a runtimes base image plus judge-server fetched at build time: `.docker/tierN/Dockerfile` in
judge-server starts `FROM vnoj/runtimes-tierN`, downloads judge-server at `TAG` (default `master`), runs
`dmoj-autoconf`, and runs `.docker/download_testlib_and_precompile` (installs and precompiles VNOI's `testlib.h` and
`testlib_themis_cms.h`, which custom checkers and interactors need). `make judge-tier1` in `.docker/` builds it.
`vnoj/runtimes-tier1` is the smallest base (about 0.4 GB compressed; tier2 about 2.8 GB, tier3 about 4.6 GB); tier1
already has C, C++ up to C++23, Java 8, Python 2 and 3, PyPy 3 and Pascal. The judge config must set
`judge_version: 2` (the default is 1, which the bridge rejects) and list its storages, e.g.
`problem_storage_globs: [{id: local, glob: /problems/*}]` for the site's default `local` storage. In Docker, an
unreadable config file is ignored silently and the judge then exits with "no problems available to grade". The unit tests mock `Submission.judge` and stay that way; real judging is a separate,
manual step (§8.1).

## 4. Bundle format v2

```yaml
format: 2
code: myorg_guess
name: Guess the number
time_limit: 1.0                   # optional in format 2 (E14), like memory_limit, points and partial
partial: false
statement: statement.md
editorial: editorial.md          # optional
tags: [interactive, binary-search]

# Exactly one of: (a) tests, (b) tests + interactive, (c) remote.

checker:                          # optional; a built-in name (string, as in v1) or a custom checker (mapping)
  type: testlib                   # one of CUSTOM_CHECKERS
  file: checker.cpp               # .cpp, .pas or .java
  points_as_percentage: false     # testlib only

interactive:                      # optional; excludes a custom checker
  file: interactor.cpp            # testlib interactor, .cpp

tests:                            # as in v1; every case needs in and out
  - {in: tests/01.in, out: tests/01.out, points: 1}

remote:                           # instead of tests / checker / interactive / solutions
  judge: codeforces               # codeforces, atcoder or vnoj
  code: 1234A                     # validated and normalised by the remote judge

solutions:
  main: {file: solutions/main.cpp, language: CPP17}             # expect defaults to AC
  wrong: {file: solutions/wrong.cpp, language: CPP17, expect: WA}
```

Rules added to v1's:
- `checker` as a string: v1 built-ins only (`bridged` is not a valid string). As a mapping: `type` and `file` required.
- `checker_args` is only allowed with a built-in checker (as in v1).
- `interactive` and a mapping `checker` together: error. `interactive` with a built-in `checker` other than
  `standard`: error.
- `remote` excludes `tests`, `checker`, `checker_args`, `interactive` and `solutions`. Its `time_limit` and
  `memory_limit` should copy the remote limits (they are shown on the problem page); the defaults apply if omitted.
- Checker and interactor files must exist in the zip, follow the same path rules as tests, and are not repacked into
  the test zip.
- `expect` is one of the site's result codes (`AC`, `WA`, `TLE`, `MLE`, `RTE`, `CE`, …).

The import response gains `kind` (`local`, `interactive`, `remote`) and, for remote problems, `remote_url` (the
remote problem page).

## 5. API changes

| Method, path | Body | Result |
|---|---|---|
| `POST /api/v1/orgs/<slug>/problems/import` | as v1 | v1 result plus `kind`, `remote_url`; 409 `kind_mismatch` (E2) |
| `GET /api/v1/problems/<code>` | — | v1 fields plus `kind`, `remote_judge`, `remote_code`, `checker` (built-in name or `{type, file}`), `interactive` |
| `POST /api/v1/contests/<key>/update` | as `PATCH` | as `PATCH` (E12) |
| `GET /api/v1/orgs/<slug>/members` | — | `[{username, is_admin}]`, members of the organization |
| `POST /api/v1/orgs/<slug>/members` | `{usernames: [...], dry_run}` | 200 `{added, already_members, not_found, over_org_limit}`; 400 `slots_exceeded` (nothing added) |
| `POST /api/v1/orgs/<slug>/members/remove` | `{usernames: [...]}` | 200 `{removed, not_members, admins}` (admins are never removed) |

`api_version` becomes `1.1` (additions only; v1 clients keep working).

## 6. Organization members on the site

- On the organization users page, admins see an **Add members** box: a textarea of usernames (separated by spaces,
  commas or new lines) and a submit button. New view `OrganizationAddMembers` (`AdminOrganizationMixin`, POST only,
  URL `organization/<slug>/members/add`), calls `add_members`, shows the result with `messages` (added / already members
  / not found / skipped because of the open-organization limit) and redirects back to the users page.
- Nothing changes for join requests or the kick button.

## 7. Tasks

| Task | Files | Content |
|---|---|---|
| T1 | `judge/services/organizations.py`, `judge/utils/organization.py`, `judge/views/organization.py` | Move `add_admin_to_group` into the service; no crash when the group is missing (E10); creator becomes admin when the field is hidden (E11). |
| T2 | `judge/services/organizations.py`, `judge/views/organization.py`, `dmoj/urls.py`, `templates/organization/users.html` | `add_members`, `remove_members`; the site form (§6). |
| T3 | `judge/utils/problem_bundle.py` | Format 2: `checker` mapping, `interactive`, `remote`, `expect`; keep format 1 behaviour. |
| T4 | `judge/services/bundles.py` | Import of the three kinds; custom checker / interactor files and `checker_args`; clearing old files on update; `kind_mismatch`; remote fields. |
| T5 | `judge/views/api/api_v1.py`, `dmoj/urls.py` | §5 endpoints, POST alias, new fields, `api_version` 1.1. |
| T6 | `judge/tests/test_api_v1.py`, `judge/utils/tests/test_problem_bundle.py`, `judge/tests/test_organization.py` | Tests (§8), including the v1 gaps. |
| T7 | `.claude/skills/oj-problem/SKILL.md`, `docs/api_v1.md` | Skill: remote problems (statement + `remote`), custom checker and interactor workflow (local testlib build, a small local interaction runner for interactors), submitting `expect` solutions, member management, POST alias for contest updates. Reference: format 2 and the new endpoints. |
| T8 | `docs/` deployment notes | Document that a deployment must log `django.request` errors (a `LOGGING` entry in local settings writing to stderr), otherwise 500s leave no trace. Then reproduce organization create/edit on the site; open a follow-up if anything still crashes after T1. |
| T9 | `dmoj/settings.py`, `judge/utils/problem_defaults.py`, `judge/views/problem.py`, `judge/admin/problem.py`, `judge/services/bundles.py`, `judge/utils/codeforces_polygon.py` | Problem defaults (E13–E15). |
| T10 | `docs/PLANS/problem-pipeline/VALIDATION_PLAN_v2.md` | Build a local `judge-tier1` from judge-server `master` (§3.6, §8.1 layer 3), judge the fixture bundles, record the verdicts. |

## 8. Tests

- **Organizations**: create on the site with the group missing → 302, organization exists, creator is admin; same for a
  user without `judge.organization_admin` (no `admins` field); edit with the group missing → 302; with the group
  present, admins are added to it.
- **Members**: add existing users; unknown usernames reported; already-members reported; `slots` exceeded → nothing
  added; open organization and a user at `DMOJ_USER_MAX_ORGANIZATION_COUNT` → skipped; a non-admin member gets 403 on
  the site form; `dry_run` adds nothing; remove refuses admins.
- **Bundle v2**: custom checker mapping valid and invalid (missing file, bad extension, unknown type); `interactive`
  with custom checker → error; `remote` with `tests` → error; unknown remote judge; bad remote code; `expect` invalid;
  every format-1 test still passes.
- **Import**: custom checker → `ProblemData.checker == 'bridged'`, file stored, `checker_args` equal to what the web
  page would build, `init.yml` has `checker: {name: bridged, args: …}`; interactive → `init.yml` has `interactive`;
  update from custom checker to built-in clears the file; remote → no `ProblemData`, `remote_code` normalised,
  `kind_mismatch` on update across kinds; storage quota counts checker files.
- **Defaults**: the site create page and the organization create page render with time limit, memory limit, points,
  partial, group (and type on the site page) filled in, and posting only code, name and statement creates the problem;
  the admin add page has the same initial values and the default languages; empty `ProblemGroup` / `ProblemType`
  tables → the page renders (no crash); the defaults pass the model validators; a format-2 bundle without limits and
  points imports with the defaults; a format-1 bundle without them is still rejected.
- **API**: `POST …/update` alias behaves like `PATCH`; `GET` problem shows the new fields; members endpoints.
- **Fixtures**: two small bundles kept in the repo under `judge/tests/fixtures/bundles/`: `checker/` (any correct
  answer accepted: e.g. "print any divisor of n", testlib checker, `main` AC and `wrong` WA) and `interactive/`
  ("guess the number", testlib interactor, `main` AC, `wrong` WA, `slow` that asks too many queries). The unit tests
  above import them; T10 judges them.
- **v1 gaps** (PLAN_v1 §7, last paragraph): the long-contest create fix; an organization admin who is not a superuser
  gets no token; import over the case limit, with the quota exceeded, `update=true` without edit rights; submit to a
  remote problem, a disallowed language, over the pending limit, an invisible problem; contest duration limit; a contest
  problem the user cannot see; submitting to a hidden problem while in the contest; a non-member opening the contest
  page.

### 8.1. How custom checkers and interactive problems are tested

Three layers, because the site cannot judge in CI (§3.6):

1. **Site, automated (T6, CI).** Everything up to the judge: bundle parsing, stored files, `checker_args` equal to
   what the web data page builds, and the generated `init.yml` (`checker: {name: bridged, args: {files, lang, type}}`,
   `interactive: {files, type: testlib, lang: CPP20}`). Also: the same problem set up through the web data page and
   through the importer produce the same `init.yml` (one test builds both). If the `init.yml` matches what the web page
   produces, the judge treats both the same, and the web page path is already used in production.
2. **Client, before upload (T7, the skill).** The setter's machine checks the checker and the interactor themselves:
   - Checker: compile `checker.cpp` with the same `testlib.h` the judge uses (the skill downloads a pinned version).
     For every test, run `main`, then `checker <in> <main output> <out>`: exit code 0 (`_ok`) everywhere. Run `wrong`:
     at least one non-zero exit (1 `_wa`, 2 `_pe`). Exit 3 (`_fail`) anywhere means the checker or the answer file is
     broken. Also check that the checker accepts the reference `out` itself (`checker <in> <out> <out>` → 0).
   - Interactor: a small runner script (Python, in the skill) starts the solution and `interactor <in> <tout> <out>`,
     connects the solution's stdout to the interactor's stdin and back, applies a time limit, and reads the
     interactor's exit code with the same meaning as above. `main` → 0 on every test, `wrong` → non-zero somewhere,
     `slow` → non-zero (query limit). A solution that hangs waiting for input must time out, not block the runner.
   - Stress: the generator produces many small tests; `main` must pass the checker / interactor on all of them.
3. **Real judges.**
   - **Once, while implementing (T10).** A local `judge-tier1` built from judge-server `master` (§3.6), with the site's
     problem data directory mounted as its storage, connected to a local bridge; the fixture bundles are imported
     through the API. First check the executors the judge reports in its handshake: C, C++ (including `CPP20`, which
     custom checkers and interactors are compiled with), Python 3 and Java are enough for this site; if one is
     missing from tier1, build tier2 instead. Submit every fixture solution
     and record the verdicts in `VALIDATION_PLAN_v2.md`: `main` AC, `wrong` WA, `slow` WA or TLE, a checker that does
     not compile → the submission shows an internal error, not AC.
   - **Every problem (E7, the skill).** After import, the skill submits `main` and every solution that has `expect`
     through the verification endpoint, waits for the final result, and stops if any result differs from `expect`.
     The problem stays hidden until this passes. This catches judge-side differences (compiler flags, `testlib.h`
     version, time limits on the real machines) that layer 2 cannot see.

## 9. Questions

- **Q1.** Decided: adding members adds existing accounts only; no bulk account creation.
- **Q2.** Decided: admins adding members to an open organization are bound by `DMOJ_USER_MAX_ORGANIZATION_COUNT`
  like users joining themselves (E8).
- **Q3.** Decided: a missing `Org Admin` group is skipped with a logged warning; no data migration (E10).
- **Q4.** Decided: the bundle accepts every `CUSTOM_CHECKERS` type, as the web data page does; the skill documents
  testlib only.
- **Q5.** Decided: member changes are not recorded in the request log in v2.
- **Q6.** Decided: default values (E13) are 1 s, 256 MB, 0 points, partial off, group `Uncategorized`, type
  `uncategorized`; each is a setting.
- **Q7.** Deferred: MCP wrapper over the services.
