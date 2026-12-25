import os
import runpy
import sys
from pathlib import Path

import pytest

import clean_csv


def test_detect_spec_by_header_regardless_of_filename() -> None:
    tp_spec = clean_csv.detect_spec("timestamp_us,temperature,pressure\n")
    assert tp_spec.kind == "temp_pressure"

    ac_spec = clean_csv.detect_spec("timestamp_us,x,y,z\r\n")
    assert ac_spec.kind == "accel"


def test_detect_spec_rejects_invalid_headers() -> None:
    for bad in [
        "timestamp_us,temperature\n",
        "foo,bar,baz\n",
        "timestamp_us,x,y,z,extra\n",
        "\n",
        "timestamp_us,x\x00,y,z\n",
        'timestamp_us,"x"bad,y,z\n',
    ]:
        with pytest.raises(clean_csv.InvalidHeaderError):
            clean_csv.detect_spec(bad)


def test_parse_row_valid_and_canonical_temp_pressure() -> None:
    spec = clean_csv.TEMP_PRESSURE_SPEC
    assert (
        clean_csv.parse_row("1704067200000000,-50,500\n", spec)
        == "1704067200000000,-50.00,500"
    )
    assert (
        clean_csv.parse_row('"1893456000000000", 100.0 , 1500 \n', spec)
        == "1893456000000000,100.00,1500"
    )
    assert (
        clean_csv.parse_row("1770000000125000,24.1,1012\n", spec)
        == "1770000000125000,24.10,1012"
    )


def test_parse_row_valid_accel() -> None:
    spec = clean_csv.ACCEL_SPEC
    assert (
        clean_csv.parse_row("1770000000100000,-500,0,500\n", spec)
        == "1770000000100000,-500,0,500"
    )


@pytest.mark.parametrize(
    "line",
    [
        "",
        "   \n",
        "\r\n",
        "1770000000125000,24.15,1012\x00\n",
        '1770000000125000,"24.15"bad,1012\n',
        "1770000000125000,24.15\n",
        "1770000000125000,24.15,1012,extra\n",
        "1770000000125000,24.15,1012,\n",
        "timestamp_us,temperature,pressure\n",
        "timestamp_us,x,y,z\n",
        "not_an_int,24.15,1012\n",
        "1770000000125000,abc,1012\n",
        "1770000000125000,24.15,1012.5\n",
        "1770000000125000,,1012\n",
        "1770_000000125000,24.15,1012\n",
        "1770000000125000,2_4.15,1012\n",
        "1770000000125000,١٢.5,1012\n",
        "1770000000125000,nan,1012\n",
        "1770000000125000,inf,1012\n",
        "1770000000125000,-inf,1012\n",
        "1704067199999999,24.15,1012\n",
        "1893456000000001,24.15,1012\n",
        "1770000000125000,-50.01,1012\n",
        "1770000000125000,100.01,1012\n",
        "1770000000125000,24.15,499\n",
        "1770000000125000,24.15,1501\n",
    ],
)
def test_parse_row_rejects_invalid_temp_pressure_lines(line: str) -> None:
    assert clean_csv.parse_row(line, clean_csv.TEMP_PRESSURE_SPEC) is None


@pytest.mark.parametrize(
    "line",
    [
        "1770000000100000,-501,0,0\n",
        "1770000000100000,0,501,0\n",
        "1770000000100000,0,0,501\n",
        "1770000000100000,1,2\n",
        "1770000000100000,1,2,3.5\n",
    ],
)
def test_parse_row_rejects_invalid_accel_lines(line: str) -> None:
    assert clean_csv.parse_row(line, clean_csv.ACCEL_SPEC) is None


def test_clean_file_temp_pressure_preserves_order_and_canonicalizes(tmp_path: Path) -> None:
    csv_path = tmp_path / "custom_sensor_dump.csv"
    csv_path.write_text(
        "\n".join(
            [
                "timestamp_us,temperature,pressure",
                "1770000000125000,24.1,1012",
                "",
                "timestamp_us,temperature,pressure",
                "1770000000125000,999.99,-500",
                "1770000000125000,999.99,-500",
                "1770000000625000,nan,1013",
                "1770000000125000,24.10,1012",
                "1770000001125000,24.20,1013",
                "1770000000625000,24.18,1014",
                "broken,row",
                "1770000001125000,24.2,1013",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    os.chmod(csv_path, 0o644)

    stats = clean_csv.clean_file(csv_path)
    assert stats == clean_csv.CleanStats(
        path=str(csv_path),
        kind="temp_pressure",
        read=11,
        kept=3,
        removed=8,
        duplicates=2,
        invalid=6,
        changed=True,
    )
    assert csv_path.read_text(encoding="utf-8") == (
        "timestamp_us,temperature,pressure\n"
        "1770000000125000,24.10,1012\n"
        "1770000001125000,24.20,1013\n"
        "1770000000625000,24.18,1014\n"
    )
    assert (csv_path.stat().st_mode & 0o777) == 0o644
    assert [p.name for p in tmp_path.iterdir()] == ["custom_sensor_dump.csv"]


def test_clean_file_accel_detected_by_header_not_name(tmp_path: Path) -> None:
    csv_path = tmp_path / "temp_pressure.csv"
    csv_path.write_text(
        "timestamp_us,x,y,z\n"
        "1770000000100000,12,-4,9\n"
        "1770000000100000,12,-4,9\n"
        "1770000000200000,600,0,0\n"
        "1770000000300000,15,-3,11\n",
        encoding="utf-8",
    )

    stats = clean_csv.clean_file(csv_path)
    assert stats.kind == "accel"
    assert stats.read == 4
    assert stats.kept == 2
    assert stats.duplicates == 1
    assert stats.invalid == 1
    assert stats.removed == 2
    assert stats.changed is True
    assert csv_path.read_text(encoding="utf-8") == (
        "timestamp_us,x,y,z\n"
        "1770000000100000,12,-4,9\n"
        "1770000000300000,15,-3,11\n"
    )


def test_clean_file_unchanged_skips_rewrite(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    csv_path = tmp_path / "accel.csv"
    content = (
        "timestamp_us,x,y,z\n"
        "1770000000100000,12,-4,9\n"
        "1770000000600000,15,-3,11\n"
    )
    csv_path.write_text(content, encoding="utf-8")
    before_inode = csv_path.stat().st_ino

    called = False

    def fail_write(*_args: object, **_kwargs: object) -> None:
        nonlocal called
        called = True
        raise AssertionError("не должно перезаписывать неизменённый файл")

    monkeypatch.setattr(clean_csv, "_write_atomic", fail_write)

    stats = clean_csv.clean_file(csv_path)
    assert not called
    assert stats.changed is False
    assert stats.read == 2
    assert stats.kept == 2
    assert stats.removed == 0
    assert csv_path.stat().st_ino == before_inode

    header_only = tmp_path / "empty_data.csv"
    header_only.write_text("timestamp_us,temperature,pressure\n", encoding="utf-8")
    header_stats = clean_csv.clean_file(header_only)
    assert header_stats.changed is False
    assert header_stats.read == 0
    assert header_stats.kept == 0


def test_clean_file_dry_run_does_not_modify_file(tmp_path: Path) -> None:
    csv_path = tmp_path / "temp_pressure.csv"
    original = (
        "timestamp_us,temperature,pressure\n"
        "1770000000125000,24.1,1012\n"
        "1770000000125000,24.10,1012\n"
        "1770000000625000,999.99,1013\n"
    )
    csv_path.write_text(original, encoding="utf-8")
    before_inode = csv_path.stat().st_ino

    stats = clean_csv.clean_file(csv_path, dry_run=True)
    assert stats.changed is True
    assert stats.read == 3
    assert stats.kept == 1
    assert stats.duplicates == 1
    assert stats.invalid == 1
    assert stats.removed == 2
    assert csv_path.read_text(encoding="utf-8") == original
    assert csv_path.stat().st_ino == before_inode


def test_clean_file_empty_bad_header_missing_and_encoding_errors(tmp_path: Path) -> None:
    empty = tmp_path / "empty.csv"
    empty.write_text("", encoding="utf-8")
    with pytest.raises(clean_csv.InvalidHeaderError):
        clean_csv.clean_file(empty)

    bad_header = tmp_path / "bad.csv"
    bad_header.write_text("a,b,c\n1,2,3\n", encoding="utf-8")
    with pytest.raises(clean_csv.InvalidHeaderError):
        clean_csv.clean_file(bad_header)

    with pytest.raises(FileNotFoundError):
        clean_csv.clean_file(tmp_path / "missing.csv")

    bad_utf8 = tmp_path / "binary.csv"
    bad_utf8.write_bytes(b"\xff\xfe\xfd\n")
    with pytest.raises(UnicodeDecodeError):
        clean_csv.clean_file(bad_utf8)


def test_clean_file_atomic_write_error_keeps_original_and_cleans_tmp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    csv_path = tmp_path / "accel.csv"
    original = (
        "timestamp_us,x,y,z\n"
        "1770000000100000,12,-4,9\n"
        "1770000000100000,12,-4,9\n"
    )
    csv_path.write_text(original, encoding="utf-8")

    def failing_replace(_src: str, _dst: str) -> None:
        raise OSError("replace failed")

    monkeypatch.setattr(os, "replace", failing_replace)

    with pytest.raises(OSError, match="replace failed"):
        clean_csv.clean_file(csv_path)

    assert csv_path.read_text(encoding="utf-8") == original
    assert [p.name for p in tmp_path.iterdir()] == ["accel.csv"]


def test_cli_explicit_files_and_dry_run(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tp = tmp_path / "one.csv"
    ac = tmp_path / "two.csv"
    tp_raw = (
        "timestamp_us,temperature,pressure\n"
        "1770000000125000,24.15,1012\n"
        "1770000000125000,24.15,1012\n"
    )
    tp.write_text(tp_raw, encoding="utf-8")
    ac.write_text(
        "timestamp_us,x,y,z\n"
        "1770000000100000,12,-4,9\n"
        "1770000000200000,999,0,0\n",
        encoding="utf-8",
    )

    rc_dry = clean_csv.main(["--dry-run", str(tp)])
    assert rc_dry == 0
    out_dry = capsys.readouterr()
    assert out_dry.err == ""
    assert out_dry.out.strip() == f"{tp}: kept=1, removed=1, duplicates=1, invalid=0 (dry-run)"
    assert tp.read_text(encoding="utf-8") == tp_raw

    rc = clean_csv.main([str(tp), str(ac)])
    assert rc == 0
    out = capsys.readouterr()
    assert out.err == ""
    assert out.out.splitlines() == [
        f"{tp}: kept=1, removed=1, duplicates=1, invalid=0",
        f"{ac}: kept=1, removed=1, duplicates=0, invalid=1",
    ]
    assert tp.read_text(encoding="utf-8") == (
        "timestamp_us,temperature,pressure\n1770000000125000,24.15,1012\n"
    )
    assert ac.read_text(encoding="utf-8") == (
        "timestamp_us,x,y,z\n1770000000100000,12,-4,9\n"
    )


def test_cli_without_arguments_uses_existing_defaults(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(tmp_path)

    rc_empty = clean_csv.main([])
    assert rc_empty == 1
    out_empty = capsys.readouterr()
    assert out_empty.out == ""
    assert "не найдены" in out_empty.err

    (tmp_path / "temp_pressure.csv").write_text(
        "timestamp_us,temperature,pressure\n"
        "1770000000125000,24.15,1012\n"
        "1770000000125000,24.15,1012\n",
        encoding="utf-8",
    )
    rc_one = clean_csv.main([])
    assert rc_one == 0
    out_one = capsys.readouterr()
    assert out_one.err == ""
    assert out_one.out.splitlines() == [
        "temp_pressure.csv: kept=1, removed=1, duplicates=1, invalid=0"
    ]

    (tmp_path / "accel.csv").write_text(
        "timestamp_us,x,y,z\n1770000000100000,12,-4,9\n",
        encoding="utf-8",
    )
    rc_both = clean_csv.main([])
    assert rc_both == 0
    out_both = capsys.readouterr()
    assert out_both.out.splitlines() == [
        "temp_pressure.csv: kept=1, removed=0, duplicates=0, invalid=0",
        "accel.csv: kept=1, removed=0, duplicates=0, invalid=0",
    ]


def test_cli_error_exit_codes_and_help(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    good = tmp_path / "good.csv"
    good.write_text(
        "timestamp_us,x,y,z\n1770000000100000,1,2,3\n",
        encoding="utf-8",
    )
    bad = tmp_path / "bad.csv"
    bad.write_text("wrong,header\n1,2\n", encoding="utf-8")
    missing = tmp_path / "missing.csv"

    rc = clean_csv.main([str(missing), str(bad), str(good)])
    assert rc == 1
    captured = capsys.readouterr()
    assert captured.out.splitlines() == [
        f"{good}: kept=1, removed=0, duplicates=0, invalid=0"
    ]
    assert str(missing) in captured.err
    assert str(bad) in captured.err

    with pytest.raises(SystemExit) as exc_help:
        clean_csv.main(["--help"])
    assert exc_help.value.code == 0
    help_out = capsys.readouterr().out
    assert "Пост-очистка CSV-файлов телеметрии" in help_out


def test_main_module_entrypoint(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    csv_path = tmp_path / "temp_pressure.csv"
    csv_path.write_text(
        "timestamp_us,temperature,pressure\n1770000000125000,24.15,1012\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(sys, "argv", ["clean_csv.py", str(csv_path)])
    with pytest.raises(SystemExit) as exc_info:
        runpy.run_path(str(Path(clean_csv.__file__)), run_name="__main__")
    assert exc_info.value.code == 0
    assert "kept=1, removed=0, duplicates=0, invalid=0" in capsys.readouterr().out
