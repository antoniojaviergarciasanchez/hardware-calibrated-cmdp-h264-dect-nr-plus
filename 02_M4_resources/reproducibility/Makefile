PYTHON ?= python3

.PHONY: setup reproduce test clean fetch-qarc

setup:
	$(PYTHON) -m venv .venv
	.venv/bin/python -m pip install --upgrade pip
	.venv/bin/python -m pip install -e .

reproduce:
	$(PYTHON) scripts/reproduce_all.py

test:
	$(PYTHON) -m unittest discover -s tests -v

fetch-qarc:
	$(PYTHON) scripts/fetch_original_qarc.py

clean:
	rm -f results/figures/*.png results/figures/*.pdf
	rm -f results/metrics/*.json results/tables/*.csv

