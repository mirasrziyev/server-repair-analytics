"""Run the whole pipeline with one command:  python run_pipeline.py

Steps run in order and the run stops at the first failure, so a failed
critical check never refreshes the dashboard files with bad data.
Schedule this file (Windows Task Scheduler, cron) to refresh the data automatically.
"""

import subprocess
import sys
import time
from pathlib import Path

STEPS = [
    "01_extract_standardize.py",
    "02_load_sql.py",
    "03_quality_checks.py",
    "04_export_tableau.py",
    "05_root_cause.py",
]
SRC = Path(__file__).resolve().parent / "src"

start = time.time()
for step in STEPS:
    print(f"\n=== {step} ===", flush=True)
    result = subprocess.run([sys.executable, str(SRC / step)], cwd=SRC.parent)
    if result.returncode != 0:
        sys.exit(f"\nPipeline stopped at {step}. Nothing after it was refreshed.")
print(f"\nPipeline finished in {time.time() - start:.0f} seconds.")
