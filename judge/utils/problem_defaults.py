"""Default values for new problems, shared by the site create pages, Django admin and the bundle importer."""
from django.conf import settings

from judge.models import Language, ProblemGroup, ProblemType


def _by_name_or_first(model, name):
    """The row of `model` called `name`; else the one with the lowest id; None when the table is empty."""
    return model.objects.filter(name=name).first() or model.objects.order_by('id').first()


def default_problem_group():
    return _by_name_or_first(ProblemGroup, settings.DMOJ_PROBLEM_DEFAULT_GROUP)


def default_problem_type():
    return _by_name_or_first(ProblemType, settings.DMOJ_PROBLEM_DEFAULT_TYPE)


def default_languages():
    return Language.objects.filter(include_in_problem=True)


def problem_initial():
    """Initial form values for a new problem. Group and types are left out when their tables are empty."""
    initial = {
        'time_limit': settings.DMOJ_PROBLEM_DEFAULT_TIME_LIMIT,
        'memory_limit': settings.DMOJ_PROBLEM_DEFAULT_MEMORY_LIMIT,
        'points': settings.DMOJ_PROBLEM_DEFAULT_POINTS,
        'partial': settings.DMOJ_PROBLEM_DEFAULT_PARTIAL,
    }
    group = default_problem_group()
    if group is not None:
        initial['group'] = group.pk
    problem_type = default_problem_type()
    if problem_type is not None:
        initial['types'] = [problem_type.pk]
    return initial
