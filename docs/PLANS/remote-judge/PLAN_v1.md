# PLAN_v1 — Remote-judge problems (Codeforces, AtCoder, VNOJ) via linked handles

Date agreed: 2026-12-07. Status: **spec agreed, implemented on branch `remote-judge`** (see `VALIDATION_PLAN_v1.md`).

## 1. Purpose, scope, how to use this document

This is an **implementation spec** for the implementer. Implement it **directly**. Do not write another plan and stop.
Where this spec is silent, follow the existing code style of the repo. Do **not** change the meaning of any decision in
§2. If something in the code contradicts this spec, stop and write the conflict into `VALIDATION_PLAN_v1.md` (§13)
instead of improvising.

Base commit: `a7e9b5e2`. Work happens on branch `remote-judge`. Each task owns the files listed for it.

### 1.1. What the feature is

An admin creates a normal problem on our site (statement, points, limits, contest membership all work as today), and
marks it as remote: "this is Codeforces problem `1234A`". On that problem:

1. A user must have **linked and verified** their handle on that remote site (one handle per site per user).
2. The **Submit** button opens the remote site's submit page in a new tab, and at the same time records a click on our
   site (a `Submission` row, created at click time).
3. The user submits on the remote site with their own account.
4. Our site **never** sees or stores source code. A background job finds the remote submission that belongs to the click
   and copies its verdict, score, time and memory into the `Submission`. Ranking, user points, problem stats and contest
   scoreboards then update through the same code the bridge uses today.

### 1.2. Out of scope (do not do, do not "fix while there")

- Submitting code to remote sites on the user's behalf, bot accounts, storing remote passwords or cookies.
- Importing statements from remote sites (admins write or paste them by hand).
- Any change to the bridge protocol, judges, `judge/balancer/`, problem data storage.
- Scanning remote submissions that were not preceded by a click on our site (they never count).
- AtCoder Heuristic Contest problems (score is not binary); Codeforces problems from a contest that is still running
  (admins simply do not add them; no code needed).
- An admin "pause site" switch, plagiarism checks, showing per-test results.
- Translations (`locale/`): wrap new strings in `_()`/`{{ _() }}` but do not run `makemessages`.

## 2. Decisions (fixed; do not change)

| # | Decision |
|---|---|
| D1 | Linked-handle model for every remote site. No source code is ever sent to or stored on our site. |
| D2 | The `Submission` row is created **at the click**. `Submission.date` = click time (server clock). No date overwrite later. |
| D3 | All remote submissions use one catch-all `Language` with key `REMOTE`. The remote language name is stored as text on the remote record and shown in the UI. |
| D4 | The remote submission's URL is stored and linked. Source pages, download, diff, resubmit, rejudge and abort are disabled for remote submissions. |
| D5 | **Matching rule:** a click claims the **earliest** remote submission by the linked handle, on the same remote problem, whose remote timestamp is in `[click − SKEW, click + WINDOW]` and which no other click has claimed. `WINDOW = 60 s`, `SKEW = 5 s`. |
| D6 | **Rate limit:** at most one click per (user, problem) per `WINDOW` (60 s). Because of this, two windows of the same user and problem never overlap. |
| D7 | There is **no "Check" button**. The search runs automatically on a per-site schedule after the click (§6). |
| D8 | Outcome of a click whose window produced nothing: if a fetch that *would* have seen the submission succeeded and found nothing → **ABANDONED**: the `Submission` (and its contest row) is **deleted**. If fetches failed or deadlines passed → **STALE**: kept, shown as Internal Error (`IE`), admin can recheck. STALE rows are never auto-deleted. |
| D9 | Polling is **database-driven**: each pending row stores `next_check_at` and `deadline`. One Celery beat task every 10 s processes due rows. Do not use chained `countdown`/`eta` tasks. |
| D10 | **Congestion control on our side:** at most one HTTP request per `min_interval` per remote site across all processes, grouped requests (one request serves all pending rows of a handle), exponential cooldown of the whole site on HTTP 429/403/5xx/timeouts. |
| D11 | Submit button = `<a href="{remote submit url}" target="_blank" rel="noopener">`. Its click handler does **not** prevent the default action; it POSTs to our endpoint to record the click, then moves the current tab to the new submission page. The button is pre-disabled when there is no verified handle, the contest submission limit is reached, or the 60 s cooldown is running (with a countdown). The server re-checks everything. |
| D12 | Handle ownership is proven the way the TLE Discord bot did before it moved to Codeforces OAuth: the site picks a **random problem** from a small per-site pool, and the user must submit a **compile error** to it within `REMOTE_JUDGE_VERIFY_WINDOW` (5 min) of starting. Checked with the same fetch code as normal polling. |
| D13 | The tail of `JudgeHandler.on_grading_end` (user points, problem stats, contest update, credit, cache invalidation, events) is moved into one shared function, called by both the bridge and the remote judge. Behaviour of the bridge must stay byte-for-byte identical. |
| D14 | Remote clicks are subject to the existing `DMOJ_SUBMISSION_LIMIT` (max pending submissions per user, currently 2) exactly like normal submissions, and pending remote rows count toward it. No separate cap. |

## 3. Facts the implementer needs (verified 2026-12-07)

### 3.1. Remote data sources

| Site | Source | Auth | Lists pending submissions? | Freshness |
|---|---|---|---|---|
| Codeforces | `GET https://codeforces.com/api/user.status?handle={h}&from=1&count=100` (JSON) | none | **yes** (no `verdict`, or `verdict == "TESTING"`) | seconds |
| AtCoder | `GET https://kenkoooo.com/atcoder/atcoder-api/v3/user/submissions?user={h}&from_second={epoch}` (AtCoder Problems, JSON) | none | **no**, judged submissions only | **≈4–5 min lag** (measured: newest item 261 s old) |
| VNOJ | `GET https://oj.vnoi.info/problem/{code}/submissions/{h}/` (HTML, newest first) | none | **yes** | seconds |

Notes:

- `atcoder.jp/contests/*/submissions` now redirects anonymous users to `/login`; do **not** scrape atcoder.jp.
  AtCoder Problems is documented at <https://github.com/kenkoooo/AtCoderProblems/blob/master/doc/api.md>:
  `user/submissions?user=…&from_second=…` returns "up to 500 submissions after the specified time", and clients must
  "sleep for more than 1 second between accesses". The doc says nothing about freshness or pending submissions; the
  lag above was measured, and every item observed was already judged.
- VNOJ has **no** `/api/v2/` (404). Its submission list page is public and is rendered by the same template as our
  `templates/submission/row.html` (VNOJ runs this codebase's upstream). Send header `Accept-Language: en`.
- Codeforces' HTML login page is behind Cloudflare (403 from the server IP), but `codeforces.com/api/*` returns 200.
  We only use the API.
- Real sample payloads (handles anonymised) are in Appendix A. Build test fixtures from them; do not fetch live sites in tests.

### 3.2. Existing code touched (read these first)

| What | Where |
|---|---|
| Normal submit flow (validation, contest rows, limits) | `judge/views/problem.py` `ProblemSubmitMixin` (≈L250–445), `get_contest_submission_count` (L57) |
| Problem page submit button | `templates/problem/problem.html` `{% block info_float %}` (≈L179–200); context in `ProblemDetail.get_context_data` (L457) |
| Contest "all problems" submit links | `templates/contest/contest-all-problems.html` L37 |
| Grading end on the bridge | `judge/bridge/judge_handler.py` `on_grading_end` (≈L366–450) |
| Live events helper | `judge/judgeapi.py` `_post_update_submission`; `judge/event_poster.py` |
| Rejudge entry points (all call `Submission.judge`) | `judge/views/widgets.py:38`, `judge/tasks/submission.py:35`, `judge/admin/submission.py:181,266`, `judge/admin/contest.py:323` |
| Abort | `Submission.abort` (`judge/models/submission.py:141`), view `judge/views/submission.py:327` |
| Source views | `judge/views/submission.py` `SubmissionSource` (L111), `SubmissionSourceRaw` (L290), `SubmissionSourceDownload` (L299), `SubmissionSourceDiff` |
| Submission page / row templates | `templates/submission/status.html`, `templates/submission/row.html`, `templates/submission/status-testcases.html` |
| Submission list queryset (uses `.only(...)`, includes `language__key`) | `judge/views/submission.py:36` `submission_related` |
| Contest scoring ignores result `NULL`, `IE`, `CE` | `judge/contest_format/icpc.py:80`, `atcoder.py:67`, `vnoj.py:94`, `ecoo.py:47` |
| Celery beat schedule | `dmoj/celery.py` `app.conf.beat_schedule`; tasks are imported in `judge/tasks/__init__.py` |
| Problem admin | `judge/admin/problem.py` `ProblemAdmin.fieldsets`, `ProblemForm` |
| Profile edit page | `templates/user/edit-profile.html`, view `user.edit_profile`, URL `edit/profile/` in `dmoj/urls.py` |
| Cache | Deployments may use memcached (`PyMemcacheCache`); CI uses `LocMemCache`. Use only `django.core.cache.cache` (`add`, `get`, `set`, `delete`, `incr`); never talk to Redis directly. |
| DB | MySQL 8. No partial unique indexes (Django conditional `UniqueConstraint` is ignored on MySQL). |
| Lint | `flake8` (max line 120, import-order style `application-import-names = dmoj,judge,...`). CI: `flake8` and `python manage.py test judge urlshortener`. |

## 4. Data model

New module `judge/models/remote_judge.py`, exported from `judge/models/__init__.py`. One migration
`judge/migrations/0243_remote_judge.py` (schema + data migration for the `REMOTE` language). Check
`python manage.py makemigrations judge --check --dry-run` is clean afterwards.

### 4.1. `Problem` (2 new fields, in `judge/models/problem.py`)

```python
remote_judge = models.CharField(max_length=20, blank=True, default='', choices=REMOTE_JUDGE_CHOICES,
                                verbose_name=_('remote judge'),
                                help_text=_('If set, users submit on this site instead of our judges.'))
remote_code = models.CharField(max_length=64, blank=True, default='', verbose_name=_('remote problem code'),
                               help_text=_('Codeforces: 1234A or 100001B (gym). AtCoder: abc300/abc300_a. VNOJ: post.'))

@property
def is_remote(self):
    return bool(self.remote_judge)
```

`REMOTE_JUDGE_CHOICES = (('codeforces', 'Codeforces'), ('atcoder', 'AtCoder'), ('vnoj', 'VNOJ'))`, defined in
`judge/remote_judge/registry.py` and imported by the model (no circular import: the registry module must not import
models at import time).

### 4.2. `RemoteAccount`

| Field | Type | Notes |
|---|---|---|
| `user` | FK `Profile`, CASCADE, `related_name='remote_accounts'` | |
| `judge` | CharField(20), choices | |
| `handle` | CharField(100) | as typed; replaced by the canonical spelling on successful verification |
| `verified_at` | DateTimeField, null | `NULL` = not verified |
| `verify_started_at` | DateTimeField, null | set when the user starts verification |
| `verify_code` | CharField(64), blank | the random problem picked when verification started |

Constraints: `unique_together = ('user', 'judge')`. A handle can be **verified** by at most one user per site: enforce in
code at verification time (case-insensitive compare), not by a DB constraint (MySQL has no partial unique index).

### 4.3. `RemoteSubmission`

| Field | Type | Notes |
|---|---|---|
| `submission` | OneToOne `Submission`, CASCADE, `primary_key=True`, `related_name='remote'` | |
| `judge` | CharField(20) | copied from the problem at click time |
| `handle` | CharField(100) | copied from the verified account at click time |
| `remote_code` | CharField(64) | copied from the problem at click time (admin edits later do not affect it) |
| `state` | CharField(10), choices `SEARCHING`, `QUEUED`, `JUDGING`, `DONE`, `STALE`, `db_index=True` | |
| `window_start` / `window_end` | DateTimeField | `click − SKEW`, `click + WINDOW` |
| `remote_id` | CharField(32), null | set when matched |
| `remote_url` | CharField(255), blank | |
| `remote_language` | CharField(100), blank | |
| `stale_reason` | CharField(20), blank | `fetch_failed`, `queue_timeout`, `judging_timeout`, `not_listed` |
| `attempt` | PositiveIntegerField, default 0 | index into the current state's delay schedule |
| `next_check_at` | DateTimeField, null, `db_index=True` | `NULL` when `DONE` or `STALE` |
| `deadline` | DateTimeField, null | deadline of the current state |

Constraint: `unique_together = ('judge', 'remote_id')` (multiple `NULL`s are allowed by MySQL). This is the safety net
for D5 "not claimed by another click".

### 4.4. `REMOTE` language (data migration)

`Language.objects.get_or_create(key='REMOTE', defaults={...})` with `name='Remote'`, `short_name='Remote'`,
`common_name='Remote'`, `ace='text'`, `pygments='text'`, `template=''`, `info=''`,
`description='Submitted on a remote judge.'`, `extension='txt'`, `include_in_problem=False`, `file_only=False`.
Reverse migration: no-op. Expose `judge.remote_judge.get_remote_language()` (cached lookup by key).

## 5. Package `judge/remote_judge/`

```
judge/remote_judge/
    __init__.py       # get_remote_language(), constants re-export
    constants.py      # WINDOW, SKEW, VERIFY_WINDOW, states, stale reasons
    base.py           # RemoteResult, FetchError, RemoteJudge base class (HTTP + throttle + cooldown)
    codeforces.py
    atcoder.py
    vnoj.py
    registry.py       # REMOTE_JUDGE_CHOICES, get_remote_judge(key)
    machine.py        # pure state machine (no DB, no HTTP)
    service.py        # DB side: create_click, apply decisions, finalize, recheck, tick
```

### 5.1. `base.py`

```python
@dataclass(frozen=True)
class RemoteResult:
    remote_id: str
    remote_code: str            # normalised exactly like Problem.remote_code for this site
    handle: str                 # canonical spelling returned by the site
    submitted_at: datetime      # aware, UTC
    state: str                  # 'QUEUED' | 'JUDGING' | 'DONE'
    result: Optional[str]       # our result code (AC, WA, TLE, MLE, OLE, IR, RTE, CE, IE, PAC, AB, SC) when DONE
    case_points: float          # 0 when not DONE
    case_total: float           # 0 when not DONE
    time: Optional[float]       # seconds
    memory: Optional[float]     # KB (our Submission.memory unit)
    language: str
    url: str

class FetchError(Exception): ...
```

`class RemoteJudge` (one subclass per site). Class attributes, values in §5.5:

`key`, `name`, `min_interval` (s), `lists_pending` (bool), `lag` (s), `search_delays` (list of s, counted **from the
click**), `search_deadline` (s from click), `verify_codes` (list of remote problem codes used for D12).

Methods:

- `parse_code(code) -> str`: validate and normalise an admin-entered remote code, raise `ValidationError` if invalid.
- `submit_url(code) -> str`, `problem_url(code) -> str`.
- `fetch(handle, codes, since) -> list[RemoteResult]`: all submissions of `handle` on any of `codes` made at or after
  `since` (aware datetime) that the source returns. May return extra items; callers filter.
- `http_get(url, params=None) -> requests.Response`: the **only** way subclasses make requests. It:
  1. If `cache.get(f'remote_judge:cooldown:{key}')` is set → raise `FetchError('cooling down')` without a request.
  2. Acquire the site slot: `cache.add(f'remote_judge:slot:{key}', 1, timeout=ceil(min_interval))`. If not acquired,
     sleep 0.25 s and retry, up to `wait` seconds (argument, default 5). Give up → `FetchError('busy')`.
  3. `requests.get(url, params=params, timeout=(5, 15), headers={'User-Agent': 'mkoj-remote-judge/1.0', ...})`.
  4. On a timeout or connection error, status 403/429 or ≥ 500: enter cooldown and raise `FetchError`.
     Cooldown: `level = cache.get(level_key, 0)`; `cache.set(cooldown_key, 1, timeout=min(30 * 2 ** level, 600))`;
     `cache.set(level_key, level + 1, timeout=3600)`.
  5. On success: `cache.delete(level_key)`. Return the response.
  Note: the `slot` key enforces "at most one request per `min_interval`" across all processes without a token-bucket
  counter. Do not add another rate limiter.

### 5.2. `codeforces.py`

- Stored code format: `^(\d+)([A-Z][0-9]?)$`, e.g. `1234A`, `1234B1`, `100001C`. `contest_id >= 100000` → gym.
- `parse_code` also accepts a pasted URL and normalises it to the stored code:
  `https://codeforces.com/contest/1234/problem/A`, `https://codeforces.com/problemset/problem/1234/A`,
  `https://codeforces.com/gym/100001/problem/C` (with or without `www.`/`mirror.`, trailing `/`, query string).
  Uppercase the index. Anything else → `ValidationError`.
- `problem_url`: `https://codeforces.com/{contest|gym}/{cid}/problem/{index}`.
- `submit_url`: **always the contest form** `https://codeforces.com/{contest|gym}/{cid}/submit/{index}`, never
  `/problemset/submit` (which makes the user type the problem code). Verified 2026-12-07: `/contest/4/submit/A`,
  `/gym/100001/submit/A` and `/contest/4/submit` all redirect to login when logged out, while
  `/contest/4/submit/A/zz/yy` is 404, so the route exists. Whether it preselects the problem could not be checked
  logged out; if it does not, the fallback is `/{contest|gym}/{cid}/submit` (same contest form, problem chosen from the
  contest's dropdown). Keep the URL built in one method so it is a one-line change.
  **Confirmed later (2026-12-07): logged in, `/contest/4/submit/A` preselects problem A.**
- Submission URL: `https://codeforces.com/{contest|gym}/{contestId}/submission/{id}`.
- `fetch`: one call to `user.status?handle=…&from=1&count=100`. JSON `status != "OK"` → `FetchError` (no cooldown if
  the HTTP status was 400, e.g. unknown handle). Keep items with `problem.contestId`+`problem.index` in `codes` and
  `creationTimeSeconds >= since`.
- State: missing `verdict` → `QUEUED`; `TESTING` → `JUDGING`; anything else → `DONE`.
- Verdict map: `OK`→AC; `WRONG_ANSWER`, `PRESENTATION_ERROR`, `CHALLENGED`→WA; `TIME_LIMIT_EXCEEDED`,
  `IDLENESS_LIMIT_EXCEEDED`→TLE; `MEMORY_LIMIT_EXCEEDED`→MLE; `RUNTIME_ERROR`, `SECURITY_VIOLATED`→RTE;
  `COMPILATION_ERROR`→CE; `PARTIAL`→PAC; `SKIPPED`→AB; everything else (`FAILED`, `CRASHED`,
  `INPUT_PREPARATION_CRASHED`, `REJECTED`, unknown)→IE.
- Points: AC → `1/1`, otherwise `0/1`. Time `timeConsumedMillis / 1000`, memory `memoryConsumedBytes / 1024`.
- Handle: `author.members[*].handle`, pick the one equal (case-insensitive) to the requested handle.

### 5.3. `atcoder.py` (AtCoder Problems)

- Code format: `^([a-z0-9_-]+)/([a-z0-9_-]+)$` = `contest/task`, e.g. `abc300/abc300_a`.
- `problem_url`: `https://atcoder.jp/contests/{contest}/tasks/{task}`;
  `submit_url`: `https://atcoder.jp/contests/{contest}/submit?taskScreenName={task}`.
- Submission URL: `https://atcoder.jp/contests/{contest_id}/submissions/{id}` (`contest_id` from the item).
- `fetch`: one call `user/submissions?user={h}&from_second={int(since.timestamp())}`. Keep items whose `problem_id`
  equals the `task` part of a requested code, and set the result's `remote_code` to **that requested code** (tasks are
  shared between contests, so the item's `contest_id` may differ from the code's contest; the submission URL still uses
  the item's `contest_id`).
- Everything returned is `DONE`. Result map: `AC`→AC, `WA`→WA, `TLE`→TLE, `MLE`→MLE, `RE`→RTE, `CE`→CE, `OLE`→OLE,
  `QLE`→WA, anything else→IE.
- Points: AC → `1/1`, else `0/1`. Time `execution_time / 1000` (may be `null`), memory `None`.

### 5.4. `vnoj.py`

- Code format: `^[a-z0-9_]+$`. `problem_url`: `https://oj.vnoi.info/problem/{code}`;
  `submit_url`: `https://oj.vnoi.info/problem/{code}/submit`. Submission URL `https://oj.vnoi.info/submission/{id}`.
- `fetch`: **one request per code**: `GET /problem/{code}/submissions/{handle}/`, header `Accept-Language: en`.
  404 → empty list for that code (no cooldown). Parse with `lxml.html`. Only page 1 is read (newest 50 rows), which is
  enough for a 60 s window.
- Each `div.submission-row`: `remote_id` = `@id`; `submitted_at` = `.sub-main .time span[data-iso]/@data-iso`;
  status text = `.state .status` text (one of `QU`, `P`, `G` or a result code); language = `.state .language` text;
  handle = `.sub-info a[href^="/user/"]` text.
- State: status `QU` or `P` → `QUEUED`; `G` → `JUDGING`; otherwise `DONE` with `result` = status text (already our
  codes). If the text is not one of our codes → IE.
- Points: `.score` text `"a / b"` → `case_points=a`, `case_total=b` (accept `,` or `.` as decimal separator);
  text `---` (IE/CE/AB) → `0/0`.
- Time: `.sub-usage .time/@title`, e.g. `"0.0101s"` → float seconds; memory `.sub-usage .memory` text, e.g.
  `"712.00 KB"`, `"1.50 MB"` → KB (accept `,` decimals; units KB/MB/GB); `---` or missing → `None`.

### 5.5. Per-site constants

| | Codeforces | AtCoder | VNOJ |
|---|---|---|---|
| `min_interval` | 2 s | 2 s | 2 s |
| `lists_pending` | True | False | True |
| `lag` | 15 s | 600 s | 15 s |
| `search_delays` (from click) | 15, 30, 75 | 180, 360, 600, 900 | 15, 30, 75 |
| `search_deadline` (from click) | 10 min | 30 min | 10 min |
| `verify_codes` (random pool) | `4A`, `1A`, `71A`, `158A`, `231A`, `282A`, `263A`, `50A` | `abc086/abc086_a`, `abc081/abc081_a`, `abc087/abc087_b`, `abc083/abc083_b`, `abc088/abc088_b` | `post` |

## 6. State machine (`machine.py`, pure, fully unit-tested)

Constants: `WINDOW = 60`, `SKEW = 5`, retry delay after a failed fetch `RETRY = 30`,
`QUEUED_DELAYS = [60, 120, 240, 300]`, `QUEUED_DEADLINE = 30 min` (from entering `QUEUED`),
`JUDGING_DELAYS = [15, 30, 60, 120, 240, 300]`, `JUDGING_DEADLINE = 20 min` (from entering `JUDGING`).
A delay list repeats its last element when exhausted.

Input: a plain snapshot of the row (`state, window_start, window_end, remote_id, attempt, deadline, created_at`), the
site class, `now`, and either `results: list[RemoteResult]` (fetch succeeded) or `fetch_failed=True`, plus
`claimed_ids: set[str]` (remote ids claimed by **other** rows on this site).
Output: a `Decision` dataclass, one of:

| Decision | Fields |
|---|---|
| `Wait` | `next_check_at`, `attempt` |
| `Match` | `result: RemoteResult` (the service then applies the result's state immediately, see below) |
| `Update` | `state` (`QUEUED`/`JUDGING`), `next_check_at`, `attempt`, `deadline` |
| `Done` | `result: RemoteResult` |
| `Abandon` | – |
| `Stale` | `reason` |

Rules:

**SEARCHING**

1. `fetch_failed` → if `now >=` the search deadline (`deadline` when set by a recheck, else
   `created_at + search_deadline`) → `Stale('fetch_failed')`; else `Wait(now + RETRY)` (attempt unchanged).
2. Candidates = results with matching `remote_code`, `window_start <= submitted_at <= window_end`,
   `remote_id not in claimed_ids`. Sort by `(submitted_at, int(remote_id))`.
3. If `lists_pending` is False and `now < window_end + lag` → `Wait(next search time)` even if candidates exist
   (an earlier submission may still be judging and not listed yet).
4. Candidates non-empty → `Match(first)`.
5. Empty and `now >= window_end + lag` → `Abandon`.
6. Empty otherwise → `Wait(next search time)`.

"Next search time" = `created_at + search_delays[attempt + 1]` (last element repeated); `attempt += 1`; never
earlier than `now + 5 s`.

**After `Match`** the service stores `remote_id/url/language` and then evaluates the matched result as below
(`QUEUED`/`JUDGING`/`DONE`) in the same transaction.

**QUEUED / JUDGING** (row has `remote_id`)

1. `fetch_failed` → past `deadline` → `Stale('queue_timeout' | 'judging_timeout')`; else `Wait(now + RETRY)`.
2. Look up `remote_id` in results. Not found → past `deadline` → `Stale('not_listed')`; else `Wait(now + RETRY)`.
3. Found and `DONE` → `Done(result)`.
4. Found and its state differs from the row's → `Update(new state, attempt=0, next_check_at=now + delays[0],
   deadline=now + that state's deadline)`.
5. Same state → past `deadline` → `Stale(...)`; else `Wait(now + delays[attempt + 1], attempt + 1)`.

**DONE / STALE**: never processed by the tick (`next_check_at` is `NULL`).

## 7. Service layer (`service.py`)

### 7.1. Mirroring into `Submission`

| Remote state | `Submission.status` | `result` | Events |
|---|---|---|---|
| `SEARCHING`, `QUEUED` | `QU` | `NULL` | none (row creation posts one update) |
| `JUDGING` | `G` | `NULL` | `sub_{secret}` `{'type': 'grading-begin'}` + `judgeapi._post_update_submission(sub)` |
| `DONE`, result `CE` | `CE` | `CE` | `{'type': 'compile-error'}` + `_post_update_submission(sub, done=True)` |
| `DONE`, other | `D` | result | via `finalize_graded_submission` (§8) + `_post_update_submission(sub, done=True)` |
| `STALE` | `IE` | `IE` | `{'type': 'internal-error'}` + `_post_update_submission(sub, done=True)`; `error` = human-readable reason |
| Abandoned | row deleted | – | `{'type': 'remote-abandoned'}` posted **before** deleting |

On `DONE` (not CE): set `case_points`, `case_total`, `time`, `memory`, `judged_date=now`, `status='D'`,
`result`, and `points` exactly like the bridge does:
`points = round(case_points / case_total * problem.points, 3) if case_total > 0 else 0`; if `not problem.partial` and
`points != problem.points` → `0`. Then call `finalize_graded_submission(submission, consumed_credit=None)`.

On `Match`: also set `SubmissionSource.source = remote_url` (see §9.1).

### 7.2. `create_click(profile, problem, contest_problem, participation) -> Submission`

Called by the click view inside `transaction.atomic()` **after** all checks (§9.2). Creates, in order:
`Submission(user, problem, language=REMOTE, status='QU')` with contest fields set exactly like
`handle_submission_post` (`contest_object`, `locked_after` when live); `ContestSubmission` if in contest;
`SubmissionSource(source='')`; `RemoteSubmission(state='SEARCHING', judge, handle, remote_code,
window_start=date-SKEW, window_end=date+WINDOW, attempt=0, next_check_at=date+search_delays[0],
deadline=None)`. `date` = the saved `Submission.date`. After commit: `judgeapi._post_update_submission(sub)`.

### 7.3. `tick(now=None, time_budget=8.0)`

1. Lock: `cache.add('remote_judge:tick', 1, timeout=60)`; not acquired → return. Always `cache.delete` in `finally`.
2. Load due rows: `RemoteSubmission.objects.filter(next_check_at__lte=now).order_by('next_check_at')[:200]`
   with `select_related('submission__problem')`.
3. Group by `(judge, handle.lower())`. Process groups in order of their earliest `next_check_at`. Stop starting new
   groups when `time_budget` is used up (remaining rows stay due for the next tick).
4. Per group: `since = min(window_start) - 60 s`; `codes = {row.remote_code}`; call `site.fetch(handle, codes, since)`
   (`wait=2`). `FetchError` → every row of the group gets `fetch_failed=True` decisions.
5. `claimed_ids` = `remote_id`s of other `RemoteSubmission` rows on this site among the fetched ids (one query per group).
6. For each row (ordered by `window_start`, so earlier clicks claim first), compute the decision and apply it in its own
   `transaction.atomic()` with `select_for_update()` on the row (re-check that it is still due and not `DONE`/`STALE`).
   An `IntegrityError` on `(judge, remote_id)` → treat as "not found" for this tick (`Wait(now + RETRY)`).
7. Log one line per group at INFO (`judge.remote_judge` logger): site, handle, rows, outcome counts. Errors at WARNING.

### 7.4. `recheck(remote_submissions)` (admin action)

For each `STALE` row: if `remote_id` is `NULL` → `state=SEARCHING`; else `state=JUDGING`. Set `attempt=0`,
`next_check_at=now`, `deadline=now + JUDGING_DEADLINE` for the polling states, `stale_reason=''`.
Reset the `Submission`: `status='QU'` (or `'G'`), `result=None`, `error=None`. For SEARCHING rechecks the window is
**not** moved; the search deadline counts from **now** (store it in `deadline`; rule 1 of SEARCHING uses
`deadline` when set, `created_at + search_deadline` otherwise).

### 7.5. Celery task

`judge/tasks/remote_judge.py`:

```python
@shared_task
def remote_judge_tick():
    from judge.remote_judge.service import tick
    tick()
```

Import it in `judge/tasks/__init__.py`. Add to `app.conf.beat_schedule` in `dmoj/celery.py`:

```python
'remote-judge-tick': {
    'task': 'judge.tasks.remote_judge.remote_judge_tick',
    'schedule': 10.0,
    'options': {'expires': 10},
},
```

## 8. Shared final step (refactor, D13)

New `judge/utils/grading.py`:

```python
def finalize_graded_submission(submission, consumed_credit=None):
    problem = submission.problem
    if problem.is_public and not problem.is_organization_private:
        submission.user._updating_stats_only = True
        submission.user.calculate_points()

    problem._updating_stats_only = True
    problem.update_stats()
    submission.update_contest()
    if consumed_credit is not None:
        submission.update_credit(consumed_credit)

    finished_submission(submission)

    event.post('sub_%s' % submission.id_secret, {'type': 'grading-end'})
    if hasattr(submission, 'contest'):
        participation = submission.contest.participation
        event.post('contest_%d' % participation.contest_id, {'type': 'update'})
```

In `JudgeHandler.on_grading_end`, replace the block from `if problem.is_public and not problem.is_organization_private:`
through the `event.post('contest_%d' …)` with `finalize_graded_submission(submission, total_time)`. The json log line,
`submission.save()` and the final `self._post_update_submission(...)` stay where they are. Statement order must be
identical to today. Nothing else in `judge_handler.py` changes.

## 9. Web side

### 9.1. Guards for remote submissions

A submission is remote iff `submission.language.key == 'REMOTE'` (cheap: `language__key` is already in
`submission_related`'s `.only()`). Add `Submission.is_remote` property returning that.

- `Submission.judge()`: if `self.is_remote` → return without doing anything (covers every rejudge path in §3.2).
  Use the submission's language, not the problem's flag, so old locally judged submissions of a problem that was later
  made remote can still be rejudged.
- `Submission.abort()`: if `self.is_remote` → return.
- `SubmissionSource.get_object` and `SubmissionSourceDownload.get_object`: remote → `Http404`. `SubmissionSourceDiff`:
  exclude remote submissions from the compared set.
- `ProblemSubmit.dispatch`: if the problem is remote → redirect to `problem_detail` (covers `/submit` and `/resubmit/<id>`).
  Load the problem with `Problem.objects.filter(code=kwargs['problem']).values_list('remote_judge', flat=True)`; keep
  the existing `old_submission` logic unchanged.
- `templates/submission/row.html`: when `submission.is_remote`, hide "source", "download" and "rejudge" links.
- `templates/submission/status.html`: when remote, hide View source / Download / Resubmit / Rejudge / Abort, and show
  `"{{ site name }} · {{ handle }} · View on {{ site name }}"` (link to `remote_url` if set) plus `remote_language`.
  In the event switch add `case 'remote-abandoned':` that replaces the test-case area with
  "No submission from {handle} was found on {site} within 60 seconds of this click. This attempt was discarded."
  and a link back to the problem. (The page must not reload, since the row no longer exists.)
- `templates/submission/status-testcases.html`: for remote submissions render no test cases, just one line per state:
  SEARCHING "Waiting for your submission on {site}…", QUEUED "In queue on {site}…", JUDGING "Judging on {site}…",
  DONE nothing extra (the header already shows result/time/memory), STALE the `error` text.
- `templates/contest/contest-all-problems.html`: for remote problems the submit button links to `problem_detail`.

### 9.2. Click endpoint

URL in the `problem/<str:problem>` include: `path('/remote-submit', problem.ProblemRemoteSubmit.as_view(),
name='problem_remote_submit')`. View `ProblemRemoteSubmit(LoginRequiredMixin, ProblemMixin, ProblemSubmitMixin, View)`,
POST only, JSON responses. Checks in this order (first failure wins):

| Check | Response |
|---|---|
| problem not remote | 404 |
| user banned from the problem (`banned_users`, unless superuser) | 403 `{"error": "..."}` |
| no **verified** `RemoteAccount` for `(profile, problem.remote_judge)` | 403 |
| in contest and `self.remaining_submission_count == 0` | 403 |
| `DMOJ_SUBMISSION_LIMIT`: same query and permission bypass (`judge.spam_submission`) as `handle_submission_post` | 429 |
| rate limit: inside the transaction, `Profile.objects.select_for_update().get(id=profile.id)`, then any `Submission` of this user on this problem with `date > now - WINDOW` and `language.key == 'REMOTE'` | 429 `{"error": ..., "retry_after": seconds}` |

Not applied (on purpose): `allowed_languages`, organization credit.
Then `create_click(...)` and return `200 {"submission_url": reverse('submission_status', ...)}`.
If `settings.VNOJ_OFFICIAL_CONTEST_MODE`, log the IP exactly like `handle_submission_post`.


### 9.3. Problem page

`ProblemDetail.get_context_data`, only when `problem.is_remote` and the user is authenticated, adds:
`remote_site` (site object), `remote_account` (the user's account for this site or `None`),
`remote_cooldown` (`max(0, WINDOW - seconds since this user's latest REMOTE submission on this problem)`, int).

`problem.html` `{% block info_float %}`: if `problem.is_remote`, render instead of the existing submit buttons:

- verified account and (not in contest or `submissions_left > 0`): the D11 link, class
  `unselectable button full remote-submit`, `data-record-url="{{ url('problem_remote_submit', problem.code) }}"`,
  `data-cooldown="{{ remote_cooldown }}"`, label "Submit on {site}". Keep the "N submissions left" line.
- otherwise a disabled button (no `href`) plus the reason: "Link your {site} account to submit" (link to the account
  page) or "0 submissions left".

JS (inline in `problem.html`, jQuery is available): on click of `.remote-submit` (do **not** call `preventDefault`;
if the button is in cooldown, call `preventDefault` and do nothing) → `$.ajax` POST to `data-record-url` with header
`X-CSRFToken`; success → `window.location.href = data.submission_url`; failure → show `responseJSON.error` in a
`<div class="remote-submit-error">` under the button, prefixed with "Not recorded. Do not submit on {site} now.", and
if `retry_after` is present start the countdown. Countdown: disable the button and show "Submit on {site} (Ns)",
ticking every second, re-enable at 0. Start it on page load when `data-cooldown > 0`.

### 9.4. Linked accounts page

URL `path('edit/remote-accounts/', remote_judge.remote_accounts, name='user_remote_accounts')`, login required, in new
`judge/views/remote_judge.py`, template `templates/user/remote-accounts.html` (extends the same base as
`edit-profile.html`). Add a link to it on `edit-profile.html` next to the existing account-security links.

One block per site:

- no account / not verified: a form with `handle` and button "Start verification" (POST `action=start`). This
  creates/updates the `RemoteAccount` (`handle`, `verified_at=None`, `verify_started_at=now`,
  `verify_code=random.choice(site.verify_codes)`). The page then shows: "Within 5 minutes, submit any code that
  **fails to compile** to {problem link} from {handle}, then press Verify." (AtCoder adds: "AtCoder results reach us
  about 5 minutes late; if Verify fails, try again a few minutes later.") plus a "Verify" button (POST `action=verify`)
  and a "Start again" button (new random problem, new start time).
- verified: handle, verified date, and "Unlink" (POST `action=unlink`, deletes the row). Changing the handle requires
  unlinking first.

`action=verify`:

1. Per-user rate limit `cache.add(f'remote_judge:verify:{profile.id}', 1, timeout=30)`; not acquired → message
   "Please wait 30 seconds between checks."
2. `now > verify_started_at + REMOTE_JUDGE_VERIFY_WINDOW + site.lag` → message "Verification expired, start again."
3. `site.fetch(handle, {verify_code}, since=verify_started_at)` with `wait=5`. `FetchError` → "{site} is not
   reachable right now, try again later."
4. Success iff some result has `state == 'DONE'`, `result == 'CE'`, `remote_code == verify_code` and
   `verify_started_at <= submitted_at <= verify_started_at + REMOTE_JUDGE_VERIFY_WINDOW`. Otherwise "No compile error
   from {handle} on that problem yet." 
5. On success: if another user has a verified account with the same site and handle (case-insensitive) → refuse
   ("This handle is already linked to another account."). Otherwise set `handle` = result's canonical handle,
   `verified_at = now`.

### 9.5. Admin

- `ProblemAdmin`: new fieldset `(_('Remote judge'), {'fields': ('remote_judge', 'remote_code')})`. `ProblemForm.clean`:
  both set or both empty; `remote_code` normalised by `get_remote_judge(key).parse_code`.
- `RemoteAccountAdmin`: list `user, judge, handle, verified_at`; filter `judge`, verified yes/no; search `handle`,
  `user__user__username`.
- `RemoteSubmissionAdmin`: list `submission, judge, handle, remote_code, state, stale_reason, next_check_at`; filters
  `judge`, `state`, `stale_reason`, `submission__contest_object` (contest key); date hierarchy `submission__date`;
  read-only everything; action "Recheck selected stale submissions" → `recheck()`. Requires `judge.rejudge_submission`.

## 10. Settings

In `dmoj/settings.py` (defaults; a deployment may override them in `local_settings.py`):

```python
REMOTE_JUDGE_WINDOW = 60
REMOTE_JUDGE_SKEW = 5
REMOTE_JUDGE_VERIFY_WINDOW = 300
```

`constants.py` reads these via `settings`. Per-site constants (§5.5) stay in code.

## 11. Tests (`judge/tests/test_remote_judge_*.py`, fixtures in `judge/tests/fixtures/remote_judge/`)

No test may touch the network: patch `requests.get` (or `RemoteJudge.http_get`).

| ID | Test |
|---|---|
| T1 | CF parser: fixture from Appendix A.1 → correct `RemoteResult`s (AC, WA, pending without verdict, TESTING, CE); gym URLs for contest ≥ 100000; `parse_code` accepts `1234A`, `1234b1` and the three URL forms of §5.2, rejects `abc` and `https://codeforces.com/blog/entry/1`; `submit_url('1234A')` is `…/contest/1234/submit/A`, `submit_url('100001C')` is `…/gym/100001/submit/C`. |
| T2 | AtCoder parser: A.2 fixture; `RE`→RTE, `QLE`→WA; match on `problem_id` across contests; `parse_code`. |
| T3 | VNOJ parser: A.3 fixture (graded AC, WA, a spinner/`QU` row, a `G` row, a `---` CE row, `1,50 MB` memory). |
| T4 | `http_get`: slot prevents a second request inside `min_interval`; 429 sets cooldown with doubling; success resets level; cooldown short-circuits without calling `requests.get`. Use `LocMemCache` and a fake clock (patch `time.sleep`/`time.monotonic` as needed). |
| T5 | Machine SEARCHING: earliest wins; boundaries `window_start`/`window_end` inclusive; submission at `click − 6 s` ignored; claimed ids skipped; `lists_pending=False` waits until `window_end + lag` even with a candidate; `Abandon` only after `window_end + lag`; fetch failure → `Wait(+30 s)` then `Stale('fetch_failed')` after the deadline; schedule follows `search_delays`. |
| T6 | Machine QUEUED/JUDGING: transitions and attempt reset; delay sequences; each deadline → the right stale reason; `not_listed`. |
| T7 | Service with DB: click → tick (mocked fetch) → `DONE` AC updates `Submission` (status D, result, points, case points) and calls `finalize_graded_submission`; CE path; STALE path sets IE; ABANDON deletes `Submission`, `ContestSubmission`, `RemoteSubmission`, `SubmissionSource`. |
| T8 | Click view: 403 without verified account; 403 banned; 403 contest limit reached; 429 within 60 s (`retry_after`); 429 when the user already has `DMOJ_SUBMISSION_LIMIT` pending submissions (remote or normal); 200 creates rows with `language.key == 'REMOTE'`. |
| T9 | Guards: `Submission.judge()` and `abort()` are no-ops for remote; source/download views 404; `/submit` on a remote problem redirects. |
| T10 | Verification: success with a CE on the picked problem inside the window; refuse a CE before start, after the window, on another problem, or when the handle is verified by another user; expiry message after window + lag; canonical handle stored; second Verify within 30 s is throttled. |
| T11 | Contest: an ICPC contest with one remote problem; a DONE WA then DONE AC give the same penalty/score as two bridge-judged submissions with the same results and dates; a pending remote row does not change the scoreboard. |
| T12 | Bridge regression: existing tests pass unchanged (`judge/tests/test_judge_list.py` etc.); add one test calling `on_grading_end` on a fake handler with test cases and asserting the same `Submission` fields and that `update_credit` received `total_time`. |

## 12. Milestones (implement in this order)

| M | Content | Done when |
|---|---|---|
| M1 | Models, migration (+ `REMOTE` language), `registry`, `constants`, admin fields on Problem | `makemigrations --check` clean, admin can save a remote problem |
| M2 | `base.py` + three site modules + T1–T4 | parsers and throttle tests pass |
| M3 | `machine.py` + T5–T6 | pure tests pass |
| M4 | §8 refactor + T12 | bridge tests unchanged and passing |
| M5 | `service.py`, Celery task, beat entry + T7, T11 | |
| M6 | Click endpoint, guards, templates, JS + T8–T9 | |
| M7 | Linked accounts page, verification, admin for accounts/submissions + T10 | |
| M8 | `flake8` clean, full `python manage.py test judge urlshortener` (if MySQL is available locally; otherwise record that it was not run) | |

## 13. Report

Write `docs/PLANS/remote-judge/VALIDATION_PLAN_v1.md`: per milestone what was done, files touched, test commands and
their real output (counts of pass/fail), anything not run and why, and every place where the code forced a deviation
from this spec. Do not claim a test passed unless its output is in the report.

## Appendix A. Sample payloads (real structure, anonymised; use as fixture basis)

### A.1. Codeforces `user.status` (trimmed)

```json
{"status": "OK", "result": [
  {"id": 401152398, "contestId": 2286, "creationTimeSeconds": 1796616241, "relativeTimeSeconds": 480841,
   "problem": {"contestId": 2286, "index": "H", "name": "N Problems During K Days", "type": "PROGRAMMING", "tags": []},
   "author": {"contestId": 2286, "participantId": 251755858, "members": [{"handle": "Example_User"}],
              "participantType": "CONTESTANT", "ghost": false, "startTimeSeconds": 1796135400},
   "programmingLanguage": "Kotlin 2.2", "verdict": "OK", "testset": "TESTS", "passedTestCount": 51,
   "timeConsumedMillis": 218, "memoryConsumedBytes": 2252800},
  {"id": 401152364, "contestId": 2286, "creationTimeSeconds": 1796616191, "...": "...",
   "verdict": "WRONG_ANSWER", "passedTestCount": 3, "timeConsumedMillis": 46, "memoryConsumedBytes": 0}
]}
```

A pending submission has no `verdict` key; one being tested has `"verdict": "TESTING"`. Errors look like
`{"status": "FAILED", "comment": "handle: User with handle x not found"}` (HTTP 400).

### A.2. AtCoder Problems `user/submissions` item

```json
{"id": 81191583, "epoch_second": 1795963489, "problem_id": "abc300_a", "contest_id": "abc300",
 "user_id": "example_user", "language": "C++ 23 (gcc 12.2)", "point": 100.0, "length": 1465,
 "result": "AC", "execution_time": 2}
```

The response is a JSON array (max 500 items per call).

### A.3. VNOJ submission row (from `/problem/post/submissions/{handle}/`, `Accept-Language: en`)

```html
<div class="submission-row" id="14119246">
<div class="sub-result AC">
    <div class="score">6 / 6</div>
    <div class="state">
        <span title="Accepted (AC)" class="status">AC</span> |
        <span class="language">C++17</span>
    </div>
</div>
<div class="sub-main">
    <div class="sub-info">
        <div>
            <span class="rating rate-none"><a href="/user/example_user" style="display: inline-block;">example_user</a></span>
            <br class="xs-br">
            <span class="time"><span data-iso="2026-12-07T08:55:44.091923+00:00" class="time-with-rel" title="..." data-format="{time}">...</span></span>
        </div>
    </div>
</div>
<div class="sub-usage">
    <div title="0.010136565892025828s" class="time">0.01s</div>
    <div class="memory">712.00 KB</div>
</div>
</div>
```

Pending rows (same template as our `templates/submission/row.html`): `.score` contains
`<i class="fa fa-spinner fa-pulse grading-spinner"></i>` and `.status` text is `QU`, `P` or `G`. IE/CE/AB rows have
`.score` text `---`. Partially accepted rows have class `_AC` on `.sub-result` and status text `PAC`.
