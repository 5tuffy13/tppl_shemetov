"""Тесты командной строки: вывод, коды возврата и обработка файловых ошибок."""

import runpy
import subprocess
import sys
from pathlib import Path

import pytest

import main

from helpers import run_cli, run_cli_path

PROGRAM = "BEGIN\n    x := 2 + 3 * 2\nEND.\n"
EXPECTED = '{"x": 8}\n'


def test_successful_run(tmp_path, capsys):
    code, out, err = run_cli(tmp_path, PROGRAM)
    assert code == 0
    assert out == EXPECTED
    assert err == ""


def test_output_is_sorted_and_has_no_extra_text(tmp_path):
    code, out, _ = run_cli(tmp_path, "BEGIN b := 1; a := 2.5 END.")
    assert code == 0
    assert out == '{"a": 2.5, "b": 1}\n'


def test_usage_without_arguments(capsys):
    code = main.main([])
    captured = capsys.readouterr()
    assert code == 2
    assert captured.out == ""
    assert "usage: python main.py <program.pas>" in captured.err


def test_usage_with_two_arguments(capsys):
    code = main.main(["a.pas", "b.pas"])
    assert code == 2
    assert "usage" in capsys.readouterr().err


def test_missing_file(tmp_path, capsys):
    path = tmp_path / "nope.pas"
    code = main.main([str(path)])
    captured = capsys.readouterr()
    assert code == 1
    assert captured.out == ""
    assert "cannot read file" in captured.err
    assert str(path) in captured.err


def test_directory_instead_of_file(tmp_path, capsys):
    code = main.main([str(tmp_path)])
    assert code == 1
    assert "cannot read file" in capsys.readouterr().err


def test_file_is_not_utf8(tmp_path, capsys):
    path = tmp_path / "broken.pas"
    path.write_bytes(b"BEGIN x := 1 \xff END.")
    code = main.main([str(path)])
    captured = capsys.readouterr()
    assert code == 1
    assert "cannot decode file as UTF-8" in captured.err


def test_utf8_bom_is_accepted(tmp_path):
    path = tmp_path / "bom.pas"
    path.write_bytes(b"\xef\xbb\xbf" + PROGRAM.encode("utf-8"))
    code, out, err = run_cli_path(path)
    assert code == 0
    assert out == EXPECTED
    assert err == ""


def test_lexical_error(tmp_path):
    code, out, err = run_cli(tmp_path, "BEGIN x := 1 @ 2 END.")
    assert code == 1
    assert out == ""
    assert err.endswith(":1:14: lexical: unexpected character '@'\n")
    assert str(tmp_path / "program.pas") in err


def test_syntax_error(tmp_path):
    code, out, err = run_cli(tmp_path, "BEGIN x := 1 y := 2 END.")
    assert code == 1
    assert out == ""
    assert err.endswith(":1:14: syntax: expected ';'\n")


def test_runtime_error(tmp_path):
    code, out, err = run_cli(tmp_path, "BEGIN x := 1 / 0 END.")
    assert code == 1
    assert out == ""
    assert err.endswith(":1:14: runtime: division by zero\n")


def test_argv_is_read_from_sys_argv(tmp_path, monkeypatch, capsys):
    path = tmp_path / "argv.pas"
    path.write_text(PROGRAM, encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["main.py", str(path)])
    code = main.main()
    captured = capsys.readouterr()
    assert code == 0
    assert captured.out == EXPECTED
    assert captured.err == ""


def test_module_entrypoint(tmp_path, monkeypatch, capsys):
    path = tmp_path / "module.pas"
    path.write_text(PROGRAM, encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["main.py", str(path)])
    with pytest.raises(SystemExit) as exit_info:
        runpy.run_module("main", run_name="__main__")
    assert exit_info.value.code == 0
    assert capsys.readouterr().out == EXPECTED


def test_deeply_nested_program(tmp_path):
    # Слишком глубокая вложенность не должна ронять программу трассировкой.
    source = "BEGIN x := " + "(" * 3000 + "1" + ")" * 3000 + " END."
    code, out, err = run_cli(tmp_path, source)
    assert code == 1
    assert out == ""
    assert err.endswith(":1:1: syntax: program is too deeply nested\n")


def test_examples_through_subprocess():
    root = Path(__file__).resolve().parent.parent
    example = root / "examples" / "02_arithmetic.pas"
    result = subprocess.run(
        [sys.executable, str(root / "main.py"), str(example)],
        capture_output=True,
        text=True,
        check=False,
        cwd=str(root),
    )
    assert result.returncode == 0
    assert result.stdout == '{"x": 17, "y": 11.0}\n'
    assert result.stderr == ""
