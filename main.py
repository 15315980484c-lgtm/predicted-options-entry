"""Sandbox entrypoint for predicted-options-all-week-01.

The make.fun sandbox runs this file offline. Its only scored job is to
copy the bind receipt PREDICTED.json that sits beside it into
/output/PREDICTED.json. It must never crash when /output is absent
(local runs, tests), so the copy is wrapped defensively.
"""

import os
import shutil
import sys


def copy_receipt(source_dir=None, output_dir="/output"):
    """Copy PREDICTED.json from source_dir to output_dir; return dest or None."""
    here = source_dir or os.path.dirname(os.path.abspath(__file__))
    src = os.path.join(here, "PREDICTED.json")
    dest = os.path.join(output_dir, "PREDICTED.json")
    try:
        os.makedirs(output_dir, exist_ok=True)
        shutil.copyfile(src, dest)
        return dest
    except Exception as exc:  # never crash the sandbox run
        print(f"receipt copy skipped: {exc}")
        return None


def main():
    dest = copy_receipt()
    if dest:
        print(f"PREDICTED.json copied to {dest}")
    else:
        print("PREDICTED.json not copied (no writable /output); continuing")
    return 0


if __name__ == "__main__":
    sys.exit(main())
