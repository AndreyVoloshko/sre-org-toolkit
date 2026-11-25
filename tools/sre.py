#!/usr/bin/env python3
"""SRE toolkit CLI. Usage: python3 tools/sre.py <command> [options]   (see --help)

Kept compatible with old interpreters up to the version check, so an old python3 gets a
clear message instead of a syntax error.
"""
import os
import sys

if sys.version_info < (3, 11):
    sys.stderr.write(
        "sre: Python 3.11 or newer is required (this is %d.%d at %s).\n"
        "Run install.py with a newer python3; it pins that interpreter for the skills.\n"
        % (sys.version_info[0], sys.version_info[1], sys.executable)
    )
    sys.exit(1)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from sre_work.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
