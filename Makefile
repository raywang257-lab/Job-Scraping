.PHONY: install test lint typecheck audit verify

install:
	python -m pip install -e '.[dev]'

test:
	pytest --cov=job_scraping --cov-report=term-missing

lint:
	ruff check .

typecheck:
	mypy src

audit:
	pip-audit

verify: lint typecheck test
