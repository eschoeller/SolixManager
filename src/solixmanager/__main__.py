"""Allows ``python -m solixmanager``."""

import sys

from .cli import main

sys.exit(main())
