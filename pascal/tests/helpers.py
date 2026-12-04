"""Вспомогательные функции для тестов."""

import contextlib
import io

import main


def run_source(source):
    """Выполняет программу и возвращает словарь переменных корневой области."""
    tokens = main.tokenize(source)
    program = main.Parser(tokens).parse()
    return main.Interpreter().run(program)


def parse_source(source):
    """Строит AST без выполнения программы."""
    return main.Parser(main.tokenize(source)).parse()


def run_cli(directory, source, name="program.pas"):
    """Запускает main() на файле из указанного каталога.

    Возвращает (код возврата, stdout, stderr).
    """
    path = directory / name
    path.write_text(source, encoding="utf-8")
    return run_cli_path(path)


def run_cli_path(path):
    """Запускает main() на готовом файле и перехватывает вывод."""
    out = io.StringIO()
    err = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main.main([str(path)])
    return code, out.getvalue(), err.getvalue()
