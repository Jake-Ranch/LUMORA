"""Make ``host/`` importable in tests without installing the package."""
import sys
from pathlib import Path

HOST_ROOT = Path(__file__).resolve().parents[1]
if str(HOST_ROOT) not in sys.path:
    sys.path.insert(0, str(HOST_ROOT))
