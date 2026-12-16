"""Validate every case in a directory and (re)write its SHA-256 manifest.

    python research/blind/freeze.py research/blind/cases/blind

Freezing is a deliberate act: run.py refuses a case set whose files no longer
match the manifest.  Re-freeze only to fix an authoring error, and say so in
the commit message; never to make a system under test pass.
"""

from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from harness.cases import load_dir, write_manifest  # noqa: E402


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    directory = Path(argv[0])
    target = write_manifest(directory)
    cases = load_dir(directory)
    checks = sum(len(case.expect) for case in cases)
    print(f"froze {len(cases)} cases, {checks} checkpoints -> {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
