"""Интерпретатор упрощённого языка Pascal.

Программа проходит три этапа обработки исходного кода:

1. лексический анализ — разбиение текста на токены;
2. синтаксический анализ — построение AST методом рекурсивного спуска;
3. вычисление — выполнение присваиваний с учётом областей видимости
   и вывод значений переменных корневой области в формате JSON.

Используется только стандартная библиотека Python.
"""

import json
import sys
from dataclasses import dataclass

LETTERS = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
DIGITS = "0123456789"
OPERATORS = "+-*/\\"
SINGLE_CHAR_TOKENS = {
    ";": "SEMI",
    "(": "LPAREN",
    ")": "RPAREN",
    ".": "DOT",
}
WHITESPACE = " \t\r\f\v"


# --------------------------------------------------------------------------
# Ошибки
# --------------------------------------------------------------------------


class PascalError(Exception):
    """Ошибка с позицией в исходном файле."""

    category = "error"

    def __init__(self, line, col, message):
        super().__init__(message)
        self.line = line
        self.col = col
        self.message = message


class LexicalError(PascalError):
    category = "lexical"


class ParseError(PascalError):
    category = "syntax"


class ExecutionError(PascalError):
    category = "runtime"


# --------------------------------------------------------------------------
# Лексический анализ
# --------------------------------------------------------------------------


@dataclass
class Token:
    kind: str
    value: str
    line: int
    col: int


def tokenize(source):
    """Разбирает исходный текст на токены.

    В конце списка всегда добавляется токен ``EOF``, позиция которого —
    символ сразу за последним символом файла. Это позволяет парсеру
    сообщать об ошибке «программа закончилась раньше времени» без
    отдельных проверок на выход за границы списка.
    """
    tokens = []
    i = 0
    line = 1
    col = 1
    size = len(source)

    while i < size:
        char = source[i]

        if char == "\n":
            i += 1
            line += 1
            col = 1
            continue

        if char in WHITESPACE:
            i += 1
            col += 1
            continue

        start_line = line
        start_col = col

        if char in LETTERS or char == "_":
            start = i
            while i < size and (source[i] in LETTERS or source[i] in DIGITS or source[i] == "_"):
                i += 1
                col += 1
            text = source[start:i]
            keyword = text.upper()
            if keyword == "BEGIN":
                kind = "BEGIN"
            elif keyword == "END":
                kind = "END"
            else:
                kind = "ID"
            tokens.append(Token(kind, text, start_line, start_col))

        elif char in DIGITS:
            start = i
            while i < size and source[i] in DIGITS:
                i += 1
                col += 1
            # Точка входит в число только если за ней идёт цифра:
            # "12.75" — одно число, "5." — число 5 и токен DOT.
            if i + 1 < size and source[i] == "." and source[i + 1] in DIGITS:
                i += 1
                col += 1
                while i < size and source[i] in DIGITS:
                    i += 1
                    col += 1
            tokens.append(Token("NUMBER", source[start:i], start_line, start_col))

        elif char in OPERATORS:
            tokens.append(Token("OP", char, start_line, start_col))
            i += 1
            col += 1

        elif char == ":":
            # Лексема ASSIGN неделима: одиночное двоеточие недопустимо.
            if i + 1 < size and source[i + 1] == "=":
                tokens.append(Token("ASSIGN", ":=", start_line, start_col))
                i += 2
                col += 2
            else:
                raise LexicalError(start_line, start_col, "unexpected character ':'")

        elif char in SINGLE_CHAR_TOKENS:
            tokens.append(Token(SINGLE_CHAR_TOKENS[char], char, start_line, start_col))
            i += 1
            col += 1

        else:
            raise LexicalError(start_line, start_col, f"unexpected character {char!r}")

    tokens.append(Token("EOF", "", line, col))
    return tokens


# --------------------------------------------------------------------------
# AST
# --------------------------------------------------------------------------


@dataclass
class Number:
    value: object
    line: int
    col: int


@dataclass
class Variable:
    name: str
    line: int
    col: int


@dataclass
class Unary:
    op: str
    operand: object
    line: int
    col: int


@dataclass
class Binary:
    op: str
    left: object
    right: object
    line: int
    col: int


@dataclass
class Assignment:
    name: str
    expr: object
    line: int
    col: int


@dataclass
class Block:
    statements: list
    line: int
    col: int


@dataclass
class Empty:
    line: int
    col: int


@dataclass
class Program:
    block: Block


# --------------------------------------------------------------------------
# Синтаксический анализ (рекурсивный спуск строго по грамматике)
# --------------------------------------------------------------------------


def describe(token):
    """Текст ошибки для неожиданного токена."""
    if token.kind == "EOF":
        return "unexpected end of file"
    return f"unexpected token {token.value!r}"


class Parser:
    """Рекурсивный спуск по грамматике:

    program           ::= complex_statement DOT
    complex_statement ::= BEGIN statement_list END
    statement_list    ::= statement { SEMI statement }
    statement         ::= complex_statement | assignment | empty
    assignment        ::= variable ASSIGN expr
    variable          ::= ID
    empty             ::= ''
    expr              ::= term { ( '+' | '-' ) term }
    term              ::= factor { ( '*' | '/' ) factor }
    factor            ::= ( '+' | '-' ) factor | NUMBER | LPAREN expr RPAREN | variable
    """

    def __init__(self, tokens):
        self.tokens = tokens
        self.pos = 0

    # -- вспомогательные методы ------------------------------------------

    @property
    def current(self):
        return self.tokens[self.pos]

    def check(self, kind):
        return self.current.kind == kind

    def advance(self):
        token = self.current
        if token.kind != "EOF":
            self.pos += 1
        return token

    def expect(self, kind, message):
        if not self.check(kind):
            token = self.current
            raise ParseError(token.line, token.col, message)
        return self.advance()

    # -- правила грамматики ----------------------------------------------

    def parse(self):
        block = self.parse_block()
        self.expect("DOT", "expected '.'")
        if not self.check("EOF"):
            token = self.current
            raise ParseError(token.line, token.col, describe(token))
        return Program(block)

    def parse_block(self):
        begin = self.expect("BEGIN", "expected 'BEGIN'")
        statements = self.parse_statement_list()
        if not self.check("END"):
            token = self.current
            if token.kind == "EOF":
                raise ParseError(token.line, token.col, describe(token))
            # После оператора может идти либо ';', либо 'END',
            # поэтому иной токен означает пропущенный разделитель.
            raise ParseError(token.line, token.col, "expected ';'")
        self.advance()
        return Block(statements, begin.line, begin.col)

    def parse_statement_list(self):
        statements = [self.parse_statement()]
        while self.check("SEMI"):
            self.advance()
            statements.append(self.parse_statement())
        return statements

    def parse_statement(self):
        token = self.current
        if token.kind == "BEGIN":
            return self.parse_block()
        if token.kind == "ID":
            return self.parse_assignment()
        if token.kind in ("SEMI", "END"):
            return Empty(token.line, token.col)
        raise ParseError(token.line, token.col, describe(token))

    def parse_assignment(self):
        name = self.advance()
        self.expect("ASSIGN", "expected ':='")
        expr = self.parse_expr()
        return Assignment(name.value, expr, name.line, name.col)

    def parse_expr(self):
        left = self.parse_term()
        while self.check("OP") and self.current.value in ("+", "-"):
            op = self.advance()
            right = self.parse_term()
            left = Binary(op.value, left, right, op.line, op.col)
        return left

    def parse_term(self):
        left = self.parse_factor()
        while self.check("OP") and self.current.value in ("*", "/", "\\"):
            op = self.advance()
            right = self.parse_factor()
            left = Binary(op.value, left, right, op.line, op.col)
        return left

    def parse_factor(self):
        token = self.current
        if token.kind == "OP" and token.value in ("+", "-"):
            self.advance()
            return Unary(token.value, self.parse_factor(), token.line, token.col)
        if token.kind == "NUMBER":
            self.advance()
            if "." in token.value:
                return Number(float(token.value), token.line, token.col)
            return Number(int(token.value), token.line, token.col)
        if token.kind == "LPAREN":
            self.advance()
            expr = self.parse_expr()
            self.expect("RPAREN", "expected ')'")
            return expr
        if token.kind == "ID":
            self.advance()
            return Variable(token.value, token.line, token.col)
        raise ParseError(token.line, token.col, describe(token))


# --------------------------------------------------------------------------
# Вычисление
# --------------------------------------------------------------------------


class Interpreter:
    """Выполняет AST.

    Каждый блок создаёт область видимости. Присваивание обновляет
    ближайшую видимую переменную, а если её нет — создаёт новую
    в текущей области. Чтение ищет имя от текущей области к внешним.
    """

    def __init__(self):
        self.scopes = []

    def run(self, program):
        # Блок всей программы — это и есть корневая область видимости,
        # поэтому её содержимое возвращается после выхода из блока.
        return self.execute_block(program.block)

    def execute_block(self, block):
        self.scopes.append({})
        for statement in block.statements:
            self.execute(statement)
        return self.scopes.pop()

    def execute(self, statement):
        if isinstance(statement, Block):
            self.execute_block(statement)
        elif isinstance(statement, Assignment):
            value = self.evaluate(statement.expr)
            for scope in reversed(self.scopes):
                if statement.name in scope:
                    scope[statement.name] = value
                    break
            else:
                self.scopes[-1][statement.name] = value
        elif isinstance(statement, Empty):
            return

    def evaluate(self, expr):
        if isinstance(expr, Number):
            return expr.value
        if isinstance(expr, Variable):
            return self.lookup(expr)
        if isinstance(expr, Unary):
            value = self.evaluate(expr.operand)
            if expr.op == "-":
                return -value
            return value

        left = self.evaluate(expr.left)
        right = self.evaluate(expr.right)
        if expr.op == "+":
            return left + right
        if expr.op == "-":
            return left - right
        if expr.op == "*":
            return left * right
        if right == 0:
            raise ExecutionError(expr.line, expr.col, "division by zero")
        return left / right

    def lookup(self, variable):
        for scope in reversed(self.scopes):
            if variable.name in scope:
                return scope[variable.name]
        raise ExecutionError(
            variable.line, variable.col, f"undefined variable {variable.name!r}"
        )


# --------------------------------------------------------------------------
# Точка входа
# --------------------------------------------------------------------------


def main(argv=None):
    args = sys.argv[1:] if argv is None else list(argv)

    if len(args) != 1:
        print("usage: python main.py <program.pas>", file=sys.stderr)
        return 2

    path = args[0]
    try:
        with open(path, "r", encoding="utf-8-sig") as stream:
            source = stream.read()
    except OSError as exc:
        print(f"{path}: error: cannot read file: {exc.strerror}", file=sys.stderr)
        return 1
    except UnicodeDecodeError:
        print(f"{path}: error: cannot decode file as UTF-8", file=sys.stderr)
        return 1

    try:
        program = Parser(tokenize(source)).parse()
        result = Interpreter().run(program)
    except PascalError as exc:
        print(
            f"{path}:{exc.line}:{exc.col}: {exc.category}: {exc.message}",
            file=sys.stderr,
        )
        return 1
    except RecursionError:
        print(f"{path}:1:1: syntax: program is too deeply nested", file=sys.stderr)
        return 1

    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
