"""Fixed-clock blind replay harness for Lumora Brain.

The harness drives the real backend through its HTTP API with a controlled
clock and simulated scheduler ticks, records what the today view actually
returns at each checkpoint, and only afterwards scores those observations
against expectations that the system under test never sees.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))
