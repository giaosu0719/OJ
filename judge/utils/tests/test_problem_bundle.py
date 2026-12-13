import io
import zipfile

from django.test import SimpleTestCase, override_settings

from judge.utils.problem_bundle import (
    BundleBatch, BundleCase, BundleCustomChecker, BundleError, BundleFile, BundleSolution, parse_bundle,
)

MAX_SIZE = 1024 * 1024

HEADER = {
    'format': '1',
    'code': 'myorg_sum2',
    'name': 'Sum of two numbers',
    'time_limit': '1.0',
    'memory_limit': '262144',
    'points': '1',
    'statement': 'statement.md',
}

PLAIN_BODY = [
    'tests:',
    '  - {in: tests/01.in, out: tests/01.out, points: 100}',
]

FULL_BODY = [
    'partial: false',
    'checker: floats',
    'checker_args: {precision: 3}',
    'editorial: editorial.md',
    'tags: [loops, math]',
    'tests:',
    '  - {in: tests/01.in, out: tests/01.out, points: 0, pretest: true}',
    '  - batch: {points: 40}',
    '    cases:',
    '      - {in: tests/02.in, out: tests/02.out}',
    '      - {in: tests/03.in, out: tests/03.out}',
    '  - {in: tests/04.in, out: tests/04.out, points: 60}',
    'solutions:',
    '  main: {file: solutions/main.cpp, language: CPP17}',
]


def make_yaml(body=(), **changes):
    values = dict(HEADER, **changes)
    lines = ['%s: %s' % (key, value) for key, value in values.items() if value is not None]
    return '\n'.join(lines + list(body)) + '\n'


def make_zip(files):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            if isinstance(content, str):
                content = content.encode('utf-8')
            archive.writestr(name, content)
    return buffer.getvalue()


def bundle_files(yml, extra=None):
    files = {
        'problem.yml': yml,
        'statement.md': 'Statement',
        'solutions/main.cpp': 'int main() {}',
    }
    for n in ('01', '02', '03', '04'):
        files['tests/%s.in' % n] = 'tests/%s.in' % n
        files['tests/%s.out' % n] = 'tests/%s.out' % n
    files.update(extra or {})
    return files


class ProblemBundleTest(SimpleTestCase):
    def run_parse(self, data, max_size=MAX_SIZE):
        return parse_bundle(io.BytesIO(data), max_size)

    def errors_of(self, data, max_size=MAX_SIZE):
        with self.assertRaises(BundleError) as ctx:
            self.run_parse(data, max_size)
        return ctx.exception.errors

    def test_valid_bundle_fields(self):
        bundle = self.run_parse(make_zip(bundle_files(
            make_yaml(FULL_BODY), {'editorial.md': 'Editorial', 'tests/99.in': 'unused', 'notes.txt': 'x'},
        )))
        self.assertEqual(bundle.code, 'myorg_sum2')
        self.assertEqual(bundle.name, 'Sum of two numbers')
        self.assertEqual(bundle.time_limit, 1.0)
        self.assertEqual(bundle.memory_limit, 262144)
        self.assertEqual(bundle.points, 1.0)
        self.assertIs(bundle.partial, False)
        self.assertEqual(bundle.checker, 'floats')
        self.assertEqual(bundle.checker_args, {'precision': 3})
        self.assertEqual(bundle.statement, 'Statement')
        self.assertEqual(bundle.editorial, 'Editorial')
        self.assertEqual(bundle.tags, ['loops', 'math'])
        self.assertEqual(bundle.solutions, {
            'main': BundleSolution(file='solutions/main.cpp', language='CPP17', source='int main() {}'),
        })
        self.assertEqual(bundle.tests, [
            BundleCase('tests/01.in', 'tests/01.out', 0, True),
            BundleBatch(40, False, [
                BundleCase('tests/02.in', 'tests/02.out', None, False),
                BundleCase('tests/03.in', 'tests/03.out', None, False),
            ]),
            BundleCase('tests/04.in', 'tests/04.out', 60, False),
        ])

    def test_defaults(self):
        bundle = self.run_parse(make_zip(bundle_files(make_yaml(PLAIN_BODY))))
        self.assertIs(bundle.partial, True)
        self.assertEqual(bundle.checker, 'standard')
        self.assertEqual(bundle.checker_args, {})
        self.assertIsNone(bundle.editorial)
        self.assertEqual(bundle.tags, [])
        self.assertEqual(bundle.solutions, {})
        self.assertEqual(bundle.tests, [BundleCase('tests/01.in', 'tests/01.out', 100, False)])

    def test_case_rows(self):
        bundle = self.run_parse(make_zip(bundle_files(
            make_yaml(FULL_BODY), {'editorial.md': 'Editorial'},
        )))
        self.assertEqual(bundle.case_rows(), [
            {'type': 'C', 'input_file': 'tests/01.in', 'output_file': 'tests/01.out',
             'points': 0, 'is_pretest': True},
            {'type': 'S', 'input_file': '', 'output_file': '', 'points': 40, 'is_pretest': False},
            {'type': 'C', 'input_file': 'tests/02.in', 'output_file': 'tests/02.out',
             'points': None, 'is_pretest': False},
            {'type': 'C', 'input_file': 'tests/03.in', 'output_file': 'tests/03.out',
             'points': None, 'is_pretest': False},
            {'type': 'E', 'input_file': '', 'output_file': '', 'points': None, 'is_pretest': False},
            {'type': 'C', 'input_file': 'tests/04.in', 'output_file': 'tests/04.out',
             'points': 60, 'is_pretest': False},
        ])

    def test_test_zip_contains_only_listed_files(self):
        bundle = self.run_parse(make_zip(bundle_files(
            make_yaml(FULL_BODY), {'editorial.md': 'Editorial', 'tests/99.in': 'unused', 'notes.txt': 'x'},
        )))
        with zipfile.ZipFile(io.BytesIO(bundle.test_zip)) as archive:
            self.assertEqual(sorted(archive.namelist()), sorted(
                'tests/%s.%s' % (n, ext) for n in ('01', '02', '03', '04') for ext in ('in', 'out')
            ))
            self.assertEqual(archive.read('tests/03.out'), b'tests/03.out')

    def test_missing_referenced_file(self):
        files = bundle_files(make_yaml(PLAIN_BODY))
        del files['tests/01.out']
        errors = self.errors_of(make_zip(files))
        self.assertIn('problem.yml:tests[0].out', errors)

    def test_dotdot_path(self):
        errors = self.errors_of(make_zip(bundle_files(make_yaml(PLAIN_BODY, statement='../statement.md'))))
        self.assertIn('problem.yml:statement', errors)

    def test_dotdot_path_in_case(self):
        body = ['tests:', '  - {in: tests/../tests/01.in, out: tests/01.out, points: 100}']
        errors = self.errors_of(make_zip(bundle_files(make_yaml(body))))
        self.assertIn('problem.yml:tests[0].in', errors)

    def test_absolute_path(self):
        errors = self.errors_of(make_zip(bundle_files(make_yaml(PLAIN_BODY, statement='/statement.md'))))
        self.assertIn('problem.yml:statement', errors)

    def test_unknown_top_level_key(self):
        errors = self.errors_of(make_zip(bundle_files(make_yaml(PLAIN_BODY, bogus='1'))))
        self.assertIn('problem.yml:bogus', errors)

    def test_unknown_case_key(self):
        body = ['tests:', '  - {in: tests/01.in, out: tests/01.out, points: 100, color: red}']
        errors = self.errors_of(make_zip(bundle_files(make_yaml(body))))
        self.assertIn('problem.yml:tests[0].color', errors)

    def test_batch_without_points(self):
        body = [
            'tests:',
            '  - batch: {}',
            '    cases:',
            '      - {in: tests/01.in, out: tests/01.out}',
        ]
        errors = self.errors_of(make_zip(bundle_files(make_yaml(body))))
        self.assertIn('problem.yml:tests[0].batch.points', errors)

    def test_batch_case_with_points(self):
        body = [
            'tests:',
            '  - batch: {points: 10}',
            '    cases:',
            '      - {in: tests/01.in, out: tests/01.out, points: 5}',
        ]
        errors = self.errors_of(make_zip(bundle_files(make_yaml(body))))
        self.assertIn('problem.yml:tests[0].cases[0].points', errors)

    def test_empty_batch(self):
        body = [
            'tests:',
            '  - batch: {points: 10}',
            '    cases: []',
        ]
        errors = self.errors_of(make_zip(bundle_files(make_yaml(body))))
        self.assertIn('problem.yml:tests[0].cases', errors)

    def test_empty_tests(self):
        errors = self.errors_of(make_zip(bundle_files(make_yaml(['tests: []']))))
        self.assertIn('problem.yml:tests', errors)

    def test_bad_checker(self):
        errors = self.errors_of(make_zip(bundle_files(make_yaml(PLAIN_BODY, checker='nope'))))
        self.assertIn('problem.yml:checker', errors)

    def test_format_not_one_or_two(self):
        errors = self.errors_of(make_zip(bundle_files(make_yaml(PLAIN_BODY, format='3'))))
        self.assertIn('problem.yml:format', errors)

    def test_not_a_zip(self):
        errors = self.errors_of(b'this is not a zip file')
        self.assertIn('bundle', errors)

    def test_no_problem_yml(self):
        errors = self.errors_of(make_zip({'statement.md': 'Statement'}))
        self.assertIn('bundle', errors)

    def test_yaml_not_mapping(self):
        errors = self.errors_of(make_zip(bundle_files('- 1\n- 2\n')))
        self.assertIn('problem.yml', errors)

    def test_invalid_yaml(self):
        errors = self.errors_of(make_zip(bundle_files('key: [unclosed\n')))
        self.assertIn('problem.yml', errors)

    def test_compressed_size_over_max(self):
        data = make_zip(bundle_files(make_yaml(PLAIN_BODY)))
        errors = self.errors_of(data, max_size=len(data) - 1)
        self.assertIn('bundle', errors)

    def test_uncompressed_size_over_limit(self):
        data = make_zip(bundle_files(make_yaml(PLAIN_BODY), {'tests/01.in': 'x' * 20000}))
        max_size = 2000
        self.assertLessEqual(len(data), max_size)
        errors = self.errors_of(data, max_size=max_size)
        self.assertIn('bundle', errors)

    def test_non_utf8_statement(self):
        errors = self.errors_of(make_zip(bundle_files(make_yaml(PLAIN_BODY), {'statement.md': b'\xff\xfe\x00bad'})))
        self.assertIn('problem.yml:statement', errors)

    def test_multiple_errors_reported_together(self):
        errors = self.errors_of(make_zip(bundle_files(make_yaml(
            PLAIN_BODY, time_limit='0', checker='nope', statement='missing.md',
        ))))
        self.assertIn('problem.yml:time_limit', errors)
        self.assertIn('problem.yml:checker', errors)
        self.assertIn('problem.yml:statement', errors)

    def test_format_one_rejects_v2_keys(self):
        errors = self.errors_of(make_zip(bundle_files(make_yaml(PLAIN_BODY + INTERACTIVE_LINES))))
        self.assertIn('problem.yml:interactive', errors)
        errors = self.errors_of(make_zip(bundle_files(make_yaml(PLAIN_BODY + REMOTE_LINES))))
        self.assertIn('problem.yml:remote', errors)

    def test_format_one_rejects_checker_mapping(self):
        errors = self.errors_of(make_zip(bundle_files(make_yaml(PLAIN_BODY + checker_lines()), CHECKER_FILES)))
        self.assertIn('problem.yml:checker', errors)

    def test_format_one_rejects_expect(self):
        errors = self.errors_of(make_zip(bundle_files(make_yaml(PLAIN_BODY + SOLUTION_LINES), SOLUTION_FILES)))
        self.assertIn('problem.yml:solutions.wrong.expect', errors)

    def test_format_one_solutions_have_no_expect(self):
        bundle = self.run_parse(make_zip(bundle_files(make_yaml(PLAIN_BODY + MAIN_SOLUTION_LINES))))
        self.assertIsNone(bundle.solutions['main'].expect)
        self.assertEqual(bundle.format, 1)
        self.assertEqual(bundle.kind, 'local')

    def test_format_one_points_zero_rejected(self):
        errors = self.errors_of(make_zip(bundle_files(make_yaml(PLAIN_BODY, points='0'))))
        self.assertIn('problem.yml:points', errors)

    def test_format_one_time_limit_required(self):
        errors = self.errors_of(make_zip(bundle_files(make_yaml(PLAIN_BODY, time_limit=None))))
        self.assertIn('problem.yml:time_limit', errors)


CHECKER_FILES = {'checker/check.cpp': 'checker source'}
INTERACTOR_FILES = {'interactor/interact.cpp': 'interactor source'}
SOLUTION_FILES = {'solutions/other.cpp': 'other', 'solutions/wrong.cpp': 'wrong'}
MAIN_SOLUTION_LINES = ['solutions:', '  main: {file: solutions/main.cpp, language: CPP17}']
SOLUTION_LINES = MAIN_SOLUTION_LINES + [
    '  other: {file: solutions/other.cpp, language: CPP17}',
    '  wrong: {file: solutions/wrong.cpp, language: CPP17, expect: WA}',
]
INTERACTIVE_LINES = ['interactive:', '  file: interactor/interact.cpp']
REMOTE_LINES = ['remote:', '  judge: codeforces', '  code: 1234A']


def checker_lines(file_name='checker/check.cpp', checker_type='testlib', extra=()):
    return ['checker:', '  type: %s' % checker_type, '  file: %s' % file_name] + list(extra)


def format2_yaml(body, **changes):
    return make_yaml(body, format='2', **changes)


class ProblemBundleV2Test(SimpleTestCase):
    def run_parse(self, data):
        return parse_bundle(io.BytesIO(data), MAX_SIZE)

    def errors_of(self, data):
        with self.assertRaises(BundleError) as ctx:
            self.run_parse(data)
        return ctx.exception.errors

    def test_minimal_bundle_uses_settings_defaults(self):
        yml = format2_yaml(PLAIN_BODY, time_limit=None, memory_limit=None, points=None)
        bundle = self.run_parse(make_zip(bundle_files(yml)))
        self.assertEqual(bundle.format, 2)
        self.assertEqual(bundle.kind, 'local')
        self.assertEqual(bundle.time_limit, 1.0)
        self.assertEqual(bundle.memory_limit, 262144)
        self.assertEqual(bundle.points, 0.0)
        self.assertIs(bundle.partial, False)

    @override_settings(
        DMOJ_PROBLEM_DEFAULT_TIME_LIMIT=2.5, DMOJ_PROBLEM_DEFAULT_MEMORY_LIMIT=1024,
        DMOJ_PROBLEM_DEFAULT_POINTS=7, DMOJ_PROBLEM_DEFAULT_PARTIAL=True,
    )
    def test_defaults_follow_settings(self):
        yml = format2_yaml(PLAIN_BODY, time_limit=None, memory_limit=None, points=None)
        bundle = self.run_parse(make_zip(bundle_files(yml)))
        self.assertEqual(bundle.time_limit, 2.5)
        self.assertEqual(bundle.memory_limit, 1024)
        self.assertEqual(bundle.points, 7.0)
        self.assertIs(bundle.partial, True)

    def test_points_zero_allowed(self):
        bundle = self.run_parse(make_zip(bundle_files(format2_yaml(PLAIN_BODY, points='0'))))
        self.assertEqual(bundle.points, 0.0)

    def test_points_negative_rejected(self):
        errors = self.errors_of(make_zip(bundle_files(format2_yaml(PLAIN_BODY, points='-1'))))
        self.assertIn('problem.yml:points', errors)

    def test_custom_checker_valid(self):
        yml = format2_yaml(PLAIN_BODY + checker_lines(extra=['  points_as_percentage: true']))
        bundle = self.run_parse(make_zip(bundle_files(yml, CHECKER_FILES)))
        self.assertEqual(bundle.checker, 'bridged')
        self.assertEqual(bundle.checker_args, {})
        self.assertEqual(bundle.kind, 'local')
        self.assertIsNone(bundle.interactor)
        self.assertEqual(bundle.custom_checker, BundleCustomChecker(
            type='testlib',
            file=BundleFile(name='checker/check.cpp', data=b'checker source'),
            points_as_percentage=True,
        ))
        with zipfile.ZipFile(io.BytesIO(bundle.test_zip)) as archive:
            self.assertEqual(sorted(archive.namelist()), ['tests/01.in', 'tests/01.out'])

    def test_custom_checker_percentage_defaults_to_false(self):
        yml = format2_yaml(PLAIN_BODY + checker_lines(checker_type='cms'))
        bundle = self.run_parse(make_zip(bundle_files(yml, CHECKER_FILES)))
        self.assertIs(bundle.custom_checker.points_as_percentage, False)

    def test_custom_checker_missing_file(self):
        errors = self.errors_of(make_zip(bundle_files(format2_yaml(PLAIN_BODY + checker_lines()))))
        self.assertIn('problem.yml:checker.file', errors)

    def test_custom_checker_bad_extension(self):
        yml = format2_yaml(PLAIN_BODY + checker_lines(file_name='checker/check.py'))
        errors = self.errors_of(make_zip(bundle_files(yml, {'checker/check.py': 'x'})))
        self.assertIn('problem.yml:checker.file', errors)

    def test_custom_checker_uppercase_extension(self):
        # Matches the model's FileExtensionValidator, which ignores case.
        yml = format2_yaml(PLAIN_BODY + checker_lines(file_name='checker/check.CPP'))
        bundle = parse_bundle(io.BytesIO(make_zip(bundle_files(yml, {'checker/check.CPP': 'x'}))), MAX_SIZE)
        self.assertEqual(bundle.custom_checker.file.name, 'checker/check.CPP')

    def test_custom_checker_unknown_type(self):
        yml = format2_yaml(PLAIN_BODY + checker_lines(checker_type='nope'))
        errors = self.errors_of(make_zip(bundle_files(yml, CHECKER_FILES)))
        self.assertIn('problem.yml:checker.type', errors)

    def test_custom_checker_percentage_needs_testlib(self):
        yml = format2_yaml(PLAIN_BODY + checker_lines(checker_type='cms', extra=['  points_as_percentage: true']))
        errors = self.errors_of(make_zip(bundle_files(yml, CHECKER_FILES)))
        self.assertIn('problem.yml:checker.points_as_percentage', errors)

    def test_custom_checker_unknown_key(self):
        yml = format2_yaml(PLAIN_BODY + checker_lines(extra=['  color: red']))
        errors = self.errors_of(make_zip(bundle_files(yml, CHECKER_FILES)))
        self.assertIn('problem.yml:checker.color', errors)

    def test_custom_checker_with_checker_args(self):
        yml = format2_yaml(PLAIN_BODY + checker_lines() + ['checker_args: {precision: 3}'])
        errors = self.errors_of(make_zip(bundle_files(yml, CHECKER_FILES)))
        self.assertIn('problem.yml:checker_args', errors)

    def test_interactive_valid(self):
        yml = format2_yaml(PLAIN_BODY + INTERACTIVE_LINES)
        bundle = self.run_parse(make_zip(bundle_files(yml, INTERACTOR_FILES)))
        self.assertEqual(bundle.kind, 'interactive')
        self.assertEqual(bundle.interactor, BundleFile(name='interactor/interact.cpp', data=b'interactor source'))
        self.assertEqual(bundle.checker, 'standard')
        self.assertIsNone(bundle.custom_checker)
        with zipfile.ZipFile(io.BytesIO(bundle.test_zip)) as archive:
            self.assertEqual(sorted(archive.namelist()), ['tests/01.in', 'tests/01.out'])

    def test_interactive_with_custom_checker(self):
        yml = format2_yaml(PLAIN_BODY + INTERACTIVE_LINES + checker_lines())
        errors = self.errors_of(make_zip(bundle_files(yml, dict(INTERACTOR_FILES, **CHECKER_FILES))))
        self.assertIn('problem.yml:interactive', errors)

    def test_interactive_with_non_standard_checker(self):
        yml = format2_yaml(PLAIN_BODY + INTERACTIVE_LINES + ['checker: floats'])
        errors = self.errors_of(make_zip(bundle_files(yml, INTERACTOR_FILES)))
        self.assertIn('problem.yml:interactive', errors)

    def test_interactive_bad_extension(self):
        lines = ['interactive:', '  file: interactor/interact.py']
        errors = self.errors_of(make_zip(bundle_files(format2_yaml(PLAIN_BODY + lines),
                                                      {'interactor/interact.py': 'x'})))
        self.assertIn('problem.yml:interactive.file', errors)

    def test_remote_valid(self):
        data = make_zip({'problem.yml': format2_yaml(REMOTE_LINES), 'statement.md': 'Statement'})
        bundle = self.run_parse(data)
        self.assertEqual(bundle.kind, 'remote')
        self.assertEqual(bundle.remote_judge, 'codeforces')
        self.assertEqual(bundle.remote_code, '1234A')
        self.assertEqual(bundle.tests, [])
        self.assertEqual(bundle.solutions, {})
        self.assertEqual(bundle.test_zip, b'')
        self.assertIsNone(bundle.custom_checker)
        self.assertIsNone(bundle.interactor)

    def test_remote_code_is_normalised(self):
        lines = ['remote:', '  judge: codeforces', '  code: 1234a']
        data = make_zip({'problem.yml': format2_yaml(lines), 'statement.md': 'Statement'})
        self.assertEqual(self.run_parse(data).remote_code, '1234A')

    def test_remote_unknown_judge(self):
        lines = ['remote:', '  judge: nope', '  code: 1234A']
        errors = self.errors_of(make_zip({'problem.yml': format2_yaml(lines), 'statement.md': 'Statement'}))
        self.assertIn('problem.yml:remote.judge', errors)

    def test_remote_invalid_code(self):
        lines = ['remote:', '  judge: codeforces', '  code: hello']
        errors = self.errors_of(make_zip({'problem.yml': format2_yaml(lines), 'statement.md': 'Statement'}))
        self.assertIn('problem.yml:remote.code', errors)

    def test_remote_with_tests(self):
        errors = self.errors_of(make_zip(bundle_files(format2_yaml(PLAIN_BODY + REMOTE_LINES))))
        self.assertIn('problem.yml:tests', errors)

    def test_remote_with_solutions(self):
        yml = format2_yaml(REMOTE_LINES + MAIN_SOLUTION_LINES)
        errors = self.errors_of(make_zip(bundle_files(yml)))
        self.assertIn('problem.yml:solutions', errors)

    def test_remote_with_checker(self):
        yml = format2_yaml(REMOTE_LINES + ['checker: floats'])
        errors = self.errors_of(make_zip(bundle_files(yml)))
        self.assertIn('problem.yml:checker', errors)

    def test_expect_defaults(self):
        yml = format2_yaml(PLAIN_BODY + SOLUTION_LINES)
        bundle = self.run_parse(make_zip(bundle_files(yml, SOLUTION_FILES)))
        self.assertEqual(bundle.solutions['main'].expect, 'AC')
        self.assertIsNone(bundle.solutions['other'].expect)
        self.assertEqual(bundle.solutions['wrong'].expect, 'WA')

    def test_expect_invalid(self):
        lines = PLAIN_BODY + MAIN_SOLUTION_LINES + ['  bad: {file: solutions/wrong.cpp, language: CPP17, expect: XX}']
        errors = self.errors_of(make_zip(bundle_files(format2_yaml(lines), SOLUTION_FILES)))
        self.assertIn('problem.yml:solutions.bad.expect', errors)
