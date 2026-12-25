# Надёжный параллельный сборщик телеметрии с двух TCP-серверов — команды для запуска и тестов.
#
#   make              — запустить тесты (цель по умолчанию)
#   make coverage     — тесты с отчётом о покрытии main.py и clean_csv.py
#   make run          — запустить сбор данных (DURATION=10 по умолчанию)
#   make demo         — короткий живой запуск к учебным серверам (5 с)
#   make clean-csv    — пост-очистка существующих CSV-файлов в каталоге
#   make clean        — удалить виртуальное окружение, кеши и выходные CSV
#   make help         — справка по целям
#
# Виртуальное окружение создаётся автоматически (через uv, если он есть,
# иначе через python3 -m venv) и не попадает в репозиторий.

PYTHON ?= python3
VENV ?= .venv
BIN = $(VENV)/bin
DURATION ?= 10

.DEFAULT_GOAL := test

.PHONY: all help run demo test coverage clean-csv clean

all: test

help:
	@echo "make              - тесты (по умолчанию)"
	@echo "make coverage     - покрытие main.py и clean_csv.py"
	@echo "make run          - сбор данных (--duration $(DURATION))"
	@echo "make demo         - живой запуск к учебным серверам (--duration 5)"
	@echo "make clean-csv    - пост-очистка CSV-файлов (temp_pressure.csv, accel.csv)"
	@echo "make test         - тесты pytest"
	@echo "make clean        - удалить .venv, кеши и CSV"

$(BIN)/pytest:
	@if command -v uv >/dev/null 2>&1; then \
		uv venv $(VENV) && uv pip install --python $(BIN)/python pytest pytest-cov; \
	else \
		$(PYTHON) -m venv $(VENV) && \
		$(BIN)/python -m pip install --quiet --upgrade pip && \
		$(BIN)/python -m pip install pytest pytest-cov; \
	fi

test: $(BIN)/pytest
	@$(BIN)/pytest -q tests

coverage: $(BIN)/pytest
	@$(BIN)/pytest -q tests --cov=main --cov=clean_csv --cov-report=term-missing

run: $(BIN)/pytest
	@$(BIN)/python main.py --duration $(DURATION)

demo: $(BIN)/pytest
	@$(BIN)/python main.py --duration 5

clean-csv:
	@$(PYTHON) clean_csv.py

clean:
	rm -rf $(VENV) __pycache__ tests/__pycache__ .pytest_cache .coverage htmlcov temp_pressure.csv accel.csv
