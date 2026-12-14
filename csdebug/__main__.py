"""python3 -m csdebug: the same as the csdebug command."""

import sys

from csdebug.cli import main

sys.exit(main(sys.argv[1:]))
