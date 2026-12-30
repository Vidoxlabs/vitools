"""Regenerate the committed golden files under ``tests/fixtures/golden/``.

Run from the repository root after changing an adapter or the canonical
fixture (``vt_helpers.make_golden_repo``)::

    uv run python packages/vitools-core/tests/regenerate_golden.py

The golden comparison test (``test_generator.py::test_golden_files``) recomputes
the same grouping via ``vt_helpers.collect_golden_files`` and compares
byte-for-byte, so this script and the test can never disagree about layout.
"""

from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from vt_helpers import collect_golden_files, make_golden_repo

GOLDEN_ROOT = Path(__file__).parent / "fixtures" / "golden"


def main() -> int:
    with tempfile.TemporaryDirectory() as td:
        root = make_golden_repo(Path(td))
        grouped = collect_golden_files(root)
    if GOLDEN_ROOT.exists():
        shutil.rmtree(GOLDEN_ROOT)
    total = 0
    for owner in sorted(grouped):
        for rel_path in sorted(grouped[owner]):
            dest = GOLDEN_ROOT / owner / rel_path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(grouped[owner][rel_path])
            total += 1
        print(f"{owner}: {len(grouped[owner])} file(s)")
    print(f"wrote {total} golden file(s) under {GOLDEN_ROOT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
