from celery import shared_task


@shared_task
def remote_judge_tick():
    from judge.remote_judge.service import tick
    tick()
