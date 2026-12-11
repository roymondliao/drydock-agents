import os
import sys
from pathlib import Path

mode = Path("status.txt").read_text().strip()
artifacts = Path(os.environ["DRY_WORKER_BROWSER_ARTIFACTS"])
(artifacts / "out.txt").write_text(mode)
print(f"attempt:{mode}", flush=True)
sys.exit(0 if mode == "pass" else 1)
