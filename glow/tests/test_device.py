"""Тесты транспорта Device и исполнения программ в режиме устройства."""

import os
import pty
import termios
import time
import tty

import pytest

import main
from helpers import parse_source, run_cli


def _open_pty_pair():
    """Создаёт PTY-пару и переводит slave в raw-режим без эха."""
    master_fd, slave_fd = pty.openpty()
    tty.setraw(slave_fd, termios.TCSANOW)
    return master_fd, slave_fd, os.ttyname(slave_fd)


def test_device_greeting_and_ok_exchange():
    master_fd, slave_fd, slave_path = _open_pty_pair()
    logs = []
    try:
        os.write(master_fd, b"READY\nOK\n")
        frame = "F" + "FF0000" + ("000000" * 7)
        with main.Device(slave_path, out=logs.append, timeout=0.2, greeting_timeout=0.1) as dev:
            dev.send_frame(frame)
        assert logs == [
            "<- READY",
            f"-> {frame}",
            "<- OK",
        ]
    finally:
        os.close(master_fd)
        os.close(slave_fd)


def test_device_without_greeting_continues():
    master_fd, slave_fd, slave_path = _open_pty_pair()
    logs = []
    try:
        frame = "F" + ("000000" * 8)
        with main.Device(slave_path, out=logs.append, timeout=0.2, greeting_timeout=0.05) as dev:
            os.write(master_fd, b"OK\r\n")
            dev.send_frame(frame)
        assert logs == [f"-> {frame}", "<- OK"]
    finally:
        os.close(master_fd)
        os.close(slave_fd)


def test_device_err_and_unexpected_response():
    master_fd, slave_fd, slave_path = _open_pty_pair()
    frame = "F" + ("000000" * 8)
    try:
        with main.Device(slave_path, out=lambda _: None, timeout=0.2, greeting_timeout=0.02) as dev:
            os.write(master_fd, b"ERR\n")
            with pytest.raises(main.DeviceError) as exc_err:
                dev.send_frame(frame)
            assert str(exc_err.value) == f"на кадр {frame} устройство ответило ERR"

            os.write(master_fd, b"WAT\n")
            with pytest.raises(main.DeviceError) as exc_bad:
                dev.send_frame(frame)
            assert str(exc_bad.value) == f"неожиданный ответ устройства на кадр {frame}: 'WAT'"
    finally:
        os.close(master_fd)
        os.close(slave_fd)


def test_device_response_timeout_and_zero_timeout():
    master_fd, slave_fd, slave_path = _open_pty_pair()
    frame = "F" + ("000000" * 8)
    try:
        with main.Device(slave_path, out=lambda _: None, timeout=0.05, greeting_timeout=0.0) as dev:
            with pytest.raises(main.DeviceError) as exc_info:
                dev.send_frame(frame)
            assert str(exc_info.value) == f"устройство не ответило на кадр {frame}"
    finally:
        os.close(master_fd)
        os.close(slave_fd)


def test_device_eof_and_os_read_error(monkeypatch):
    master_fd, slave_fd, slave_path = _open_pty_pair()
    frame = "F" + ("000000" * 8)
    try:
        dev = main.Device(slave_path, out=lambda _: None, timeout=0.1, greeting_timeout=0.02)
        dev.open()
        # Закрываем master (и наш дубликат slave), чтобы на slave пришёл реальный EOF.
        os.close(master_fd)
        master_fd = -1
        os.close(slave_fd)
        slave_fd = -1
        assert dev._read_line(0.1) is None
        dev.close()
    finally:
        if master_fd != -1:
            os.close(master_fd)
        if slave_fd != -1:
            os.close(slave_fd)

    # Имитируем EOF и OSError при чтении ответа на отправленный кадр.
    master_fd2, slave_fd2, slave_path2 = _open_pty_pair()
    try:
        with main.Device(slave_path2, out=lambda _: None, timeout=0.1, greeting_timeout=0.0) as dev:
            os.write(master_fd2, b"part")
            monkeypatch.setattr(os, "read", lambda _fd, _n: b"")
            with pytest.raises(main.DeviceError) as exc_eof:
                dev.send_frame(frame)
            assert str(exc_eof.value) == f"устройство не ответило на кадр {frame}"

            os.write(master_fd2, b"part")

            def broken_read(_fd, _n):
                raise OSError(5, "Input/output error")

            monkeypatch.setattr(os, "read", broken_read)
            with pytest.raises(main.DeviceError) as exc_io:
                dev.send_frame(frame)
            assert str(exc_io.value) == f"устройство не ответило на кадр {frame}"
    finally:
        os.close(master_fd2)
        os.close(slave_fd2)


def test_device_open_errors(tmp_path):
    missing = str(tmp_path / "no_such_tty")
    with pytest.raises(main.DeviceError) as exc_missing:
        main.Device(missing).open()
    assert f"не удалось открыть порт '{missing}'" in str(exc_missing.value)

    regular_file = tmp_path / "not_a_tty.txt"
    regular_file.write_text("hello", encoding="utf-8")
    with pytest.raises(main.DeviceError) as exc_tty:
        main.Device(str(regular_file)).open()
    assert f"не удалось открыть порт '{regular_file}'" in str(exc_tty.value)


def test_device_write_errors_and_safe_close():
    master_fd, slave_fd, slave_path = _open_pty_pair()
    frame = "F" + ("000000" * 8)
    try:
        dev = main.Device(slave_path, out=lambda _: None, timeout=0.1, greeting_timeout=0.0)
        dev.open()
        dev.close()
        with pytest.raises(main.DeviceError) as exc_closed:
            dev.send_frame(frame)
        assert "не удалось записать кадр в порт" in str(exc_closed.value)

        # Закрываем дескриптор напрямую: os.write и повторный close() должны выстоять.
        dev.open()
        os.close(dev._fd)
        with pytest.raises(main.DeviceError) as exc_badfd:
            dev.send_frame(frame)
        assert "не удалось записать кадр в порт" in str(exc_badfd.value)
        dev.close()
    finally:
        os.close(master_fd)
        os.close(slave_fd)


def test_device_mode_wait_uses_injected_sleeper():
    master_fd, slave_fd, slave_path = _open_pty_pair()
    sleeps = []
    logs = []
    program = parse_source(
        "leds 2;\n"
        "set 0 color #FF0000;\n"
        "set 0 brightness 50%;\n"
        "on 0;\n"
        "wait 500ms;\n"
        "wait 1s;\n"
        "off 0;\n"
    )
    try:
        os.write(master_fd, b"OK\nOK\nOK\nOK\n")
        with main.Device(slave_path, out=logs.append, timeout=0.2, greeting_timeout=0.0) as dev:
            main.Interpreter(out=logs.append, sleeper=sleeps.append).run(program, device=dev)
        assert sleeps == [0.5, 1.0]
        expected_on = "F" + "800000" + ("000000" * 7)
        expected_off = "F" + ("000000" * 8)
        assert logs == [
            f"-> {expected_off}",
            "<- OK",
            f"-> {expected_off}",
            "<- OK",
            f"-> {expected_on}",
            "<- OK",
            f"-> {expected_off}",
            "<- OK",
        ]
    finally:
        os.close(master_fd)
        os.close(slave_fd)


def test_device_cli_integration_and_max_8_leds_limit(tmp_path, monkeypatch):
    # > 8 LED в режиме устройства — ошибка ещё до открытия порта.
    code, out, err = run_cli(
        tmp_path,
        "leds 9;\non 0;\n",
        extra_args=["--device", "/dev/null"],
    )
    assert code == 1
    assert out == ""
    assert err == "Строка 1: в режиме устройства поддерживается не более 8 светодиодов (задано 9)\n"

    # Полный прогон main.main([prog, "--device", slave_path]) через pty.
    master_fd, slave_fd, slave_path = _open_pty_pair()
    monkeypatch.setattr(time, "sleep", lambda _sec: None)
    try:
        os.write(master_fd, b"READY\nOK\nOK\nOK\n")
        # В этом тесте реальный Device использует greeting_timeout=1.0, но READY уже в буфере,
        # поэтому _read_line сразу возвращает READY без ожидания.
        code, out, err = run_cli(
            tmp_path,
            "leds 1;\nset 0 color #FF0000;\non 0;\nwait 500ms;\noff 0;\n",
            extra_args=["--device", slave_path],
        )
        assert code == 0
        assert err == ""
        frame_off = "F" + ("000000" * 8)
        frame_on = "F" + "FF0000" + ("000000" * 7)
        assert out == (
            "<- READY\n"
            f"-> {frame_off}\n"
            "<- OK\n"
            f"-> {frame_on}\n"
            "<- OK\n"
            f"-> {frame_off}\n"
            "<- OK\n"
        )
    finally:
        os.close(master_fd)
        os.close(slave_fd)
