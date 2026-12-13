# API v1 for teachers

The API lets an organization's teachers create problems, check them with a model solution and build contests from a script or from Claude Code. Only site administrators (superusers) can use it. Get a token on your profile edit page (`/edit/profile/`) with the Generate button, and send it on every request as `Authorization: Bearer <token>`. The token has the full rights of its user, so keep it private: do not commit it, paste it into chat, or share it. The page shows the token only once, so copy it then. Generating a new token invalidates the old one.

Base URL in this document: `https://oj.example.com`. All paths are under `/api/v1/`.

## Responses

Every response is JSON with `api_version` set to `"1.1"`. Version 1.1 only adds to 1.0 (bundle format 2, member
endpoints, a POST alias for contest changes, more problem fields): every 1.0 request works unchanged.

Success:

```json
{"api_version": "1.1", "data": {...}}
```

Error:

```json
{"api_version": "1.1", "error": {"code": "invalid_contest", "message": "The contest is invalid.", "fields": {"start_time": "..."}}}
```

- `code` is a short machine-readable code (see each endpoint).
- `message` is a short human-readable text.
- `fields` maps a field name (or a bundle path such as `problem.yml:tests[1].in`) to an error message. It is empty when there is nothing to point at.

Exceptions to the envelope: a missing or malformed `Authorization` header or an unknown token gets a plain-text `401` (or `400` for a malformed header) from the middleware.

## Endpoints

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/v1/me` | Your user name and your organizations |
| POST | `/api/v1/orgs/<slug>/problems/import` | Create or update a problem from a bundle |
| GET | `/api/v1/problems/<code>` | Read a problem |
| POST | `/api/v1/problems/<code>/submissions` | Submit a solution |
| GET | `/api/v1/submissions/<id>` | Read a verdict |
| POST | `/api/v1/orgs/<slug>/contests` | Create a contest in an organization |
| GET | `/api/v1/contests/<key>` | Read a contest |
| PATCH | `/api/v1/contests/<key>` | Change a contest (add/remove problems, publish) |
| POST | `/api/v1/contests/<key>/update` | Same as the PATCH above, for networks that block PATCH |
| GET | `/api/v1/orgs/<slug>/members` | List the organization's members |
| POST | `/api/v1/orgs/<slug>/members` | Add existing users to the organization |
| POST | `/api/v1/orgs/<slug>/members/remove` | Remove members from the organization |

### `GET /api/v1/me`

Returns your user name and the organizations you can create problems in (all of them for users with the `edit_all_organization` permission, otherwise the ones you administer). Each organization has `slug`, `name`, `prefix` (the required start of problem codes, e.g. `myorg_`), `max_problems`, `current_problem_count`, `max_storage`, `current_storage`.

```bash
curl -H "Authorization: Bearer $OJ_TOKEN" https://oj.example.com/api/v1/me
```

### `POST /api/v1/orgs/<slug>/problems/import`

Multipart form.

| Field | Required | Meaning |
|---|---|---|
| `bundle` | yes | The problem bundle, a zip file (see below) |
| `dry_run` | no | `true` runs all checks and creates nothing. Default `false` |
| `update` | no | `true` replaces an existing problem with this code. Default `false` |

```bash
curl -H "Authorization: Bearer $OJ_TOKEN" \
     -F bundle=@problem.zip -F dry_run=true \
     https://oj.example.com/api/v1/orgs/myorg/problems/import
```

Success: `201` when a problem is created, `200` for a dry run or an update. Data:

```json
{"code": "myorg_sum2", "url": "https://oj.example.com/problem/myorg_sum2", "created": true,
 "dry_run": false, "cases": 4, "warnings": [], "kind": "local", "remote_url": null,
 "solutions": {"main": {"file": "solutions/main.cpp", "language": "CPP17", "expect": "AC"}}}
```

- `cases` is the number of test-case rows (a batch counts its cases plus two marker rows).
- `url` is `null` on a dry run.
- `warnings` holds messages from test-data compilation. Read them.
- `solutions` lists the solutions named in the bundle, with their expected verdict (`expect`, format 2; `null` when
  none is given and always in format 1). They are not stored.
- `kind` is `local`, `interactive` or `remote`; `remote_url` is the problem page on the remote site for remote
  problems, else `null`. A warning says so when that remote judge is paused on this site.

Errors:

| HTTP | `code` | When |
|---|---|---|
| 400 | `invalid_bundle` | No `bundle` file, not a zip, bundle too large, `problem.yml` invalid, or a field fails a check. Details in `fields`. |
| 400 | `invalid_bundle` | Code does not start with the organization prefix, quota reached, test-case limit exceeded, or another form error |
| 403 | `forbidden` | You may not create problems in this organization, or you may not update the existing problem |
| 404 | `not_found` | No organization with this slug |
| 409 | `conflict` | A problem with this code exists and `update` is not `true` |
| 409 | `kind_mismatch` | `update` would turn a remote problem into a local or interactive one, or the other way round |

### `GET /api/v1/problems/<code>`

Returns `code`, `name`, `time_limit`, `memory_limit`, `points`, `partial`, `is_public`, `organization`, `languages` (the language keys you can submit: allowed for the problem and with a judge online; empty when no judge is connected), `cases` (number of test cases), `url`, `kind` (`local`, `interactive` or `remote`), `remote_judge` and `remote_code` (empty strings unless remote), `checker` (`null` without test data, a built-in checker name, or `{"type": "testlib", "file": "checker.cpp"}` for a custom checker) and `interactive` (`true` or `false`). Returns `404` if you cannot see the problem.

```bash
curl -H "Authorization: Bearer $OJ_TOKEN" https://oj.example.com/api/v1/problems/myorg_sum2
```

### `POST /api/v1/problems/<code>/submissions`

JSON body: `{"language": "CPP17", "source": "<source code>"}`. `language` is a language key from the problem's `languages` list.

```bash
curl -H "Authorization: Bearer $OJ_TOKEN" -H 'Content-Type: application/json' \
     -d '{"language": "CPP17", "source": "#include <bits/stdc++.h>\nint main(){}"}' \
     https://oj.example.com/api/v1/problems/myorg_sum2/submissions
```

Success: `201` with `{"id": 12345, "url": "https://oj.example.com/submission/12345"}`.

The submission goes through the same checks as a submission on the site. Superusers, the only API users, are exempt from the pending-submission limit and from problem bans, as on the site. It never counts toward a contest, so contest submission limits do not apply. Remote problems are refused.

Errors:

| HTTP | `code` | When |
|---|---|---|
| 400 | `invalid_submission` | Unknown language, a language not in the problem's `languages`, or empty source. Details in `fields`. |
| 400 | `remote_problem` | The problem is a remote-judge problem |
| 403 | `no_credit` | The organization has no credit left (only when organization credit limitation is on) |

### `GET /api/v1/submissions/<id>`

Returns the verdict. Poll it until `is_graded` is `true`.

| Field | Meaning |
|---|---|
| `id`, `problem`, `language`, `date` | Basic data |
| `status` | Judging status code |
| `result` | Verdict code, e.g. `AC`, `WA`, `TLE`, `MLE`, `RTE`, `CE`. `AC` means accepted. |
| `is_graded` | `true` when judging has finished |
| `points`, `case_points`, `case_total` | Score |
| `time`, `memory` | Totals |
| `error` | Compile or runtime error text, or an empty string |
| `cases` | Per-case list: `case`, `batch`, `status`, `time`, `memory`, `points`, `total`, in order |

Errors: `404` `not_found` if the submission does not exist or you cannot see its details.

### `POST /api/v1/orgs/<slug>/contests`

JSON body:

| Field | Required | Meaning |
|---|---|---|
| `key` | yes | Contest key (URL name). Must start with the organization prefix, e.g. `myorg_week1` |
| `name` | yes | Contest name |
| `start_time`, `end_time` | yes | ISO 8601 with a time zone, e.g. `2026-12-14T08:00:00+07:00` |
| `description` | no | Markdown |
| `format_name` | no | Contest format. Default `default` |
| `is_private` | no | Default `false` |
| `private_contestants` | no | List of user names. Default empty |
| `problems` | no | List of `{"code", "points", "order", "max_submissions"}`. `max_submissions` may be `null` for no limit |
| `dry_run` | no | `true` runs all checks and creates nothing |

```bash
curl -H "Authorization: Bearer $OJ_TOKEN" -H 'Content-Type: application/json' -d '{
  "key": "myorg_week1", "name": "Week 1", "start_time": "2026-12-14T08:00:00+07:00",
  "end_time": "2026-12-14T10:00:00+07:00",
  "problems": [{"code": "myorg_sum2", "points": 100, "order": 1, "max_submissions": null}]
}' https://oj.example.com/api/v1/orgs/myorg/contests
```

Success: `201` with the contest (see GET). A dry run returns `200` with `{"key": "myorg_week1", "dry_run": true}`.

The contest is always created hidden (`is_visible: false`). It is an organization contest, so only members of the organization can see it.

Errors: `400` `invalid_contest` (details in `fields`, e.g. `start_time`, `problems[0].code`), `403` `forbidden`, `404` `not_found`.

### `GET /api/v1/contests/<key>`

Returns the contest: `key`, `name`, `organization`, `start_time`, `end_time`, `is_visible`, `is_private`, `format_name`, `description`, `private_contestants`, `problems` (list of `code`, `points`, `order`, `max_submissions`) and `url`. Returns `404` if you cannot edit the contest.

### `PATCH /api/v1/contests/<key>`

JSON body. Send only the fields you change.

| Field | Meaning |
|---|---|
| `name`, `description` | Text |
| `is_visible` | `true` publishes the contest, `false` hides it |
| `is_private`, `private_contestants` | Narrow the audience (list of user names) |
| `start_time`, `end_time` | ISO 8601 with a time zone |
| `add_problems` | List of `{"code", "points", "order", "max_submissions"}` to add. A problem already in the contest is refused. |
| `remove_problems` | List of problem codes to remove. Only before the contest starts. |

`is_visible` and `is_private` must be JSON `true` or `false`, here and in `POST /api/v1/orgs/<slug>/contests`. A string such as `"false"` is refused with `400`.

Publish a contest:

```bash
curl -X PATCH -H "Authorization: Bearer $OJ_TOKEN" -H 'Content-Type: application/json' \
     -d '{"is_visible": true}' https://oj.example.com/api/v1/contests/myorg_week1
```

Add a problem:

```bash
curl -X PATCH -H "Authorization: Bearer $OJ_TOKEN" -H 'Content-Type: application/json' \
     -d '{"add_problems": [{"code": "myorg_max3", "points": 100, "order": 2, "max_submissions": null}]}' \
     https://oj.example.com/api/v1/contests/myorg_week1
```

Success: `200` with the contest (see GET).

Errors: `400` `invalid_contest` (details in `fields`), `409` `contest_started` (removing problems from a contest that has already started), `403` `forbidden`, `404` `not_found`.

### `POST /api/v1/contests/<key>/update`

Exactly the same body, result and errors as `PATCH /api/v1/contests/<key>`. Some proxies and firewalls refuse `PATCH`
(often with a `405` that is not JSON); use this path there.

```bash
curl -H "Authorization: Bearer $OJ_TOKEN" -H 'Content-Type: application/json' \
     -d '{"is_visible": true}' https://oj.example.com/api/v1/contests/myorg_week1/update
```

### `GET /api/v1/orgs/<slug>/members`

Returns the members as a list of `{"username", "is_admin"}`, sorted by user name. Needs the right to edit the
organization (its admins and users with `edit_all_organization`; every superuser).

### `POST /api/v1/orgs/<slug>/members`

JSON body: `{"usernames": ["alice", "bob"], "dry_run": false}`. Adds existing accounts; it never creates one.

```bash
curl -H "Authorization: Bearer $OJ_TOKEN" -H 'Content-Type: application/json' \
     -d '{"usernames": ["alice", "bob", "carol"]}' https://oj.example.com/api/v1/orgs/myorg/members
```

Success: `200` with `{"added": [...], "already_members": [...], "not_found": [...], "over_org_limit": [...],
"dry_run": false}`. `over_org_limit` lists users skipped because the organization is open and they are already in the
maximum number of open organizations (`DMOJ_USER_MAX_ORGANIZATION_COUNT`), as when joining by themselves.

Errors: `400` `invalid_members` (`usernames` is not a list of non-empty strings, or `dry_run` is not a JSON boolean),
`400` `slots_exceeded` (the organization's member limit would be passed; nobody is added), `403` `forbidden`,
`404` `not_found`.

### `POST /api/v1/orgs/<slug>/members/remove`

JSON body: `{"usernames": [...]}`. Success: `200` with `{"removed", "not_members", "admins", "not_found"}`. Admins of
the organization are never removed (they are listed under `admins`). Errors as for adding.

## Bundle format

A bundle is a zip file. Its root must contain `problem.yml`. Every other file is referenced from `problem.yml`.
There are two versions: `format: 1` (below) and `format: 2`, which adds custom checkers, interactive problems, remote
problems, expected verdicts and default values ([Format 2](#format-2)).

```yaml
format: 1
code: myorg_sum2           # must start with the organization prefix (see GET /api/v1/me)
name: Sum of two numbers
time_limit: 1.0            # seconds
memory_limit: 262144       # KB
points: 1
partial: true
checker: standard          # one of the built-in checkers
checker_args: {}           # optional, e.g. {precision: 6} for floats
statement: statement.md    # site Markdown; math: ~inline~ and $$display$$
editorial: editorial.md    # optional; saved hidden
tags: [loops, math]        # organization tags; missing ones are created
tests:                     # order = order in this list
  - {in: tests/01.in, out: tests/01.out, points: 0, pretest: true}
  - batch: {points: 40}
    cases:
      - {in: tests/02.in, out: tests/02.out}
      - {in: tests/03.in, out: tests/03.out}
  - {in: tests/04.in, out: tests/04.out, points: 60}
solutions:                 # optional; not stored, returned in the response
  main: {file: solutions/main.cpp, language: CPP17}
```

### Top-level keys

| Key | Required | Rule | Default |
|---|---|---|---|
| `format` | yes | `1` (this table) or `2` ([Format 2](#format-2)) | |
| `code` | yes | Non-empty string; must start with the organization prefix | |
| `name` | yes | Non-empty string | |
| `time_limit` | yes | Number > 0 (seconds). The site cap `VNOJ_PROBLEM_TIMELIMIT_LIMIT` (5 s by default) applies unless the user may set higher limits. Superusers may, so it does not stop API users. | |
| `memory_limit` | yes | Integer > 0 (KB) | |
| `points` | yes | Number > 0 | |
| `partial` | no | `true` or `false` | `true` |
| `checker` | no | One of `standard`, `floats`, `floatsabs`, `floatsrel`, `identical`, `linecount` | `standard` |
| `checker_args` | no | Mapping | `{}` |
| `statement` | yes | Path to a UTF-8 file in the bundle | |
| `editorial` | no | Path to a UTF-8 file in the bundle | none |
| `tags` | no | List of non-empty strings | `[]` |
| `tests` | yes | Non-empty list of cases and batches | |
| `solutions` | no | Mapping of name to `{file, language}` | `{}` |

Unknown keys are an error. This catches typos.

### Test entries

A test entry is either a **case** or a **batch**.

Case (outside a batch):

| Key | Required | Rule | Default |
|---|---|---|---|
| `in` | yes | Path to a file in the bundle | |
| `out` | yes | Path to a file in the bundle | |
| `points` | yes | Integer >= 0 | |
| `pretest` | no | `true` or `false` | `false` |

Batch:

| Key | Required | Rule |
|---|---|---|
| `batch` | yes | Mapping with `points` (integer >= 0, required) and `pretest` (optional, default `false`) |
| `cases` | yes | Non-empty list of `{in, out}` |

Inside a batch, a case has only `in` and `out`. `points` and `pretest` are set on the batch header and are an error on a case.

### Solutions

`solutions` names the solution files you want returned to the client. Each entry needs `file` (a path in the bundle, UTF-8 text) and `language` (a non-empty string such as `CPP17`). The files are read but not stored. The language is checked when you submit, not at import.

### Paths and files

- Paths are relative, use `/`, and must not start with `/`, contain `\`, or contain `..` or `.` parts.
- Every `in`, `out`, `statement`, `editorial` and `solutions` file must exist in the zip.
- Files that no test uses are not needed. Only the files named in `tests` are stored, so generators and solutions are never kept on the site.

### Format 2

`format: 2` accepts everything format 1 does, plus:

```yaml
format: 2
code: myorg_guess
name: Guess the number
# time_limit, memory_limit, points and partial are optional: see the defaults below
statement: statement.md
interactive: {file: interactor.cpp}     # an interactive problem (testlib interactor, C++)
tests:
  - {in: tests/01.in, out: tests/01.out, points: 50}
  - {in: tests/02.in, out: tests/02.out, points: 50}
solutions:
  main: {file: solutions/main.cpp, language: CPP17}               # expect defaults to AC for main
  wrong: {file: solutions/wrong.cpp, language: CPP17, expect: WA}
```

| Key | Rule | Default |
|---|---|---|
| `time_limit` | As format 1, but optional | `DMOJ_PROBLEM_DEFAULT_TIME_LIMIT` (1 s) |
| `memory_limit` | As format 1, but optional | `DMOJ_PROBLEM_DEFAULT_MEMORY_LIMIT` (262144 KB) |
| `points` | Number >= 0, optional | `DMOJ_PROBLEM_DEFAULT_POINTS` (0) |
| `partial` | Optional | `DMOJ_PROBLEM_DEFAULT_PARTIAL` (`false`) |
| `checker` | A built-in name as in format 1, or a custom checker `{type, file, points_as_percentage}` | `standard` |
| `interactive` | `{file}`: a testlib interactor, `.cpp` | none |
| `remote` | `{judge, code}`: a problem judged on another site | none |
| `solutions.<name>.expect` | A verdict code (`AC`, `WA`, `TLE`, `MLE`, `RTE`, `CE`, `IE`, ...) | `AC` for `main`, none otherwise |

**Custom checker.** `type` is one of `testlib`, `themis`, `cms`, `coci`, `peg`, `default`; `file` is a `.cpp`, `.pas`
or `.java` file in the bundle; `points_as_percentage` (testlib only, default `false`) reads partial points as a
percentage of the case's points. C++ checkers are compiled as `CPP20` and Java ones as `JAVA8`, as on the site's test
data page. `checker_args` is not allowed with a custom checker. A testlib checker is called as
`checker <input> <contestant output> <answer>`: exit code 0 accepts, 1 wrong answer, 2 presentation error, 3 means the
checker itself failed (shown as an internal error, never as accepted).

**Interactive.** The interactor is compiled as `CPP20` and called as `interactor <input> <log> <answer>`, with the
contestant's output on its standard input and its standard output going to the contestant. Exit codes are those of a
testlib checker. Every case still needs `in` and `out` (the answer file). The interactor gives the verdict, so the only
checker allowed with `interactive` is `standard`.

**Remote.** `judge` is `codeforces`, `atcoder` or `vnoj`; `code` is the problem on that site in the form the admin page
asks for (Codeforces `1234A` or gym `100001B`, AtCoder `abc300/abc300_a`, VNOJ `post`); it is normalised. A remote
bundle has no `tests`, `checker`, `checker_args`, `interactive` or `solutions`. `time_limit` and `memory_limit` are
shown on the problem page, so copy them from the remote problem. Students submit on the remote site with their linked
account; the API cannot submit to remote problems. Re-importing cannot turn a remote problem into a local one or back
(`409 kind_mismatch`).

**Expected verdicts.** `expect` is not checked by the site: it is returned in the import response so a client can
submit each solution and compare the final `result`.

The checker and interactor files are stored with the test data and count towards the organization's storage.

### Size limits

| Limit | Default | Setting |
|---|---|---|
| Zip file size | 64 MiB | `VNOJ_API_BUNDLE_MAX_SIZE` |
| Total uncompressed size of all zip entries | 8 times the zip size limit | (fixed ratio) |
| Test-case rows (a batch adds two marker rows) | 100 | `VNOJ_TESTCASE_HARD_LIMIT` (users with `create_mass_testcases` are not limited; superusers have it) |

## Hidden by default, and how publishing works

- Every problem created by the API is hidden. It is organization-private and not public.
- Every editorial created by the API is hidden.
- Every contest created by the API is hidden (`is_visible: false`).
- The API never makes a problem or editorial public. Do that on the site.
- Contests are published with `PATCH /api/v1/contests/<key>` and `{"is_visible": true}`.
- Only members of the organization can see an organization contest.
- After a contest starts, members can join it. While they are in the contest, they can open its hidden problems.
- After the contest ends, students practise through virtual participation. Virtual participation opens the hidden problems the same way, unless the contest disallows it.
- Problems cannot be removed from a contest that has started (`409 contest_started`).
- Re-importing with `update: true` replaces the statement, limits, tests, tags and editorial. Submissions are kept. An update without `editorial` removes the existing editorial.
