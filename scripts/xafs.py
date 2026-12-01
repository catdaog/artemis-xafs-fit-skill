"""Common entry point for the local XAFS workbench."""

from pathlib import Path
import runpy
import sys

HERE = Path(__file__).resolve().parent
ROUTES = {
    "review": "scan_review.py",
    "plan": "sample_plan.py",
    "fit": "fit_pipeline.py",
    "study": "fit_compare.py",
    "view": "review_view.py",
    "export": "project_export.py",
    "wt": "exafs_wavelet.py",
    "cif": "cif_tools.py",
    "calibrate": "foil_calibrate.py",
    "xanes": "xanes_fit.py",
}


def main():
    if len(sys.argv) < 2 or sys.argv[1] in ("-h", "--help"):
        print(
            "xafs "
            + " | ".join(ROUTES)
            + "\nUse xafs ROUTE --help for inputs and options."
        )
        return
    command = sys.argv.pop(1)
    if command not in ROUTES:
        raise SystemExit("Unknown XAFS task: " + command)
    local = HERE.parent / ".deps" / "python"
    if local.is_dir():
        sys.path.insert(0, str(local))
    script = HERE / ROUTES[command]
    sys.argv[0] = str(script)
    runpy.run_path(str(script), run_name="__main__")


if __name__ == "__main__":
    main()
