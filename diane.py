#!/usr/bin/env python3
"""Diane's commands from the checkout: `python diane.py X` is `diane X` (`pip install -e .` makes the `diane` command,
with the venv's Python; the code is diane/cli.py)."""
import sys

if sys.version_info < (3, 11):      # tomllib, and the anthropic package Diane needs, start there
    sys.exit(f"Diane needs Python 3.11 or newer, and this is {sys.version.split()[0]} ({sys.executable}): "
             "docs/INSTALL.md, step 2, says which Python to make the venv with")

from diane.cli import main  # noqa: E402

if __name__ == "__main__":
    main()
