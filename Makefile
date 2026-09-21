PYTHON_VERSION = 3.14
PROJECT_NAME = http_deadline
TEST_FOLDER_NAME = tests
RUN ?= local-01
SCENARIO ?= slow_headers

develop: clean-dev ##@Develop Create virtualenv
	python$(PYTHON_VERSION) -m venv .venv
	.venv/bin/pip install -U pip uv
	.venv/bin/uv sync --locked --all-groups --all-extras
	.venv/bin/pre-commit install

develop-ci: ##@Develop Install locked dependencies for CI
	uv sync --locked --all-groups --all-extras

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
	.venv/bin/ruff check ./$(PROJECT_NAME) ./tests/ ./tools/ ./examples/

ruff-format: ##@Linting Run ruff format
	.venv/bin/ruff format ./$(PROJECT_NAME) ./tests/ ./tools/ ./examples/

mypy: ##@Linting Run mypy
	.venv/bin/mypy --config-file ./pyproject.toml ./$(PROJECT_NAME) ./tools ./examples

lint-imports: ##@Linting Run arch imports
	.venv/bin/lint-imports --config ./pyproject.toml

demo: ##@Experiments Run one operation per policy and print timelines (SCENARIO=...)
	.venv/bin/python -m $(PROJECT_NAME) demo $(SCENARIO)

benchmark-smoke: ##@Experiments Short suite: 3 operations per policy, one repetition
	.venv/bin/python -m $(PROJECT_NAME) run --suite experiments/suites/smoke.yaml --profile smoke --output results/$(RUN)

benchmark: ##@Experiments Full core suite (takes roughly 40 minutes)
	.venv/bin/python -m $(PROJECT_NAME) run --suite experiments/suites/core.yaml --profile full --output results/$(RUN)

validate-results: ##@Experiments Check invariants and checksums of results/RUN
	.venv/bin/python -m tools.validate_results results/$(RUN)

plots: ##@Experiments Draw figures from results/RUN into results/RUN/derived
	.venv/bin/python -m tools.plot_results results/$(RUN)

plots-compact: ##@Experiments Two-variant figures with plain labels into results/RUN/derived
	.venv/bin/python -m tools.plot_results results/$(RUN) --compact

tables: ##@Experiments Build Markdown tables and numbers.json from results/RUN
	.venv/bin/python -m tools.build_tables results/$(RUN)

docs-check: ##@Experiments Fail on placeholders, local paths and dead local links in READMEs; run the example
	.venv/bin/python -m tools.verify_links README.md
	.venv/bin/python -m tools.verify_links results/README.md
	.venv/bin/python examples/deadline_placement.py

HELP_FUN = \
	%help; while(<>){push@{$$help{$$2//'options'}},[$$1,$$3] \
	if/^([\w-_]+)\s*:.*\#\#(?:@(\w+))?\s(.*)$$/}; \
    print"$$_:\n", map"  $$_->[0]".(" "x(20-length($$_->[0])))."$$_->[1]\n",\
    @{$$help{$$_}},"\n" for keys %help; \

help: ##@Help Show this help
	@echo -e "Usage: make [target] ... \n"
	@perl -e '$(HELP_FUN)' $(MAKEFILE_LIST)
