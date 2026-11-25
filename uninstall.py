#!/usr/bin/env python3
"""Remove the SRE toolkit's skills, agent, hooks and approval rules.

    python3 uninstall.py [--dry-run] [--purge]

Without --purge, ~/.sre-toolkit (config, plans, audit) and your stored credentials stay.
"""
import os
import sys

if sys.version_info < (3, 11):
    sys.stderr.write("uninstall.py: Python 3.11 or newer is required.\n")
    sys.exit(1)

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "tools"))

from sre_work.clients import uninstall_main  # noqa: E402

if __name__ == "__main__":
    sys.exit(uninstall_main(sys.argv[1:]))
