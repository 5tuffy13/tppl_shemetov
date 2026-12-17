"""Тесты семантической проверки Glow."""

from pathlib import Path

from helpers import check_source, run_cli_path


def test_semantics_valid_boundary_values():
    errors = check_source(
        "leds 1024;\n"
        "set 1023 color #ABCDEF;\n"
        "set 0 brightness 0%;\n"
        "set all brightness 100%;\n"
        "wait 3600000ms;\n"
        "wait 3600s;\n"
    )
    assert errors == []
    assert check_source("leds 1;\nrepeat 1000000 { }\n") == []


def test_semantics_leds_zero_skips_index_check_but_checks_other_rules():
    errors = check_source("leds 0;\nset 5 brightness 150%;\non 10;\n")
    assert [(e.line, e.message) for e in errors] == [
        (1, "количество светодиодов должно быть положительным"),
        (2, "яркость 150% вне диапазона 0-100%"),
    ]


def test_semantics_leds_over_limit():
    errors = check_source("leds 1025;\non 0;\n")
    assert [(e.line, e.message) for e in errors] == [
        (1, "количество светодиодов 1025 превышает предел 1024"),
    ]


def test_semantics_index_and_brightness_errors_order():
    errors = check_source(
        "leds 3;\n"
        "set 3 color #FF0000;\n"
        "set 5 brightness 101%;\n"
        "on 3;\n"
        "off 4;\n"
    )
    assert [(e.line, e.message) for e in errors] == [
        (2, "индекс светодиода 3 вне диапазона 0..2"),
        (3, "индекс светодиода 5 вне диапазона 0..2"),
        (3, "яркость 101% вне диапазона 0-100%"),
        (4, "индекс светодиода 3 вне диапазона 0..2"),
        (5, "индекс светодиода 4 вне диапазона 0..2"),
    ]


def test_semantics_example_04_exact_stderr():
    example = Path(__file__).resolve().parent.parent / "examples" / "04_semantic_errors.glow"
    code, out, err = run_cli_path(example)
    assert code == 1
    assert out == ""
    assert err == (
        "Строка 2: индекс светодиода 5 вне диапазона 0..2\n"
        "Строка 2: яркость 150% вне диапазона 0-100%\n"
    )


def test_semantics_wait_limits_ms_and_s():
    errors = check_source(
        "leds 1;\n"
        "wait 3600001ms;\n"
        "wait 3601s;\n"
    )
    assert [(e.line, e.message) for e in errors] == [
        (2, "длительность 3600001ms превышает предел 3600000 ms"),
        (3, "длительность 3601s превышает предел 3600000 ms"),
    ]


def test_semantics_repeat_zero_body_is_checked():
    errors = check_source(
        "leds 2;\n"
        "repeat 0 {\n"
        "  set 9 brightness 200%;\n"
        "}\n"
    )
    assert [(e.line, e.message) for e in errors] == [
        (3, "индекс светодиода 9 вне диапазона 0..1"),
        (3, "яркость 200% вне диапазона 0-100%"),
    ]


def test_semantics_repeat_limit_and_total_steps_limit():
    errors = check_source(
        "leds 1;\n"
        "repeat 1000001 { }\n"
    )
    assert [(e.line, e.message) for e in errors] == [
        (2, "количество повторений 1000001 превышает предел 1000000"),
        (1, "программа слишком большая: 1000001 шагов выполнения, предел 1000000"),
    ]


def test_semantics_total_steps_with_all_and_nested_repeat():
    # 1024 * 1000 = 1_024_000 шагов (> 1_000_000), но число повторений в пределах лимита.
    errors = check_source(
        "leds 1024;\n"
        "repeat 1000 {\n"
        "  on all;\n"
        "}\n"
    )
    # 1000 * (1 + 1024) = 1_025_000
    assert [(e.line, e.message) for e in errors] == [
        (1, "программа слишком большая: 1025000 шагов выполнения, предел 1000000"),
    ]
