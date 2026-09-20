#!/usr/bin/env python3
from dect_cmdp.plots import plot_original_qarc_architecture, plot_original_qarc_costs
from dect_cmdp.qarc import save_original_qarc_results


if __name__ == "__main__":
    print(save_original_qarc_results())
    plot_original_qarc_architecture()
    plot_original_qarc_costs()

