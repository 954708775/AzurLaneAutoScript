#!/usr/bin/env python3
"""Keep normal Git operations and refuse hard reset over tracked local work."""

import os
import shutil
import subprocess
import sys


def main(args):
    git = shutil.which('git')
    if git is None or os.path.realpath(git) == os.path.realpath(__file__):
        print('ALAS local-change guard: cannot find Git on PATH.', file=sys.stderr)
        return 2
    if args and args[0] == 'reset' and any(a == '--hard' or a.startswith('--hard=') for a in args[1:]):
        result = subprocess.run([git, 'diff', '--quiet', 'HEAD', '--'])
        if result.returncode != 0:
            print('ALAS local-change guard: hard reset refused; preserve/review local repairs before updating.', file=sys.stderr)
            return 2
    os.execv(git, [git] + args)


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
