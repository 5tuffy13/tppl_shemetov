import argparse
import csv
from dataclasses import dataclass
import os
import stat
import sys
import tempfile
from typing import Callable, Dict, List, Optional, Sequence, Set, Tuple, Union

import main as telemetry


class InvalidHeaderError(ValueError):
    """Ошибка при пустом CSV-файле или неизвестном заголовке."""


@dataclass(frozen=True)
class CsvSpec:
    """Спецификация поддерживаемого формата CSV-файла телеметрии."""

    kind: str
    columns: Tuple[str, ...]
    header_line: str
    server_spec: telemetry.ServerSpec
    parse_values: Callable[[Sequence[str]], Tuple[float, ...]]


@dataclass(frozen=True)
class CleanStats:
    """Статистика очистки одного CSV-файла."""

    path: str
    kind: str
    read: int
    kept: int
    removed: int
    duplicates: int
    invalid: int
    changed: bool


def _parse_int(raw: str) -> int:
    """Разбирает целое ASCII-число без разделителей подчёркивания."""
    text = raw.strip()
    if not text or "_" in text or not text.isascii():
        raise ValueError(f"некорректное целое число: {raw!r}")
    return int(text, 10)


def _parse_float(raw: str) -> float:
    """Разбирает конечное вещественное ASCII-число без подчёркиваний."""
    text = raw.strip()
    if not text or "_" in text or not text.isascii():
        raise ValueError(f"некорректное вещественное число: {raw!r}")
    value = float(text)
    if not telemetry.math.isfinite(value):
        raise ValueError(f"неконечное число: {raw!r}")
    return value


def _parse_temp_pressure_values(fields: Sequence[str]) -> Tuple[float, int]:
    """Разбирает значения температуры и давления для server1."""
    return (_parse_float(fields[0]), _parse_int(fields[1]))


def _parse_accel_values(fields: Sequence[str]) -> Tuple[int, int, int]:
    """Разбирает три целочисленные оси акселерометра для server2."""
    return (
        _parse_int(fields[0]),
        _parse_int(fields[1]),
        _parse_int(fields[2]),
    )


TEMP_PRESSURE_SPEC = CsvSpec(
    kind="temp_pressure",
    columns=("timestamp_us", "temperature", "pressure"),
    header_line=telemetry.SERVER1.header,
    server_spec=telemetry.SERVER1,
    parse_values=_parse_temp_pressure_values,
)

ACCEL_SPEC = CsvSpec(
    kind="accel",
    columns=("timestamp_us", "x", "y", "z"),
    header_line=telemetry.SERVER2.header,
    server_spec=telemetry.SERVER2,
    parse_values=_parse_accel_values,
)

SPECS_BY_COLUMNS: Dict[Tuple[str, ...], CsvSpec] = {
    TEMP_PRESSURE_SPEC.columns: TEMP_PRESSURE_SPEC,
    ACCEL_SPEC.columns: ACCEL_SPEC,
}

DEFAULT_CSV_FILES: Tuple[str, ...] = (
    telemetry.SERVER1.csv_name,
    telemetry.SERVER2.csv_name,
)


def detect_spec(header_line: str) -> CsvSpec:
    """Определяет формат CSV по строке заголовка."""
    try:
        fields = next(csv.reader([header_line], strict=True), [])
    except csv.Error as exc:
        raise InvalidHeaderError(f"некорректный заголовок CSV: {exc}") from exc

    spec = SPECS_BY_COLUMNS.get(tuple(fields))
    if spec is None:
        joined = ",".join(fields)
        raise InvalidHeaderError(
            f"неизвестный заголовок CSV {joined!r}; "
            "ожидается 'timestamp_us,temperature,pressure' или 'timestamp_us,x,y,z'"
        )
    return spec


def parse_row(raw_line: str, spec: CsvSpec) -> Optional[str]:
    """Проверяет строку данных и возвращает каноничную CSV-строку или None."""
    if not raw_line.strip():
        return None
    try:
        fields = next(csv.reader([raw_line], strict=True))
    except csv.Error:
        return None
    if len(fields) != len(spec.columns):
        return None
    try:
        ts = _parse_int(fields[0])
        values = spec.parse_values(fields[1:])
    except ValueError:
        return None
    if not telemetry.is_plausible(ts, values, spec.server_spec):
        return None
    return spec.server_spec.render(ts, values)


def _write_atomic(path: str, header_line: str, rows: Sequence[str]) -> None:
    """Атомарно перезаписывает файл через временный файл в том же каталоге."""
    abs_path = os.path.abspath(path)
    target_dir = os.path.dirname(abs_path)
    base_name = os.path.basename(abs_path)
    mode = stat.S_IMODE(os.stat(abs_path).st_mode)
    fd, tmp_path = tempfile.mkstemp(
        prefix=f".{base_name}.",
        suffix=".tmp",
        dir=target_dir,
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as dst:
            dst.write(header_line)
            for row in rows:
                dst.write(row + "\n")
            dst.flush()
            os.fsync(dst.fileno())
        os.chmod(tmp_path, mode)
        os.replace(tmp_path, abs_path)
    except BaseException:
        os.unlink(tmp_path)
        raise


def clean_file(path: Union[str, os.PathLike], dry_run: bool = False) -> CleanStats:
    """Очищает CSV-файл от битых строк, выбросов и дубликатов.

    Тип файла определяется по заголовку. Корректные строки сохраняются
    в исходном порядке и в каноничном формате из main.py. При отсутствии
    изменений или при dry_run=True файл на диске не изменяется.
    """
    path_str = os.fspath(path)
    with open(path_str, "r", encoding="utf-8", newline="") as src:
        header_line = src.readline()
        if not header_line:
            raise InvalidHeaderError(f"файл {path_str!r} пуст, заголовок отсутствует")
        spec = detect_spec(header_line)
        changed = header_line != spec.header_line
        kept_rows: List[str] = []
        seen: Set[str] = set()
        read_count = 0
        duplicates = 0
        invalid = 0

        for raw_line in src:
            read_count += 1
            canonical = parse_row(raw_line, spec)
            if canonical is None:
                invalid += 1
                changed = True
                continue
            if canonical in seen:
                duplicates += 1
                changed = True
                continue
            seen.add(canonical)
            kept_rows.append(canonical)
            if raw_line != canonical + "\n":
                changed = True

    if changed and not dry_run:
        _write_atomic(path_str, spec.header_line, kept_rows)

    return CleanStats(
        path=path_str,
        kind=spec.kind,
        read=read_count,
        kept=len(kept_rows),
        removed=duplicates + invalid,
        duplicates=duplicates,
        invalid=invalid,
        changed=changed,
    )


def discover_default_files(directory: str = ".") -> List[str]:
    """Находит существующие в каталоге файлы temp_pressure.csv и accel.csv."""
    return [
        name
        for name in DEFAULT_CSV_FILES
        if os.path.exists(os.path.join(directory, name))
    ]


def format_stats(stats: CleanStats, dry_run: bool = False) -> str:
    """Форматирует строку статистики очистки для вывода в stdout."""
    line = (
        f"{stats.path}: kept={stats.kept}, removed={stats.removed}, "
        f"duplicates={stats.duplicates}, invalid={stats.invalid}"
    )
    if dry_run:
        return f"{line} (dry-run)"
    return line


def build_parser() -> argparse.ArgumentParser:
    """Создаёт парсер аргументов командной строки утилиты очистки CSV."""
    parser = argparse.ArgumentParser(
        prog="clean_csv.py",
        description=(
            "Пост-очистка CSV-файлов телеметрии (temp_pressure.csv и accel.csv): "
            "удаление битых строк, выбросов и дубликатов."
        ),
    )
    parser.add_argument(
        "files",
        nargs="*",
        metavar="FILE",
        help=(
            "пути к CSV-файлам; если не указаны, обрабатываются существующие "
            "в текущем каталоге temp_pressure.csv и accel.csv"
        ),
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="только подсчитать статистику без изменения файлов",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Точка входа CLI: очищает выбранные CSV-файлы и печатает отчёт."""
    parser = build_parser()
    args = parser.parse_args(argv)
    targets = list(args.files) if args.files else discover_default_files()
    if not targets:
        expected = ", ".join(DEFAULT_CSV_FILES)
        print(
            f"ошибка: в текущем каталоге не найдены файлы ({expected})",
            file=sys.stderr,
        )
        return 1

    exit_code = 0
    for path in targets:
        try:
            stats = clean_file(path, dry_run=args.dry_run)
        except (OSError, ValueError) as exc:
            print(f"ошибка ({path}): {exc}", file=sys.stderr)
            exit_code = 1
            continue
        print(format_stats(stats, dry_run=args.dry_run))
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
