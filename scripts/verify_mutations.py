"""Check that the business oracles reject representative allocator regressions."""

from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
MODELS = Path("addons/stock_allocation_workbench/models")
TESTS = Path("tests")
CASES = (
    ("ignore stock decrements", "allocation.py", "remaining -= allocated", "remaining -= 0"),
    ("reverse same-count urgency", "allocation.py",
     "complete_queue = _complete_first(due_queue, prepared.remaining_template, available_qty, bound)",
     "complete_queue = _complete_first(list(reversed(due_queue)), prepared.remaining_template, available_qty, bound)"),
    ("drop identity check", "proof.py", 'if not digest or seal_snapshot(inputs, totals, rows, strategy) != digest:',
     'if False:'),
)


def run_case(label, filename, original, replacement):
    with tempfile.TemporaryDirectory(prefix="portfolio-mutation-") as work:
        copy = Path(work)
        shutil.copytree(ROOT / MODELS, copy / MODELS, ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(ROOT / TESTS, copy / TESTS, ignore=shutil.ignore_patterns("__pycache__"))
        target = copy / MODELS / filename
        source = target.read_text()
        if source.count(original) != 1:
            raise AssertionError(f"The mutation point for {label} changed.")
        target.write_text(source.replace(original, replacement, 1))
        trial = subprocess.run(
            [sys.executable, "-m", "pytest", "-x", "-q", "tests"],
            cwd=copy, capture_output=True, text=True, timeout=40,
        )
        if trial.returncode != 1 or "failed" not in trial.stdout:
            raise AssertionError(f"Oracle did not reject {label}:\n{trial.stdout}\n{trial.stderr}")
        failed = next((line for line in trial.stdout.splitlines() if line.startswith("FAILED")), trial.stdout[-300:])
        print(f"Rejected {label}: {failed}")


if __name__ == "__main__":
    for case in CASES:
        run_case(*case)
