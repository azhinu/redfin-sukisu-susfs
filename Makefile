PYTHON ?= python3

.PHONY: check test lint

check: test lint

test:
	PYTHONPATH=scripts $(PYTHON) -m unittest discover -s tests -p 'test_*.py'

lint:
	$(PYTHON) scripts/check-style.py
