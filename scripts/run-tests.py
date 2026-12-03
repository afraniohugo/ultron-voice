"""Run pytest with an owned temporary root, avoiding the unrelated global Temp ACL."""
from __future__ import annotations
import datetime
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]

def main():
    args = sys.argv[1:]
    if any(arg.startswith("--basetemp") for arg in args):
        raise SystemExit("The runner owns --basetemp; pass test paths and ordinary pytest options.")
    runs = ROOT / ".pytest_runs"
    runs.mkdir(exist_ok=True)
    if runs.is_symlink() or runs.resolve().parent != ROOT.resolve():
        raise SystemExit("TEST_ROOT_UNSAFE")
    run = Path(tempfile.mkdtemp(prefix="run-", dir=runs))
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1", "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"}
    result = subprocess.run([sys.executable, "-X", "utf8", "-m", "pytest", "--basetemp", str(run / "temp"), *args], cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
    (run / "pytest.log").write_text(result.stdout, encoding="utf-8")
    cleanup_error = "Exception ignored in atexit callback" in result.stdout or ("PermissionError" in result.stdout and "pytest-current" in result.stdout)
    receipt = {"at": datetime.datetime.now(datetime.timezone.utc).isoformat(), "exit_code": result.returncode, "cleanup_error": cleanup_error, "pass": result.returncode == 0 and not cleanup_error, "log": str(run / "pytest.log"), "basetemp": str(run / "temp"), "global_temp_modified": False}
    (run / "receipt.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")
    print(result.stdout[-6000:])
    print(json.dumps(receipt))
    return 0 if receipt["pass"] else result.returncode or 1

if __name__ == "__main__":
    raise SystemExit(main())
