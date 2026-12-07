# DEPLOY_v1: Remote judge, deployment and operations

For any site deploying branch `remote-judge` (PLAN_v1). Assumes the usual setup: uwsgi, the bridge (`runbridged`),
a Celery worker and Celery beat, the event daemon.

## Before

1. **Outbound access.** From the server, each line should print 200:

   ```sh
   UA=mkoj-remote-judge/1.0
   curl -s -o /dev/null -w "%{http_code} codeforces\n" -A $UA "https://codeforces.com/api/user.info?handles=tourist"
   curl -s -o /dev/null -w "%{http_code} kenkoooo\n" -A $UA "https://kenkoooo.com/atcoder/atcoder-api/v3/user/submissions?user=chokudai&from_second=4102444800"
   curl -s -o /dev/null -w "%{http_code} atcoder\n" -A $UA "https://atcoder.jp/users/chokudai/history/json"
   curl -s -o /dev/null -w "%{http_code} vnoj\n" -A $UA "https://oj.vnoi.info/problem/post"
   ```

   A site may block the server's address (for example a Cloudflare challenge: 403 with `cf-mitigated: challenge`,
   page title "Just a moment..."). Pause that site (below) and ask its operators; if they agree to traffic through
   another network, set `REMOTE_JUDGE_PROXIES` for that site only. Do not work around a block they have not agreed to.
2. **Back up the database** (`mysqldump`) and `local_settings.py`.
3. **Pick a quiet time**: no contest running and no submission being graded. Restarting the bridge interrupts grading
   in progress (such a submission needs a rejudge).

## Deploy

1. Update the code. No new Python packages are needed.
2. In `local_settings.py`, set `REMOTE_JUDGE_PAUSED` / `REMOTE_JUDGE_PROXIES` if a check above failed, **before**
   restarting anything.
3. `python manage.py migrate`: applies `judge.0243_remote_judge` (adds `remote_judge`/`remote_code` to problems, two
   new tables, the `REMOTE` language) and `judge.0244_remoteaccount_rating`. Rehearsed forward, back to 0242 and
   forward again on MySQL 8 with existing languages: exactly one `REMOTE` row.
4. `python manage.py collectstatic --noinput`: three new logos in `resources/remote_judge/`. No stylesheet changes.
5. Restart **all four**: uwsgi, the Celery worker (new tasks), **Celery beat** (new schedule entries:
   `remote-judge-tick` every 10 s, `remote-judge-ratings` hourly at :17), and the bridge (shared final step
   `finalize_graded_submission` moved out of `judge_handler.py`; behaviour unchanged).

## Check after deploy

- Admin, Remote submissions: no warning about a site, except those you paused on purpose.
- Celery worker log: `remote_judge_tick ... succeeded` every 10 s.
- Normal judging: submit one solution to a normal problem and see it graded (bridge refactor).
- Make a remote problem (admin, "Remote judge" fieldset; a Codeforces URL is accepted), link an account
  (Edit profile, Linked judge accounts), click Submit, submit on the site, see the verdict. A paused site's problems
  show "Submitting to ... is paused for now".
- The site logo shows on a profile with a linked account (otherwise `collectstatic` was missed).

## Settings

| Setting | Default | Meaning |
|---|---|---|
| `REMOTE_JUDGE_PAUSED` | `[]` | Site keys (`codeforces`, `atcoder`, `vnoj`) that get no requests at all; their Submit buttons show "paused". |
| `REMOTE_JUDGE_PROXIES` | `{}` | Per-site HTTP proxy, e.g. `{'vnoj': 'http://10.0.0.2:8888'}`. Only that site's requests (verdicts, verification, ratings) use it; a proxy that is down counts as the site being unreachable. |

Changing either needs a restart of uwsgi, the Celery worker and beat.

## Operations

| Situation | What happens on its own | What to do |
|---|---|---|
| A site is slow, errors (403/429/5xx), times out, or returns a page we cannot read | That site gets no requests for 30 s, doubling per failure up to 10 min; the first success resets it. Admin shows a warning. Pending clicks wait; after 10 min of failures they become STALE (shown as internal error, not scored) | Usually nothing. Once the site is back: admin, Remote submissions, filter State = Stale, action "Recheck". |
| A site changes its pages/API or blocks us | Same as above, repeatedly; errors with tracebacks in the Celery worker log (`unreadable response`) | Pause it in `REMOTE_JUDGE_PAUSED`, restart uwsgi + Celery worker + beat. Remove and restart to resume; waiting clicks are then handled (abandoned or matched as usual). |
| Event daemon down | Live updates missing; logged, nothing else fails | Restart it. |
| A bug in our code for one row | Logged with traceback; that row retried every 30 s; other rows unaffected | Fix and deploy. |
| Codeforces queue during their rounds | A matched submission may stay "In queue" longer than 30 min, then STALE | Recheck later. |
| Verdict changed on the remote site after we recorded it (hacks, rejudge) | Not followed: a recorded verdict is final | Rejudge is not possible; adjust manually if it matters. |

Request budgets (shared by verdict polling, verification and ratings, across all processes through the cache; use a
shared cache such as memcached or Redis, not a per-process one): Codeforces, VNOJ, AtCoder each at most one request
per 3 s. Ratings refresh: at most 20 accounts per site per run and 2 minutes per run. Verification makes one request
(blocks one web worker up to ~20 s if the site hangs; then the site cools down and further attempts fail fast).

Logging: the code logs to `judge.remote_judge` (INFO per tick, WARNING and above for problems). To keep the INFO lines,
add a logger for it in `local_settings.py` `LOGGING`, e.g.
`'judge.remote_judge': {'handlers': ['bridge'], 'level': 'INFO', 'propagate': True}`.

## Rollback

- **Fast, no code change:** pause all three sites. Nothing is sent anywhere; normal judging is untouched.
- **Full:** `python manage.py migrate judge 0242`, check out the previous commit, restart the four processes. This
  drops the remote tables and the problems' remote fields (remote problems become ordinary problems without test
  data). Clicks already recorded stay as submissions in the `REMOTE` language with no source.
