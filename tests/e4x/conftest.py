"""Make the E4-X modules (paper/e4x) importable by plain name, as the checker does."""

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parents[2] / "paper" / "e4x"
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
