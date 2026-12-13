# VALIDATION_PLAN_v2 — Problem pipeline v2

Verification of [PLAN_v2](PLAN_v2.md). Date: 2026-12-13, branch `problem-pipeline-v2`.

## 1. Automated tests and lint

- `python manage.py test judge urlshortener`: 576 tests, all pass (MySQL 8.0, Python 3.12, the CI settings).
- `flake8`: clean.

New test modules: `judge/tests/test_bundle_import_v2.py`, `test_bundle_fixtures.py`, `test_api_v1_v2.py`,
`test_organization_v2.py`, `test_problem_defaults.py`; format 2 cases in `judge/utils/tests/test_problem_bundle.py`;
the PLAN_v1 §7 gaps in `judge/tests/test_api_v1.py` and `test_api_token.py`.

Note on PLAN_v1 §7: a non-member opening an organization-private contest gets **403** (`PrivateContest`), not 404.
The test asserts 403, the site's existing behaviour.

## 2. Local checks of the fixture bundles (PLAN_v2 §8.1, layer 2)

`judge/tests/fixtures/bundles/checker` (any proper divisor, testlib checker) and `.../interactive` (guess the number,
testlib interactor, at most 25 queries), run with the skill's scripts and VNOI's `testlib.h`:

| Script, solution | Result |
|---|---|
| `check_checker.py`, `main` (prints the largest divisor; the answer files hold the smallest) | all accepted; reference accepted by the checker |
| `check_checker.py`, `wrong` | rejected on every case |
| `run_interactive.py`, `main` | accepted (7 and 19 queries) |
| `run_interactive.py`, `wrong` | rejected |
| `run_interactive.py`, `slow` | test 1 accepted, test 2 rejected (more than 25 queries) |
| `run_interactive.py`, a solution that never answers, 1 s limit | TLE on both tests, the script returns |

## 3. Real judge (PLAN_v2 §8.1, layer 3; T10)

Judge: `judge-tier1` built from VNOI judge-server `master` (`23759617`, 2026-10-10) on `vnoj/runtimes-tier1`, judge
config with `judge_version: 2` and `problem_storage_globs: [{id: local, glob: /problems/*}]`, connected to a local
bridge. Runtimes in the image include C, C++ (up to C++23), Java 8, Python 2 and 3, PyPy 3 and Pascal; `testlib.h` is
installed. The fixture bundles were imported through `POST /api/v1/orgs/<slug>/problems/import` and every solution
submitted through `POST /api/v1/problems/<code>/submissions`.

| Problem | Solution | Expected | Got | Cases |
|---|---|---|---|---|
| checker | `main` | AC | AC | AC, AC, AC |
| checker | `wrong` | WA | WA | WA, then short-circuited |
| interactive | `main` | AC | AC | AC, AC |
| interactive | `wrong` | WA | WA | WA ("contestant stopped after 1 queries") |
| interactive | `slow` | WA | WA | AC, WA ("more than 25 queries") |
| checker with a `checker.cpp` that does not compile | `main` | IE | IE | — |

### Bug found and fixed by this run

The first run gave **WA for the interactive `main`**. The importer stored `checker_args = '{}'` for a built-in checker
(v1 did the same), so `init.yml` had `checker: {name: standard, args: {}}`. The judge's interactive grader
(`dmoj/graders/bridged.py: check_result`) runs the checker after an accepting interactor whenever the checker is not
the plain string `standard`, and that checker compared the interactor's output with the answer file. The web data page
stores `''` instead. The importer now does the same (`init.yml` gets `checker: standard`), and
`test_bundle_fixtures.py` asserts it. Non-interactive problems were not affected.

## 4. Not verified here

- Judges other than tier1 (production images are built the same way from the same judge-server source).
- A real remote-judge submission (the remote-judge flow itself is validated in the remote-judge plan; v2 only creates
  the problems).
- The organization pages in a browser: covered by view tests (create, edit, add members, users page form), not
  clicked through.
