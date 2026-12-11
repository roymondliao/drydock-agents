import os
import time
from pathlib import Path

Path("pgid.txt").write_text(str(os.getpgrp()))
time.sleep(60)
