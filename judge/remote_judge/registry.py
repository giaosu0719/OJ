from django.conf import settings
from django.utils.module_loading import import_string

# Must not import models (judge.models.problem imports this module).
REMOTE_JUDGE_CHOICES = (
    ('codeforces', 'Codeforces'),
    ('atcoder', 'AtCoder'),
    ('vnoj', 'VNOJ'),
)

_CLASSES = {
    'codeforces': 'judge.remote_judge.codeforces.Codeforces',
    'atcoder': 'judge.remote_judge.atcoder.AtCoder',
    'vnoj': 'judge.remote_judge.vnoj.VNOJ',
}

_instances = {}


def is_paused(key):
    """Sites listed in settings.REMOTE_JUDGE_PAUSED get no requests at all: no clicks, polling, verification or
    ratings. An emergency switch, e.g. when a site blocks us or changes its pages."""
    return key in getattr(settings, 'REMOTE_JUDGE_PAUSED', ())


def paused_judges():
    return [key for key, _ in REMOTE_JUDGE_CHOICES if is_paused(key)]


def get_remote_judge(key):
    """Return the singleton RemoteJudge for `key`. Raises KeyError for unknown keys."""
    if key not in _instances:
        _instances[key] = import_string(_CLASSES[key])()
    return _instances[key]
