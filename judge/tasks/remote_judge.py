from celery import shared_task


@shared_task
def remote_judge_tick():
    from judge.remote_judge.service import tick
    tick()


@shared_task
def remote_judge_refresh_ratings():
    from judge.remote_judge.ratings import refresh_ratings
    refresh_ratings()
