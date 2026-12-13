#!/usr/bin/env python3
"""Run a solution against a testlib interactor on every test, with a wall time limit.

The solution's stdout feeds the interactor's stdin and the interactor's stdout feeds
the solution's stdin. The interactor runs as `interactor in tout ans`. Both processes
are killed when the interactor does not finish within --time-limit seconds.

Interactor exit codes: 0 ok, 1 wa, 2 pe, 3 fail (broken interactor or answer), 7 points.

Example:
  run_interactive.py --interactor interactor.cpp --testlib DIR --solution ./main \
      --tests tests --expect ok
"""
import argparse
import glob
import os
import subprocess
import sys
import tempfile
import time
from shutil import which

VERDICTS = {0: 'OK', 1: 'WA', 2: 'PE', 3: 'FAIL', 7: 'POINTS'}


def die(msg):
    print('error: ' + msg, file=sys.stderr)
    sys.exit(2)


def compile_interactor(source, testlib_dir, build_dir):
    if which('g++') is None:
        die('g++ not found in PATH; install it to compile the interactor')
    binary = os.path.join(build_dir, 'interactor')
    cmd = ['g++', '-std=c++20', '-O2', '-I', testlib_dir, source, '-o', binary]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        print(res.stderr, file=sys.stderr)
        die('interactor failed to compile')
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


def run_test(interactor, solution, inp, ans, tmp, time_limit):
    """Returns (interactor_rc or None on timeout, status string)."""
    tout = os.path.join(tmp, 'tout')
    open(tout, 'w').close()
    r1, w1 = os.pipe()  # solution stdout -> interactor stdin
    r2, w2 = os.pipe()  # interactor stdout -> solution stdin
    sol = inter = None
    try:
        sol = subprocess.Popen([solution], stdin=r2, stdout=w1, stderr=subprocess.DEVNULL)
        inter = subprocess.Popen([interactor, inp, tout, ans], stdin=r1, stdout=w2,
                                 stderr=subprocess.PIPE, text=True)
    finally:
        for fd in (r1, w1, r2, w2):
            os.close(fd)
    if inter is None:
        sol.kill()
        sol.wait()
        die('could not start the interactor')
    try:
        inter.wait(timeout=time_limit)
        status = 'done'
    except subprocess.TimeoutExpired:
        inter.kill()
        inter.wait()
        status = 'TLE'
    sol.kill()  # the interactor is done or killed; a waiting solution must not linger
    sol.wait()
    err = (inter.stderr.read() or '').strip() if inter.stderr else ''
    if status == 'TLE':
        return None, 'TLE', err
    return inter.returncode, 'done', err


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--interactor', required=True, help='interactor .cpp (testlib)')
    p.add_argument('--testlib', required=True, help='directory containing testlib.h')
    p.add_argument('--solution', required=True, help='compiled solution binary')
    p.add_argument('--tests', nargs='+', required=True, help='directories (NAME.in/NAME.out) or globs of .in files')
    p.add_argument('--expect', choices=['ok', 'reject'], default='ok',
                   help='ok: solution must pass every test; reject: must fail at least one')
    p.add_argument('--time-limit', type=float, default=5.0, help='wall seconds per test (default 5)')
    args = p.parse_args()

    pairs = collect_inputs(args.tests)
    with tempfile.TemporaryDirectory(prefix='run_interactive_') as tmp:
        interactor = compile_interactor(args.interactor, args.testlib, tmp)
        print(f"{'test':<24}{'result':<10}{'time':>8}  message")
        failed = 0
        bad = False
        for inp, ans in pairs:
            name = os.path.basename(inp)
            start = time.monotonic()
            rc, status, err = run_test(interactor, args.solution, inp, ans, tmp, args.time_limit)
            elapsed = time.monotonic() - start
            if status == 'TLE':
                label = 'TLE'
                failed += 1
            else:
                label = VERDICTS.get(rc, f'EXIT{rc}')
                if rc == 3:
                    bad = True
                if rc != 0:
                    failed += 1
            print(f'{name:<24}{label:<10}{elapsed:>7.2f}s  {err[:70]}')
        if args.expect == 'ok' and failed:
            bad = True
        if args.expect == 'reject' and not failed:
            bad = True
            print('expected the solution to be rejected, but every test passed', file=sys.stderr)
        if bad:
            print('RESULT: FAILED', file=sys.stderr)
            return 1
        print('RESULT: OK')
        return 0


if __name__ == '__main__':
    sys.exit(main())
