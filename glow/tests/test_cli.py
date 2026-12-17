"""Тесты CLI, чтения файлов, кодов возврата и точки входа __main__."""

import runpy
import sys
from pathlib import Path

import pytest

import main
from helpers import run_cli, run_cli_path


def test_cli_missing_file_and_directory(tmp_path):
    missing = tmp_path / "missing.glow"
    code, out, err = run_cli_path(missing)
    assert code == 1
    assert out == ""
    assert err.startswith(f"Ошибка: не удалось прочитать файл '{missing}':")

    code_dir, out_dir, err_dir = run_cli_path(tmp_path)
    assert code_dir == 1
    assert out_dir == ""
    assert err_dir.startswith(f"Ошибка: не удалось прочитать файл '{tmp_path}':")


def test_cli_invalid_utf8_and_utf8_bom(tmp_path):
    bad_file = tmp_path / "bad_utf8.glow"
    bad_file.write_bytes(b"\xff\xfe\x00\x00")
    code, out, err = run_cli_path(bad_file)
    assert code == 1
    assert out == ""
    assert err == f"Ошибка: не удалось декодировать файл '{bad_file}' как UTF-8\n"

    bom_file = tmp_path / "bom.glow"
    bom_file.write_bytes(b"\xef\xbb\xbfleds 1;\non 0;\n")
    code_bom, out_bom, err_bom = run_cli_path(bom_file)
    assert code_bom == 0
    assert err_bom == ""
    assert out_bom == (
        "0ms: LED 0 off, color #000000, brightness 100%\n"
        "0ms: LED 0 on, color #000000, brightness 100%\n"
        "Время завершения программы: 0 ms\n"
    )


def test_cli_lexical_and_syntax_errors_empty_stdout(tmp_path):
    code_lex, out_lex, err_lex = run_cli(tmp_path, "leds 1;\n@")
    assert code_lex == 1
    assert out_lex == ""
    assert err_lex == "Строка 2: недопустимый символ '@'\n"

    code_syn, out_syn, err_syn = run_cli(tmp_path, "leds 1;\non all\n")
    assert code_syn == 1
    assert out_syn == ""
    assert err_syn == "Строка 3: ожидалась ';'\n"


def test_cli_device_error_message(tmp_path):
    missing_port = str(tmp_path / "no_port")
    code, out, err = run_cli(
        tmp_path,
        "leds 1;\non 0;\n",
        extra_args=["--device", missing_port],
    )
    assert code == 1
    assert out == ""
    assert err.startswith(f"Ошибка устройства: не удалось открыть порт '{missing_port}':")


def test_cli_argparse_help_and_bad_args(capsys):
    with pytest.raises(SystemExit) as exc_help:
        main.main(["--help"])
    assert exc_help.value.code == 0
    captured = capsys.readouterr()
    assert "--device" in captured.out

    with pytest.raises(SystemExit) as exc_no_args:
        main.main([])
    assert exc_no_args.value.code == 2

    with pytest.raises(SystemExit) as exc_extra:
        main.main(["a.glow", "extra"])
    assert exc_extra.value.code == 2


def test_cli_sys_argv_and_run_as_main_module(tmp_path, monkeypatch, capsys):
    prog = tmp_path / "hello.glow"
    prog.write_text("leds 1;\nwait 10ms;\n", encoding="utf-8")

    monkeypatch.setattr(sys, "argv", ["glow", str(prog)])
    assert main.main() == 0
    captured = capsys.readouterr()
    assert captured.out == (
        "0ms: LED 0 off, color #000000, brightness 100%\n"
        "Время завершения программы: 10 ms\n"
    )
    assert captured.err == ""

    with pytest.raises(SystemExit) as exc_mod:
        runpy.run_module("main", run_name="__main__")
    assert exc_mod.value.code == 0
