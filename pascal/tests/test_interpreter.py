"""Тесты вычисления: семантика выражений, областей видимости и ошибки."""

import pytest

import main

from helpers import run_source


def test_empty_program():
    assert run_source("BEGIN END.") == {}


def test_arithmetic_from_the_task():
    result = run_source(
        "BEGIN\n"
        "    x := 2 + 3 * (2 + 3);\n"
        "    y := 2 / 2 - 2 + 3 * ((1 + 1) + (1 + 1));\n"
        "END."
    )
    assert result == {"x": 17, "y": 11.0}
    assert isinstance(result["x"], int)
    assert isinstance(result["y"], float)


def test_nested_block_variables_disappear():
    result = run_source(
        "BEGIN\n"
        "    y := 2;\n"
        "    BEGIN\n"
        "        a := 3;\n"
        "        a := a;\n"
        "        b := 10 + a + 10 * y / 4;\n"
        "        c := a - b\n"
        "    END;\n"
        "    x := 11;\n"
        "END."
    )
    assert result == {"x": 11, "y": 2}


def test_unary_operators_and_real_division():
    result = run_source("BEGIN\n    a := -7 / 2;\n    b := +3 * -2;\nEND.")
    assert result == {"a": -3.5, "b": -6}
    assert isinstance(result["b"], int)


def test_float_literals():
    result = run_source(
        "BEGIN\n"
        "    a := 1.5;\n"
        "    b := a * 2;\n"
        "    c := 1 / 4;\n"
        "    d := a + 1;\n"
        "    e := 4 / 2\n"
        "END."
    )
    assert result == {"a": 1.5, "b": 3.0, "c": 0.25, "d": 2.5, "e": 2.0}


def test_assignment_updates_outer_scope():
    result = run_source(
        "BEGIN\n"
        "    x := 1;\n"
        "    BEGIN\n"
        "        x := x + 1;\n"
        "        y := 10\n"
        "    END;\n"
        "    z := x\n"
        "END."
    )
    assert result == {"x": 2, "z": 2}


def test_integer_arithmetic_stays_integer():
    result = run_source("BEGIN x := 2 + 3 * 4 - 6 END.")
    assert result["x"] == 8
    assert isinstance(result["x"], int)


def test_division_always_returns_float():
    result = run_source("BEGIN a := 2 / 2; b := 10 / 4 END.")
    assert result["a"] == 1.0
    assert isinstance(result["a"], float)
    assert result["b"] == 2.5


def test_mixed_arithmetic_becomes_float():
    result = run_source("BEGIN a := 1 + 1.0; b := 2 * 1.5 - 1 END.")
    assert result == {"a": 2.0, "b": 2.0}
    assert isinstance(result["a"], float)
    assert isinstance(result["b"], float)


def test_backslash_works_as_division():
    assert run_source("BEGIN x := 9 \\ 2 END.") == {"x": 4.5}


def test_shadowing_is_not_performed():
    # Присваивание обновляет ближайшую видимую переменную,
    # новая переменная с тем же именем не создаётся.
    result = run_source("BEGIN x := 1; BEGIN x := 2 END; y := x END.")
    assert result == {"x": 2, "y": 2}


def test_deeply_nested_blocks():
    result = run_source("BEGIN a := 1; BEGIN b := 2; BEGIN c := 3; d := a + b + c END END END.")
    assert result == {"a": 1}


def test_variables_are_case_sensitive():
    assert run_source("BEGIN x := 1; X := 2 END.") == {"X": 2, "x": 1}


def test_empty_statements_are_ignored():
    assert run_source("BEGIN ; ; x := 1; ; END.") == {"x": 1}


def test_variable_must_be_defined_before_use():
    with pytest.raises(main.ExecutionError) as error:
        run_source("BEGIN x := y; y := 1 END.")
    assert error.value.message == "undefined variable 'y'"
    assert (error.value.line, error.value.col) == (1, 12)


def test_undefined_variable_in_nested_block():
    with pytest.raises(main.ExecutionError) as error:
        run_source("BEGIN\n    y := 1;\n    BEGIN\n        x := y + z\n    END\nEND.")
    assert (error.value.line, error.value.col) == (4, 18)
    assert error.value.message == "undefined variable 'z'"
    assert error.value.category == "runtime"


def test_division_by_zero():
    with pytest.raises(main.ExecutionError) as error:
        run_source("BEGIN\n    x := 1 / 0\nEND.")
    assert (error.value.line, error.value.col) == (2, 12)
    assert error.value.message == "division by zero"
    assert error.value.category == "runtime"


def test_division_by_zero_float():
    with pytest.raises(main.ExecutionError) as error:
        run_source("BEGIN x := 1 / 0.0 END.")
    assert (error.value.line, error.value.col) == (1, 14)
    assert error.value.message == "division by zero"


def test_division_by_zero_from_expression():
    with pytest.raises(main.ExecutionError) as error:
        run_source("BEGIN x := 1 / (2 - 2) END.")
    assert (error.value.line, error.value.col) == (1, 14)
    assert error.value.message == "division by zero"


def test_integer_literals_are_exact():
    result = run_source("BEGIN x := 12345678901234567890 + 1 END.")
    assert result["x"] == 12345678901234567891


def test_result_contains_only_root_scope():
    result = run_source("BEGIN x := 1; BEGIN y := 2 END END.")
    assert result == {"x": 1}
