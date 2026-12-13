"""The fixture bundles in judge/tests/fixtures/bundles go through the parser and the importer end to end.

They are also the bundles judged on a real judge when validating custom checkers and interactors (PLAN_v2 §8.1).
"""
import io
import os
import shutil
import zipfile
from unittest.mock import patch

import yaml
from django.conf import settings
from django.test import TestCase

from judge.models import ProblemData, ProblemTestCase, problem_data_storage
from judge.models.tests.util import create_organization, create_problem_group, create_user
from judge.services.bundles import import_problem_bundle
from judge.utils.problem_bundle import KIND_INTERACTIVE, KIND_LOCAL, parse_bundle

FIXTURES = os.path.join(os.path.dirname(__file__), 'fixtures', 'bundles')
MAX_SIZE = 4 * 1024 * 1024


def zip_fixture(name):
    root = os.path.join(FIXTURES, name)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as archive:
        for folder, _dirs, files in os.walk(root):
            for file_name in files:
                path = os.path.join(folder, file_name)
                archive.write(path, os.path.relpath(path, root))
    buffer.seek(0)
    return buffer


class BundleFixturesTest(TestCase):
    fixtures = ['language_all.json']

    def setUp(self):
        self.admin = create_user(username='teacher', is_superuser=True, is_staff=True)
        self.org = create_organization(name='fixorg', slug='fixorg', admins=('teacher',))
        create_problem_group(name='Uncategorized')

    def import_fixture(self, name):
        bundle = parse_bundle(zip_fixture(name), MAX_SIZE)
        self.addCleanup(shutil.rmtree, os.path.join(settings.DMOJ_PROBLEM_DATA_ROOT, bundle.code), True)
        with patch('judge.services.problems.on_new_problem'):
            result = import_problem_bundle(self.admin, self.org, bundle)
        self.assertEqual(result['warnings'], [])
        return bundle, result['problem']

    def init_yml(self, problem):
        with problem_data_storage.open('%s/init.yml' % problem.code) as f:
            return yaml.safe_load(f.read())

    def test_checker_fixture(self):
        bundle, problem = self.import_fixture('checker')
        self.assertEqual(bundle.kind, KIND_LOCAL)
        self.assertEqual(bundle.solutions['wrong'].expect, 'WA')
        self.assertEqual(bundle.solutions['main'].expect, 'AC')
        self.assertEqual(ProblemTestCase.objects.filter(dataset=problem).count(), 3)
        init = self.init_yml(problem)
        self.assertEqual(init['checker'], {
            'name': 'bridged',
            'args': {'files': 'checker.cpp', 'lang': 'CPP20', 'type': 'testlib'},
        })
        self.assertTrue(problem_data_storage.exists('%s/checker.cpp' % problem.code))

    def test_interactive_fixture(self):
        bundle, problem = self.import_fixture('interactive')
        self.assertEqual(bundle.kind, KIND_INTERACTIVE)
        self.assertEqual(ProblemData.objects.get(problem=problem).grader, 'interactive')
        init = self.init_yml(problem)
        self.assertEqual(init['interactive'], {'files': 'interactor.cpp', 'type': 'testlib', 'lang': 'CPP20'})
        # Not a mapping: the judge runs a checker after the interactor unless the checker is the plain 'standard'.
        self.assertEqual(init['checker'], 'standard')
        self.assertEqual(len(init['test_cases']), 2)
        self.assertTrue(problem_data_storage.exists('%s/interactor.cpp' % problem.code))
