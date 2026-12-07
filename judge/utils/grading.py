from judge import event_poster as event
from judge.caching import finished_submission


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
