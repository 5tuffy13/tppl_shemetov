

import sys

KEYWORDS = ("if", "else", "while", "return", "for", "def")
DIGITS = "0123456789"
IDENT_START = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ_"
IDENT_PART = IDENT_START + DIGITS
OPERATORS = "+-*/=<>"
TWO_CHAR_OPERATORS = ("==", "<=", ">=")
SEPARATORS = "(){};,"
WHITESPACE = " \t\r\f\v"


class LexerError(Exception):

    def __init__(self, line, col, message):
        super().__init__(message)
        self.line = line
        self.col = col
        self.message = message


def tokenize(source):

    tokens = []
    i = 0
    line = 1
    col = 1
    n = len(source)

    while i < n:
        ch = source[i]

        if ch == "\n":
            i += 1
            line += 1
            col = 1
            continue

        if ch in WHITESPACE:
            i += 1
            col += 1
            continue

        if ch == "#":
            while i < n and source[i] != "\n":
                i += 1
                col += 1
            continue

        start_line = line
        start_col = col

        if ch in IDENT_START:
            start = i
            while i < n and source[i] in IDENT_PART:
                i += 1
                col += 1

            value = source[start:i]
            token_type = "KEYWORD" if value in KEYWORDS else "IDENT"
            tokens.append((token_type, value, start_line, start_col))

        elif ch in DIGITS:
            start = i
            while i < n and source[i] in DIGITS:
                i += 1
                col += 1

            is_float = False
            if i < n and source[i] == ".":
                is_float = True
                i += 1
                col += 1
                while i < n and source[i] in DIGITS:
                    i += 1
                    col += 1

            value = source[start:i]
            token_type = "FLOAT" if is_float else "INT"
            tokens.append((token_type, value, start_line, start_col))

        elif ch == "." and i + 1 < n and source[i + 1] in DIGITS:
            start = i
            i += 1
            col += 1
            while i < n and source[i] in DIGITS:
                i += 1
                col += 1

            value = source[start:i]
            tokens.append(("FLOAT", value, start_line, start_col))

        elif ch == '"':
            start = i
            i += 1
            col += 1
            closed = False

            while i < n:
                c = source[i]

                if c == "\\":
                    if i + 1 >= n:
                        break
                    if source[i + 1] == "\n":
                        break
                    i += 2
                    col += 2
                    continue

                if c == '"':
                    closed = True
                    i += 1
                    col += 1
                    break

                if c == "\n":
                    break

                i += 1
                col += 1

            if not closed:
                raise LexerError(start_line, start_col, "unterminated string literal")

            value = source[start:i]
            tokens.append(("STRING", value, start_line, start_col))

        elif ch in OPERATORS:
            two = source[i:i + 2]
            if two in TWO_CHAR_OPERATORS:
                tokens.append(("OP", two, start_line, start_col))
                i += 2
                col += 2
            else:
                tokens.append(("OP", ch, start_line, start_col))
                i += 1
                col += 1

        elif ch in SEPARATORS:
            tokens.append(("SEP", ch, start_line, start_col))
            i += 1
            col += 1

        else:
            raise LexerError(line, col, f"unexpected character {ch!r}")

    return tokens


def format_token(token):
    token_type, value, line, col = token
    return f"({token_type}, {value}, {line}:{col})"


def main(argv=None):
    if argv is None:
        argv = sys.argv

    prog = argv[0] if argv else "main.py"

    if len(argv) != 2:
        print(f"usage: {prog} <source-file>", file=sys.stderr)
        return 2

    path = argv[1]

    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            source = f.read()
    except OSError:
        print(f"{path}:1:1: lexical: cannot open file")
        return 1
    except UnicodeDecodeError:
        print(f"{path}:1:1: lexical: invalid file encoding")
        return 1

    try:
        tokens = tokenize(source)
    except LexerError as e:
        print(f"{path}:{e.line}:{e.col}: lexical: {e.message}")
        return 1

    for token in tokens:
        print(format_token(token))

    return 0


if __name__ == "__main__":
    sys.exit(main())