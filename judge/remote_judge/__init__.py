def get_remote_language():
    from judge.models import Language
    from judge.remote_judge.constants import REMOTE_LANGUAGE_KEY
    return Language.objects.get(key=REMOTE_LANGUAGE_KEY)
