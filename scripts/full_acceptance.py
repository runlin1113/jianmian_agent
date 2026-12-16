"""Run the repository's end-to-end suite without overwriting _build artifacts."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "_build" / "e2e_full.py"


def main() -> int:
    if not SOURCE.is_file():
        raise SystemExit("Existing full Chrome acceptance script is missing")
    with tempfile.TemporaryDirectory(prefix="jianmian-full-e2e-", ignore_cleanup_errors=True) as tmp:
        work = Path(tmp)
        runner = work / "e2e_full.py"
        runner.write_bytes(SOURCE.read_bytes())
        env = os.environ.copy()
        env["TEMP"] = str(work / "temp")
        Path(env["TEMP"]).mkdir()
        result = subprocess.run([sys.executable, str(runner), "http://127.0.0.1:8000"],
                                env=env, check=False)
        report_path = work / "e2e_report.json"
        if report_path.exists():
            report = json.loads(report_path.read_text(encoding="utf-8"))
            print(f"Isolated E2E report: {report.get('passed')} passed / {report.get('failed')} failed")
        return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
