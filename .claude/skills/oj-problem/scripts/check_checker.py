#!/usr/bin/env python3
"""Check a testlib checker against a solution and the reference answers.

For every tests/NAME.in with a matching NAME.out, runs the solution (stdin = .in),
then `checker in contestant_out ans`, and also `checker in ans ans` (must be 0).

Checker exit codes: 0 ok, 1 wa, 2 pe, 3 fail (broken checker or answer), 7 points.

Example:
  check_checker.py --checker checker.cpp --testlib DIR --solution ./main \
      --tests tests --expect ok
"""
import argparse
import glob
import os
import subprocess
import sys
import tempfile
from shutil import which

VERDICTS = {0: 'OK', 1: 'WA', 2: 'PE', 3: 'FAIL', 7: 'POINTS'}


def die(msg):
    print('error: ' + msg, file=sys.stderr)
    sys.exit(2)


def compile_checker(checker, testlib_dir, build_dir):
    if which('g++') is None:
        die('g++ not found in PATH; install it to compile the checker')
    binary = os.path.join(build_dir, 'checker')
    cmd = ['g++', '-std=c++20', '-O2', '-I', testlib_dir, checker, '-o', binary]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        print(res.stderr, file=sys.stderr)
        die('checker failed to compile')
    return binary


def collect_inputs(patterns):
    pairs = []
    for pat in patterns:
        paths = sorted(glob.glob(os.path.join(pat, '*.in'))) if os.path.isdir(pat) else sorted(glob.glob(pat))
        for inp in paths:
            out = inp[:-3] + '.out'
            if os.path.exists(out):
                pairs.append((inp, out))
    if not pairs:
        die('no tests with a matching .out found in: ' + ' '.join(patterns))
    return pairs


def run_checker(binary, inp, out, ans):
    res = subprocess.run([binary, inp, out, ans], capture_output=True, text=True)
    return res.returncode, (res.stderr or res.stdout).strip()


def run_solution(solution, inp, out_path, timeout):
    with open(inp, 'rb') as fin, open(out_path, 'wb') as fout:
        try:
            res = subprocess.run([solution], stdin=fin, stdout=fout, stderr=subprocess.DEVNULL, timeout=timeout)
        except subprocess.TimeoutExpired:
            return 'TLE'
    return 'RTE' if res.returncode != 0 else 'run'


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--checker', required=True, help='checker .cpp (testlib)')
    p.add_argument('--testlib', required=True, help='directory containing testlib.h')
    p.add_argument('--solution', required=True, help='compiled solution binary')
    p.add_argument('--tests', nargs='+', required=True, help='directories (NAME.in/NAME.out) or globs of .in files')
    p.add_argument('--expect', choices=['ok', 'reject'], default='ok',
                   help='ok: solution must be accepted everywhere; reject: must be rejected somewhere')
    p.add_argument('--timeout', type=float, default=5.0, help='solution time limit per test, seconds')
    args = p.parse_args()

    pairs = collect_inputs(args.tests)
    with tempfile.TemporaryDirectory(prefix='check_checker_') as tmp:
        checker = compile_checker(args.checker, args.testlib, tmp)
        print(f"{'test':<24}{'solution':<10}{'checker':<10}{'ans-self':<10}")
        bad = False
        nonzero = 0
        for inp, ans in pairs:
            name = os.path.basename(inp)
            contestant = os.path.join(tmp, 'contestant.out')
            status = run_solution(args.solution, inp, contestant, args.timeout)
            if status != 'run':
                open(contestant, 'w').close()
            rc, msg = run_checker(checker, inp, contestant, ans)
            self_rc, self_msg = run_checker(checker, inp, ans, ans)
            if status != 'run' or rc != 0:
                nonzero += 1
            if rc == 3 or self_rc != 0:
                bad = True
            label = VERDICTS.get(rc, f'EXIT{rc}')
            print(f"{name:<24}{status:<10}{label:<10}{VERDICTS.get(self_rc, f'EXIT{self_rc}'):<10}  {msg[:70]}")
            if self_rc != 0:
                print(f'  reference rejected by checker: {self_msg}', file=sys.stderr)

        if nonzero == 0 and args.expect == 'reject':
            bad = True
            print('expected the solution to be rejected, but every test was accepted', file=sys.stderr)
        if nonzero and args.expect == 'ok':
            bad = True
        if bad:
            print('RESULT: FAILED', file=sys.stderr)
            return 1
        print('RESULT: OK')
        return 0


if __name__ == '__main__':
    sys.exit(main())
