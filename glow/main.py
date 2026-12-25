"""Интерпретатор учебного DSL Glow для управления светодиодной лентой.

Обработка программы проходит четыре этапа:

1. лексический анализ (`tokenize`) — разбиение исходного текста на лексемы;
2. синтаксический анализ (`Parser`) — построение AST методом рекурсивного спуска;
3. семантическая проверка (`check_semantics`) — сбор всех статических ошибок;
4. исполнение (`Interpreter`) — симуляция с выводом трассы или отправка кадров
   на устройство через POSIX-порт (`Device`).

Используется только стандартная библиотека Python.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import os
from pathlib import Path
import select
import sys
import termios
import time
import tty
from typing import Callable, List, Optional, Sequence, Tuple, Type, Union

KEYWORDS = frozenset(
    {
        "leds",
        "set",
        "color",
        "brightness",
        "on",
        "off",
        "wait",
        "repeat",
        "all",
        "ms",
        "s",
    }
)

SINGLE_CHAR_TOKENS = {
    ";": "SEMI",
    "{": "LBRACE",
    "}": "RBRACE",
    "%": "PERCENT",
}

WHITESPACE = " \t\r"
HEX_DIGITS = frozenset("0123456789abcdefABCDEF")

# Защитные пределы (см. README.md)
MAX_INT_DIGITS = 18
MAX_REPEAT_DEPTH = 64
MAX_LEDS = 1024
MAX_DEVICE_LEDS = 8
MAX_WAIT_MS = 3_600_000
MAX_REPEAT_COUNT = 1_000_000
MAX_STEPS = 1_000_000


# --------------------------------------------------------------------------
# Исключения
# --------------------------------------------------------------------------


class GlowError(Exception):
    """Базовая ошибка языка с номером строки в исходном файле."""

    def __init__(self, line: int, message: str) -> None:
        super().__init__(message)
        self.line = line
        self.message = message


class LexicalError(GlowError):
    """Ошибка лексического анализа."""


class ParseError(GlowError):
    """Ошибка синтаксического анализа."""


class SemanticError(GlowError):
    """Семантическая ошибка программы."""


class DeviceError(Exception):
    """Ошибка взаимодействия с физическим или эмулируемым устройством."""


# --------------------------------------------------------------------------
# Лексический анализ
# --------------------------------------------------------------------------


@dataclass
class Token:
    """Лексема исходного текста Glow."""

    kind: str
    value: str
    line: int


def tokenize(source: str) -> List[Token]:
    """Разбивает исходный код Glow на список токенов с завершающим EOF."""
    tokens: List[Token] = []
    i = 0
    line = 1
    size = len(source)

    while i < size:
        ch = source[i]

        if ch == "\n":
            i += 1
            line += 1
            continue

        if ch in WHITESPACE:
            i += 1
            continue

        if ch == "/":
            if i + 1 < size and source[i + 1] == "/":
                # Комментарий тянется до перевода строки; сам '\n' обработает цикл.
                i += 2
                while i < size and source[i] != "\n":
                    i += 1
                continue
            raise LexicalError(line, f"недопустимый символ '{ch}'")

        if ch == "#":
            i += 1
            start = i
            while i < size and source[i] in HEX_DIGITS:
                i += 1
            hex_part = source[start:i]
            if len(hex_part) != 6:
                raise LexicalError(
                    line,
                    f"строка цвета должна содержать ровно шесть шестнадцатеричных цифр: '#{hex_part}'",
                )
            tokens.append(Token("COLOR_LITERAL", "#" + hex_part.upper(), line))
            continue

        if "0" <= ch <= "9":
            start = i
            while i < size and "0" <= source[i] <= "9":
                i += 1
            num_text = source[start:i]
            if len(num_text) > MAX_INT_DIGITS:
                raise LexicalError(line, "слишком длинное число")
            tokens.append(Token("INT", num_text, line))
            continue

        if ("a" <= ch <= "z") or ("A" <= ch <= "Z") or ch == "_":
            start = i
            while i < size and (
                ("a" <= source[i] <= "z")
                or ("A" <= source[i] <= "Z")
                or ("0" <= source[i] <= "9")
                or source[i] == "_"
            ):
                i += 1
            word = source[start:i]
            if word not in KEYWORDS:
                raise LexicalError(line, f"неизвестное слово '{word}'")
            tokens.append(Token(word.upper(), word, line))
            continue

        if ch in SINGLE_CHAR_TOKENS:
            tokens.append(Token(SINGLE_CHAR_TOKENS[ch], ch, line))
            i += 1
            continue

        raise LexicalError(line, f"недопустимый символ '{ch}'")

    tokens.append(Token("EOF", "конец файла", line))
    return tokens


# --------------------------------------------------------------------------
# Абстрактное синтаксическое дерево (AST)
# --------------------------------------------------------------------------


@dataclass
class SetColor:
    line: int
    target: Optional[int]
    color: str


@dataclass
class SetBrightness:
    line: int
    target: Optional[int]
    brightness: int


@dataclass
class TurnOn:
    line: int
    target: Optional[int]


@dataclass
class TurnOff:
    line: int
    target: Optional[int]


@dataclass
class Wait:
    line: int
    value: int
    unit: str


@dataclass
class Repeat:
    line: int
    count: int
    body: List["Statement"]


Statement = Union[SetColor, SetBrightness, TurnOn, TurnOff, Wait, Repeat]


@dataclass
class Program:
    line: int
    led_count: int
    statements: List[Statement]


# --------------------------------------------------------------------------
# Синтаксический анализ (рекурсивный спуск)
# --------------------------------------------------------------------------


class Parser:
    """Парсер Glow методом рекурсивного спуска."""

    def __init__(self, tokens: Sequence[Token]) -> None:
        self.tokens = tokens
        self.pos = 0

    def _current(self) -> Token:
        return self.tokens[self.pos]

    def _advance(self) -> Token:
        tok = self.tokens[self.pos]
        self.pos += 1
        return tok

    def _expect(self, kind: str, message: str) -> Token:
        tok = self._current()
        if tok.kind != kind:
            raise ParseError(tok.line, message)
        self.pos += 1
        return tok

    def parse(self) -> Program:
        """Разбирает программу целиком: заголовок leds, команды и EOF."""
        leds_tok = self._expect("LEDS", "ожидалось 'leds'")
        count_tok = self._expect("INT", "ожидалось целое число")
        self._expect("SEMI", "ожидалась ';'")
        statements = self._parse_statements(stop_on_rbrace=False, depth=0)
        return Program(
            line=leds_tok.line,
            led_count=int(count_tok.value),
            statements=statements,
        )

    def _parse_statements(self, stop_on_rbrace: bool, depth: int) -> List[Statement]:
        statements: List[Statement] = []
        while True:
            tok = self._current()
            if tok.kind == "EOF":
                if stop_on_rbrace:
                    raise ParseError(tok.line, "не закрыт блок repeat: ожидалась '}'")
                break
            if tok.kind == "RBRACE":
                if stop_on_rbrace:
                    self._advance()
                    break
                raise ParseError(tok.line, "лишняя '}'")
            statements.append(self._parse_statement(depth))
        return statements

    def _parse_statement(self, depth: int) -> Statement:
        tok = self._current()
        if tok.kind == "SET":
            return self._parse_set()
        if tok.kind == "ON":
            return self._parse_turn(TurnOn)
        if tok.kind == "OFF":
            return self._parse_turn(TurnOff)
        if tok.kind == "WAIT":
            return self._parse_wait()
        if tok.kind == "REPEAT":
            return self._parse_repeat(depth)
        raise ParseError(tok.line, f"ожидалась команда, получено '{tok.value}'")

    def _parse_target(self) -> Optional[int]:
        tok = self._current()
        if tok.kind == "ALL":
            self._advance()
            return None
        if tok.kind == "INT":
            self._advance()
            return int(tok.value)
        raise ParseError(tok.line, "ожидалось 'all' или целое число")

    def _parse_set(self) -> Union[SetColor, SetBrightness]:
        set_tok = self._advance()
        target = self._parse_target()
        prop_tok = self._current()
        if prop_tok.kind == "COLOR":
            self._advance()
            color_tok = self._expect("COLOR_LITERAL", "ожидался литерал цвета")
            self._expect("SEMI", "ожидалась ';'")
            return SetColor(line=set_tok.line, target=target, color=color_tok.value)
        if prop_tok.kind == "BRIGHTNESS":
            self._advance()
            val_tok = self._expect("INT", "ожидалось целое число")
            self._expect("PERCENT", "ожидалась '%'")
            self._expect("SEMI", "ожидалась ';'")
            return SetBrightness(
                line=set_tok.line,
                target=target,
                brightness=int(val_tok.value),
            )
        raise ParseError(prop_tok.line, "ожидалось 'color' или 'brightness'")

    def _parse_turn(self, node_cls: Union[Type[TurnOn], Type[TurnOff]]) -> Union[TurnOn, TurnOff]:
        tok = self._advance()
        target = self._parse_target()
        self._expect("SEMI", "ожидалась ';'")
        return node_cls(line=tok.line, target=target)

    def _parse_wait(self) -> Wait:
        tok = self._advance()
        val_tok = self._expect("INT", "ожидалось целое число")
        unit_tok = self._current()
        if unit_tok.kind not in ("MS", "S"):
            raise ParseError(unit_tok.line, "ожидалось 'ms' или 's'")
        self._advance()
        self._expect("SEMI", "ожидалась ';'")
        return Wait(line=tok.line, value=int(val_tok.value), unit=unit_tok.value)

    def _parse_repeat(self, depth: int) -> Repeat:
        tok = self._advance()
        if depth >= MAX_REPEAT_DEPTH:
            raise ParseError(
                tok.line,
                f"слишком глубокая вложенность repeat (максимум {MAX_REPEAT_DEPTH})",
            )
        count_tok = self._expect("INT", "ожидалось целое число")
        self._expect("LBRACE", "ожидалась '{'")
        body = self._parse_statements(stop_on_rbrace=True, depth=depth + 1)
        # Необязательная ';' после '}' допустима (согласовано с таблицей команд).
        if self._current().kind == "SEMI":
            self._advance()
        return Repeat(line=tok.line, count=int(count_tok.value), body=body)


# --------------------------------------------------------------------------
# Семантическая проверка
# --------------------------------------------------------------------------


def _duration_to_ms(value: int, unit: str) -> int:
    return value * 1000 if unit == "s" else value


def check_semantics(program: Program) -> List[SemanticError]:
    """Проверяет всю программу до выполнения и возвращает список всех ошибок."""
    errors: List[SemanticError] = []
    led_count = program.led_count
    leds_valid = True

    if led_count == 0:
        errors.append(
            SemanticError(program.line, "количество светодиодов должно быть положительным")
        )
        leds_valid = False
    elif led_count > MAX_LEDS:
        errors.append(
            SemanticError(
                program.line,
                f"количество светодиодов {led_count} превышает предел {MAX_LEDS}",
            )
        )
        leds_valid = False

    def check_index(line: int, target: Optional[int]) -> None:
        if target is not None and leds_valid and target >= led_count:
            errors.append(
                SemanticError(
                    line,
                    f"индекс светодиода {target} вне диапазона 0..{led_count - 1}",
                )
            )

    def walk(statements: Sequence[Statement]) -> int:
        steps = 0
        for stmt in statements:
            if isinstance(stmt, SetColor):
                check_index(stmt.line, stmt.target)
                steps += led_count if stmt.target is None else 1
            elif isinstance(stmt, SetBrightness):
                # Для одной команды порядок строгий: сначала индекс, затем яркость.
                check_index(stmt.line, stmt.target)
                if not (0 <= stmt.brightness <= 100):
                    errors.append(
                        SemanticError(
                            stmt.line,
                            f"яркость {stmt.brightness}% вне диапазона 0-100%",
                        )
                    )
                steps += led_count if stmt.target is None else 1
            elif isinstance(stmt, (TurnOn, TurnOff)):
                check_index(stmt.line, stmt.target)
                steps += led_count if stmt.target is None else 1
            elif isinstance(stmt, Wait):
                if _duration_to_ms(stmt.value, stmt.unit) > MAX_WAIT_MS:
                    errors.append(
                        SemanticError(
                            stmt.line,
                            f"длительность {stmt.value}{stmt.unit} превышает предел {MAX_WAIT_MS} ms",
                        )
                    )
                steps += 1
            else:
                # Repeat: тело проверяется всегда, даже если count == 0.
                if stmt.count > MAX_REPEAT_COUNT:
                    errors.append(
                        SemanticError(
                            stmt.line,
                            f"количество повторений {stmt.count} превышает предел {MAX_REPEAT_COUNT}",
                        )
                    )
                body_steps = walk(stmt.body)
                steps += stmt.count * (1 + body_steps)
        return steps

    total_steps = walk(program.statements)
    if total_steps > MAX_STEPS:
        errors.append(
            SemanticError(
                program.line,
                f"программа слишком большая: {total_steps} шагов выполнения, предел {MAX_STEPS}",
            )
        )
    return errors


# --------------------------------------------------------------------------
# Состояние светодиодов, формирование кадра и интерпретатор
# --------------------------------------------------------------------------


@dataclass
class LedState:
    """Текущее состояние одного светодиода."""

    on: bool = False
    color: str = "#000000"
    brightness: int = 100


def parse_rgb(color: str) -> Tuple[int, int, int]:
    """Разбирает строку '#RRGGBB' в тройку целых значений 0..255."""
    return int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16)


def effective_component(component: int, brightness: int) -> int:
    """Вычисляет компоненту цвета с учётом яркости (округление вверх)."""
    return (component * brightness + 99) // 100


def effective_color_hex(led: LedState) -> str:
    """Возвращает 6 hex-цифр эффективного цвета светодиода для кадра устройства."""
    if not led.on:
        return "000000"
    r, g, b = parse_rgb(led.color)
    return (
        f"{effective_component(r, led.brightness):02X}"
        f"{effective_component(g, led.brightness):02X}"
        f"{effective_component(b, led.brightness):02X}"
    )


def build_frame(leds: Sequence[LedState]) -> str:
    """Собирает 49-символьный кадр 'F' + 8 × RRGGBB (недостающие LED — 000000)."""
    chunks = ["F"]
    for idx in range(MAX_DEVICE_LEDS):
        if idx < len(leds):
            chunks.append(effective_color_hex(leds[idx]))
        else:
            chunks.append("000000")
    return "".join(chunks)


class Device:
    """POSIX-транспорт последовательного порта без сторонних зависимостей."""

    def __init__(
        self,
        path: str,
        out: Callable[[str], None] = print,
        timeout: float = 2.0,
        greeting_timeout: float = 3.0,
    ) -> None:
        self.path = path
        self._out = out
        self.timeout = timeout
        self.greeting_timeout = greeting_timeout
        self._fd: Optional[int] = None
        self._buf = bytearray()

    def open(self) -> None:
        """Открывает порт в raw-режиме 115200 бод и ждёт необязательное приветствие READY."""
        try:
            fd = os.open(self.path, os.O_RDWR | os.O_NOCTTY)
        except OSError as exc:
            strerror = exc.strerror or str(exc)
            raise DeviceError(f"не удалось открыть порт '{self.path}': {strerror}") from exc

        try:
            # TCSANOW не сбрасывает входной буфер, чтобы не потерять приветствие READY.
            tty.setraw(fd, termios.TCSANOW)
            attrs = termios.tcgetattr(fd)
            attrs[4] = termios.B115200
            attrs[5] = termios.B115200
            termios.tcsetattr(fd, termios.TCSANOW, attrs)
        except (OSError, termios.error) as exc:
            os.close(fd)
            strerror = getattr(exc, "strerror", None) or str(exc)
            raise DeviceError(f"не удалось открыть порт '{self.path}': {strerror}") from exc

        self._fd = fd
        self._read_greeting()

    def close(self) -> None:
        """Закрывает файловый дескриптор порта."""
        if self._fd is not None:
            fd = self._fd
            self._fd = None
            try:
                os.close(fd)
            except OSError:
                pass

    def __enter__(self) -> "Device":
        self.open()
        return self

    def __exit__(self, exc_type: object, exc_val: object, exc_tb: object) -> None:
        self.close()

    def _extract_line(self) -> Optional[str]:
        idx = self._buf.find(b"\n")
        if idx == -1:
            return None
        raw = bytes(self._buf[:idx])
        del self._buf[: idx + 1]
        return raw.rstrip(b"\r").decode("utf-8", errors="replace")

    def _read_line(self, timeout: float) -> Optional[str]:
        line = self._extract_line()
        if line is not None:
            return line
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            ready, _, _ = select.select([self._fd], [], [], remaining)
            if not ready:
                return None
            try:
                chunk = os.read(self._fd, 256)
            except OSError:
                return None
            if not chunk:
                return None
            self._buf.extend(chunk)
            line = self._extract_line()
            if line is not None:
                return line

    def _read_greeting(self) -> None:
        deadline = time.monotonic() + self.greeting_timeout
        while True:
            line = self._read_line(deadline - time.monotonic())
            if line is None:
                return
            if line == "READY":
                self._out("<- READY")
                return

    def _drain_input(self) -> None:
        self._buf.clear()
        while True:
            try:
                ready, _, _ = select.select([self._fd], [], [], 0)
                if not ready:
                    return
                chunk = os.read(self._fd, 256)
            except (OSError, ValueError):
                return
            if not chunk:
                return

    def send_frame(self, frame: str) -> None:
        """Очищает входной буфер, отправляет кадр на устройство и ждёт ответа OK."""
        if self._fd is None:
            raise DeviceError("не удалось записать кадр в порт: порт закрыт")

        self._drain_input()
        self._out(f"-> {frame}")
        data = (frame + "\n").encode("ascii")
        try:
            view = memoryview(data)
            while view:
                written = os.write(self._fd, view)
                view = view[written:]
        except OSError as exc:
            strerror = exc.strerror or str(exc)
            raise DeviceError(f"не удалось записать кадр в порт: {strerror}") from exc

        resp = self._read_line(self.timeout)
        if resp is None:
            raise DeviceError(f"устройство не ответило на кадр {frame}")
        self._out(f"<- {resp}")
        if resp == "ERR":
            raise DeviceError(f"на кадр {frame} устройство ответило ERR")
        if resp != "OK":
            raise DeviceError(f"неожиданный ответ устройства на кадр {frame}: '{resp}'")


class Interpreter:
    """Исполнитель AST-программ Glow (режим симуляции или устройства)."""

    def __init__(
        self,
        out: Callable[[str], None] = print,
        sleeper: Callable[[float], None] = time.sleep,
    ) -> None:
        self._out = out
        self._sleeper = sleeper

    @staticmethod
    def _format_led(time_ms: int, index: int, led: LedState) -> str:
        state = "on" if led.on else "off"
        return f"{time_ms}ms: LED {index} {state}, color {led.color}, brightness {led.brightness}%"

    def run(self, program: Program, device: Optional[Device] = None) -> int:
        """Выполняет программу и возвращает итоговое виртуальное время (в мс)."""
        leds = [LedState() for _ in range(program.led_count)]
        time_ms = 0

        if device is None:
            for idx, led in enumerate(leds):
                self._out(self._format_led(time_ms, idx, led))

        def execute_block(statements: Sequence[Statement]) -> None:
            nonlocal time_ms
            for stmt in statements:
                if isinstance(stmt, Repeat):
                    for _ in range(stmt.count):
                        execute_block(stmt.body)
                    continue

                if isinstance(stmt, Wait):
                    ms = _duration_to_ms(stmt.value, stmt.unit)
                    if device is None:
                        time_ms += ms
                    else:
                        self._sleeper(ms / 1000.0)
                    continue

                indices = range(len(leds)) if stmt.target is None else (stmt.target,)
                for idx in indices:
                    led = leds[idx]
                    if isinstance(stmt, SetColor):
                        led.color = stmt.color
                    elif isinstance(stmt, SetBrightness):
                        led.brightness = stmt.brightness
                    elif isinstance(stmt, TurnOn):
                        led.on = True
                    else:
                        led.on = False

                if device is None:
                    for idx in indices:
                        self._out(self._format_led(time_ms, idx, leds[idx]))
                else:
                    device.send_frame(build_frame(leds))

        execute_block(program.statements)

        if device is None:
            self._out(f"Время завершения программы: {time_ms} ms")

        return time_ms


# --------------------------------------------------------------------------
# Интерфейс командной строки
# --------------------------------------------------------------------------


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="glow",
        description="Интерпретатор учебного DSL Glow для управления светодиодами.",
    )
    parser.add_argument("file", help="путь к файлу программы (.glow)")
    parser.add_argument(
        "--device",
        metavar="PATH",
        default=None,
        help="путь к последовательному порту устройства (без флага — симуляция)",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Точка входа CLI. Возвращает код завершения процесса."""
    args = _build_arg_parser().parse_args(argv)

    path = Path(args.file)
    try:
        source = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        strerror = exc.strerror or str(exc)
        print(f"Ошибка: не удалось прочитать файл '{args.file}': {strerror}", file=sys.stderr)
        return 1
    except UnicodeDecodeError:
        print(f"Ошибка: не удалось декодировать файл '{args.file}' как UTF-8", file=sys.stderr)
        return 1

    try:
        tokens = tokenize(source)
        program = Parser(tokens).parse()
    except GlowError as exc:
        print(f"Строка {exc.line}: {exc.message}", file=sys.stderr)
        return 1

    errors = check_semantics(program)
    if errors:
        for err in errors:
            print(f"Строка {err.line}: {err.message}", file=sys.stderr)
        return 1

    if args.device is not None:
        if program.led_count > MAX_DEVICE_LEDS:
            print(
                f"Строка {program.line}: в режиме устройства поддерживается не более "
                f"{MAX_DEVICE_LEDS} светодиодов (задано {program.led_count})",
                file=sys.stderr,
            )
            return 1
        try:
            with Device(args.device, out=print) as dev:
                Interpreter().run(program, device=dev)
        except DeviceError as exc:
            print(f"Ошибка устройства: {exc}", file=sys.stderr)
            return 1
        return 0

    Interpreter().run(program)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
