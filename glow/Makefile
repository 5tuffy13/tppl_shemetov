# Интерпретатор учебного DSL Glow — удобные команды для запуска и тестов.
#
#   make              — запустить тесты (цель по умолчанию)
#   make coverage     — тесты с отчётом о покрытии main.py
#   make run          — выполнить пример (файл можно задать: FILE=...)
#   make demo         — прогнать все файлы из examples/
#   make device-demo  — запустить пример через pty-эмулятор устройства
#   make clean        — удалить виртуальное окружение и кеши
#   make help         — справка по целям
#
# Виртуальное окружение создаётся автоматически (через uv, если он есть,
# иначе через python3 -m venv) и не попадает в репозиторий.

PYTHON ?= python3
VENV ?= .venv
BIN = $(VENV)/bin
FILE ?= examples/03_trace.glow

.DEFAULT_GOAL := test

.PHONY: all help run demo device-demo test coverage clean

all: test

help:
	@echo "make              - тесты (по умолчанию)"
	@echo "make coverage     - покрытие main.py"
	@echo "make run          - выполнить FILE=$(FILE)"
	@echo "make demo         - выполнить все examples/*.glow"
	@echo "make device-demo  - эмулятор устройства через pty (FILE=$(FILE))"
	@echo "make test         - тесты pytest"
	@echo "make clean        - удалить .venv и кеши"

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
	@for file in examples/*.glow; do \
		echo "== $$file"; \
		$(BIN)/python main.py "$$file" || true; \
	done

device-demo: $(BIN)/pytest
	@$(BIN)/python tools/device_emulator.py $(FILE)

test: $(BIN)/pytest
	@$(BIN)/pytest -q tests

coverage: $(BIN)/pytest
	@$(BIN)/pytest -q tests --cov=main --cov-report=term-missing

clean:
	rm -rf $(VENV) __pycache__ tests/__pycache__ tools/__pycache__ .pytest_cache .coverage htmlcov
