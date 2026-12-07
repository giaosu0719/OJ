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


def get_remote_judge(key):
    """Return the singleton RemoteJudge for `key`. Raises KeyError for unknown keys."""
    if key not in _instances:
        _instances[key] = import_string(_CLASSES[key])()
    return _instances[key]
