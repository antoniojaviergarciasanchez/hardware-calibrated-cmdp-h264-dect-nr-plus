#!/usr/bin/env python3
from dect_cmdp.calibration import save_calibration_results


if __name__ == "__main__":
    summary = save_calibration_results()
    print(summary)

