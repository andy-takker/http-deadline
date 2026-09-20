PYTHON_VERSION = 3.14
PROJECT_NAME = http_deadline
TEST_FOLDER_NAME = tests

develop: clean-dev ##@Develop Create virtualenv
	python$(PYTHON_VERSION) -m venv .venv
	.venv/bin/pip install -U pip uv
	.venv/bin/uv sync --all-groups --all-extras
	.venv/bin/pre-commit install

clean-dev: ##@Develop Remove virtualenv
	rm -rf .venv

clean-cache: ##@Develop Remove Python cache files
	find . -type d -name __pycache__ -exec rm -rf {} +
	find . -type f -name "*.pyc" -delete
	find . -type f -name "*.pyo" -delete
	find . -type d -name "*.egg-info" -exec rm -rf {} +
	find . -type d -name ".mypy_cache" -exec rm -rf {} +
	find . -type d -name ".ruff_cache" -exec rm -rf {} +
	find . -type d -name ".pytest_cache" -exec rm -rf {} +

lint-ci: ruff mypy lint-imports ##@Linting Run all linters in CI

test-ci: ##@Test Run tests with pytest and coverage in CI
	.venv/bin/pytest ./tests --junitxml=./junit.xml --cov=./$(PROJECT_NAME) --cov-report=xml

ruff: ##@Linting Run ruff
	.venv/bin/ruff check ./$(PROJECT_NAME) ./tests/

ruff-format: ##@Linting Run ruff
	.venv/bin/ruff format ./$(PROJECT_NAME) ./tests/

mypy: ##@Linting Run mypy
	.venv/bin/mypy --config-file ./pyproject.toml ./$(PROJECT_NAME)

lint-imports: ##@Linting Run arch imports
	.venv/bin/lint-imports --config ./pyproject.toml
