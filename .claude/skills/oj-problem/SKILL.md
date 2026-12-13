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
- Problem code. It must start with the organization prefix. Get the prefix from `curl -H "Authorization: Bearer $OJ_TOKEN" "$OJ_URL/api/v1/me"` (the `prefix` field of the organization).
- Limits: time limit (seconds), memory limit (KB).
- Scoring: plain test cases with points, or subtask batches (points per batch, see `docs/api_v1.md`).
- Language for the model solution (e.g. `CPP17`). Check that it is in the problem's `languages` after import. `languages` lists only languages with a judge online; if it is empty, no judge is connected and submissions will be refused.
- Contest: create a new one (ask for key, name, start and end time with time zone) or add to an existing one (its key).

## 2. Write the files

In the working folder:

- `statement.md`: the statement in site Markdown with LaTeX (`$...$`). Sections: Input, Output, Constraints, Examples.
- `solutions/main.cpp`: the model solution.
- `solutions/brute.cpp`: a slow solution that is obviously correct.
- `gen.py`: a random generator. It takes a seed and a size argument.
- `validator.py`: checks that one input file meets the constraints. It exits non-zero on a bad input.
- `editorial.md` (optional): the editorial, saved hidden.

## 3. Compile and test locally

1. Compile both C++ solutions with `-O2 -std=c++17`.
2. Run `validator.py` on every generated input.
3. Stress-test: generate many small random inputs with `gen.py`, run `main` and `brute` on each, and compare. Repeat until there are 0 mismatches over a large number of runs.
4. Generate the final tests into `tests/NN.in` and `tests/NN.out` (NN = 01, 02, ...). Use: a few small samples, edge cases, and max-size cases. Produce each `.out` with `main`. Validate every `.in`.
5. Keep the total test-case rows at or below 100, the site's limit for setters (the API does not enforce it for superusers). A batch adds two marker rows, so count them.

## 4. Write `problem.yml` and zip the bundle

Write `problem.yml` in the bundle format from `docs/api_v1.md`. Include `solutions: {main: {file: solutions/main.cpp, language: CPP17}}`.

Zip only what the bundle needs, with `problem.yml` at the zip root:

```bash
cd <folder> && zip -r problem.zip problem.yml statement.md editorial.md tests solutions
```

Leave out `editorial.md` if there is none. Do not include `gen.py` or `validator.py`.

## 5. Import

Dry run first. Fix every `fields` error in the response, then rebuild the zip and repeat:

```bash
curl -H "Authorization: Bearer $OJ_TOKEN" \
     -F bundle=@problem.zip -F dry_run=true \
     "$OJ_URL/api/v1/orgs/<slug>/problems/import"
```

Check `warnings` in the response and report them to the teacher. Then import for real with the same command and `-F dry_run=false`. If the response is `409 conflict`, the code already exists. Stop and ask the teacher whether to pick another code or to replace the existing problem. Only use `-F update=true` if they say to replace it.

## 6. Verify with the model solution

Submit `solutions/main.cpp`:

```bash
curl -H "Authorization: Bearer $OJ_TOKEN" -H 'Content-Type: application/json' \
     -d "$(jq -n --rawfile src solutions/main.cpp '{language: "CPP17", source: $src}')" \
     "$OJ_URL/api/v1/problems/<code>/submissions"
```

Take the `id` from the response. Poll `GET $OJ_URL/api/v1/submissions/<id>` every few seconds until `is_graded` is `true`.

The result must be `AC` on every case. If it is not:

- Read `error`, the failing `cases`, and their time and memory.
- Decide if the cause is the limits (too tight), a judge difference, or a bug in `main.cpp`. Re-check the stress test if the solution changed.
- Fix the files, re-zip, and re-import with `update=true` only after the teacher agrees to replace the problem.

## 7. Contest

- New contest: `POST $OJ_URL/api/v1/orgs/<slug>/contests` with `key`, `name`, `start_time`, `end_time` (ISO 8601 with time zone) and `problems: [{code, points, order, max_submissions}]`. `max_submissions` is `null` for no limit; `0` is refused. Run with `"dry_run": true` first.
- Existing contest: `PATCH $OJ_URL/api/v1/contests/<key>` with `{"add_problems": [{code, points, order, max_submissions}]}`.

A contest created by the API is hidden. Report its key and URL.

## 8. Publish (only on explicit request)

Publish a contest only when the teacher explicitly says so in this conversation:

```bash
curl -X PATCH -H "Authorization: Bearer $OJ_TOKEN" -H 'Content-Type: application/json' \
     -d '{"is_visible": true}' "$OJ_URL/api/v1/contests/<key>"
```

Problems and editorials are never published through the API. Tell the teacher that students must be members of the organization to see the contest, and that the problems open for them while they are in the contest. The teacher publishes problems and editorials on the site by hand.

## Finish

Give the teacher a short summary: the problem URL, the number of cases and total points, the model solution's verdict, the contest key and URL, and whether the contest is published. List any steps not done.
