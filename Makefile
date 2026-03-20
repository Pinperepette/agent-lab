.PHONY: install install-dev install-web test test-cov lint clean

install:
	pip install -e .

install-dev:
	pip install -e ".[dev]"

install-web:
	pip install -e ".[web]"

test:
	pytest tests/ -v

test-cov:
	pytest tests/ -v --cov=agent_lab --cov-report=term-missing

clean:
	rm -rf build/ dist/ *.egg-info .pytest_cache htmlcov .coverage
	find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true
