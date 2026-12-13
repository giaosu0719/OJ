# DEPLOY_v2 — Problem pipeline v2

Deployment checklist for [PLAN_v2](PLAN_v2.md).

## What changes

- No database migration, no new Python package, no static, compress or translation step.
- New settings, all optional (defaults in `dmoj/settings.py`): `DMOJ_PROBLEM_DEFAULT_TIME_LIMIT`,
  `DMOJ_PROBLEM_DEFAULT_MEMORY_LIMIT`, `DMOJ_PROBLEM_DEFAULT_POINTS`, `DMOJ_PROBLEM_DEFAULT_PARTIAL`,
  `DMOJ_PROBLEM_DEFAULT_GROUP`, `DMOJ_PROBLEM_DEFAULT_TYPE`. They only set initial values of the problem create pages
  and of bundles that omit them.
- The site's problem create page now starts with partial points **off** (it used to start on) and 0 points.
- API `api_version` is `1.1`; every v1 request keeps working.

## Steps

1. Pull, restart the web workers and Celery (worker and beat). The bridge and the event daemon do not use the changed
   code.
2. Make sure 500 errors are logged (below). Without it, a server error leaves no traceback anywhere when `DEBUG` is
   off and `ADMINS` is empty.
3. Check on the site: create an organization as a user without the "Administer organizations" permission (the creator
   must become its admin), edit it, add members from its users page.
4. Custom checkers and interactors need judges that ship `testlib.h` (VNOI judge images install it with
   `.docker/download_testlib_and_precompile`) and support `CPP20`.

## Logging server errors

Add to `local_settings.py` (merge with an existing `LOGGING` if there is one):

```python
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {
        'file': {'format': '%(levelname)s %(asctime)s %(name)s %(message)s'},
    },
    'handlers': {
        'console': {'level': 'INFO', 'class': 'logging.StreamHandler', 'formatter': 'file'},
    },
    'loggers': {
        'django.request': {'handlers': ['console'], 'level': 'ERROR', 'propagate': False},
        'judge.organization': {'handlers': ['console'], 'level': 'WARNING', 'propagate': False},
    },
}
```

With uwsgi, stderr goes to the uwsgi log. `judge.organization` logs a warning when the `GROUP_PERMISSION_FOR_ORG_ADMIN`
group is missing (organization admins then get no permissions from it; create the group in Django admin to give them
some).

## Rollback

Check out the previous commit and restart the same processes. Problems imported with a custom checker, an interactor
or as remote problems keep working: they use existing model fields.
