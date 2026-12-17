"""Вспомогательные функции для тестов Glow."""

import contextlib
import io
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

import main


def parse_source(source: str) -> main.Program:
    """Токенизирует и строит AST без семантической проверки и исполнения."""
    return main.Parser(main.tokenize(source)).parse()


def check_source(source: str) -> List[main.SemanticError]:
    """Разбирает программу и возвращает список семантических ошибок."""
    return main.check_semantics(parse_source(source))


def run_source(source: str) -> Tuple[int, List[str]]:
    """Выполняет корректную программу в режиме симуляции и возвращает (время_мс, строки)."""
    program = parse_source(source)
    errors = main.check_semantics(program)
    assert not errors, f"Неожиданные семантические ошибки: {errors}"
    lines: List[str] = []
    total_ms = main.Interpreter(out=lines.append).run(program)
    return total_ms, lines


def run_cli(
    directory: Path,
    source: str,
    name: str = "program.glow",
    extra_args: Optional[Sequence[str]] = None,
) -> Tuple[int, str, str]:
    """Записывает файл во временный каталог и запускает main.main()."""
    path = directory / name
    path.write_text(source, encoding="utf-8")
    return run_cli_path(path, extra_args=extra_args)


def run_cli_path(
    path: Path, extra_args: Optional[Sequence[str]] = None
) -> Tuple[int, str, str]:
    """Запускает main.main() на готовом пути и перехватывает stdout/stderr."""
    argv = [str(path)]
    if extra_args:
        argv.extend(extra_args)
    out = io.StringIO()
    err = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main.main(argv)
    return code, out.getvalue(), err.getvalue()
