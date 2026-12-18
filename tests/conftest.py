"""The scripts are PEP 723 scripts and modules, not a package: import them
from scripts/."""

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))
