import runpy
from pathlib import Path

runpy.run_path(str(Path(__file__).resolve().parent / "inspect_v5.py"), run_name="__main__")
