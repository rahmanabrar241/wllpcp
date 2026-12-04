"""Central configuration. Everything is overridable by environment variables (no secrets needed)."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_PACK = Path(os.getenv("DATA_PACK", ROOT / "Data_Pack"))
DB_PATH = Path(os.getenv("DB_PATH", ROOT / "runtime" / "water.db"))
LOG_DIR = Path(os.getenv("LOG_DIR", ROOT / "runtime" / "logs"))
GEN_DIR = Path(os.getenv("GEN_DIR", ROOT / "runtime" / "generated"))

POLICY_VERSION = "fusion-policy-1.0"
MODEL_VERSION = "roles-1.0"

# History extension (data note): days of generated baseline before the first real row
HISTORY_DAYS = int(os.getenv("HISTORY_DAYS", "28"))
SEED = int(os.getenv("SEED", "42"))

# Optional fixed clock for demos (ISO, UTC). Default: latest event time seen in the data.
AS_OF_OVERRIDE = os.getenv("AS_OF") or None

ROLE_NAMES = ["temporal", "hydraulic", "reports", "impact"]
# Fusion weights for the three signal roles (impact multiplies, it does not add)
ROLE_WEIGHTS = {"temporal": 0.45, "hydraulic": 0.30, "reports": 0.25}

REPORT_WINDOW_H = 6         # "recent" report window
REPORT_CONTEXT_H = 24       # reports older than this do not drive rank
CRITICAL_RADIUS_M = 400
