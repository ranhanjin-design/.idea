"""Run the offline test bank and write an evaluation report."""

from __future__ import annotations

import json
import os
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPORT_DIR = ROOT / "reports"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main() -> int:
    os.environ["PAWPLAN_FORCE_DEV"] = "1"
    os.chdir(ROOT)
    suite = unittest.defaultTestLoader.discover(str(ROOT / "tests"), top_level_dir=str(ROOT))
    result = unittest.TextTestRunner(verbosity=1).run(suite)
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "tests_run": result.testsRun,
        "failures": len(result.failures),
        "errors": len(result.errors),
        "was_successful": result.wasSuccessful(),
        "failed_cases": [str(case) for case, _ in result.failures + result.errors],
    }
    (REPORT_DIR / "eval_report.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    md = [
        "# PawPlan evaluation report",
        "",
        f"- Generated: {payload['generated_at']}",
        f"- Tests run: {payload['tests_run']}",
        f"- Failures: {payload['failures']}",
        f"- Errors: {payload['errors']}",
        f"- Success: {payload['was_successful']}",
        "",
    ]
    if payload["failed_cases"]:
        md.append("## Failed cases")
        md.extend(f"- {name}" for name in payload["failed_cases"])
    (REPORT_DIR / "eval_report.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
