---
name: oj-problem
description: Use when a teacher gives a problem sketch or idea and wants it created on the OJ, with a statement, tests, a verified model solution, upload to an organization and optionally a contest. Drives the v1 problem API.
---

# Create an OJ problem from a sketch

The OJ API is documented in `docs/api_v1.md` in the repo. Read it before the first call. This skill covers the workflow. It does not repeat the endpoint details.

Rules for Claude in this skill:

- Read the token from the environment variable `OJ_TOKEN` and the base URL from `OJ_URL`. Never print, echo, log or store the token. Send it only as `-H "Authorization: Bearer $OJ_TOKEN"`.
- Never use `update=true` unless the teacher asked to replace that exact problem.
- Never publish (`"is_visible": true`) without explicit confirmation from the teacher in this conversation.
- Report each step's result briefly: what was done, and the key numbers or errors.
- Work in a folder the teacher names, outside the repo. Do not commit anything.

## 1. Confirm the setup

Ask for anything not given, and confirm it back:

- Organization slug (for `/api/v1/orgs/<slug>/...`).
- Kind of problem: **normal** (one correct output, built-in checker), **custom checker** (several correct outputs, a
  testlib checker decides), **interactive** (the program talks to an interactor) or **remote** (an existing
  Codeforces, AtCoder or VNOJ problem, judged there: see §9).
- Problem code. It must start with the organization prefix. Get the prefix from `curl -H "Authorization: Bearer $OJ_TOKEN" "$OJ_URL/api/v1/me"` (the `prefix` field of the organization).
- Limits: time limit (seconds), memory limit (KB). If the teacher gives none, leave them out of `problem.yml`: the
  site defaults apply (1 s, 256 MB, 0 points, partial off).
- Scoring: plain test cases with points, or subtask batches (points per batch, see `docs/api_v1.md`).
- Language for the model solution (e.g. `CPP17`). Check that it is in the problem's `languages` after import. `languages` lists only languages with a judge online; if it is empty, no judge is connected and submissions will be refused.
- Contest: create a new one (ask for key, name, start and end time with time zone) or add to an existing one (its key).

## 2. Write the files

In the working folder:

- `statement.md`: the statement in site Markdown with LaTeX. Inline math is `~...~` (e.g. `~1 \le n \le 10^{18}~`); display math is `$$...$$` on its own line. Never use single `$...$`: the site shows it as raw text. The same rule holds for `editorial.md` and contest descriptions. Sections: Input, Output, Constraints, Examples.
- `solutions/main.cpp`: the model solution.
- `solutions/brute.cpp`: a slow solution that is obviously correct.
- `gen.py`: a random generator. It takes a seed and a size argument.
- `validator.py`: checks that one input file meets the constraints. It exits non-zero on a bad input.
- `editorial.md` (optional): the editorial, saved hidden.
- Custom checker problems: `checker.cpp` (testlib, `registerTestlibCmd`; reads `inf`, `ouf`, `ans`; `quitf(_ok/_wa)`;
  `_fail` only when the answer file itself is wrong). Also `solutions/wrong.cpp`: a plausible wrong solution the
  checker must reject.
- Interactive problems: `interactor.cpp` (testlib, `registerInteraction`; reads the test from `inf` and the answer
  from `ans`, talks to the program through `ouf` and `cout` with `endl` after every line, enforces the query limit).
  The `.in` file holds what the interactor needs (e.g. the hidden value); the `.out` file is the answer it is checked
  against. Also `solutions/wrong.cpp` and, if there is a query limit, `solutions/slow.cpp` that goes over it.
  The statement must describe the protocol exactly, and say that the program must flush after every line.

## 3. Compile and test locally

1. Compile both C++ solutions with `-O2 -std=c++17`.
2. Run `validator.py` on every generated input.
3. Stress-test: generate many small random inputs with `gen.py`, run `main` and `brute` on each, and compare. Repeat until there are 0 mismatches over a large number of runs.
4. Generate the final tests into `tests/NN.in` and `tests/NN.out` (NN = 01, 02, ...). Use: a few small samples, edge cases, and max-size cases. Produce each `.out` with `main`. Validate every `.in`.
5. Custom checker or interactor: get `testlib.h` once (`curl -L https://raw.githubusercontent.com/VNOI-Admin/testlib/master/testlib.h -o <folder>/testlib/testlib.h`; the judges use VNOI's testlib), then run the skill's scripts from `.claude/skills/oj-problem/scripts/` (Python 3, `--help` for options):
   - `check_checker.py --checker checker.cpp --testlib <folder>/testlib --solution <main binary> --tests tests --expect ok`: every case accepted, and the checker accepts the reference answer itself. Then `--solution <wrong binary> --expect reject`: rejected somewhere. Also run it on the stress-test inputs.
   - `run_interactive.py --interactor interactor.cpp --testlib <folder>/testlib --solution <main binary> --tests tests --expect ok`, then `wrong` and `slow` with `--expect reject`.
   - Exit code 3 (`FAIL`) anywhere means the checker or interactor is wrong: fix it before going on.
6. Keep the total test-case rows at or below 100, the site's limit for setters (the API does not enforce it for superusers). A batch adds two marker rows, so count them.

## 4. Write `problem.yml` and zip the bundle

Write `problem.yml` in bundle format 2 from `docs/api_v1.md`. Include `solutions: {main: {file: solutions/main.cpp, language: CPP17}}`, plus every wrong solution with its expected verdict, e.g. `wrong: {file: solutions/wrong.cpp, language: CPP17, expect: WA}`.

- Custom checker: `checker: {type: testlib, file: checker.cpp}`.
- Interactive: `interactive: {file: interactor.cpp}` and no `checker` line.

Zip only what the bundle needs, with `problem.yml` at the zip root:

```bash
cd <folder> && zip -r problem.zip problem.yml statement.md editorial.md tests solutions
```

Leave out `editorial.md` if there is none. Add `checker.cpp` or `interactor.cpp` when the problem has one. Do not include `gen.py`, `validator.py` or `testlib/`.

## 5. Import

Dry run first. Fix every `fields` error in the response, then rebuild the zip and repeat:

```bash
curl -H "Authorization: Bearer $OJ_TOKEN" \
     -F bundle=@problem.zip -F dry_run=true \
     "$OJ_URL/api/v1/orgs/<slug>/problems/import"
```

Check `warnings` in the response and report them to the teacher. Then import for real with the same command and `-F dry_run=false`. If the response is `409 conflict`, the code already exists. Stop and ask the teacher whether to pick another code or to replace the existing problem. Only use `-F update=true` if they say to replace it.

## 6. Verify with the model solution

Submit `solutions/main.cpp`, then every solution that has an `expect` in the import response's `solutions`:

```bash
curl -H "Authorization: Bearer $OJ_TOKEN" -H 'Content-Type: application/json' \
     -d "$(jq -n --rawfile src solutions/main.cpp '{language: "CPP17", source: $src}')" \
     "$OJ_URL/api/v1/problems/<code>/submissions"
```

Take the `id` from the response. Poll `GET $OJ_URL/api/v1/submissions/<id>` every few seconds until `is_graded` is `true`.

`main` must be `AC` on every case, and every other solution must end with its `expect` verdict. A custom checker or interactor that does not compile on the judges shows as `IE` (internal error). If a result differs:

- Read `error`, the failing `cases`, and their time and memory.
- Decide if the cause is the limits (too tight), a judge difference, or a bug in `main.cpp`. Re-check the stress test if the solution changed.
- Fix the files, re-zip, and re-import with `update=true` only after the teacher agrees to replace the problem.

## 7. Contest

- New contest: `POST $OJ_URL/api/v1/orgs/<slug>/contests` with `key`, `name`, `start_time`, `end_time` (ISO 8601 with time zone) and `problems: [{code, points, order, max_submissions}]`. `max_submissions` is `null` for no limit; `0` is refused. Run with `"dry_run": true` first.
- Existing contest: `PATCH $OJ_URL/api/v1/contests/<key>` with `{"add_problems": [{code, points, order, max_submissions}]}`.
- If `PATCH` returns a `405` that is not the API's JSON, a proxy is blocking it: send the same body with
  `POST $OJ_URL/api/v1/contests/<key>/update` instead (here and in §8).

A contest created by the API is hidden. Report its key and URL.

## 8. Publish (only on explicit request)

Publish a contest only when the teacher explicitly says so in this conversation:

```bash
curl -X PATCH -H "Authorization: Bearer $OJ_TOKEN" -H 'Content-Type: application/json' \
     -d '{"is_visible": true}' "$OJ_URL/api/v1/contests/<key>"
```

Problems and editorials are never published through the API. Tell the teacher that students must be members of the organization to see the contest, and that the problems open for them while they are in the contest. The teacher publishes problems and editorials on the site by hand.

## 9. Remote problems

For an existing Codeforces, AtCoder or VNOJ problem, do not write tests or solutions. Find the problem's title and
limits (for Codeforces use `https://codeforces.com/api/problemset.problems`; its problem pages refuse scripts), write
`statement.md` (the teacher's language, same math rules), and a bundle with only `problem.yml` and `statement.md`:

```yaml
format: 2
code: myorg_cf1234a
name: <title>
time_limit: 2.0          # copy from the remote problem
memory_limit: 262144
statement: statement.md
remote: {judge: codeforces, code: 1234A}   # codeforces | atcoder | vnoj
```

Import it as in §5 (the response has `kind: remote` and `remote_url`; check that the URL opens the right problem) and
add it to contests as usual. Skip §6: the API cannot submit to remote problems. Students need a linked account on that
site to submit.

## 10. Organization members

Students must be members of the organization to see its contests. Add existing accounts (never create accounts):

```bash
curl -H "Authorization: Bearer $OJ_TOKEN" -H 'Content-Type: application/json' \
     -d '{"usernames": ["alice", "bob"], "dry_run": true}' "$OJ_URL/api/v1/orgs/<slug>/members"
```

Report `not_found` and `over_org_limit` to the teacher, then repeat without `dry_run`. Organization admins can also
paste usernames on the organization's users page.

## Finish

Give the teacher a short summary: the problem URL, the number of cases and total points, the model solution's verdict, the contest key and URL, and whether the contest is published. List any steps not done.
