import io
import zipfile

from django.test import SimpleTestCase

from judge.utils.problem_bundle import BundleBatch, BundleCase, BundleError, BundleSolution, parse_bundle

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

    def test_format_not_one(self):
        errors = self.errors_of(make_zip(bundle_files(make_yaml(PLAIN_BODY, format='2'))))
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
