"""Allow `python -m crawler`."""

import sys

from crawler.cli import main

# Exit with the code returned by the command.
sys.exit(main())
