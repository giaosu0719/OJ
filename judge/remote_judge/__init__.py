def get_remote_language():
    from judge.models import Language
    from judge.remote_judge.constants import REMOTE_LANGUAGE_DEFAULTS, REMOTE_LANGUAGE_KEY
    language, _ = Language.objects.get_or_create(key=REMOTE_LANGUAGE_KEY, defaults=REMOTE_LANGUAGE_DEFAULTS)
    return language
