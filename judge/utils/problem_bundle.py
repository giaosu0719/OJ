import io
import math
import zipfile
import zlib
from dataclasses import dataclass
from typing import Dict, List, Optional, Union

import yaml
from django.utils.translation import gettext as _

CHECKERS = ('standard', 'floats', 'floatsabs', 'floatsrel', 'identical', 'linecount')
# Format 2. Custom checkers mirror the web data page (judge/models/problem_data.py: CUSTOM_CHECKERS, and the
# `custom_checker` FileField validator); interactors are testlib, C++ only (ProblemDataCompiler.make_grader).
CUSTOM_CHECKER_TYPES = ('themis', 'testlib', 'cms', 'coci', 'peg', 'default')
CUSTOM_CHECKER_EXTENSIONS = ('cpp', 'pas', 'java')
INTERACTOR_EXTENSIONS = ('cpp',)
SUBMISSION_RESULT_CODES = ('AC', 'PAC', 'WA', 'TLE', 'MLE', 'OLE', 'IR', 'RTE', 'CE', 'IE', 'SC', 'AB')
KIND_LOCAL = 'local'
KIND_INTERACTIVE = 'interactive'
KIND_REMOTE = 'remote'
MAX_UNCOMPRESSED_RATIO = 8

TOP_LEVEL_KEYS = (
    'format', 'code', 'name', 'time_limit', 'memory_limit', 'points', 'partial', 'checker',
    'checker_args', 'statement', 'editorial', 'tags', 'tests', 'solutions',
)
CASE_KEYS = ('in', 'out', 'points', 'pretest')
BATCH_CASE_KEYS = ('in', 'out')
BATCH_KEYS = ('batch', 'cases')
BATCH_HEADER_KEYS = ('points', 'pretest')
BATCH_ONLY_KEYS = ('points', 'pretest')
SOLUTION_KEYS = ('file', 'language')


class BundleError(Exception):
    def __init__(self, errors):
        super().__init__(errors)
        self.errors = errors


@dataclass
class BundleCase:
    input_file: str
    output_file: str
    points: Optional[int]
    is_pretest: bool


@dataclass
class BundleBatch:
    points: int
    is_pretest: bool
    cases: List[BundleCase]


@dataclass
class BundleSolution:
    file: str
    language: str
    source: str
    # Format 2: the result code the verification submit must end with (one of SUBMISSION_RESULT_CODES), or None.
    # The parser sets 'AC' for `main` when the bundle gives none; other solutions default to None.
    expect: Optional[str] = None


@dataclass
class BundleFile:
    """A file of the bundle stored next to the test data (custom checker, interactor)."""
    name: str           # path inside the bundle zip; stored under its base name
    data: bytes


@dataclass
class BundleCustomChecker:
    type: str           # one of CUSTOM_CHECKER_TYPES
    file: BundleFile    # extension in CUSTOM_CHECKER_EXTENSIONS
    points_as_percentage: bool  # testlib only; False for other types


@dataclass
class ProblemBundle:
    code: str
    name: str
    time_limit: float
    memory_limit: int
    points: float
    partial: bool
    checker: str        # a built-in name from CHECKERS, or 'bridged' when `custom_checker` is set
    checker_args: dict  # built-in checker arguments; {} with a custom checker (the importer builds those)
    statement: str
    editorial: Optional[str]
    tags: List[str]
    tests: List[Union[BundleCase, BundleBatch]]  # [] for remote problems
    solutions: Dict[str, BundleSolution]         # {} for remote problems
    test_zip: bytes                              # b'' for remote problems
    format: int = 1
    kind: str = KIND_LOCAL                       # KIND_LOCAL, KIND_INTERACTIVE or KIND_REMOTE
    custom_checker: Optional[BundleCustomChecker] = None
    interactor: Optional[BundleFile] = None      # set iff kind == KIND_INTERACTIVE
    remote_judge: str = ''                       # a key of REMOTE_JUDGE_CHOICES iff kind == KIND_REMOTE
    remote_code: str = ''                        # normalised by RemoteJudge.parse_code

    def case_rows(self):
        rows = []
        for item in self.tests:
            if isinstance(item, BundleBatch):
                rows.append(_case_row('S', '', '', item.points, item.is_pretest))
                for case in item.cases:
                    rows.append(_case_row('C', case.input_file, case.output_file, None, item.is_pretest))
                rows.append(_case_row('E', '', '', None, False))
            else:
                rows.append(_case_row('C', item.input_file, item.output_file, item.points, item.is_pretest))
        return rows


def _case_row(kind, input_file, output_file, points, is_pretest):
    return {
        'type': kind,
        'input_file': input_file,
        'output_file': output_file,
        'points': points,
        'is_pretest': is_pretest,
    }


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _is_nonnegative_int(value):
    return _is_int(value) and value >= 0


def _is_positive_int(value):
    return _is_int(value) and value > 0


def _is_positive_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value > 0


def _is_bool(value):
    return isinstance(value, bool)


def _is_str(value):
    return isinstance(value, str) and value.strip() != ''


def _is_mapping(value):
    return isinstance(value, dict)


def _is_nonempty_list(value):
    return isinstance(value, list) and len(value) > 0


def _is_tag_list(value):
    return isinstance(value, list) and all(_is_str(tag) for tag in value)


def _is_format(value):
    return _is_int(value) and value == 1


def _is_checker(value):
    return value in CHECKERS


def _is_safe_path(name):
    if name.startswith('/') or '\\' in name:
        return False
    return all(part not in ('', '.', '..') for part in name.split('/'))


def _loc(path):
    return 'problem.yml:%s' % path


def _join(path, key):
    return '%s.%s' % (path, key) if path else str(key)


class _BundleParser:
    def __init__(self, archive, members):
        self.archive = archive
        self.members = members
        self.errors = {}
        # zip member name -> location, every in/out file referenced by a test
        self.used = {}

    def error(self, location, message):
        self.errors.setdefault(location, message)

    def check_keys(self, node, allowed, path, batch_only=()):
        for key in node:
            if key in allowed:
                continue
            if key in batch_only:
                message = _('Not allowed inside a batch')
            else:
                message = _('Unknown key')
            self.error(_loc(_join(path, key)), message)

    def field(self, node, key, path, valid, message, required=False, default=None):
        location = _loc(_join(path, key))
        value = node.get(key)
        if value is None:
            if required:
                self.error(location, _('Required field is missing'))
            return default
        if not valid(value):
            self.error(location, message)
            return None
        return value

    def member(self, node, key, path, required=False):
        location = _loc(_join(path, key))
        name = self.field(node, key, path, _is_str, _('Must be a non-empty string'), required=required)
        if name is None:
            return None
        if not _is_safe_path(name):
            self.error(location, _('Path must be relative, use "/" and must not contain ".."'))
            return None
        if name not in self.members:
            self.error(location, _('File not found in bundle: %s') % name)
            return None
        return name

    def member_text(self, node, key, path, required=False):
        name = self.member(node, key, path, required=required)
        if name is None:
            return None
        return self.read_text(name, _loc(_join(path, key)))

    def read_bytes(self, name, location):
        try:
            return self.archive.read(name)
        except (zipfile.BadZipFile, NotImplementedError, OSError, RuntimeError, zlib.error):
            self.error(location, _('Cannot read file from bundle'))
            return None

    def read_text(self, name, location):
        data = self.read_bytes(name, location)
        if data is None:
            return None
        try:
            return data.decode('utf-8')
        except UnicodeDecodeError:
            self.error(location, _('File is not valid UTF-8'))
            return None

    def use_files(self, path, input_file, output_file):
        for key, name in (('in', input_file), ('out', output_file)):
            if name is not None:
                self.used.setdefault(name, _loc(_join(path, key)))

    def parse(self, spec):
        self.check_keys(spec, TOP_LEVEL_KEYS, '')
        self.field(spec, 'format', '', _is_format, _('Must be 1'), required=True)
        code = self.field(spec, 'code', '', _is_str, _('Must be a non-empty string'), required=True)
        name = self.field(spec, 'name', '', _is_str, _('Must be a non-empty string'), required=True)
        time_limit = self.field(spec, 'time_limit', '', _is_positive_number, _('Must be a number > 0'), required=True)
        memory_limit = self.field(spec, 'memory_limit', '', _is_positive_int, _('Must be an integer > 0'),
                                  required=True)
        points = self.field(spec, 'points', '', _is_positive_number, _('Must be a number > 0'), required=True)
        partial = self.field(spec, 'partial', '', _is_bool, _('Must be true or false'), default=True)
        checker = self.field(spec, 'checker', '', _is_checker, _('Must be one of: %s') % ', '.join(CHECKERS),
                             default='standard')
        checker_args = self.field(spec, 'checker_args', '', _is_mapping, _('Must be a mapping'), default={})
        statement = self.member_text(spec, 'statement', '', required=True)
        editorial = self.member_text(spec, 'editorial', '')
        tags = self.field(spec, 'tags', '', _is_tag_list, _('Must be a list of non-empty strings'), default=[])
        tests = self.parse_tests(spec)
        solutions = self.parse_solutions(spec)

        test_zip = self.build_test_zip()
        if self.errors:
            raise BundleError(self.errors)
        return ProblemBundle(
            code=code,
            name=name,
            time_limit=float(time_limit),
            memory_limit=memory_limit,
            points=float(points),
            partial=partial,
            checker=checker,
            checker_args=checker_args,
            statement=statement,
            editorial=editorial,
            tags=tags,
            tests=tests,
            solutions=solutions,
            test_zip=test_zip,
        )

    def parse_tests(self, spec):
        tests = self.field(spec, 'tests', '', _is_nonempty_list, _('Must be a non-empty list'), required=True)
        result = []
        for index, entry in enumerate(tests or []):
            path = 'tests[%d]' % index
            if not isinstance(entry, dict):
                self.error(_loc(path), _('Must be a mapping'))
            elif 'batch' in entry:
                result.append(self.parse_batch(entry, path))
            else:
                result.append(self.parse_case(entry, path))
        return result

    def parse_case(self, entry, path):
        self.check_keys(entry, CASE_KEYS, path)
        input_file = self.member(entry, 'in', path, required=True)
        output_file = self.member(entry, 'out', path, required=True)
        points = self.field(entry, 'points', path, _is_nonnegative_int, _('Must be an integer >= 0'), required=True)
        is_pretest = self.field(entry, 'pretest', path, _is_bool, _('Must be true or false'), default=False)
        self.use_files(path, input_file, output_file)
        return BundleCase(input_file=input_file, output_file=output_file, points=points, is_pretest=is_pretest)

    def parse_batch(self, entry, path):
        self.check_keys(entry, BATCH_KEYS, path)
        header_path = _join(path, 'batch')
        header = entry.get('batch')
        points = None
        is_pretest = False
        if not isinstance(header, dict):
            self.error(_loc(header_path), _('Must be a mapping with points'))
        else:
            self.check_keys(header, BATCH_HEADER_KEYS, header_path)
            points = self.field(header, 'points', header_path, _is_nonnegative_int,
                                _('Must be an integer >= 0'), required=True)
            is_pretest = self.field(header, 'pretest', header_path, _is_bool, _('Must be true or false'),
                                    default=False)

        raw_cases = self.field(entry, 'cases', path, _is_nonempty_list, _('Must be a non-empty list'), required=True)
        cases = []
        for index, raw in enumerate(raw_cases or []):
            case = self.parse_batch_case(raw, '%s.cases[%d]' % (path, index))
            if case is not None:
                case.is_pretest = is_pretest
                cases.append(case)
        return BundleBatch(points=points, is_pretest=is_pretest, cases=cases)

    def parse_batch_case(self, entry, path):
        if not isinstance(entry, dict):
            self.error(_loc(path), _('Must be a mapping'))
            return None
        self.check_keys(entry, BATCH_CASE_KEYS, path, batch_only=BATCH_ONLY_KEYS)
        input_file = self.member(entry, 'in', path, required=True)
        output_file = self.member(entry, 'out', path, required=True)
        self.use_files(path, input_file, output_file)
        return BundleCase(input_file=input_file, output_file=output_file, points=None, is_pretest=False)

    def parse_solutions(self, spec):
        solutions = self.field(spec, 'solutions', '', _is_mapping, _('Must be a mapping'), default={})
        result = {}
        for key, node in (solutions or {}).items():
            path = _join('solutions', key)
            if not isinstance(node, dict):
                self.error(_loc(path), _('Must be a mapping'))
                continue
            self.check_keys(node, SOLUTION_KEYS, path)
            file_name = self.member(node, 'file', path, required=True)
            language = self.field(node, 'language', path, _is_str, _('Must be a non-empty string'), required=True)
            if file_name is None:
                continue
            source = self.read_text(file_name, _loc(_join(path, 'file')))
            if source is not None and language is not None:
                result[key] = BundleSolution(file=file_name, language=language, source=source)
        return result

    def build_test_zip(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
            for name, location in self.used.items():
                data = self.read_bytes(name, location)
                if data is not None:
                    archive.writestr(name, data)
        return buffer.getvalue()


def parse_bundle(fileobj, max_size):
    raw = fileobj.read(max_size + 1)
    if len(raw) > max_size:
        raise BundleError({'bundle': _('Bundle is larger than %d bytes') % max_size})

    try:
        archive = zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile:
        raise BundleError({'bundle': _('Not a valid zip file')})

    infos = archive.infolist()
    if sum(info.file_size for info in infos) > MAX_UNCOMPRESSED_RATIO * max_size:
        raise BundleError({'bundle': _('Bundle expands to more than the allowed size')})
    members = {info.filename for info in infos}
    if 'problem.yml' not in members:
        raise BundleError({'bundle': _('problem.yml not found in the bundle root')})

    parser = _BundleParser(archive, members)
    data = parser.read_bytes('problem.yml', 'problem.yml')
    if data is None:
        raise BundleError(parser.errors)
    try:
        spec = yaml.safe_load(data)
    except yaml.YAMLError:
        raise BundleError({'problem.yml': _('Invalid YAML')})
    if not isinstance(spec, dict):
        raise BundleError({'problem.yml': _('Top level must be a mapping')})
    return parser.parse(spec)
