"""The `venastine-bench` command: what the GitHub installer's launcher runs.

The installer builds the runner's own environment (Python 3.12+, Harbor)
and writes a `venastine-bench` command that runs this file with it. It is
`python -m venastine_bench` from any folder: the package beside this file
comes first on the import path, so the installed runner is always the one
of the installed harness.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from venastine_bench.__main__ import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main(prog="venastine-bench"))
