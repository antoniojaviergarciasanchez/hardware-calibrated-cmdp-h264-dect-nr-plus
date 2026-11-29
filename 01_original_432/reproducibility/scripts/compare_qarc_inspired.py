#!/usr/bin/env python3
from dect_cmdp.plots import plot_qarc_inspired_sensitivity
from dect_cmdp.sensitivity import save_sensitivity_results


if __name__ == "__main__":
    print(save_sensitivity_results())
    plot_qarc_inspired_sensitivity()

