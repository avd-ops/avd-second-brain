"""Allow invocation via `PYTHONPATH=estate_rag python3 -m avd_estate_rag`."""
from __future__ import annotations

import sys

from .cli import main

if __name__ == "__main__":
    sys.exit(main())
