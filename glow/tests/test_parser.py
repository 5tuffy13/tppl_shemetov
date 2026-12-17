"""Тесты синтаксического анализатора (парсера) Glow."""

import pytest

import main
from helpers import parse_source


def test_parse_all_statement_kinds():
    program = parse_source(
        "leds 4;\n"
        "set all color #112233;\n"
        "set 2 brightness 75%;\n"
        "on 1;\n"
        "off all;\n"
        "wait 250ms;\n"
        "repeat 0 {\n"
        "  wait 1s;\n"
        "};\n"
    )
    assert program.line == 1
    assert program.led_count == 4
    assert program.statements == [
        main.SetColor(line=2, target=None, color="#112233"),
        main.SetBrightness(line=3, target=2, brightness=75),
        main.TurnOn(line=4, target=1),
        main.TurnOff(line=5, target=None),
        main.Wait(line=6, value=250, unit="ms"),
        main.Repeat(line=7, count=0, body=[main.Wait(line=8, value=1, unit="s")]),
    ]


def test_parse_optional_semicolon_after_repeat_only_once():
    prog = parse_source("leds 1; repeat 1 { on 0; }; off 0;")
    assert len(prog.statements) == 2

    with pytest.raises(main.ParseError) as exc_info:
        parse_source("leds 1;\nrepeat 1 { on 0; };;")
    assert exc_info.value.line == 2
    assert exc_info.value.message == "ожидалась команда, получено ';'"


@pytest.mark.parametrize(
    "source, expected_line, expected_msg",
    [
        ("", 1, "ожидалось 'leds'"),
        ("on 0;", 1, "ожидалось 'leds'"),
        ("leds all;", 1, "ожидалось целое число"),
        ("leds 3 on 0;", 1, "ожидалась ';'"),
        ("leds 1;\nset color #000000;", 2, "ожидалось 'all' или целое число"),
        ("leds 1;\nset 0 on;", 2, "ожидалось 'color' или 'brightness'"),
        ("leds 1;\nset 0 color 123;", 2, "ожидался литерал цвета"),
        ("leds 1;\nset 0 color #000000", 2, "ожидалась ';'"),
        ("leds 1;\nset 0 brightness all;", 2, "ожидалось целое число"),
        ("leds 1;\nset 0 brightness 50;", 2, "ожидалась '%'"),
        ("leds 1;\nset 0 brightness 50%", 2, "ожидалась ';'"),
        ("leds 1;\non;", 2, "ожидалось 'all' или целое число"),
        ("leds 1;\noff 0", 2, "ожидалась ';'"),
        ("leds 1;\nwait ms;", 2, "ожидалось целое число"),
        ("leds 1;\nwait 10;", 2, "ожидалось 'ms' или 's'"),
        ("leds 1;\nwait 10ms", 2, "ожидалась ';'"),
        ("leds 1;\nrepeat { on 0; }", 2, "ожидалось целое число"),
        ("leds 1;\nrepeat 2 on 0;", 2, "ожидалась '{'"),
        ("leds 1;\nleds 2;", 2, "ожидалась команда, получено 'leds'"),
        ("leds 1;\n#FF0000;", 2, "ожидалась команда, получено '#FF0000'"),
        ("leds 1;\n}", 2, "лишняя '}'"),
        ("leds 1;\nrepeat 2 {\n  on 0;\n", 4, "не закрыт блок repeat: ожидалась '}'"),
    ],
)
def test_parse_errors_and_line_numbers(source, expected_line, expected_msg):
    with pytest.raises(main.ParseError) as exc_info:
        parse_source(source)
    assert exc_info.value.line == expected_line
    assert exc_info.value.message == expected_msg


def test_parse_eof_when_command_expected_inside_set():
    with pytest.raises(main.ParseError) as exc_info:
        parse_source("leds 1;\nset")
    assert exc_info.value.line == 2
    assert exc_info.value.message == "ожидалось 'all' или целое число"


def test_parse_unexpected_eof_message():
    tokens = main.tokenize("leds 1; ")
    # Имитируем вызов _parse_statement прямо на EOF
    parser = main.Parser(tokens)
    parser.pos = len(tokens) - 1
    with pytest.raises(main.ParseError) as exc_info:
        parser._parse_statement(0)
    assert exc_info.value.message == "ожидалась команда, получено 'конец файла'"


def test_parse_repeat_nesting_limit():
    # 64 вложенных repeat допустимы
    depth_64 = "leds 1;\n" + ("repeat 1 { " * 64) + "on 0;" + (" }" * 64)
    prog = parse_source(depth_64)
    assert isinstance(prog.statements[0], main.Repeat)

    # 65-й repeat должен упасть на строке этого repeat
    depth_65 = "leds 1;\n" + ("repeat 1 {\n" * 64) + "repeat 1 { on 0; }" + ("}" * 64)
    with pytest.raises(main.ParseError) as exc_info:
        parse_source(depth_65)
    assert exc_info.value.line == 66
    assert exc_info.value.message == "слишком глубокая вложенность repeat (максимум 64)"
