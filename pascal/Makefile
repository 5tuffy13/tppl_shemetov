# Interpreter for a Pascal subset — удобные команды для запуска и тестов.
#
#   make            — запустить тесты (цель по умолчанию)
#   make run        — выполнить пример (файл можно задать: FILE=...)
#   make demo       — прогнать все файлы из examples/
#   make test       — тесты pytest
#   make coverage   — тесты с отчётом о покрытии main.py
#   make clean      — удалить виртуальное окружение и кеши
#
# Виртуальное окружение создаётся автоматически (через uv, если он есть,
# иначе через python3 -m venv) и не попадает в репозиторий.

PYTHON ?= python3
VENV ?= .venv
BIN = $(VENV)/bin
FILE ?= examples/02_arithmetic.pas

.DEFAULT_GOAL := test

.PHONY: all help run demo test coverage clean

all: test

help:
	@echo "make            - тесты (по умолчанию)"
	@echo "make run        - выполнить FILE=$(FILE)"
	@echo "make demo       - выполнить все examples/*.pas"
	@echo "make test       - тесты pytest"
	@echo "make coverage   - покрытие main.py"
	@echo "make clean      - удалить .venv и кеши"

$(BIN)/pytest:
	@if command -v uv >/dev/null 2>&1; then \
		uv venv $(VENV) && uv pip install --python $(BIN)/python pytest pytest-cov; \
	else \
		$(PYTHON) -m venv $(VENV) && \
		$(BIN)/python -m pip install --quiet --upgrade pip && \
		$(BIN)/python -m pip install pytest pytest-cov; \
	fi

run: $(BIN)/pytest
	@$(BIN)/python main.py $(FILE)

demo: $(BIN)/pytest
	@for file in examples/*.pas; do \
		echo "== $$file"; \
		$(BIN)/python main.py "$$file" || true; \
	done

test: $(BIN)/pytest
	@$(BIN)/pytest -q tests

coverage: $(BIN)/pytest
	@$(BIN)/pytest -q tests --cov=main --cov-report=term-missing

clean:
	rm -rf $(VENV) __pycache__ tests/__pycache__ .pytest_cache .coverage htmlcov
