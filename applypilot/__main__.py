import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENV_PY = ROOT / ".venv" / "Scripts" / "python.exe"


def _bootstrap_and_rerun(missing: str) -> int:
    """Plain `python -m applypilot` used a Python without our packages: set up .venv once, then rerun in it."""
    if Path(sys.executable).resolve() == VENV_PY.resolve():
        # Already inside .venv but a package is missing: repair the install, then ask for a rerun (no loop).
        print(f"Missing package '{missing}' in .venv; reinstalling requirements...")
        rc = subprocess.call([str(VENV_PY), "-m", "pip", "install", "-q", "-r", str(ROOT / "requirements.txt")])
        print("Repaired. Run your command again." if rc == 0 else "Reinstall failed; run setup.ps1.")
        return 1
    if not VENV_PY.exists():
        print("First run: setting up ApplyPilot's Python environment in .venv (one time, ~1 minute)...")
        if subprocess.call([sys.executable, "-m", "venv", str(ROOT / ".venv")]):
            return 1
        if subprocess.call([str(VENV_PY), "-m", "pip", "install", "-q", "-r", str(ROOT / "requirements.txt")]):
            print("Installing requirements failed. Check your internet connection and run setup.ps1.")
            return 1
        print("Setup done.\n")
    return subprocess.call([str(VENV_PY), "-m", "applypilot", *sys.argv[1:]],
                           env={**os.environ, "PYTHONPATH": str(ROOT)})


try:
    from .cli import main
except ModuleNotFoundError as e:
    sys.exit(_bootstrap_and_rerun(e.name))

main()
