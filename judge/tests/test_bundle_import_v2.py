import json
import os
import shutil
from unittest.mock import patch

import yaml
from django.conf import settings
from django.core.files.base import ContentFile
from django.test import TestCase, override_settings

from judge.models import Problem, ProblemData, ProblemGroup, ProblemTestCase, Solution, problem_data_storage
from judge.models.tests.util import create_organization, create_problem_group, create_user
from judge.remote_judge.registry import get_remote_judge
from judge.services.bundles import BundleImportError, import_problem_bundle
from judge.utils.problem_bundle import BundleCase, BundleCustomChecker, BundleFile, KIND_INTERACTIVE, KIND_LOCAL, \
    KIND_REMOTE, ProblemBundle
from judge.utils.problem_data import ProblemDataCompiler

CHECKER_SOURCE = b'#include "testlib.h"\nint main() {}\n'
INTERACTOR_SOURCE = b'#include "testlib.h"\nint main() {}\n'
CASES = [
    BundleCase(input_file='tests/01.in', output_file='tests/01.out', points=40, is_pretest=True),
    BundleCase(input_file='tests/02.in', output_file='tests/02.out', points=60, is_pretest=False),
]


def make_bundle(code, **overrides):
    fields = dict(
        code=code,
        name='Sum of two numbers',
        time_limit=1.0,
        memory_limit=262144,
        points=100,
        partial=True,
        checker='standard',
        checker_args={},
        statement='Add $a$ and $b$.',
        editorial=None,
        tags=[],
        tests=list(CASES),
        solutions={},
        test_zip=b'zip-bytes',
    )
    fields.update(overrides)
    return ProblemBundle(**fields)


def custom_bundle(code, file_name='checker.cpp', checker_type='testlib', points_as_percentage=False, **overrides):
    return make_bundle(code, checker='bridged', custom_checker=BundleCustomChecker(
        type=checker_type,
        file=BundleFile(name=file_name, data=CHECKER_SOURCE),
        points_as_percentage=points_as_percentage,
    ), **overrides)


def interactive_bundle(code, **overrides):
    interactor = BundleFile(name='interactor.cpp', data=INTERACTOR_SOURCE)
    return make_bundle(code, kind=KIND_INTERACTIVE, interactor=interactor, **overrides)


def remote_bundle(code, remote_code='1234A', **overrides):
    return make_bundle(code, kind=KIND_REMOTE, remote_judge='codeforces', remote_code=remote_code,
                       tests=[], test_zip=b'', **overrides)


class BundleImportV2TestMixin:
    fixtures = ['language_all.json']

    def setUp(self):
        self.admin = create_user(username='teacher', is_superuser=True, is_staff=True)
        self.org = create_organization(name='class1', admins=('teacher',))
        create_problem_group(name='Uncategorized')
        self.codes = []

    def tearDown(self):
        for code in self.codes:
            shutil.rmtree(os.path.join(settings.DMOJ_PROBLEM_DATA_ROOT, code), ignore_errors=True)

    def import_(self, bundle, **kwargs):
        self.codes.append(bundle.code)
        with patch('judge.services.problems.on_new_problem'):
            return import_problem_bundle(self.admin, self.org, bundle, **kwargs)

    def init_yml(self, code):
        return yaml.safe_load(problem_data_storage.open('%s/init.yml' % code).read())


class CustomCheckerImportTest(BundleImportV2TestMixin, TestCase):
    def test_testlib_checker_stored_and_compiled(self):
        result = self.import_(custom_bundle('class1_sum'))
        self.assertEqual(result['kind'], KIND_LOCAL)
        self.assertIsNone(result['remote_url'])

        problem = Problem.objects.get(code='class1_sum')
        data = ProblemData.objects.get(problem=problem)
        self.assertEqual(data.checker, 'bridged')
        self.assertEqual(json.loads(data.checker_args), {'files': 'checker.cpp', 'lang': 'CPP20', 'type': 'testlib'})
        self.assertEqual(data.custom_checker.name, 'class1_sum/checker.cpp')
        with data.custom_checker.open('rb') as f:
            self.assertEqual(f.read(), CHECKER_SOURCE)

        init = self.init_yml('class1_sum')
        self.assertEqual(init['checker'], {
            'name': 'bridged',
            'args': {'files': 'checker.cpp', 'lang': 'CPP20', 'type': 'testlib'},
        })

    def test_points_as_percentage(self):
        self.import_(custom_bundle('class1_pct', points_as_percentage=True))
        data = ProblemData.objects.get(problem__code='class1_pct')
        self.assertEqual(json.loads(data.checker_args), {
            'files': 'checker.cpp', 'lang': 'CPP20', 'type': 'testlib', 'treat_checker_points_as_percentage': True,
        })

    def test_points_as_percentage_only_for_testlib(self):
        self.import_(custom_bundle('class1_cms', checker_type='cms', points_as_percentage=True))
        data = ProblemData.objects.get(problem__code='class1_cms')
        self.assertEqual(json.loads(data.checker_args), {'files': 'checker.cpp', 'lang': 'CPP20', 'type': 'cms'})

    def test_java_checker_lang(self):
        self.import_(custom_bundle('class1_java', file_name='Checker.java', checker_type='default'))
        data = ProblemData.objects.get(problem__code='class1_java')
        self.assertEqual(json.loads(data.checker_args), {'files': 'Checker.java', 'lang': 'JAVA8', 'type': 'default'})

    def test_pascal_checker_lang(self):
        self.import_(custom_bundle('class1_pas', file_name='checker.pas', checker_type='themis'))
        data = ProblemData.objects.get(problem__code='class1_pas')
        self.assertEqual(json.loads(data.checker_args), {'files': 'checker.pas', 'lang': 'PAS', 'type': 'themis'})

    def test_matches_web_data_page_path(self):
        # The problem built by hand the way judge/views/problem_data.py + templates/problem/data.html do it.
        self.import_(custom_bundle('class1_web_a'))

        web = Problem.objects.create(
            code='class1_web_b', name='Sum of two numbers', time_limit=1.0, memory_limit=262144, points=100,
            partial=True, description='Add $a$ and $b$.', group=ProblemGroup.objects.get(name='Uncategorized'),
            is_organization_private=True, organization=self.org,
        )
        self.codes.append('class1_web_b')
        web_data = ProblemData(problem=web, checker='bridged', grader='standard')
        web_data.checker_args = json.dumps({'files': 'checker.cpp', 'lang': 'CPP20', 'type': 'testlib'})
        web_data.custom_checker.save('checker.cpp', ContentFile(CHECKER_SOURCE), save=False)
        web_data.zipfile.save('tests.zip', ContentFile(b'zip-bytes'), save=False)
        web_data.save()
        for order, case in enumerate(CASES, 1):
            ProblemTestCase.objects.create(dataset=web, order=order, type='C', input_file=case.input_file,
                                           output_file=case.output_file, points=case.points,
                                           is_pretest=case.is_pretest)
        files = sorted(case.input_file for case in CASES) + sorted(case.output_file for case in CASES)
        ProblemDataCompiler.generate(web, web_data, web.cases.order_by('order'), files)

        self.assertEqual(self.init_yml('class1_web_a'), self.init_yml('class1_web_b'))


class InteractiveImportTest(BundleImportV2TestMixin, TestCase):
    def test_interactor_stored_and_compiled(self):
        result = self.import_(interactive_bundle('class1_inter'))
        self.assertEqual(result['kind'], KIND_INTERACTIVE)
        data = ProblemData.objects.get(problem__code='class1_inter')
        self.assertEqual(data.grader, 'interactive')
        self.assertEqual(data.grader_args, '')
        self.assertEqual(data.custom_grader.name, 'class1_inter/interactor.cpp')
        with data.custom_grader.open('rb') as f:
            self.assertEqual(f.read(), INTERACTOR_SOURCE)
        self.assertEqual(self.init_yml('class1_inter')['interactive'], {
            'files': 'interactor.cpp', 'type': 'testlib', 'lang': 'CPP20',
        })

    def test_update_interactive_to_local_clears_grader(self):
        self.import_(interactive_bundle('class1_switch'))
        self.import_(make_bundle('class1_switch'), update=True)
        data = ProblemData.objects.get(problem__code='class1_switch')
        self.assertEqual(data.grader, 'standard')
        self.assertFalse(data.custom_grader)
        self.assertNotIn('interactive', self.init_yml('class1_switch'))

    def test_update_custom_checker_to_builtin_clears_checker(self):
        self.import_(custom_bundle('class1_clear'))
        self.import_(make_bundle('class1_clear', checker='floats', checker_args={'precision': 3}), update=True)
        data = ProblemData.objects.get(problem__code='class1_clear')
        self.assertEqual(data.checker, 'floats')
        self.assertFalse(data.custom_checker)
        self.assertEqual(json.loads(data.checker_args), {'precision': 3})
        self.assertEqual(self.init_yml('class1_clear')['checker'], {'name': 'floats', 'args': {'precision': 3}})


class RemoteImportTest(BundleImportV2TestMixin, TestCase):
    def test_remote_problem_has_no_data(self):
        result = self.import_(remote_bundle('class1_remote'))
        problem = Problem.objects.get(code='class1_remote')
        self.assertEqual(result['kind'], KIND_REMOTE)
        self.assertEqual(result['remote_url'], get_remote_judge('codeforces').problem_url('1234A'))
        self.assertEqual(result['warnings'], [])
        self.assertEqual(problem.remote_judge, 'codeforces')
        self.assertEqual(problem.remote_code, '1234A')
        self.assertTrue(problem.is_remote)
        self.assertFalse(problem.is_public)
        self.assertTrue(problem.is_organization_private)
        self.assertFalse(ProblemData.objects.filter(problem=problem).exists())
        self.assertFalse(ProblemTestCase.objects.filter(dataset=problem).exists())
        self.assertEqual(result['cases'], 0)

    def test_remote_code_normalised(self):
        self.import_(remote_bundle('class1_remote_n', remote_code=' 1234a '))
        self.assertEqual(Problem.objects.get(code='class1_remote_n').remote_code, '1234A')

    def test_remote_with_tags_and_editorial(self):
        self.import_(remote_bundle('class1_remote_t', tags=['greedy'], editorial='Think.'))
        problem = Problem.objects.get(code='class1_remote_t')
        self.assertEqual(list(problem.tags.values_list('name', flat=True)), ['greedy'])
        self.assertTrue(Solution.objects.filter(problem=problem).exists())

    def test_paused_judge_is_a_warning(self):
        with override_settings(REMOTE_JUDGE_PAUSED=['codeforces']):
            result = self.import_(remote_bundle('class1_paused'))
        self.assertEqual(len(result['warnings']), 1)
        self.assertIn('codeforces', result['warnings'][0])
        self.assertTrue(Problem.objects.filter(code='class1_paused').exists())

    def test_bad_remote_code(self):
        with self.assertRaises(BundleImportError) as cm:
            self.import_(remote_bundle('class1_bad', remote_code='not a problem'))
        self.assertEqual(cm.exception.status, 400)
        self.assertFalse(Problem.objects.filter(code='class1_bad').exists())


class KindMismatchTest(BundleImportV2TestMixin, TestCase):
    def assert_mismatch(self, error):
        self.assertEqual(error.status, 409)
        self.assertEqual(error.code, 'kind_mismatch')
        self.assertIn('problem.yml:remote', error.errors)

    def test_local_to_remote(self):
        self.import_(make_bundle('class1_lr'))
        with self.assertRaises(BundleImportError) as cm:
            self.import_(remote_bundle('class1_lr'), update=True)
        self.assert_mismatch(cm.exception)
        self.assertFalse(Problem.objects.get(code='class1_lr').is_remote)

    def test_remote_to_local(self):
        self.import_(remote_bundle('class1_rl'))
        with self.assertRaises(BundleImportError) as cm:
            self.import_(make_bundle('class1_rl'), update=True)
        self.assert_mismatch(cm.exception)
        self.assertTrue(Problem.objects.get(code='class1_rl').is_remote)

    def test_dry_run_detects_mismatch(self):
        self.import_(make_bundle('class1_dry'))
        with self.assertRaises(BundleImportError) as cm:
            self.import_(remote_bundle('class1_dry'), update=True, dry_run=True)
        self.assert_mismatch(cm.exception)

    def test_local_to_interactive_allowed(self):
        self.import_(make_bundle('class1_li'))
        result = self.import_(interactive_bundle('class1_li'), update=True)
        self.assertEqual(result['kind'], KIND_INTERACTIVE)

    def test_existing_remote_problem_can_be_updated_remotely(self):
        self.import_(remote_bundle('class1_rr'))
        result = self.import_(remote_bundle('class1_rr', remote_code='71A'), update=True)
        self.assertEqual(result['remote_url'], get_remote_judge('codeforces').problem_url('71A'))
        self.assertEqual(Problem.objects.get(code='class1_rr').remote_code, '71A')


class DryRunAndStorageTest(BundleImportV2TestMixin, TestCase):
    def test_dry_run_writes_nothing(self):
        result = self.import_(custom_bundle('class1_dryrun'), dry_run=True)
        self.assertIsNone(result['problem'])
        self.assertFalse(Problem.objects.filter(code='class1_dryrun').exists())
        self.assertFalse(ProblemData.objects.filter(problem__code='class1_dryrun').exists())
        self.assertFalse(problem_data_storage.exists('class1_dryrun/checker.cpp'))

    def test_zipfile_size_includes_checker(self):
        self.import_(custom_bundle('class1_size'))
        data = ProblemData.objects.get(problem__code='class1_size')
        self.assertEqual(data.zipfile_size, len(b'zip-bytes') + len(CHECKER_SOURCE))

    def test_zipfile_size_includes_interactor(self):
        self.import_(interactive_bundle('class1_size_i'))
        data = ProblemData.objects.get(problem__code='class1_size_i')
        self.assertEqual(data.zipfile_size, len(b'zip-bytes') + len(INTERACTOR_SOURCE))

    def test_update_replaces_checker_file(self):
        self.import_(custom_bundle('class1_replace'))
        self.import_(custom_bundle('class1_replace', checker_type='cms'), update=True)
        data = ProblemData.objects.get(problem__code='class1_replace')
        self.assertEqual(json.loads(data.checker_args)['type'], 'cms')
        self.assertEqual(data.zipfile_size, len(b'zip-bytes') + len(CHECKER_SOURCE))
