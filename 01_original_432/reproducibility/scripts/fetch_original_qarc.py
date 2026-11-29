#!/usr/bin/env python3
import subprocess
from pathlib import Path


REPOSITORY = "https://github.com/thu-media/QARC.git"
COMMIT = "02c081703e5fd8fd0787b308aed3a48283d1ad7f"
DESTINATION = Path(__file__).resolve().parents[1] / "external" / "QARC"


def main() -> None:
    if DESTINATION.exists():
        raise SystemExit(f"Destination already exists: {DESTINATION}")
    DESTINATION.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "clone", REPOSITORY, str(DESTINATION)], check=True)
    subprocess.run(["git", "checkout", COMMIT], cwd=DESTINATION, check=True)
    print(f"Original QARC checked out at {COMMIT}")
    print("QARC uses its own BSD-3-Clause license and legacy Python 2.7 environment.")


if __name__ == "__main__":
    main()

