#!/usr/bin/env python3
"""Install the SRE toolkit for Copilot (CLI, VS Code) and Claude Code.

    python3 install.py [--profile profiles/pnr-sre.toml] [--dry-run] [--no-copilot] [--no-claude] [--no-vscode]

Run it with the Python 3.11+ you want the skills to use; rerun it after `git pull`.
"""
import os
import sys

if sys.version_info < (3, 11):
    sys.stderr.write("install.py: Python 3.11 or newer is required (this is %d.%d at %s).\n"
                     "Run it with a newer interpreter, e.g. python3.12 install.py\n"
                     % (sys.version_info[0], sys.version_info[1], sys.executable))
    sys.exit(1)

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "tools"))

from sre_work.clients import install_main  # noqa: E402

if __name__ == "__main__":
    sys.exit(install_main(sys.argv[1:]))
