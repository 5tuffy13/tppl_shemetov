"""Тесты синтаксического анализатора: структура AST и сообщения об ошибках."""

import pytest

import main

from helpers import parse_source


def statements(source):
    return parse_source(source).block.statements


def error_of(source):
    with pytest.raises(main.ParseError) as error:
        parse_source(source)
    return error.value


# -- структура дерева ------------------------------------------------------


def test_empty_program():
    program = parse_source("BEGIN END.")
    assert program.block.line == 1
    assert program.block.col == 1
    assert len(program.block.statements) == 1
    assert isinstance(program.block.statements[0], main.Empty)


def test_precedence_multiplication_before_addition():
    expr = statements("BEGIN x := 2 + 3 * 4 END.")[0].expr
    assert isinstance(expr, main.Binary) and expr.op == "+"
    assert isinstance(expr.left, main.Number) and expr.left.value == 2
    assert isinstance(expr.right, main.Binary) and expr.right.op == "*"
    assert expr.right.left.value == 3
    assert expr.right.right.value == 4


def test_left_associativity():
    expr = statements("BEGIN x := 1 - 2 + 3 END.")[0].expr
    assert expr.op == "+"
    assert isinstance(expr.left, main.Binary) and expr.left.op == "-"


def test_parentheses_change_precedence():
    expr = statements("BEGIN x := (2 + 3) * 4 END.")[0].expr
    assert expr.op == "*"
    assert isinstance(expr.left, main.Binary) and expr.left.op == "+"


def test_unary_operators_nest():
    expr = statements("BEGIN x := - -1 END.")[0].expr
    assert isinstance(expr, main.Unary) and expr.op == "-"
    assert isinstance(expr.operand, main.Unary) and expr.operand.op == "-"
    assert isinstance(expr.operand.operand, main.Number)


def test_assignment_keeps_name_and_position():
    node = statements("BEGIN\n    value := 1\nEND.")[0]
    assert isinstance(node, main.Assignment)
    assert node.name == "value"
    assert (node.line, node.col) == (2, 5)


def test_operator_position_is_stored_in_binary_node():
    node = statements("BEGIN x := 1 / 0 END.")[0]
    assert (node.expr.line, node.expr.col) == (1, 14)


def test_statements_are_separated_by_semicolons():
    nodes = statements("BEGIN x := 1; y := 2; END.")
    assert [type(node).__name__ for node in nodes] == [
        "Assignment",
        "Assignment",
        "Empty",
    ]


def test_empty_statements_are_allowed():
    nodes = statements("BEGIN ; ; END.")
    assert len(nodes) == 3
    assert all(isinstance(node, main.Empty) for node in nodes)


def test_nested_block_is_a_statement():
    node = statements("BEGIN BEGIN END END.")[0]
    assert isinstance(node, main.Block)
    assert isinstance(node.statements[0], main.Empty)


def test_number_kinds():
    nodes = statements("BEGIN a := 1; b := 1.5 END.")
    assert isinstance(nodes[0].expr.value, int)
    assert isinstance(nodes[1].expr.value, float)


# -- синтаксические ошибки -------------------------------------------------


def test_missing_semicolon():
    error = error_of("BEGIN\n    x := 1\n    y := 2\nEND.")
    assert (error.line, error.col) == (3, 5)
    assert error.message == "expected ';'"
    assert error.category == "syntax"


def test_program_ended_too_early():
    error = error_of("BEGIN x := 1")
    assert (error.line, error.col) == (1, 13)
    assert error.message == "unexpected end of file"


def test_unexpected_token_after_dot():
    error = error_of("BEGIN END. x")
    assert (error.line, error.col) == (1, 12)
    assert error.message == "unexpected token 'x'"


def test_unexpected_token_in_expression():
    error = error_of("BEGIN x := ;")
    assert (error.line, error.col) == (1, 12)
    assert error.message == "unexpected token ';'"


def test_program_must_start_with_begin():
    error = error_of("x := 1.")
    assert (error.line, error.col) == (1, 1)
    assert error.message == "expected 'BEGIN'"


def test_assignment_requires_assign_token():
    error = error_of("BEGIN x END.")
    assert (error.line, error.col) == (1, 9)
    assert error.message == "expected ':='"


def test_unclosed_parenthesis():
    error = error_of("BEGIN x := (1 + 2;")
    assert (error.line, error.col) == (1, 18)
    assert error.message == "expected ')'"


def test_missing_dot_at_end_of_file():
    error = error_of("BEGIN END")
    assert (error.line, error.col) == (1, 10)
    assert error.message == "expected '.'"


def test_empty_source():
    error = error_of("")
    assert (error.line, error.col) == (1, 1)
    assert error.message == "expected 'BEGIN'"


def test_statement_list_hits_end_of_file():
    error = error_of("BEGIN ;")
    assert (error.line, error.col) == (1, 8)
    assert error.message == "unexpected end of file"
