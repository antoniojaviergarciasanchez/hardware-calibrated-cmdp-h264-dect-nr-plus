#!/usr/bin/env python3
from dect_cmdp.plots import plot_fixed_trajectory


if __name__ == "__main__":
    plot_fixed_trajectory("static", 4)
    plot_fixed_trajectory("dynamic", 5)

