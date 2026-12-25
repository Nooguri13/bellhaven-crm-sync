"""Settings. Secrets come from the environment or a git-ignored .env file."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_env = ROOT / ".env"
if _env.exists():
    for line in _env.read_text().splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())

BASE_URL = os.environ.get("BASE_URL", "https://analyst-assessment-production.up.railway.app").rstrip("/")
CRM_TOKEN = os.environ.get("CRM_TOKEN", "")
DB_PATH = os.environ.get("DB_PATH", str(ROOT / "review.db"))

OPERATOR = "Bellhaven"
PARENT_NAME = "Bellhaven Senior Living (Parent Account)"

# Operators Bellhaven says it absorbed (its About page). Only used as a last
# tie-break when several unowned copies of one facility exist. Harborview was
# acquired whole in 2025; only "select" Cedar Trail communities joined in 2026.
ACQUIRED = {"Harborview Care Group": 2, "Cedar Trail Communities": 1}

# Website care offering -> CRM care_type
CARE_TYPES = {
    "Short-Term Rehabilitation & Nursing": "Skilled Nursing",
    "Assisted Living": "Assisted Living",
    "Memory Support": "Memory Care",
}
