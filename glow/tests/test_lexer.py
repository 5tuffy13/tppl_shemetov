"""Тесты лексического анализатора Glow."""

import pytest

import main


def test_tokenize_valid_program_and_line_numbers():
    source = (
        "leds 8;\n"
        "set all color #ff00aA;// комментарий сразу после цвета\n"
        "set 007 brightness 50%;\n"
        "repeat 2 {\n"
        "  on 0;\n"
        "  wait 500ms;\n"
        "  off all;\n"
        "  wait 1 s;\n"
        "}\n"
    )
    tokens = main.tokenize(source)
    pairs = [(t.kind, t.value, t.line) for t in tokens]
    assert pairs == [
        ("LEDS", "leds", 1),
        ("INT", "8", 1),
        ("SEMI", ";", 1),
        ("SET", "set", 2),
        ("ALL", "all", 2),
        ("COLOR", "color", 2),
        ("COLOR_LITERAL", "#FF00AA", 2),
        ("SEMI", ";", 2),
        ("SET", "set", 3),
        ("INT", "007", 3),
        ("BRIGHTNESS", "brightness", 3),
        ("INT", "50", 3),
        ("PERCENT", "%", 3),
        ("SEMI", ";", 3),
        ("REPEAT", "repeat", 4),
        ("INT", "2", 4),
        ("LBRACE", "{", 4),
        ("ON", "on", 5),
        ("INT", "0", 5),
        ("SEMI", ";", 5),
        ("WAIT", "wait", 6),
        ("INT", "500", 6),
        ("MS", "ms", 6),
        ("SEMI", ";", 6),
        ("OFF", "off", 7),
        ("ALL", "all", 7),
        ("SEMI", ";", 7),
        ("WAIT", "wait", 8),
        ("INT", "1", 8),
        ("S", "s", 8),
        ("SEMI", ";", 8),
        ("RBRACE", "}", 9),
        ("EOF", "конец файла", 10),
    ]


def test_tokenize_comments_and_whitespace():
    source = "// старт\r\nleds\t1;\n// конец без перевода строки"
    tokens = main.tokenize(source)
    assert [(t.kind, t.value, t.line) for t in tokens] == [
        ("LEDS", "leds", 2),
        ("INT", "1", 2),
        ("SEMI", ";", 2),
        ("EOF", "конец файла", 3),
    ]


def test_tokenize_empty_file_eof_line_one():
    tokens = main.tokenize("")
    assert tokens == [main.Token("EOF", "конец файла", 1)]


@pytest.mark.parametrize(
    "source, expected_msg",
    [
        ("-5", "недопустимый символ '-'"),
        ("leds 1; /", "недопустимый символ '/'"),
        ("leds 1.0;", "недопустимый символ '.'"),
        ("leds 1, 2;", "недопустимый символ ','"),
        ("leds: 1;", "недопустимый символ ':'"),
        ("leds 1; ф", "недопустимый символ 'ф'"),
    ],
)
def test_lexical_invalid_characters(source, expected_msg):
    with pytest.raises(main.LexicalError) as exc_info:
        main.tokenize(source)
    assert exc_info.value.line == 1
    assert exc_info.value.message == expected_msg


@pytest.mark.parametrize(
    "source, expected_word",
    [
        ("LEDS 1;", "LEDS"),
        ("Set 0 color #000000;", "Set"),
        ("wait 500mS;", "mS"),
        ("wait 500mss;", "mss"),
        ("wait 500s1;", "s1"),
        ("abc1", "abc1"),
        ("_foo", "_foo"),
    ],
)
def test_lexical_unknown_words(source, expected_word):
    with pytest.raises(main.LexicalError) as exc_info:
        main.tokenize(source)
    assert exc_info.value.line == 1
    assert exc_info.value.message == f"неизвестное слово '{expected_word}'"


@pytest.mark.parametrize(
    "color_literal, expected_raw",
    [
        ("#FF000", "#FF000"),
        ("#FF0000F", "#FF0000F"),
        ("#GG0000", "#"),
        ("#", "#"),
        ("#12ab", "#12ab"),
    ],
)
def test_lexical_invalid_color_literals(color_literal, expected_raw):
    source = f"leds 1;\nset 0 color {color_literal};"
    with pytest.raises(main.LexicalError) as exc_info:
        main.tokenize(source)
    assert exc_info.value.line == 2
    assert (
        exc_info.value.message
        == f"строка цвета должна содержать ровно шесть шестнадцатеричных цифр: '{expected_raw}'"
    )


def test_lexical_number_length_limit():
    ok_18 = "9" * 18
    tokens = main.tokenize(f"leds {ok_18};")
    assert tokens[1].value == ok_18

    too_long = "1" * 19
    with pytest.raises(main.LexicalError) as exc_info:
        main.tokenize(f"leds 1;\nwait {too_long}ms;")
    assert exc_info.value.line == 2
    assert exc_info.value.message == "слишком длинное число"
