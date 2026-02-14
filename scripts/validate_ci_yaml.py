#!/usr/bin/env python3
import sys
import traceback
from pathlib import Path

try:
    import yaml
except Exception:
    import subprocess
    subprocess.check_call([sys.executable, "-m", "pip", "install", "pyyaml"]) 
    import yaml

p = Path(r"d:\Programming projects\NUS ISS HireWise AI\hirewise-ai\.github\workflows\ci.yml")
if not p.exists():
    print(f"File not found: {p}")
    sys.exit(1)

try:
    with p.open(encoding="utf-8") as f:
        yaml.safe_load(f)
    print("YAML parse: OK")
except Exception:
    print("YAML parse error:")
    traceback.print_exc()
    sys.exit(2)
