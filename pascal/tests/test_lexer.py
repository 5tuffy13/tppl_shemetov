"""Тесты лексического анализатора."""

import pytest

import main

from helpers import parse_source


def kinds(source):
    return [token.kind for token in main.tokenize(source)]


def values(source):
    return [token.value for token in main.tokenize(source)]


def test_token_positions():
    tokens = main.tokenize("BEGIN\n  x := 1.5;\nEND.")
    assert [(t.kind, t.value, t.line, t.col) for t in tokens] == [
        ("BEGIN", "BEGIN", 1, 1),
        ("ID", "x", 2, 3),
        ("ASSIGN", ":=", 2, 5),
        ("NUMBER", "1.5", 2, 8),
        ("SEMI", ";", 2, 11),
        ("END", "END", 3, 1),
        ("DOT", ".", 3, 4),
        ("EOF", "", 3, 5),
    ]


def test_keywords_are_case_insensitive():
    assert kinds("Begin bEgIn BEGIN") == ["BEGIN", "BEGIN", "BEGIN", "EOF"]
    assert kinds("end End END.") == ["END", "END", "END", "DOT", "EOF"]


def test_identifiers_are_case_sensitive():
    assert values("x X _a a1") == ["x", "X", "_a", "a1", ""]


def test_keyword_prefix_is_identifier():
    assert kinds("beginners ending") == ["ID", "ID", "EOF"]


def test_numbers():
    assert values("12 0.5 12.75") == ["12", "0.5", "12.75", ""]
    # Точка входит в число только при цифрах с обеих сторон.
    assert [(t.kind, t.value) for t in main.tokenize("5.")] == [
        ("NUMBER", "5"),
        ("DOT", "."),
        ("EOF", ""),
    ]
    assert [(t.kind, t.value) for t in main.tokenize(".5")] == [
        ("DOT", "."),
        ("NUMBER", "5"),
        ("EOF", ""),
    ]


def test_operators_and_assign():
    assert values("+-*/\\") == ["+", "-", "*", "/", "\\", ""]
    assert kinds(":=") == ["ASSIGN", "EOF"]
    # Обратный слэш и прямой слэш одинаково допустимы в выражениях.
    assert parse_source("BEGIN x := 6 \\ 2 END.").block.statements[0].expr.op == "\\"
    assert parse_source("BEGIN x := 6 / 2 END.").block.statements[0].expr.op == "/"


def test_punctuation():
    assert kinds(";().") == ["SEMI", "LPAREN", "RPAREN", "DOT", "EOF"]


def test_whitespace_is_skipped():
    tokens = main.tokenize(" \t\r\f\v\n  x")
    assert (tokens[0].kind, tokens[0].value, tokens[0].line, tokens[0].col) == ("ID", "x", 2, 3)


def test_eof_position_after_trailing_newline():
    eof = main.tokenize("BEGIN\n")[-1]
    assert (eof.line, eof.col) == (2, 1)


def test_eof_position_in_empty_source():
    eof = main.tokenize("")[-1]
    assert (eof.line, eof.col) == (1, 1)
    assert eof.kind == "EOF"


def test_unexpected_character():
    with pytest.raises(main.LexicalError) as error:
        main.tokenize("x := 1 @ 2")
    assert (error.value.line, error.value.col) == (1, 8)
    assert error.value.message == "unexpected character '@'"
    assert error.value.category == "lexical"


def test_colon_without_equals_is_a_lexical_error():
    with pytest.raises(main.LexicalError) as error:
        main.tokenize("x : 1")
    assert (error.value.line, error.value.col) == (1, 3)
    assert error.value.message == "unexpected character ':'"


def test_colon_at_end_of_file():
    with pytest.raises(main.LexicalError) as error:
        main.tokenize("x :")
    assert (error.value.line, error.value.col) == (1, 3)


def test_exponential_notation_is_not_supported():
    # "1e3" — это NUMBER "1" и IDENT "e3", а не одно число.
    assert [(t.kind, t.value) for t in main.tokenize("1e3")] == [
        ("NUMBER", "1"),
        ("ID", "e3"),
        ("EOF", ""),
    ]
