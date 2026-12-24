import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLASSES = json.loads((ROOT / "shared/detect_classes.json").read_text("utf-8"))
