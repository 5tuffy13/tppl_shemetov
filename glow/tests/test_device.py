"""Тесты транспорта Device и исполнения программ в режиме устройства."""

import os
import pty
import select
import termios
import threading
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


def _make_responder_out(master_fd, logs, responses):
    """Возвращает callback out, который пишет ответ в master после строки '-> ...'."""
    pending = list(responses)

    def _out(msg: str) -> None:
        logs.append(msg)
        if msg.startswith("-> ") and pending:
            os.write(master_fd, pending.pop(0))

    return _out


def test_device_greeting_and_ok_exchange():
    master_fd, slave_fd, slave_path = _open_pty_pair()
    logs = []
    try:
        assert main.Device(slave_path).greeting_timeout == 3.0
        os.write(master_fd, b"READY\n")
        frame = "F" + "FF0000" + ("000000" * 7)
        out = _make_responder_out(master_fd, logs, [b"OK\n"])
        with main.Device(slave_path, out=out, timeout=0.2, greeting_timeout=0.2) as dev:
            dev.send_frame(frame)
        assert logs == [
            "<- READY",
            f"-> {frame}",
            "<- OK",
        ]
    finally:
        os.close(master_fd)
        os.close(slave_fd)


def test_device_boot_noise_before_ready():
    master_fd, slave_fd, slave_path = _open_pty_pair()
    logs = []
    try:
        os.write(master_fd, b"\r\nets Jan  8 2013\r\nboot mode:(3,6)\nREADY\n")
        frame = "F" + "00FF00" + ("000000" * 7)
        out = _make_responder_out(master_fd, logs, [b"OK\n"])
        with main.Device(slave_path, out=out, timeout=0.2, greeting_timeout=0.2) as dev:
            dev.send_frame(frame)
        assert logs == [
            "<- READY",
            f"-> {frame}",
            "<- OK",
        ]
    finally:
        os.close(master_fd)
        os.close(slave_fd)


def test_device_late_ready_after_open_starts():
    master_fd, slave_fd, slave_path = _open_pty_pair()
    logs = []

    def send_delayed_ready():
        time.sleep(0.03)
        os.write(master_fd, b"init\r\n")
        time.sleep(0.03)
        os.write(master_fd, b"READY\n")

    sender = threading.Thread(target=send_delayed_ready, daemon=True)
    try:
        sender.start()
        frame = "F" + "0000FF" + ("000000" * 7)
        out = _make_responder_out(master_fd, logs, [b"OK\n"])
        with main.Device(slave_path, out=out, timeout=0.2, greeting_timeout=0.5) as dev:
            dev.send_frame(frame)
        assert logs == [
            "<- READY",
            f"-> {frame}",
            "<- OK",
        ]
    finally:
        sender.join(timeout=1.0)
        os.close(master_fd)
        os.close(slave_fd)


def test_device_without_greeting_and_noise_only_continues():
    master_fd, slave_fd, slave_path = _open_pty_pair()
    logs = []
    try:
        os.write(master_fd, b"boot noise without ready\n")
        frame = "F" + ("000000" * 8)
        out = _make_responder_out(master_fd, logs, [b"OK\r\n"])
        with main.Device(slave_path, out=out, timeout=0.2, greeting_timeout=0.05) as dev:
            dev.send_frame(frame)
        assert logs == [f"-> {frame}", "<- OK"]
    finally:
        os.close(master_fd)
        os.close(slave_fd)


def test_device_drain_input_discards_stale_data_and_buffer():
    master_fd, slave_fd, slave_path = _open_pty_pair()
    logs = []
    try:
        os.write(master_fd, b"READY\nLEFTOVER\n")
        frame = "F" + "112233" + ("000000" * 7)
        out = _make_responder_out(master_fd, logs, [b"OK\n", b"OK\n"])
        with main.Device(slave_path, out=out, timeout=0.2, greeting_timeout=0.2) as dev:
            # Имитируем незавершённый кусок в _buf и >256 байт грязи в порту.
            dev._buf.extend(b"partial_buf")
            os.write(master_fd, (b"JUNK\n" * 70) + b"tail")
            dev.send_frame(frame)
            assert dev._buf == bytearray()
            dev.send_frame(frame)
        assert logs == [
            "<- READY",
            f"-> {frame}",
            "<- OK",
            f"-> {frame}",
            "<- OK",
        ]
    finally:
        os.close(master_fd)
        os.close(slave_fd)


def test_device_err_and_unexpected_response():
    master_fd, slave_fd, slave_path = _open_pty_pair()
    logs = []
    frame = "F" + ("000000" * 8)
    try:
        out = _make_responder_out(master_fd, logs, [b"ERR\n", b"WAT\n"])
        with main.Device(slave_path, out=out, timeout=0.2, greeting_timeout=0.02) as dev:
            with pytest.raises(main.DeviceError) as exc_err:
                dev.send_frame(frame)
            assert str(exc_err.value) == f"на кадр {frame} устройство ответило ERR"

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

    # Имитируем EOF и OSError при чтении ответа на отправленный кадр (и при дренаже).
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

        # Закрываем дескриптор напрямую: дренаж должен выстоять, а os.write и close() не упасть.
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
        out = _make_responder_out(master_fd, logs, [b"OK\n"] * 4)
        with main.Device(slave_path, out=out, timeout=0.2, greeting_timeout=0.0) as dev:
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

    # Полный прогон main.main([prog, "--device", slave_path]) через pty с честным responder-потоком.
    master_fd, slave_fd, slave_path = _open_pty_pair()
    monkeypatch.setattr(time, "sleep", lambda _sec: None)
    stop_event = threading.Event()
    received_frames = []

    def responder():
        buf = bytearray()
        while not stop_event.is_set():
            try:
                ready, _, _ = select.select([master_fd], [], [], 0.02)
            except (OSError, ValueError):
                return
            if not ready:
                continue
            try:
                chunk = os.read(master_fd, 4096)
            except OSError:
                return
            if not chunk:
                return
            buf.extend(chunk)
            while True:
                idx = buf.find(b"\n")
                if idx == -1:
                    break
                line = bytes(buf[:idx]).rstrip(b"\r").decode("ascii", errors="replace")
                del buf[: idx + 1]
                if line:
                    received_frames.append(line)
                    os.write(master_fd, b"OK\n")

    worker = threading.Thread(target=responder, daemon=True)
    try:
        os.write(master_fd, b"READY\n")
        worker.start()
        code, out, err = run_cli(
            tmp_path,
            "leds 1;\nset 0 color #FF0000;\non 0;\nwait 500ms;\noff 0;\n",
            extra_args=["--device", slave_path],
        )
        assert code == 0
        assert err == ""
        frame_off = "F" + ("000000" * 8)
        frame_on = "F" + "FF0000" + ("000000" * 7)
        assert received_frames == [frame_off, frame_on, frame_off]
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
        stop_event.set()
        worker.join(timeout=1.0)
        os.close(master_fd)
        os.close(slave_fd)
